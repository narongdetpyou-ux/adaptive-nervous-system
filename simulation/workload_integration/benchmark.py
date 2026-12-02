"""Causal, reproducible workload replay for the integration round."""

import argparse
from collections import deque
import csv
import json
from pathlib import Path

import numpy as np

from .metrics import gates, metrics
from .online import Adaptive
from .sources import HOUR_DELTA, load


def replay(series, *, decline_guard=False):
    if series.first_hour + len(series.counts) * HOUR_DELTA != series.stop:
        raise ValueError("Series length does not match the hourly interval")
    # Settings frozen before the independent UCI evaluation.
    default = Adaptive(12, False, .5)
    no_floor = Adaptive(12, False, 0.) if decline_guard else None
    actual_history = deque(maxlen=24)
    weekly_history = deque(maxlen=24)
    rows = []
    for i, counts in enumerate(series.counts):
        time = series.first_hour + i * HOUR_DELTA
        clock = time.astimezone(series.local_zone) if series.local_zone else time
        forecast, weekly, persistence, low, shift = default.forecast(clock)
        use_no_floor = False
        if no_floor is not None:
            alternative, *_ = no_floor.forecast(clock)
            use_no_floor = shift and sum(actual_history) < sum(weekly_history)
            if use_no_floor:
                forecast = alternative
        if time >= series.evaluation_start:
            rows.append((time.isoformat(), *counts, *forecast, *weekly, *persistence,
                         int(low), int(shift), int(use_no_floor)))
        # Counts are delivered after the corresponding prediction.
        default.observe(counts)
        if no_floor is not None:
            no_floor.observe(counts)
            actual_history.append(float(sum(counts)))
            weekly_history.append(float(sum(weekly)))
    return rows


def evaluate(series, *, decline_guard=False):
    rows = replay(series, decline_guard=decline_guard)
    if not rows:
        raise ValueError("The evaluation window is empty")
    values = np.array([row[1:] for row in rows])
    actual = values[:, :2]
    if not np.any(actual):
        raise ValueError("No observed workload in the evaluation window")
    candidates = {name: metrics(actual, values[:, sl]) for name, sl in (
        ("adaptive", slice(2, 4)), ("weekly_mean", slice(4, 6)), ("persistence", slice(6, 8)))}
    passed = gates(candidates["adaptive"], candidates["weekly_mean"])
    return rows, {
        "evaluation_start": series.evaluation_start.isoformat(), "stop": series.stop.isoformat(),
        "source_audit": series.audit, "metrics": candidates, "gates": passed,
        "all_gates_passed": all(passed.values()),
        "low_support_hours": int(values[:, 8].sum()), "level_change_hours": int(values[:, 9].sum()),
        "decline_guard_hours": int(values[:, 10].sum()),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dataset", choices=("bank", "volvo", "uci"))
    cli.add_argument("--source", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--phase", choices=("main", "earlier"), default="main")
    cli.add_argument("--decline-guard", action="store_true", help="Replay the development-only decline sensitivity")
    args = cli.parse_args()
    if args.out.exists():
        cli.error("--out must be a new directory")
    series = load(args.source, args.dataset, args.phase)
    rows, summary = evaluate(series, decline_guard=args.decline_guard)
    summary.update(dataset=args.dataset, phase=args.phase, decline_guard=args.decline_guard)
    args.out.mkdir(parents=True)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    with (args.out / "forecasts.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("hour", "actual_start", "actual_resume", "adaptive_start", "adaptive_resume",
                         "weekly_start", "weekly_resume", "persistence_start", "persistence_resume",
                         "low_support", "level_change", "decline_guard"))
        writer.writerows(rows)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
