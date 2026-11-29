"""Reconstruct the frozen selection and validation metrics from independent reader traces."""

import argparse
import json
import math
from pathlib import Path
from statistics import median

from experiment import (FIXED, OCTOBER_END, ORDERS, ROOT, SOURCE_FILES, THRESHOLDS,
                        choose, load_rows, read_json)
from fingerprint import TABLES
from gate1 import dump_json
from inputs import FIRST, LAST, MANIFEST_SHA, Replication, digest, require
from policy import select_fixed, train_config

CACHE = "No flush. Clone the same immutable staging base and reader seed before each timed run."
ABLATION = "C/C0 compares choices in September only. October tests A/B/C with no history-effect claim."


def clock_row(row, last):
    return (row["ready_ns"] - last) / 1e9


def read_matches(observation, state, expected):
    seq, timestamp, sha256 = observation["state"]
    require((seq, timestamp, sha256) == (state["sequence"], state["timestamp"],
                                       state["state_sha256"]), f"Unexpected read of state {seq}")
    require(observation["samples"] == expected[seq]["samples"], f"Sample discrepancy at {seq}")


def audit_run(folder, states, inventory, expected):
    meta = read_json(folder / "run.json")
    start, stop = min(states), max(states)
    require((start, stop) == (meta["first"], meta["last"]), "Incorrect replay window")
    read_matches(meta["initial"], states[start], expected)
    clock = read_json(folder / "clock.json")
    require(clock["clock"] == "perf_counter_ns", "Unexpected clock")
    begin = last = clock["begin_ns"]
    current = start
    history = []
    for row in load_rows(folder / "events.jsonl"):
        require(last <= row["decision_ns"] < row["ready_ns"], "Invalid event order")
        queue = [inventory[str(i)] for i in range(current + 1, stop + 1)]
        compressed = [x["archive_bytes"] for x in queue]
        upstream = [x["upstream_buffer_bytes"] for x in queue]
        n = choose(meta["policy"], compressed, upstream, history, meta["config"])
        end = current + n
        require(n > 0 and (row["first"], row["last"]) == (current + 1, end),
                "Incorrect choice or sequence coverage")
        require(row["bytes"] == sum(compressed[:n]), "Incorrect input size")
        seconds = clock_row(row, last)
        require(math.isclose(row["seconds"], seconds, abs_tol=1e-12, rel_tol=0), "Incorrect interval")
        if meta["policy"] in ("C", "C0"):
            require(row["without_history_size"] == choose("C0", compressed, upstream, [], meta["config"]),
                    "Incorrect trace for frozen history")
        read_matches(row["reader"], states[end], expected)
        history.append({**row, "seconds": seconds})
        last, current = row["ready_ns"], end
    require(current == stop, "Incomplete sequence coverage")
    ledger = [[start, start], *[[x["first"], x["last"]] for x in history]]
    require(read_json(folder / "ledger.json") == ledger, "Unexpected publication ledger")
    return {"max_gap_s": max(x["seconds"] for x in history), "total_s": (last - begin) / 1e9,
            "batches": history}


def write_selection_input(folder, policy, result):
    dump_json(folder / "timing.json", {"policy": policy, **result})


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCE_FILES}


def verify_freeze(path):
    freeze = read_json(path)
    require(freeze["files"] == source_hashes(), "Source differs from freeze")
    require(freeze["manifest_sha256"] == MANIFEST_SHA and freeze["orders"] == list(ORDERS)
            and freeze["thresholds"] == THRESHOLDS and freeze["cache"] == CACHE
            and freeze["ablation_scope"] == ABLATION and freeze["fixed"] in FIXED, "Protocol differs from freeze")
    return freeze


def comparison(folder, reference):
    rows = read_json(folder / "comparison.json")
    require(set(rows) == set(reference) == set(TABLES), "Missing reference tables")
    require(all(row["reference"] == reference[table] for table, row in rows.items()),
            "Run used a different reference")
    return all(row["actual"] == row["reference"] and
               row["extra"] == row["missing"] == row["different_ids"] == 0 for row in rows.values())


def audit_inventory(inputs, inventory):
    require(set(inventory) == {str(n) for n in range(inputs.first + 1, inputs.last + 1)},
            "Unexpected input inventory")
    for seq, row in inventory.items():
        require(row["archive_bytes"] == inputs.states[int(seq)]["bytes"] and
                row["upstream_buffer_bytes"] > 0, "Unexpected input size in inventory")


def freeze_development(args):
    inputs = Replication(args.data, FIRST, LAST)
    inventory = read_json(args.results / "inventory.json")
    audit_inventory(inputs, inventory)
    reference = read_json(args.reference)
    oracle = {r["state"][0]: r for r in load_rows(args.oracle)}
    for folder, policy in [("standard", "A"), *((str(n), str(n)) for n in FIXED), ("C", "C"), ("C0", "C0")]:
        source = args.results / folder
        require(comparison(source, reference), f"September correctness failure in {folder}")
        require(read_json(source / "run.json")["policy"] == policy, f"Incorrect policy in {folder}")
        result = audit_run(source, inputs.states, inventory, oracle)
        if folder not in ("C", "C0"):
            require(read_json(source / "timing.json") == {"policy": policy, **result},
                    "Selection input differs from raw reader clocks")
    chosen, within_budget = select_fixed(args.results)
    cfg = train_config(args.results, chosen)
    require(all(read_json(args.results / arm / "run.json")["config"] == cfg for arm in ("C", "C0")),
            "September C and C0 must use the trained configuration")
    record = {"fixed": int(chosen["policy"]), "within_budget": within_budget, "config": cfg,
              "files": source_hashes(), "manifest_sha256": MANIFEST_SHA,
              "development_input_sha256": {name: digest(args.results / name) for name in
                                           ("inventory.json", "runtime.json", "standard/timing.json",
                                            *(f"{n}/timing.json" for n in FIXED))},
              "runtime": read_json(args.results / "runtime.json"), "machine": args.machine,
              "created_utc": args.created_utc, "orders": list(ORDERS), "thresholds": THRESHOLDS,
              "cache": CACHE, "held_out": [LAST, OCTOBER_END],
              "prepared_image_id": args.image_id, "ablation_scope": ABLATION}
    with args.write.open("x") as out:
        json.dump(record, out, indent=2, sort_keys=True)
        out.write("\n")


def evaluate_validation(args):
    freeze = verify_freeze(args.freeze)
    require(freeze["runtime"] == read_json(args.results / "runtime.json"), "Runtime mismatch")
    inputs = Replication(args.data, LAST, OCTOBER_END)
    inventory = read_json(args.results / "inventory.json")
    audit_inventory(inputs, inventory)
    reference = read_json(args.results / "direct" / "summary.json")
    require(comparison(args.results / "oracle", reference), "Independent October oracle failed")
    oracle = {r["state"][0]: r for r in load_rows(args.results / "oracle-samples.jsonl")}
    require(set(oracle) == set(inputs.states), "Incomplete independent October oracle")
    ratios = {metric: [] for metric in THRESHOLDS}
    groups = []
    for number, order in enumerate(freeze["orders"], 1):
        block = args.results / f"group-{number}"
        require(read_json(block / "complete.json") == {"group": number, "order": order},
                "Incomplete group")
        readings = {}
        finish = 0
        for arm in order:
            folder = block / arm
            begin = read_json(folder / "clock.json")["begin_ns"]
            require(begin > finish, "Arms were not run serially in the frozen order")
            run = read_json(folder / "run.json")
            require(run["arm"] == arm and run["policy"] == (str(freeze["fixed"]) if arm == "B" else arm)
                    and run["config"] == (freeze["config"] if arm == "C" else {}),
                    "Invalid arm or config")
            timing = audit_run(folder, inputs.states, inventory, oracle)
            finish = timing["batches"][-1]["ready_ns"]
            readings[arm] = {"G": timing["max_gap_s"], "T": timing["total_s"],
                             "ends": [b["last"] for b in timing["batches"]],
                             "all_rows_match": comparison(folder, reference)}
        paired = {}
        for metric in ratios:
            m, _, control = metric.split("_")
            paired[metric] = readings["C"][m] / readings[control][m]
            ratios[metric].append(paired[metric])
        groups.append({"group": number, "order": order, "arms": readings, "ratios": paired})
    metrics = {metric: {"pairs": samples, "median": median(samples), "worst": max(samples),
                        "threshold": THRESHOLDS[metric], "pass": median(samples) <= THRESHOLDS[metric]}
               for metric, samples in ratios.items()}
    correct = sum(arm["all_rows_match"] for group in groups for arm in group["arms"].values())
    invalid_control = any(not group["arms"][arm]["all_rows_match"] for group in groups for arm in ("A", "B"))
    verdict = "NOT_EVALUATED" if invalid_control else (
        "PASS" if correct == 18 and all(m["pass"] for m in metrics.values()) else "FAIL")
    return {"decision": verdict, "correct_runs": correct, "total_runs": 18, "groups": groups,
            "metrics": metrics, "C_beats_B_G": sum(x < 1 for x in ratios["G_C_B"]),
            "C_beats_B_T": sum(x < 1 for x in ratios["T_C_B"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    freeze = sub.add_parser("freeze")
    score = sub.add_parser("score")
    for tool in (freeze, score):
        tool.add_argument("results", type=Path)
        tool.add_argument("data", type=Path)
        tool.add_argument("--write", type=Path, required=True)
    freeze.add_argument("--oracle", type=Path, required=True)
    freeze.add_argument("--reference", type=Path, required=True)
    freeze.add_argument("--machine", required=True)
    freeze.add_argument("--created-utc", required=True)
    freeze.add_argument("--image-id", required=True)
    score.add_argument("--freeze", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "freeze":
        freeze_development(args)
    else:
        dump_json(args.write, evaluate_validation(args))
