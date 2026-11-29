"""Fingerprint every row of each standard osm2pgsql output table, preserving multiplicity."""
import argparse
from collections import Counter
import gzip
import hashlib
import itertools
import json
from pathlib import Path
import subprocess

TABLES = ("planet_osm_point", "planet_osm_line", "planet_osm_polygon", "planet_osm_roads")


def canonical_query(database, table):
    result = subprocess.check_output([
        "psql", "-XAt", "-d", database, "-c",
        "SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
        f"AND table_name='{table}' ORDER BY ordinal_position"
    ], text=True)
    columns = result.splitlines()
    if not {"osm_id", "way", "tags"}.issubset(columns):
        raise ValueError(f"Unexpected columns in {table}: {columns}")
    values = []
    for name in columns:
        if name == "way":
            # Ring orientation/start are representational. Road direction can carry meaning.
            geom = "ST_Normalize(way)" if table == "planet_osm_polygon" else "way"
            values.append(f"ST_AsEWKB({geom}, 'NDR')")
        elif name == "tags":
            values.append("hstore_to_jsonb(tags)::text")
        else:
            values.append('"' + name.replace('"', '""') + '"')
    args = ", ".join(values)
    return (f"SELECT osm_id, encode(sha256(record_send(ROW({args}))), 'hex') AS digest "
            f"FROM {table} ORDER BY 1, 2")


def fingerprint(database, target):
    target.mkdir(parents=True, exist_ok=True)
    result = {}
    for table in TABLES:
        sql = f"COPY ({canonical_query(database, table)}) TO STDOUT"
        path = target / (table + ".tsv.gz")
        digest = hashlib.sha256()
        count = 0
        with subprocess.Popen(["psql", "-Xq", "-v", "ON_ERROR_STOP=1", "-d", database,
                               "-c", sql], stdout=subprocess.PIPE) as proc, gzip.open(path, "wb", 1) as out:
            while chunk := proc.stdout.read(1024 * 1024):
                out.write(chunk)
                digest.update(chunk)
                count += chunk.count(b"\n")
            if proc.wait():
                raise RuntimeError(f"Fingerprint query failed for {table}")
        result[table] = {"rows": count, "sha256": digest.hexdigest()}
    (target / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def id_groups(path):
    with gzip.open(path, "rt") as source:
        for key, rows in itertools.groupby(source, key=lambda line: int(line.split("\t", 1)[0])):
            yield key, Counter(line.rstrip().split("\t")[1] for line in rows)


def compare(actual, reference):
    summaries = [json.loads((p / "summary.json").read_text()) for p in (actual, reference)]
    result = {}
    for table in TABLES:
        extra = missing = different_ids = 0
        examples = []
        if summaries[0][table] != summaries[1][table]:
            streams = [iter(id_groups(p / (table + ".tsv.gz"))) for p in (actual, reference)]
            pair = [next(it, None) for it in streams]
            while any(p is not None for p in pair):
                key = min(p[0] for p in pair if p is not None)
                counts = []
                for i, value in enumerate(pair):
                    if value is not None and value[0] == key:
                        counts.append(value[1])
                        pair[i] = next(streams[i], None)
                    else:
                        counts.append(Counter())
                n_extra = (counts[0] - counts[1]).total()
                n_missing = (counts[1] - counts[0]).total()
                if n_extra or n_missing:
                    extra += n_extra
                    missing += n_missing
                    different_ids += 1
                    if len(examples) < 12:
                        examples.append({"osm_id": key, "extra": n_extra, "missing": n_missing})
        result[table] = {"actual": summaries[0][table], "reference": summaries[1][table],
                         "extra": extra, "missing": missing, "different_ids": different_ids,
                         "examples": examples}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    fingerprint(args.database, args.output)
