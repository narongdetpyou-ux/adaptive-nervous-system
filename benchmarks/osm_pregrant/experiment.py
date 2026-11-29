"""Time A, B and C on the same ordered publisher and independently check each revision."""

import argparse
import gzip
import json
import os
import re
import subprocess
from datetime import UTC, datetime
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path
from time import perf_counter_ns

from fingerprint import TABLES, canonical_query, compare, fingerprint
from gate1 import dump_json, expected_revision, import_full, observe, sampled_rows
from inputs import FIRST, LAST, Replication, digest, require
from policy import choose_size, select_fixed, train_config
from publish import STYLE, clone, connect, initialize_reader, initialize_stage, osm2pgsql, publish, reader

OCTOBER_END = 4939
ORDERS = ("ABC", "ACB", "BAC", "BCA", "CAB", "CBA")
FIXED = (1, 2, 4, 8)
MAX_BYTES = 500 * 1024 * 1024
THRESHOLDS = {"G_C_A": 0.80, "G_C_B": 1.00, "T_C_A": 1.05, "T_C_B": 1.05}
ROOT = Path(__file__).resolve().parent
SOURCE_FILES = (
    "experiment.py", "verify_timing.py", "policy.py", "inputs.py", "fetch_inputs.py",
    "publish.py", "merge_in_order.py", "fingerprint.py", "gate1.py", "stage_october.py",
)


def read_json(path):
    return json.loads(path.read_text())


def load_rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def stock_size(queue):
    """Use the upstream pre-add cutoff, including the file that crosses the limit."""
    total = 0
    for index, size in enumerate(queue, 1):
        total += size
        if total >= MAX_BYTES:
            return index
    return len(queue)


def input_inventory(inputs):
    from osmium import MergeInputReader

    # Same units and parser as osm2pgsql-replication's ReplicationServer.collect_diffs.
    parser = MergeInputReader()
    return {str(seq): {"archive_bytes": inputs.states[seq]["bytes"],
                       "upstream_buffer_bytes": parser.add_buffer(
                           inputs.path(seq, ".osc.gz").read_bytes(), "osc.gz")}
            for seq in range(inputs.first + 1, inputs.last + 1)}


def sample_queries(database):
    return {table: canonical_query(database, table).removesuffix(" ORDER BY 1, 2")
            for table in TABLES}


def sample_seed(base, september):
    witnesses = {table: set() for table in TABLES}
    if september:
        witnesses["planet_osm_point"].add(2598501705)
    with reader(base) as conn:
        for table in TABLES:
            witnesses[table].update(osm_id for osm_id, in
                                    conn.execute(f"SELECT osm_id FROM public.{table} ORDER BY osm_id LIMIT 2"))
    return witnesses


def add_witnesses(witnesses, changes):
    for table in TABLES:
        witnesses[table].update(changes[table])
    return {table: sorted(ids) for table, ids in witnesses.items()}


def load_oracle(path, inputs, base):
    witnesses = sample_seed(base, inputs.first == FIRST)
    expected = {}
    for sequence, row in zip(range(inputs.first, inputs.last + 1), load_rows(path), strict=True):
        require(row["state"] == list(expected_revision(inputs, sequence)), "Oracle state mismatch")
        expected[sequence] = {"witnesses": add_witnesses(witnesses, row["added_from_changes"]),
                              "samples": row["samples"]}
    return expected


def make_oracle(path, inputs, base, db, queries):
    initialize_stage(base, db)
    witnesses = sample_seed(base, False)
    with path.open("x") as log:
        for seq in range(inputs.first, inputs.last + 1):
            if seq > inputs.first:
                with connect(db) as conn:
                    conn.execute("TRUNCATE ans_stage.changed")
                osm2pgsql(db, inputs.path(seq, ".osc.gz"), STYLE, "--append")
            with reader(db) as conn:
                changes = {table: [osm_id for osm_id, in conn.execute("""
                    SELECT osm_id FROM ans_stage.changed WHERE table_name = %s ORDER BY osm_id LIMIT 4
                    """, (table,))] for table in TABLES}
                samples = sampled_rows(conn, queries, add_witnesses(witnesses, changes))
            print(json.dumps({"state": expected_revision(inputs, seq), "added_from_changes": changes,
                              "samples": samples}), file=log, flush=True)


def check_tables(db, folder, reference):
    data = folder / "fingerprint"
    fingerprint(db, data)
    result = compare(data, reference)
    dump_json(folder / "comparison.json", result)
    same = set(result) == set(TABLES) and all(
        row["actual"] == row["reference"] and row["extra"] == row["missing"] == 0
        for row in result.values())
    if same:
        for path in data.glob("*.tsv.gz"):
            path.unlink()
    return same


def choose(policy, queue, upstream, history, cfg):
    if policy == "A":
        return stock_size(upstream)
    if policy in ("C", "C0"):
        return choose_size(queue, history if policy == "C" else [], cfg)
    return min(int(policy), len(queue))


def time_run(inputs, prefix, base, seed, folder, arm, policy, cfg, inventory, queries, expected, ref):
    folder.mkdir(exist_ok=False, parents=True)
    live = prefix + "_live"
    stage = prefix + "_stage"
    initialize_stage(base, stage)
    clone(live, seed)
    with connect(live) as conn:
        conn.execute("UPDATE ans_publication.control SET stage_db = %s", (stage,))
    with reader(live) as initial:
        start = observe(initial, inputs.first, inputs, queries, expected)
    dump_json(folder / "run.json", {"arm": arm, "policy": policy, "config": cfg,
                                     "first": inputs.first, "last": inputs.last, "initial": start})
    history = []
    # No global cache flush. Refresh the connection and restore the same DB images for each arm.
    # Publish confirmation includes the independent reader's state and changed-object samples.
    with (folder / "events.jsonl").open("x") as log:
        seq = inputs.first
        begin = last = perf_counter_ns()
        while seq < inputs.last:
            decision = perf_counter_ns()
            available = [inventory[str(i)] for i in range(seq + 1, inputs.last + 1)]
            queue = [row["archive_bytes"] for row in available]
            size = choose(policy, queue, [row["upstream_buffer_bytes"] for row in available],
                          history, cfg)
            end = seq + size
            require(publish(inputs, live, end), f"Expected publication at {end}")
            with reader(live) as conn:
                result = observe(conn, end, inputs, queries, expected)
            now = perf_counter_ns()
            record = {"first": seq + 1, "last": end, "bytes": sum(queue[:size]),
                      "decision_ns": decision, "ready_ns": now, "reader": result,
                      "seconds": (now - last) / 1e9}
            if policy in ("C", "C0"):
                # The validator reconstructs the budget computation from these inputs.
                record["without_history_size"] = choose_size(queue, [], cfg)
            print(json.dumps(record), file=log, flush=True)
            history.append(record)
            last, seq = now, end
    dump_json(folder / "clock.json", {"clock": "perf_counter_ns", "begin_ns": begin})
    with reader(live) as conn:
        ledger = conn.execute("""SELECT first_seq, last_seq FROM ans_publication.revisions
                                 ORDER BY last_seq""").fetchall()
    require(ledger == [(inputs.first, inputs.first),
                       *((x["first"], x["last"]) for x in history)], "Incorrect publication ledger")
    dump_json(folder / "ledger.json", ledger)
    correct = check_tables(live, folder, ref)
    if correct:
        for db in (live, stage):
            subprocess.run(["dropdb", db], check=True)
    print(f"{folder.parent.name}/{folder.name}: {len(history)} publications, "
          f"all tables match={correct}", flush=True)
    return correct


def setup_month(args, first, last):
    inputs = Replication(args.data, first, last)
    provenance = inputs.verify(STYLE)
    base, seed = args.base, args.prefix + "_seed"
    with reader(base) as conn:
        properties = dict(conn.execute("TABLE public.osm2pgsql_properties"))
        meta = inputs.states[first]
        require(properties.get("replication_sequence_number") == str(first) and
                properties.get("replication_timestamp") == meta["timestamp"] and
                properties.get("version") == "2.1.1", "Wrong baseline import")
        runtime = {"server_version": conn.info.parameter_status("server_version"),
                   "postgis": conn.execute("SELECT postgis_lib_version()").fetchone()[0],
                   "machine": os.uname().machine,
                   "affinity_cpus": len(os.sched_getaffinity(0)),
                   "python": sys.version.split()[0], "psycopg": version("psycopg"),
                   "osmium": version("osmium"),
                   "pg_settings": {key: conn.execute(f"SHOW {key}").fetchone()[0]
                                   for key in ("shared_buffers", "maintenance_work_mem")}}
    dump_json(args.output / "provenance.json", provenance)
    dump_json(args.output / "runtime.json", runtime)
    inventory = input_inventory(inputs)
    dump_json(args.output / "inventory.json", inventory)
    print(f"{first}–{last}, upstream unpacked bytes: "
          f"{sum(x['upstream_buffer_bytes'] for x in inventory.values())}", flush=True)
    initialize_reader(inputs, base, seed, "unused")
    return inputs, seed, inventory, sample_queries(base)


def dev_size_runs(args):
    """Run and verify September A and the four candidate fixed sizes, then measure C and C0."""
    from verify_timing import audit_run, write_selection_input

    inputs, seed, inventory, queries = setup_month(args, FIRST, LAST)
    expected = load_oracle(args.oracle, inputs, args.base)
    for path, arm, policy in [("standard", "A", "A"), *((str(n), "B", str(n)) for n in FIXED)]:
        folder = args.output / path
        require(time_run(inputs, args.prefix, args.base, seed, folder, arm, policy, {},
                         inventory, queries, expected, args.reference), f"Incorrect September {path}")
        write_selection_input(folder, policy, audit_run(folder, inputs.states, inventory, expected))
    chosen, within_budget = select_fixed(args.output)
    trained = train_config(args.output, chosen)
    dump_json(args.output / "selection.json", {"fixed": int(chosen["policy"]),
                                               "within_budget": within_budget, "config": trained})
    for policy in ("C", "C0"):
        folder = args.output / policy
        require(time_run(inputs, args.prefix, args.base, seed, folder, policy, policy, trained,
                         inventory, queries, expected, args.reference), f"Incorrect September {policy}")
        audit_run(folder, inputs.states, inventory, expected)
    subprocess.run(["dropdb", seed], check=True)
    print(f"September selection frozen inputs ready: fixed={chosen['policy']}", flush=True)


def validation_inputs(args, freeze):
    stamp = args.output / "prepared.json"
    prepared = {"freeze_sha256": digest(args.freeze), "base": args.base, "prefix": args.prefix}
    ref = args.output / "direct"
    oracle_path = args.output / "oracle-samples.jsonl"
    if args.resume_after_infrastructure:
        require(read_json(stamp) == prepared, "Validation preparation differs from original run")
        inputs = Replication(args.data, LAST, OCTOBER_END)
        return inputs, args.prefix + "_seed", read_json(args.output / "inventory.json"), (
            sample_queries(args.base), ref, oracle_path)
    inputs, seed, inventory, queries = setup_month(args, LAST, OCTOBER_END)
    runtime = read_json(args.output / "runtime.json")
    require(runtime == freeze["runtime"], "Validation runtime differs from frozen development runtime")
    reference_db, oracle_db = args.prefix + "_direct", args.prefix + "_one"
    snapshot = inputs.root / inputs.snapshots[OCTOBER_END]["file"]

    def direct_import():
        import_full(reference_db, snapshot, STYLE)
        fingerprint(reference_db, ref)

    # Independent reference preparation finishes before any arm starts timing.
    with ThreadPoolExecutor(max_workers=1) as pool:
        direct = pool.submit(direct_import)
        make_oracle(oracle_path, inputs, args.base, oracle_db, queries)
        direct.result()
    oracle_results = args.output / "oracle"
    oracle_results.mkdir()
    require(check_tables(oracle_db, oracle_results, ref),
            "October one-file oracle differs from direct import")
    subprocess.run(["dropdb", oracle_db], check=True)
    print("October one-file oracle matches the direct 4939 import", flush=True)
    dump_json(stamp, prepared)
    return inputs, seed, inventory, (queries, ref, oracle_path)


def retain_partial_group(folder, args):
    now = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    previous = args.output / "interrupted" / f"{folder.name}-{now}"
    previous.parent.mkdir(exist_ok=True)
    folder.rename(previous)
    dump_json(previous / "interruption.json", {"reason": args.resume_after_infrastructure, "at": now})
    for suffix in ("live", "stage"):
        subprocess.run(["dropdb", "--if-exists", f"{args.prefix}_{suffix}"], check=True)


def validate_month(args):
    from verify_timing import audit_run, verify_freeze

    freeze = verify_freeze(args.freeze)
    inputs, seed, inventory, (queries, ref, oracle_path) = validation_inputs(args, freeze)
    expected = load_oracle(oracle_path, inputs, args.base)
    for group, order in enumerate(freeze["orders"], 1):
        block = args.output / f"group-{group}"
        if (block / "complete.json").is_file():
            require(args.resume_after_infrastructure, "Use a new validation output directory")
            continue
        if block.exists():
            require(args.resume_after_infrastructure, f"Unexpected existing {block}")
            retain_partial_group(block, args)
        for arm in order:
            policy = str(freeze["fixed"]) if arm == "B" else arm
            cfg = freeze["config"] if arm == "C" else {}
            folder = block / arm
            if not time_run(inputs, args.prefix, args.base, seed, folder, arm, policy, cfg,
                            inventory, queries, expected, ref):
                raise RuntimeError(f"All-row difference in group {group}, arm {arm}")
            audit_run(folder, inputs.states, inventory, expected)
        dump_json(block / "complete.json", {"group": group, "order": order})
        print(f"Group {group} {order} complete", flush=True)
    subprocess.run(["dropdb", seed], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("september", "october"))
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--base", required=True, help="Immutable full import of the start PBF")
    parser.add_argument("--prefix", required=True, help="Unique names for disposable run databases")
    parser.add_argument("--oracle", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--resume-after-infrastructure", metavar="REASON",
                        help="Retain a partial October group and repeat the complete group")
    args = parser.parse_args()
    if args.mode == "september" and (args.oracle is None or args.reference is None):
        parser.error("September requires --oracle and --reference")
    if args.mode == "october" and args.freeze is None:
        parser.error("October requires --freeze")
    require(re.fullmatch(r"[a-z][a-z0-9_]{0,35}", args.prefix), "Invalid database prefix")
    if args.resume_after_infrastructure:
        require(args.mode == "october" and args.output.is_dir(), "Only prepared October runs can resume")
    else:
        args.output.mkdir(exist_ok=False, parents=True)
    if args.mode == "september":
        dev_size_runs(args)
    else:
        validate_month(args)
