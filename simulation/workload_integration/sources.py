"""Read the original sources using only the recorded fields needed for replay."""

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import file_digest
import io
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from .ledger import EPOCH, Event, Observer, make_hours, timestamp


HOUR_DELTA = timedelta(hours=1)
WEEK = timedelta(days=7)
HASHES = {
    "bank": "183c5e5189282779c811c78c33ff936351b3dd201165d612211fc220936f8249",
    "volvo": "6ec2136c607648608655802486df97a866f351668751b7ecbca51e1f8715d522",
    "uci": "6294e29a311647306bfdfc85783f7df66517c197b9cd49aa5ee36ba9c525d1d6",
}


@dataclass(frozen=True)
class Series:
    first_hour: datetime
    evaluation_start: datetime
    stop: datetime
    counts: list[tuple[int, int]]
    local_zone: ZoneInfo | None
    audit: dict


def verify_original(path, dataset):
    with path.open("rb") as raw:
        digest = file_digest(raw, "sha256").hexdigest()
    if digest != HASHES[dataset]:
        raise ValueError(f"Unexpected version of the {dataset} source")


def kind(element):
    return element.tag.rsplit("}", 1)[-1]


def read_traces(path: Path):
    with gzip.open(path, "rb") as raw:
        parser = ET.iterparse(raw, events=("start", "end"))
        _, root = next(parser)
        for phase, node in parser:
            if phase == "end" and kind(node) == "trace":
                yield [{field.get("key"): field.get("value") for field in event}
                       for event in node if kind(event) == "event"]
                root.remove(node)


def bank(path):
    events = []
    for trace, items in enumerate(read_traces(path), 1):
        for order, row in enumerate(items, 1):
            if row.get("concept:name") == "W_Validate application":
                events.append(Event(timestamp(row["time:timestamp"]), trace, order, row["lifecycle:transition"]))
    events.sort()
    observer = Observer()
    for event in events:
        observer.apply(event)
    if len(events) != sum(observer.counts.values()):
        raise ValueError("Bank event accounting failed")
    first, cut, stop = (datetime(y, m, d, tzinfo=timezone.utc)
                        for y, m, d in ((2016, 1, 1), (2016, 10, 1), (2017, 1, 1)))
    hours = make_hours(events, timestamp(first.isoformat()), timestamp(stop.isoformat()))
    counts = [(row["outcomes"]["first_start"], row["outcomes"]["resume"]) for row in hours]
    return Series(first, cut, stop, counts, ZoneInfo("Europe/Amsterdam"), {
        "source_events": len(events), "observer_counts": dict(observer.counts),
        "incompatible": dict(observer.incompatible), "ready_waiting_observable": False,
    })


def record(clock, status, detail=""):
    """Convert one source status to a recorded state marker."""
    if status == "active" or (status == "accepted" and detail == "in progress"):
        return clock, "active"
    if status.startswith("awaiting ") or (status == "accepted" and (detail == "wait" or detail.startswith("wait - "))):
        return clock, "paused"
    if status in ("completed", "resolved", "closed", "canceled", "cancelled"):
        return clock, "closed"
    return clock, None


def ticket_targets(records):
    seen = active_spell = paused = False
    for clock, state in records:
        if state == "active":
            if not seen:
                yield clock, 0
                seen = True
            elif paused:
                yield clock, 1
            active_spell, paused = True, False
        elif state == "paused" and active_spell:
            paused = True
        elif state == "closed":
            active_spell = paused = False


def complete_weeks(first, last):
    def monday(time):
        return time.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=time.weekday())
    start, stop = monday(first) + WEEK, monday(last)
    weeks = (stop - start) // WEEK
    if weeks < 4:
        raise ValueError("Source range has fewer than four complete weeks")
    return start, start + (3 * weeks // 4) * WEEK, stop


def ticket_series(traces, zone, population, earlier=False):
    counts = defaultdict(lambda: [0, 0])
    first = last = None
    total_events = tickets = 0
    for trace in traces:
        tickets += 1
        rows = sorted(trace, key=lambda row: (row[0], row[1]))
        total_events += len(rows)
        if rows:
            first = rows[0][0] if first is None else min(first, rows[0][0])
            last = rows[-1][0] if last is None else max(last, rows[-1][0])
        for time, target in ticket_targets(record(time, state, detail) for time, _, state, detail in rows):
            counts[time.replace(minute=0, second=0, microsecond=0)][target] += 1
    if (tickets, total_events) != population:
        raise ValueError("Parsed population differs from the source record")
    start, cut, stop = complete_weeks(first, last)
    if earlier:
        cut, stop = start + 4 * WEEK, cut
    values = [tuple(counts[start + i * HOUR_DELTA]) for i in range((stop - start) // HOUR_DELTA)]
    return Series(start, cut, stop, values, zone, {
        "tickets": tickets, "source_events": total_events,
        "first_source_time": first.isoformat(), "last_source_time": last.isoformat(),
        "source_clock_without_timezone": zone is None,
    })


def volvo(path):
    def traces():
        for trace in read_traces(path):
            yield [(EPOCH + timedelta(microseconds=timestamp(row["time:timestamp"])), order,
                    row["concept:name"].strip().lower(), row["lifecycle:transition"].strip().lower())
                   for order, row in enumerate(trace)]
    return ticket_series(traces(), ZoneInfo("Europe/Brussels"), (7554, 65533))


def uci(path, earlier):
    traces = defaultdict(list)
    with ZipFile(path) as archive, archive.open("incident_event_log.csv") as raw:
        with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as text:
            for ordinal, row in enumerate(csv.DictReader(text)):
                time = datetime.strptime(row["sys_updated_at"].strip(), "%d/%m/%Y %H:%M")
                traces[row["number"]].append((time, ordinal, row["incident_state"].strip().lower(), ""))
    return ticket_series(traces.values(), None, (24918, 141712), earlier)


def load(path, dataset, phase):
    if phase == "earlier" and dataset != "uci":
        raise ValueError("The earlier-window protocol is defined for UCI only")
    verify_original(path, dataset)
    if dataset == "bank":
        return bank(path)
    if dataset == "volvo":
        return volvo(path)
    return uci(path, phase == "earlier")
