"""Measure direct grid work and reconstruct FIFO from the captured arrivals."""

import argparse
from contextlib import closing
from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import resource
import sqlite3
from time import perf_counter_ns, process_time_ns
from urllib.parse import quote

import netCDF4
import numpy as np
import pyart

from capture import BUCKET, ENDPOINT
from replay import replay_fifo

GRID = {
    "grid_shape": (1, 131, 131),
    "grid_limits": ((1000.0, 1000.0), (-65000.0, 65000.0), (-65000.0, 65000.0)),
    "grid_projection": {"proj": "pyart_aeqd", "_include_lon_0_lat_0": True},
    "fields": ["reflectivity"],
    "gridding_algo": "map_gates_to_grid",
    "weighting_function": "Barnes2",
    "roi_func": "dist_beam",
    "min_radius": 500.0,
}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def utc(value):
    return value.replace(tzinfo=UTC).isoformat(timespec="microseconds")


def grid_time(offset, units):
    return utc(netCDF4.num2date(offset, units, only_use_cftime_datetimes=False,
                               only_use_python_datetimes=True))


def build_grid(source, output, row):
    start = perf_counter_ns()
    cpu_start = process_time_ns()
    radar = pyart.io.read_nexrad_archive(str(source), include_fields=GRID["fields"])
    if radar.metadata.get("instrument_name") != row["station"]:
        raise ValueError("Radar station disagrees with the object key")
    gates = pyart.filters.GateFilter(radar)
    gates.exclude_invalid("reflectivity")
    gates.exclude_masked("reflectivity")
    grid = pyart.map.grid_from_radars((radar,), **GRID, gatefilters=(gates,))
    field = grid.fields["reflectivity"]
    values = np.ma.masked_invalid(field["data"])
    metadata = dict(id=row["id"], station=row["station"], object_key=row["object_key"],
                    source_sha256=row["sha256"], ready_utc=row["ready_utc"],
                    units=field["units"], projection=grid.projection,
                    axis_units=[grid.z["units"], grid.y["units"], grid.x["units"]],
                    origin=[float(grid.origin_latitude["data"][0]), float(grid.origin_longitude["data"][0]),
                            float(grid.origin_altitude["data"][0])],
                    scan_start_utc=grid_time(radar.time["data"].min(), radar.time["units"]),
                    scan_end_utc=grid_time(radar.time["data"].max(), radar.time["units"]))
    partial = output.with_suffix(".part")
    with partial.open("wb") as stream:
        np.savez(stream, reflectivity=values.filled(np.nan), mask=np.ma.getmaskarray(values),
                 x=grid.x["data"], y=grid.y["data"], z=grid.z["data"],
                 metadata=np.asarray(json.dumps(metadata, sort_keys=True)))
        stream.flush()
        os.fsync(stream.fileno())
    partial.replace(output)
    fd = os.open(output.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return {"elapsed_ns": perf_counter_ns() - start, "cpu_ns": process_time_ns() - cpu_start}


def validate_grid(source, output, row):
    with closing(pyart.io.nexrad_level2.NEXRADLevel2File(
        pyart.io.common.prepare_for_read(str(source))
    )) as volume:
        base, times = volume.get_times()
        if not len(times) or not np.isfinite(times).all():
            raise ValueError("Invalid source ray timestamps")
        scan_start, scan_end = [utc(base + timedelta(seconds=float(t))) for t in (times.min(), times.max())]
        origin = list(volume.location())
    with np.load(output, allow_pickle=False) as saved:
        meta = json.loads(saved["metadata"].item())
        checks = {"id": row["id"], "station": row["station"], "object_key": row["object_key"],
                  "source_sha256": row["sha256"], "ready_utc": row["ready_utc"],
                  "scan_start_utc": scan_start, "scan_end_utc": scan_end,
                  "units": "dBZ", "axis_units": ["m", "m", "m"], "origin": origin,
                  "projection": GRID["grid_projection"]}
        if any(meta[k] != v for k, v in checks.items()) or not scan_start <= scan_end <= row["ready_utc"]:
            raise ValueError("Saved grid metadata is inconsistent with the source")
        for axis, limit, points in zip("zyx", GRID["grid_limits"], GRID["grid_shape"]):
            if not np.array_equal(saved[axis], np.linspace(*limit, points)):
                raise ValueError(f"Saved grid coordinate mismatch for {axis}")
        values, mask = saved["reflectivity"], saved["mask"]
        if (values.shape != GRID["grid_shape"] or mask.shape != values.shape or mask.dtype != np.bool_
                or not np.array_equal(mask, np.isnan(values)) or not np.isfinite(values[~mask]).all()):
            raise ValueError("Saved grid reflectivity or mask is inconsistent")
        return dict(scan_start_utc=scan_start, scan_end_utc=scan_end, origin=origin,
                    valid_cells=int(np.count_nonzero(~mask)))


def input_rows(directory):
    database = directory / "capture.sqlite3"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        campaign = dict(db.execute("SELECT * FROM campaign").fetchone())
        if not db.execute("SELECT 1 FROM events WHERE kind='collection_finished'").fetchone():
            raise ValueError("The collection must have finished before analysis")
        missing = [dict(row) for row in db.execute("""
            SELECT station, object_key, role, state, attempts FROM volumes
            WHERE state='pending' OR role IN ('unbracketed','revision') ORDER BY id
        """)]
        events = dict(db.execute("SELECT kind, count(*) FROM events GROUP BY kind"))
        anomalies = [dict(row) for row in db.execute("""
            SELECT utc,kind,detail FROM events
            WHERE kind IN ('listing_error','poll_slots_missed','collector_resumed','download_retry')
            ORDER BY id
        """)]
        rows = [dict(row) for row in db.execute("""
            SELECT * FROM volumes WHERE role='live' AND state='ready' ORDER BY ready_utc,id
        """)]
    return campaign, missing, events, anomalies, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    directory = args.capture.resolve()
    campaign, missing, events, anomalies, rows = input_rows(directory)
    args.output.mkdir()
    jobs = []
    failures = []
    with (args.output / "jobs.jsonl").open("x") as receipts:
        for row in rows:
            source = directory / row["spool_path"]
            output = args.output / f"{row['id']:06d}.npz"
            try:
                if source.stat().st_size != row["bytes"] or sha256(source) != row["sha256"]:
                    raise ValueError("Source size or SHA-256 mismatch")
                timings = build_grid(source, output, row)
                verified = validate_grid(source, output, row)
            except (OSError, ValueError, KeyError) as exc:
                failures.append(dict(id=row["id"], station=row["station"], error=str(exc)))
                continue
            record = row | timings | verified | {
                "source_url": ENDPOINT + quote(row["object_key"], safe="/"),
                "grid_sha256": sha256(output),
            }
            jobs.append(record)
            print(json.dumps(record, sort_keys=True), file=receipts, flush=True)
            print(f"{row['station']} {row['id']} {timings['elapsed_ns'] / 1e9:.3f}s", flush=True)
    summary = dict(campaign=campaign, source=BUCKET, grid=GRID, pyart=pyart.__version__,
                   logical_cpus=sorted(os.sched_getaffinity(0)), events=events,
                   capture_anomalies=anomalies, excluded_or_pending=missing,
                   ready=len(rows), grids=len(jobs), failures=failures,
                   peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if not failures and jobs:
        summary["fifo"] = replay_fifo(jobs)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(dict(ready=len(rows), validated=len(jobs), errors=len(failures))), flush=True)
    if failures or not jobs:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
