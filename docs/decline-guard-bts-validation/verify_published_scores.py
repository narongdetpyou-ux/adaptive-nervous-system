"""Recompute the BTS scorecard from the files published in Git.

The metric formulas and decimal tolerance follow verify_results.py in the
original evidence ZIP. This check reads the published hourly rows and labels.
"""

import csv
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, DecimalException
import hashlib
from itertools import product
import json
from pathlib import Path


METHODS = ("A", "B", "W", "L")
GROUPS = ("all", "D", "G", "P", "P0", "R6", "R24", "first", "heavy", "guard_changed")
EPSILON = Decimal("0.000000001")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify_digest(path, expected):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    require(actual == expected, f"{path.name}: SHA-256 does not match the published record")


def audited_hours(coverage):
    hours = {}
    for event, window in coverage["windows"].items():
        for label in window["hourly_labels"]:
            if "scoring" in label["groups"]:
                key = (event, datetime.fromisoformat(label["hour_utc"]).isoformat())
                require(key not in hours, f"{key}: duplicate coverage label")
                hours[key] = label
    require(bool(hours), "Coverage report has no scored hours")
    return hours


def load_forecast_scopes(path, hours):
    forecasts = read_csv(path)
    scopes = defaultdict(list)
    for row in forecasts:
        event = row["event"]
        key = (event, row["hour_utc"])
        label = hours.pop(key, None)
        require(label is not None, f"{key}: unexpected or duplicate scored hour")
        actual = int(row["actual"])
        airport = row["airport"]
        require(
            actual == label["actual"]
            and airport == label["airport"]
            and row["hour_local"] == datetime.fromisoformat(label["hour_local"]).isoformat(),
            f"{key}: forecast row disagrees with audited flight count, airport or local hour",
        )
        predictions = {method: Decimal(row[method]) for method in METHODS}
        require(
            all(value.is_finite() and value >= 0 for value in predictions.values()),
            f"{key}: invalid forecast count",
        )
        require(
            row["guard_selected"] in ("0", "1") and row["forecast_changed"] in ("0", "1"),
            f"{key}: invalid guard flags",
        )
        selected = int(row["guard_selected"])
        changed = abs(predictions["A"] - predictions["B"]) > EPSILON
        require(
            int(changed) == int(row["forecast_changed"]) and (selected or not changed),
            f"{key}: guard flags disagree with forecasts",
        )
        groups = ["all", *(group for group in label["groups"] if group != "scoring")]
        if changed:
            groups.append("guard_changed")
        require(row["groups"].split("|") == groups, f"{key}: groups disagree with audited labels")

        record = {
            **predictions,
            "actual": actual,
            "groups": set(groups),
            "guard_selected": selected,
            "forecast_changed": int(changed),
        }
        suite = "covid" if event == "COVID_2020" else "storms"
        scopes["event", event].append(record)
        scopes["suite", suite].append(record)
        if suite == "storms":
            scopes["storm_airport", airport].append(record)
    require(not hours, f"{len(hours)} audited hours have no forecast row")
    return len(forecasts), scopes


def metrics(rows, method):
    hours = len(rows)
    actual = sum(row["actual"] for row in rows)
    forecast = sum((row[method] for row in rows), Decimal(0))
    over = sum((max(row[method] - row["actual"], 0) for row in rows), Decimal(0))
    under = sum((max(row["actual"] - row[method], 0) for row in rows), Decimal(0))
    return {
        "hours": hours,
        "actual_sum": actual,
        "forecast_sum": forecast,
        "O": over,
        "U": under,
        "MAE": (over + under) / hours if hours else None,
        "Cost": over + 2 * under,
        "net_volume_bias": forecast / actual - 1 if actual else None,
        "O_over_actual": over / actual if actual else None,
        "U_over_actual": under / actual if actual else None,
        "O_per_hour": over / hours if hours else None,
        "guard_selected_hours": sum(row["guard_selected"] for row in rows),
        "guard_changed_hours": sum(row["forecast_changed"] for row in rows),
    }


def verify_scorecard(path, scopes):
    expected = {
        (scope, name, group, method)
        for (scope, name), group, method in product(scopes, GROUPS, METHODS)
    }
    scores = read_csv(path)
    for score in scores:
        key = (score["scope"], score["name"], score["group"], score["method"])
        require(key in expected, f"{key}: unexpected or duplicate scorecard row")
        expected.remove(key)
        scope, name, group, method = key
        rows = [row for row in scopes[scope, name] if group in row["groups"]]
        for column, recalculated in metrics(rows, method).items():
            saved = score[column]
            if recalculated is None:
                matches = saved == ""
            else:
                recorded = Decimal(saved)
                matches = recorded.is_finite() and abs(recorded - recalculated) <= EPSILON
            require(matches, f"{key} {column}: published {saved!r}, recomputed {recalculated}")
    require(not expected, f"Missing {len(expected)} scorecard rows")
    return len(scores)


def verify(evidence_dir):
    results = evidence_dir / "results"
    manifest = read_json(results / "manifest.json")
    decision = read_json(results / "decision.json")
    verify_digest(evidence_dir / "frozen.json", manifest["protocol_sha256"])
    verify_digest(results / "coverage.json", decision["coverage_sha256"])

    forecast_count, scopes = load_forecast_scopes(
        results / "forecasts.csv",
        audited_hours(read_json(results / "coverage.json")),
    )
    score_count = verify_scorecard(results / "scorecard.csv", scopes)
    return {
        "result": "verified",
        "forecast_rows_checked": forecast_count,
        "scorecard_rows_recomputed": score_count,
        "linked_sha256_verified": 2,
        "published_bts_decision": decision["decision"],
    }


if __name__ == "__main__":
    try:
        print(json.dumps(verify(Path(__file__).resolve().parent), ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError, KeyError, DecimalException, csv.Error) as exc:
        raise SystemExit(f"BTS score verification failed: {exc}") from exc
