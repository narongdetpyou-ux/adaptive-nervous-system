"""Verify regional replication data against the pinned upstream manifest."""

import gzip
import json
import subprocess
from hashlib import file_digest, sha256
from pathlib import Path
from zipfile import ZipFile

from fetch_inputs import sequence_path

FIRST, LAST = 4878, 4908
ARCHIVE = "ANS_OSM_Thailand_September_Evidence.zip"
ARCHIVE_SHA = "653f17c598026095d8e2c16598fd727b5a214534bd7126b52213f005006b94b6"
MANIFEST_SHA = "f529396747abb3125eaed115f13525c79178641358d64206debf13d31b553095"
STYLE_SHA = "537c28ad9950ce857b0444e107860d1e1c033f70197994a3e32526c6dc062979"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Replication:
    def __init__(self, directory, first, last):
        self.root = Path(directory).resolve()
        self.replication = self.root / "replication"
        self.first, self.last = first, last
        raw = (self.root / "manifest.json").read_bytes()
        require(sha256(raw).hexdigest() == MANIFEST_SHA, "Unexpected manifest")
        manifest = json.loads(raw)
        self.states = {row["sequence"]: row for row in manifest["states"]
                       if first <= row["sequence"] <= last}
        self.snapshots = {row["sequence"]: row for row in manifest["snapshots"]
                          if row["sequence"] in (first, last)}
        require(list(self.states) == list(range(first, last + 1)), "Incomplete state range")
        require(set(self.snapshots) == {first, last}, "Missing boundary snapshot")

    def path(self, sequence, suffix):
        return (self.replication / sequence_path(sequence)).with_suffix(suffix)

    def verify_range(self, first, last):
        require(self.first <= first <= last <= self.last, f"Outside replay window: {first}–{last}")
        for sequence in range(first, last + 1):
            row = self.states[sequence]
            state = self.path(sequence, ".state.txt")
            raw = state.read_bytes()
            require(sha256(raw).hexdigest() == row["state_sha256"], f"State hash: {state}")
            fields = dict(line.split("=", 1) for line in raw.decode().splitlines()
                          if "=" in line)
            require(int(fields["sequenceNumber"]) == sequence and
                    fields["timestamp"].replace(r"\:", ":") == row["timestamp"],
                    f"State contents: {state}")
            if sequence > self.first:
                change = self.path(sequence, ".osc.gz")
                require(change.stat().st_size == row["bytes"] and digest(change) == row["sha256"],
                        f"Change bytes or hash: {change}")
                with gzip.open(change) as stream:
                    while stream.read(1024 * 1024):
                        pass

    def verify(self, style):
        self.verify_range(self.first, self.last)
        require(digest(style) == STYLE_SHA, "Unexpected osm2pgsql default.style")
        for sequence, row in self.snapshots.items():
            path = self.root / row["file"]
            require(path.stat().st_size == row["bytes"] and digest(path) == row["sha256"],
                    f"Snapshot bytes or hash: {path}")
            header = json.loads(subprocess.check_output(["osmium", "fileinfo", "-j", path]))
            fields = header["header"]["option"]
            require(int(fields["osmosis_replication_sequence_number"]) == sequence and
                    fields["osmosis_replication_timestamp"] == row["timestamp"] ==
                    self.states[sequence]["timestamp"] and
                    fields["osmosis_replication_base_url"].endswith(
                        ("thailand-updates", "thailand/updates")),
                    f"Unexpected PBF header: {path}")
        return {"snapshots": self.snapshots, "states": len(self.states),
                "diffs": len(self.states) - 1,
                "diff_bytes": sum(row["bytes"] for seq, row in self.states.items() if seq > self.first),
                "manifest_sha256": MANIFEST_SHA,
                "style_sha256": STYLE_SHA}


class September(Replication):
    def __init__(self, directory, archive=None):
        super().__init__(directory, FIRST, LAST)
        self.archive = archive if archive is not None else self.root / ARCHIVE

    def verify(self, style):
        archive = self.archive
        require(digest(archive) == ARCHIVE_SHA, "September ZIP hash mismatch")
        with ZipFile(archive) as bundle:
            require(sha256(bundle.read("benchmark/manifest.json")).hexdigest() == MANIFEST_SHA,
                    "Archive manifest differs")
        return {**super().verify(style), "archive_sha256": ARCHIVE_SHA}
