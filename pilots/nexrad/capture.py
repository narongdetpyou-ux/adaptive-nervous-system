"""Record when complete NEXRAD Level II volumes become usable by the pilot."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import threading
from time import monotonic, monotonic_ns
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

BUCKET = "unidata-nexrad-level2"
ENDPOINT = f"https://{BUCKET}.s3.amazonaws.com/"
STATIONS = ("KTLX", "KVNX", "KINX", "KFDR", "KSRX")
VOLUME = re.compile(r"([A-Z0-9]{4})(\d{8}_\d{6})_V\d{2}(?:\.gz)?")
POLL_SECONDS = 30
DRAIN_SECONDS = 180
VERSION = "nexrad-multistation-1"
SCHEMA = """
CREATE TABLE IF NOT EXISTS campaign (
    start_utc TEXT NOT NULL, cutoff_utc TEXT NOT NULL, configuration TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, utc TEXT NOT NULL, monotonic_ns INTEGER NOT NULL,
    boot_id TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listings (
    prefix TEXT PRIMARY KEY, started_utc TEXT NOT NULL, ended_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS volumes (
    id INTEGER PRIMARY KEY, station TEXT NOT NULL, object_key TEXT NOT NULL,
    etag TEXT NOT NULL, bytes INTEGER NOT NULL, scan_start_from_name_utc TEXT NOT NULL,
    archive_last_modified_utc TEXT, first_seen_utc TEXT,
    previous_check_started_utc TEXT, previous_check_ended_utc TEXT,
    role TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    retry_utc TEXT, sha256 TEXT, spool_path TEXT, ready_utc TEXT,
    ready_monotonic_ns INTEGER, ready_boot_id TEXT,
    UNIQUE (object_key, etag)
);
CREATE INDEX IF NOT EXISTS pending_by_station ON volumes(station, state, retry_utc, first_seen_utc);
"""


def stamp():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def prefixes_at(now, stations):
    dates = [now.date(), (now - timedelta(days=1)).date()]
    upcoming = (now + timedelta(minutes=2)).date()
    if upcoming != dates[0]:
        dates.append(upcoming)
    return [f"{date:%Y/%m/%d}/{station}/" for date in dates for station in stations]


@dataclass(frozen=True)
class Listing:
    prefix: str
    started: str
    ended: str
    pages: int
    volumes: list


def list_volumes(prefix):
    started = stamp()
    station = prefix.split("/")[3]
    volumes = []
    tokens = set()
    params = {"list-type": "2", "prefix": prefix}
    while True:
        request = Request(ENDPOINT + "?" + urlencode(params), headers={"Cache-Control": "no-cache"})
        with urlopen(request, timeout=8) as response:
            doc = ET.fromstring(response.read())
            observed = stamp()
        if doc.tag.split("}")[-1] != "ListBucketResult" or doc.findtext("{*}Prefix") != prefix:
            raise ValueError("Unexpected ListObjectsV2 response")
        for item in doc.findall("{*}Contents"):
            key = item.findtext("{*}Key")
            name = VOLUME.fullmatch(key[len(prefix):]) if key and key.startswith(prefix) else None
            if not name or name[1] != station:
                continue
            scan = datetime.strptime(name[2], "%Y%m%d_%H%M%S").replace(tzinfo=UTC)
            if scan.strftime("%Y/%m/%d") != prefix[:10]:
                raise ValueError(f"Unexpected scan day: {key}")
            size = int(item.findtext("{*}Size", "0"))
            etag = item.findtext("{*}ETag")
            if size <= 0 or not etag:
                raise ValueError(f"Missing object size or ETag: {key}")
            volumes.append((key, etag, size, scan.isoformat(), item.findtext("{*}LastModified"), observed))
        truncated = doc.findtext("{*}IsTruncated")
        if truncated == "false":
            return Listing(prefix, started, stamp(), len(tokens) + 1, volumes)
        token = doc.findtext("{*}NextContinuationToken")
        if truncated != "true" or not token or token in tokens:
            raise ValueError("Incomplete object listing")
        tokens.add(token)
        params["continuation-token"] = token


def download(row, spool):
    if shutil.disk_usage(spool).free < 1024**3 + row["bytes"]:
        raise OSError("Insufficient space for the capture")
    path = spool / f"{row['id']:06d}-{row['object_key'].rsplit('/', 1)[-1]}"
    partial = path.with_suffix(path.suffix + ".part")
    request = Request(ENDPOINT + quote(row["object_key"], safe="/"),
                      headers={"If-Match": row["etag"], "Accept-Encoding": "identity"})
    digest = hashlib.sha256()
    count = 0
    deadline = monotonic() + 120
    try:
        with urlopen(request, timeout=12) as response, partial.open("wb") as stream:
            for block in iter(lambda: response.read(256 * 1024), b""):
                if monotonic() > deadline:
                    raise TimeoutError("Full-object download exceeded its time budget")
                if count == 0 and not block.startswith((b"AR2V", b"ARCHIVE2", b"\x1f\x8b")):
                    raise ValueError("Unexpected Level II archive header")
                count += len(block)
                if count > row["bytes"]:
                    raise ValueError("Download is larger than the listed object")
                stream.write(block)
                digest.update(block)
            if count != row["bytes"]:
                raise ValueError(f"Read {count} of {row['bytes']} listed bytes")
            stream.flush()
            os.fsync(stream.fileno())
        partial.replace(path)
        fd = os.open(spool, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return path, digest.hexdigest()
    finally:
        partial.unlink(missing_ok=True)


class Capture:
    def __init__(self, root, stations, minutes):
        self.root = root
        self.stations = stations
        self.duration = timedelta(minutes=minutes)
        self.configuration = json.dumps(dict(version=VERSION, stations=stations, minutes=minutes,
                                             poll_s=POLL_SECONDS, bucket=BUCKET), sort_keys=True)
        self.boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        self.stop = threading.Event()
        self.drain = threading.Event()

    def connect(self):
        db = sqlite3.connect(self.root / "capture.sqlite3", timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        return db

    def event(self, db, kind, **detail):
        db.execute("INSERT INTO events(utc,monotonic_ns,boot_id,kind,detail) VALUES(?,?,?,?,?)",
                   (stamp(), monotonic_ns(), self.boot_id, kind, json.dumps(detail, sort_keys=True)))

    def save_listing(self, db, listing, *, initial=False, cutoff=None):
        prefix = listing.prefix
        station = prefix.split("/")[3]
        previous = db.execute("SELECT * FROM listings WHERE prefix=?", (prefix,)).fetchone()
        added = 0
        for key, etag, size, scan, modified, seen in listing.volumes:
            if cutoff and seen >= cutoff:
                continue
            known = db.execute("SELECT etag FROM volumes WHERE object_key=?", (key,)).fetchall()
            if any(row["etag"] == etag for row in known):
                continue
            if initial:
                role = "startup_inventory"
            elif known:
                role = "revision"
            else:
                role = "live" if previous else "unbracketed"
            prev_start, prev_end = (tuple(previous)[1:] if role == "live" else (None, None))
            db.execute("""
                INSERT INTO volumes(station,object_key,etag,bytes,scan_start_from_name_utc,
                  archive_last_modified_utc,first_seen_utc,previous_check_started_utc,
                  previous_check_ended_utc,role,state) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """, (station, key, etag, size, scan, modified, None if initial else seen,
                  prev_start, prev_end, role, "pending" if role == "live" else "inventory"))
            if not initial:
                self.event(db, "object_seen", station=station, key=key, etag=etag, role=role, observed_utc=seen)
            added += 1
        db.execute("REPLACE INTO listings VALUES(?,?,?)", (prefix, listing.started, listing.ended))
        self.event(db, "listing_ok", prefix=prefix, started_utc=listing.started,
                   ended_utc=listing.ended, pages=listing.pages, listed=len(listing.volumes),
                   added=added, startup=initial)

    def poll_listings(self, db, pool, prefixes, cutoff):
        pending = {pool.submit(list_volumes, prefix): prefix for prefix in prefixes}
        for future in as_completed(pending):
            try:
                listing = future.result()
            except (OSError, ValueError, ET.ParseError) as exc:
                with db:
                    self.event(db, "listing_error", prefix=pending[future], error=str(exc))
                continue
            with db:
                self.save_listing(db, listing, cutoff=cutoff)

    def bootstrap(self, db, pool):
        row = db.execute("SELECT * FROM campaign").fetchone()
        if row:
            if row["configuration"] != self.configuration:
                raise ValueError("Arguments differ from the saved campaign")
            with db:
                self.event(db, "collector_resumed")
            return row["cutoff_utc"]
        prefixes = prefixes_at(datetime.now(UTC), self.stations)
        listings = list(pool.map(list_volumes, prefixes))
        start = datetime.now(UTC)
        cutoff = (start + self.duration).isoformat(timespec="microseconds")
        with db:
            for listing in listings:
                self.save_listing(db, listing, initial=True)
            db.execute("INSERT INTO campaign VALUES(?,?,?)",
                       (start.isoformat(timespec="microseconds"), cutoff, self.configuration))
            self.event(db, "collection_started", cutoff_utc=cutoff)
        return cutoff

    def receive(self, db, row, cutoff):
        attempt = row["attempts"] + 1
        with db:
            db.execute("UPDATE volumes SET attempts=? WHERE id=?", (attempt, row["id"]))
            self.event(db, "download_started", station=row["station"], volume_id=row["id"], attempt=attempt)
        try:
            path, digest = download(row, self.root / "spool")
        except (OSError, ValueError) as exc:
            retry = datetime.now(UTC) + timedelta(seconds=min(15 * 2**min(attempt - 1, 4), 180))
            with db:
                db.execute("UPDATE volumes SET retry_utc=? WHERE id=?",
                           (retry.isoformat(timespec="microseconds"), row["id"]))
                self.event(db, "download_retry", station=row["station"], volume_id=row["id"],
                           attempt=attempt, error=str(exc))
            return

        with db:
            db.execute("BEGIN IMMEDIATE")
            duplicate = db.execute("""SELECT id FROM volumes WHERE station=? AND state='ready' AND sha256=?
                                      LIMIT 1""", (row["station"], digest)).fetchone()
            if duplicate:
                db.execute("UPDATE volumes SET state='duplicate', sha256=? WHERE id=?", (digest, row["id"]))
                self.event(db, "duplicate_content", volume_id=row["id"], kept_id=duplicate["id"])
                path.unlink(missing_ok=True)
                return
            ready = stamp()
            db.execute("""UPDATE volumes SET state='ready',sha256=?,spool_path=?,ready_utc=?,
                          ready_monotonic_ns=?,ready_boot_id=? WHERE id=?""",
                       (digest, str(path.relative_to(self.root)), ready, monotonic_ns(),
                        self.boot_id, row["id"]))
            self.event(db, "ready", station=row["station"], volume_id=row["id"],
                       ready_utc=ready, after_cutoff=ready >= cutoff)

    def download_station(self, station, cutoff):
        drain_end = (datetime.fromisoformat(cutoff) + timedelta(seconds=DRAIN_SECONDS)).isoformat(
            timespec="microseconds")
        with closing(self.connect()) as db:
            while not self.stop.is_set():
                if self.drain.is_set() and stamp() >= drain_end:
                    return
                row = db.execute("""
                    SELECT * FROM volumes WHERE station=? AND state='pending'
                    AND (retry_utc IS NULL OR retry_utc<=?) ORDER BY first_seen_utc, object_key LIMIT 1
                """, (station, stamp())).fetchone()
                if row:
                    self.receive(db, row, cutoff)
                elif self.drain.is_set() and not db.execute(
                        "SELECT 1 FROM volumes WHERE station=? AND state='pending' LIMIT 1", (station,)
                ).fetchone():
                    return
                else:
                    self.stop.wait(0.5)

    def run(self):
        (self.root / "spool").mkdir(parents=True, exist_ok=True)
        with (self.root / "capture.lock").open("a") as lock, closing(self.connect()) as db:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            if db.execute("SELECT 1 FROM events WHERE kind='collection_finished'").fetchone():
                return
            with ThreadPoolExecutor(max_workers=len(self.stations) * 3) as polls:
                cutoff = self.bootstrap(db, polls)
                print(json.dumps(dict(status="running", cutoff_utc=cutoff)), flush=True)
                with ThreadPoolExecutor(max_workers=len(self.stations)) as workers:
                    tasks = [workers.submit(self.download_station, station, cutoff) for station in self.stations]
                    try:
                        due = monotonic()
                        while not self.stop.is_set():
                            for task in tasks:
                                if task.done():
                                    task.result()
                            remaining = (datetime.fromisoformat(cutoff) - datetime.now(UTC)).total_seconds()
                            if remaining <= 0 or self.stop.wait(max(0, min(due - monotonic(), remaining))):
                                break
                            if stamp() >= cutoff:
                                break
                            self.poll_listings(db, polls, prefixes_at(datetime.now(UTC), self.stations), cutoff)
                            due += POLL_SECONDS
                            if due < monotonic():
                                missed = int((monotonic() - due) // POLL_SECONDS) + 1
                                due += missed * POLL_SECONDS
                                with db:
                                    self.event(db, "poll_slots_missed", count=missed)
                        self.drain.set()
                        for task in tasks:
                            task.result()
                    finally:
                        if not self.drain.is_set():
                            self.stop.set()
            with db:
                status = "collector_stopped" if self.stop.is_set() else "collection_finished"
                self.event(db, status)
            print(json.dumps(dict(status=status)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--stations", nargs="+", default=STATIONS)
    parser.add_argument("--minutes", type=int, default=60)
    args = parser.parse_args()
    if args.minutes < 1 or any(not re.fullmatch(r"[A-Z][A-Z0-9]{3}", s) for s in args.stations):
        parser.error("Provide a positive duration and four-character station IDs")
    if len(set(args.stations)) != len(args.stations):
        parser.error("Station IDs must be unique")
    capture = Capture(args.directory.resolve(), tuple(args.stations), args.minutes)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: capture.stop.set())
    capture.run()


if __name__ == "__main__":
    main()
