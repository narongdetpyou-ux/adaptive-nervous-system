"""Run the untimed September correctness gate on a dedicated local PostgreSQL cluster."""

import argparse
import json
import re
import subprocess
import sys
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

from fingerprint import TABLES, canonical_query, compare, fingerprint
from inputs import FIRST, LAST, September, require
from publish import STYLE, clone, connect, initialize, install_journal, osm2pgsql, publish, reader, revision

BATCH_SIZES = (1, 2, 4, 8, 30)
TIE_NODE = 2598501705


def dump_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def import_full(name, path, style):
    subprocess.run(["createdb", name], check=True)
    with connect(name) as conn:
        conn.execute("CREATE EXTENSION postgis; CREATE EXTENSION hstore;")
    osm2pgsql(name, path, style, "--create")


def sampled_rows(conn, queries, witnesses):
    summary = {}
    for table, canonical in queries.items():
        rows = conn.execute(canonical + " WHERE osm_id = ANY(%s) ORDER BY 1, 2",
                            (witnesses[table],)).fetchall()
        summary[table] = {
            "witness_ids": len(witnesses[table]),
            "rows": len(rows),
            "sha256": sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest(),
        }
        if table == "planet_osm_point":
            summary[table]["tie_node"] = [digest for osm_id, digest in rows if osm_id == TIE_NODE]
    return summary


def expected_revision(inputs, sequence):
    state = inputs.states[sequence]
    return sequence, state["timestamp"], state["state_sha256"]


def create_oracle(inputs, base, oracle, style, queries, target):
    clone(oracle, base)
    witnesses = {table: [] for table in TABLES}
    witnesses["planet_osm_point"].append(TIE_NODE)
    expected = {}
    with connect(oracle) as conn:
        install_journal(conn)
        for table in TABLES:
            rows = conn.execute(f"SELECT osm_id FROM public.{table} ORDER BY osm_id LIMIT 2")
            witnesses[table].extend(osm_id for osm_id, in rows)

    with (target / "oracle-samples.jsonl").open("w") as log:
        for seq in range(FIRST, LAST + 1):
            if seq > FIRST:
                with connect(oracle) as conn:
                    conn.execute("TRUNCATE ans_stage.changed")
                # One unmerged source file per invocation. The reference never uses these diffs.
                osm2pgsql(oracle, inputs.path(seq, ".osc.gz"), style, "--append")

            with reader(oracle) as conn:
                changes = {}
                for table in TABLES:
                    rows = conn.execute("""
                        SELECT osm_id FROM ans_stage.changed WHERE table_name = %s
                        ORDER BY osm_id LIMIT 4
                    """, (table,)).fetchall()
                    changes[table] = [osm_id for osm_id, in rows]
                    witnesses[table] = sorted(set(witnesses[table] + changes[table]))
                samples = sampled_rows(conn, queries, witnesses)
            expected[seq] = {"witnesses": witnesses.copy(), "samples": samples}
            print(json.dumps({"state": expected_revision(inputs, seq), "added_from_changes": changes,
                              "samples": samples}), file=log, flush=True)

    tie = [expected[seq]["samples"]["planet_osm_point"]["tie_node"] for seq in (4879, 4880, 4884, 4885)]
    require(tie[0] != tie[1] and tie[1] and tie[1] == tie[2] and not tie[3],
            "The oracle must observe the real 4880 modification and 4885 deletion")
    return expected


def observe(conn, seq, inputs, queries, expected):
    state = revision(conn)
    require(state == expected_revision(inputs, seq), f"Reader state {state} at {seq}")
    oracle = expected[seq]
    samples = sampled_rows(conn, queries, oracle["witnesses"])
    require(samples == oracle["samples"], f"Reader data differ from one-file oracle at {seq}")
    return {"state": state, "samples": samples}


def check_final(database, reference, target):
    fingerprint(database, target)
    result = compare(target, reference)
    dump_json(target / "comparison.json", result)
    require(all(row["extra"] == row["missing"] == 0 and row["actual"] == row["reference"]
                for row in result.values()), f"Full comparison failed for {database}")
    return {table: {"rows": row["actual"]["rows"], "extra": row["extra"],
                    "missing": row["missing"], "sha256": row["actual"]["sha256"]}
            for table, row in result.items()}


def interrupt(inputs, live, end, style, moment):
    result = subprocess.run(
        [sys.executable, Path(__file__).with_name("publish.py"), inputs.root, live, str(end),
         "--style", style, "--interrupt-at", moment])
    require(result.returncode == 75, f"Expected interruption at {moment}, got {result.returncode}")


def control(conn):
    return conn.execute("SELECT pending_end, ready FROM ans_publication.control").fetchone()


def test_candidate(inputs, base, stage, live, style, batch, queries, expected, target, reference):
    initialize(inputs, base, live, stage)
    faults = {4881: "imported", 4885: "staged", 4886: "before_commit", 4887: "committed"}
    interruptions = []
    boundaries = []
    start = FIRST
    with (target / f"batch-{batch}-publications.jsonl").open("w") as evidence:
        with reader(live) as fresh:
            print(json.dumps({"initial": observe(fresh, start, inputs, queries, expected)}),
                  file=evidence, flush=True)
        while start < LAST:
            end = min(LAST, start + batch)
            with reader(live) as held:
                observe(held, start, inputs, queries, expected)
                moment = faults.get(end) if batch == 1 else None
                if moment:
                    interrupt(inputs, live, end, style, moment)
                    committed = moment == "committed"
                    expected_control = (None, False) if committed else (end, moment != "imported")
                    with reader(live) as fresh:
                        after_stop = observe(fresh, end if committed else start, inputs, queries, expected)
                        require(control(fresh) == expected_control, f"Wrong durable marker at {moment}")
                    require(publish(inputs, live, end, style) != committed, f"Wrong retry result at {moment}")
                    interruptions.append({"batch_end": end, "stop": moment, "reader_after_stop": after_stop,
                                          "pending_after_stop": expected_control, "retry_published": not committed})
                else:
                    require(publish(inputs, live, end, style), f"Expected publication at {end}")
                with reader(live) as fresh:
                    new_read = observe(fresh, end, inputs, queries, expected)
                    require(control(fresh) == (None, False), f"Pending batch after publication at {end}")
                old_read = observe(held, start, inputs, queries, expected)
            print(json.dumps({"first": start + 1, "last": end, "fresh": new_read, "held": old_read}),
                  file=evidence, flush=True)
            boundaries.append((start + 1, end))
            start = end

    with reader(live) as conn:
        ledger = conn.execute("""
            SELECT first_seq, last_seq FROM ans_publication.revisions ORDER BY last_seq
        """).fetchall()
        require(ledger == [(FIRST, FIRST), *boundaries], f"Unexpected publication ledger: {ledger}")
        require([seq for a, b in ledger[1:] for seq in range(a, b + 1)] ==
                list(range(FIRST + 1, LAST + 1)), "Missing, duplicate or reordered sequence")

    comparison = check_final(live, reference, target / f"batch-{batch}-fingerprints")
    return {"boundaries": boundaries, "interruptions": interruptions, "comparison": comparison}


def run(args):
    require(re.fullmatch(r"[a-z][a-z0-9_]{0,35}", args.prefix), "Invalid disposable database prefix")
    inputs, target = September(args.data, args.archive), args.output
    target.mkdir(parents=True, exist_ok=False)
    provenance = inputs.verify(args.style)
    with connect("postgres") as conn:
        provenance["postgresql"] = conn.info.parameter_status("server_version")
        provenance["database_collation"] = conn.execute(
            "SELECT datcollate FROM pg_database WHERE datname = current_database()"
        ).fetchone()[0]
    for cmd in ("osm2pgsql", "osmium"):
        result = subprocess.run([cmd, "--version"], capture_output=True, text=True, check=True)
        provenance[cmd] = (result.stdout + result.stderr).strip().splitlines()[0]
    provenance.update(python=sys.version.split()[0], psycopg=version("psycopg"))
    dump_json(target / "provenance.json", provenance)
    subprocess.run([sys.executable, Path(__file__).with_name("check_september.py"), inputs.archive],
                   check=True)

    base, ref = args.prefix + "_base", args.prefix + "_ref"
    if not args.reuse_imports:
        import_full(base, inputs.root / inputs.snapshots[FIRST]["file"], args.style)
        import_full(ref, inputs.root / inputs.snapshots[LAST]["file"], args.style)
    for database, sequence in ((base, FIRST), (ref, LAST)):
        with connect(database) as conn:
            properties = dict(conn.execute("TABLE public.osm2pgsql_properties").fetchall())
            require(properties.get("replication_sequence_number") == str(sequence) and
                    properties.get("replication_timestamp") == inputs.states[sequence]["timestamp"]
                    and properties.get("version") == "2.1.1" and properties.get("updatable") == "true",
                    f"Full import metadata mismatch in {database}")
    with connect(ref) as conn:
        provenance["postgis"] = conn.execute("SELECT postgis_lib_version()").fetchone()[0]
    dump_json(target / "provenance.json", provenance)
    queries = {table: canonical_query(base, table).removesuffix(" ORDER BY 1, 2") for table in TABLES}
    reference = target / "direct-4908-fingerprints"
    fingerprint(ref, reference)
    print("Independent direct 4908 fingerprint complete", flush=True)
    oracle = args.prefix + "_oracle"
    expected = create_oracle(inputs, base, oracle, args.style, queries, target)
    result = {"one_file_oracle": check_final(oracle, reference, target / "oracle-fingerprints"),
              "candidates": {}}
    subprocess.run(["dropdb", oracle], check=True)
    print("Independent one-file oracle matches the direct 4908 import", flush=True)

    for batch in BATCH_SIZES:
        live, stage = f"{args.prefix}_live_{batch}", f"{args.prefix}_stage_{batch}"
        result["candidates"][batch] = test_candidate(inputs, base, stage, live, args.style, batch,
                                                      queries, expected, target, reference)
        for database in (stage, live):
            subprocess.run(["dropdb", database], check=True)
        dump_json(target / "gate1-summary.json", result)
        print(f"Batch size {batch}: all publication and final-table checks passed", flush=True)
    print("September gate passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path, help="A new evidence directory")
    parser.add_argument("--archive", type=Path, help="Override the ZIP path inside the data directory")
    parser.add_argument("--prefix", required=True, help="Prefix for newly created disposable databases")
    parser.add_argument("--style", type=Path, default=STYLE)
    parser.add_argument("--reuse-imports", action="store_true",
                        help="Use already successful gate imports named PREFIX_base and PREFIX_ref")
    run(parser.parse_args())
