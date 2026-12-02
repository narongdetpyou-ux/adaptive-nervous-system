"""Recompute the BTS recovery development scores from published forecasts and dated notices."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path

from verify_published_scores import METHODS, metrics, read_csv, read_json, require


BTS = Path(__file__).resolve().parent
AUDIT = BTS / "recovery-signal-audit"
SCORES = ("O", "U", "Cost")


def release_from_guard(hour, published_by, effective, duration):
    return published_by <= hour and effective <= hour < effective + duration


def replay(protocol, source_manifest, forecast_path):
    signals = {signal["event"]: signal for signal in source_manifest["development_notices"]}
    require(len(signals) == len(source_manifest["development_notices"]), "Duplicate development notice")
    duration = timedelta(hours=protocol["release_hours"])
    require(duration > timedelta(0), "Release duration must be positive")
    windows = {}
    for event, signal in signals.items():
        published_by = datetime.fromisoformat(signal["published_by_utc"])
        effective = datetime.fromisoformat(signal["scheduled_reopen_utc"])
        for stamp in (published_by, effective):
            require(stamp.utcoffset() == timedelta(0), f"{event}: expected UTC timestamp")
        windows[event] = (published_by, effective)

    event_rows = defaultdict(list)
    first_hour_notices = {}
    changed_hours = Counter()
    for row in read_csv(forecast_path):
        event = row["event"]
        hour = datetime.fromisoformat(row["hour_utc"])
        groups = set(row["groups"].split("|"))
        predictions = {method: Decimal(row[method]) for method in METHODS}
        active = False
        if event in signals:
            require(row["airport"] == signals[event]["airport"], f"{event}: airport mismatch")
            published_by, effective = windows[event]
            active = release_from_guard(hour, published_by, effective, duration)
            require(not (active and "P" in groups), f"{event}: release overlaps the frozen pause")
            if "first" in groups:
                require(event not in first_hour_notices, f"{event}: duplicate first hour")
                first_hour_notices[event] = {
                    "forecast_hour_utc": hour.isoformat(),
                    "notice_available_by_first_forecast": published_by <= hour,
                    "release_active_at_first_forecast": active,
                }
        candidate = predictions["A" if active else "B"]
        changed_hours[event] += int(candidate != predictions["B"])
        event_rows[event].append({
            **predictions,
            "candidate": candidate,
            "actual": int(row["actual"]),
            "groups": groups,
            "guard_selected": int(row["guard_selected"]),
            "forecast_changed": int(row["forecast_changed"]),
        })
    require(set(signals) == set(first_hour_notices), "Development notice has no matching forecast")
    return event_rows, first_hour_notices, changed_hours


def score(rows, groups):
    output = {}
    for group in groups:
        hours = [row for row in rows if group in row["groups"]]
        values = {method: metrics(hours, method) for method in (*METHODS, "candidate")}
        output[group] = {
            "hours": len(hours),
            "actual_sum": values["A"]["actual_sum"],
            "guard_selected_hours": values["A"]["guard_selected_hours"],
            "methods": {
                method: {
                    key: format(value[key].quantize(Decimal("0.000001")), "f")
                    for key in SCORES
                }
                for method, value in values.items()
            },
        }
    return output


def compute(protocol, sources, forecast_path):
    event_rows, first_hour_notices, changed_hours = replay(protocol, sources, forecast_path)
    all_rows = [row for rows in event_rows.values() for row in rows]
    return {
        "decision": protocol["decision"],
        "phase": protocol["phase"],
        "forecast_rows_checked": len(all_rows),
        "recovery_events_in_existing_evidence": sum(
            any("first" in row["groups"] for row in rows) for rows in event_rows.values()
        ),
        "development_notices_checked": len(first_hour_notices),
        "notices_available_by_first_forecast": sum(
            notice["notice_available_by_first_forecast"] for notice in first_hour_notices.values()
        ),
        "forecast_changes": sum(changed_hours.values()),
        "candidate_source_archives_with_metadata": len(sources["bts_candidate_archives"]),
        "confirmatory_events_scored": 0,
        "aggregate": score(all_rows, ("P", "D", "R6", "R24")),
        "development_events": {
            event: {
                **notice,
                "forecast_changes": changed_hours[event],
                "scores": score(event_rows[event], ("R6", "R24")),
            }
            for event, notice in sorted(first_hour_notices.items())
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calculate", action="store_true", help="Print results without comparison")
    options = parser.parse_args()
    try:
        result = compute(
            read_json(AUDIT / "protocol.json"),
            read_json(AUDIT / "source_manifest.json"),
            BTS / "results" / "forecasts.csv",
        )
        if not options.calculate:
            require(result == read_json(AUDIT / "decision.json"),
                    "Recomputed development results differ from decision.json")
            result = {
                "result": "verified",
                **{key: value for key, value in result.items()
                   if key not in ("aggregate", "development_events")},
            }
    except (OSError, ValueError, KeyError, ArithmeticError) as error:
        parser.exit(1, f"BTS recovery audit: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
