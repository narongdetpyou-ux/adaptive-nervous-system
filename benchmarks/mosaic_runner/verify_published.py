"""Verify the published Mosaic evidence with its exact original scorer."""

import csv
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from manifest import require


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EVIDENCE = HERE / "evidence"
RUNNER = "benchmarks/mosaic_runner"
POLICIES = ("v5", "oldest-ready", "ans")


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *map(str, args)])


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def checked_file(entry):
    path = EVIDENCE / entry["filename"]
    data = path.read_bytes()
    require(len(data) == entry["size_bytes"] and sha256(data) == entry["sha256"], path.name)
    return path


def restore_source(directory, source, decision):
    directory.mkdir()
    git(directory, "init", "--quiet")
    # Import the original objects only into a temporary repository.
    base_ref = f"{source['prerequisite_commit']}:refs/heads/evidence-base"
    git(directory, "fetch", "--quiet", "--no-tags", "--update-shallow", ROOT, base_ref)
    bundle = checked_file(source)
    git(directory, "bundle", "verify", bundle)
    git(directory, "fetch", "--quiet", "--no-tags", bundle, source["ref"])
    require(git(directory, "rev-parse", "FETCH_HEAD").decode().strip() == source["recorded_result_commit"],
            "Original result commit does not match")
    git(directory, "merge-base", "--is-ancestor", source["scored_commit"], "FETCH_HEAD")
    git(directory, "checkout", "--quiet", "--detach", source["scored_commit"])
    require(git(directory, "rev-parse", "HEAD").decode().strip() == source["scored_commit"],
            "Original scored commit does not match")
    paths = {"run.py": f"{RUNNER}/run.py", "manifest.py": f"{RUNNER}/manifest.py",
             "science.py": "benchmarks/mosaic_v1/science.py",
             "queue_engine.py": "benchmarks/mosaic_v1/queue_engine.py"}
    expected = decision["provenance"]["implementation_sha256"]
    require(set(paths) == set(expected), "Unexpected set of recorded implementation files")
    for name, relpath in paths.items():
        original = (directory / relpath).read_bytes()
        require(sha256(original) == expected[name], f"Original implementation digest differs: {relpath}")
        require((ROOT / relpath).read_bytes() == original, f"Published implementation differs: {relpath}")


def restore_evidence(archive_path, scratch, report):
    runs = {}
    with ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        names = archive.namelist()
        require(len(names) == len(set(names)) and set(names) == {"manifest.json", *manifest["files"]},
                "Archive contents do not match the original manifest")
        require(manifest["scored_commit"] == report["scored_commit"] and
                manifest["policy_source_commit"] == report["v5_policy_commit"], "Unexpected original commit")
        for name, expected in manifest["files"].items():
            path = PurePosixPath(name)
            require(not path.is_absolute() and ".." not in path.parts, f"Invalid archive path: {name}")
            data = archive.read(name)
            require(len(data) == expected["size_bytes"] and sha256(data) == expected["sha256"], name)
            if path.parts[0] == "validation-scored" and path.name != "decision.json":
                destination = scratch.joinpath(*path.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
                if path.name == "summary.json":
                    runs[path.parts[1], path.parts[2]] = json.loads(data)
        decision = json.loads(archive.read("validation-scored/decision.json"))
        references = json.loads(archive.read("oracle-check/oracle-sha256.json"))
        timings = list(csv.DictReader(io.StringIO(archive.read("request-latencies.csv").decode("utf-8"))))
    return decision, references, timings, runs, len(manifest["files"])


def verify_requests(runs, references, timings, large_minimum):
    csv_rows = {(r["block"], r["policy"], r["request_id"]): r for r in timings}
    require(len(csv_rows) == len(timings), "Duplicate request in the timing CSV")
    counts = {p: {"requests": 0, "requests_15s": 0, "mosaics_15s": 0, "requests_20s": 0,
                  "small_requests_15s": 0, "large_requests_15s": 0} for p in POLICIES}
    matching_pairs = 0
    for (block, policy), run in runs.items():
        totals = counts[policy]
        for row in run["completed"]:
            products = row["products"]
            for product in products:
                require(product["sha256"] == references[product["product"]],
                        f"Recorded reference digest differs: {block}/{policy}/{row['id']}")
            matching_pairs += len(products)
            csv_row = csv_rows.pop((block, policy, row["id"]))
            require(int(csv_row["mosaics"]) == len(products), "Different Mosaic product count in CSV")
            for field, column in (("at_seconds", "released_seconds"),
                                  ("first_projection_seconds", "first_projection_seconds"),
                                  ("finished_seconds", "finished_seconds"), ("latency_seconds", "latency_seconds")):
                require(row[field] == float(csv_row[column]), f"Timing CSV differs: {block}/{policy}/{row['id']}")
            totals["requests"] += 1
            elapsed = row["latency_seconds"]
            if elapsed <= 15:
                totals["requests_15s"] += 1
                totals["mosaics_15s"] += len(products)
                key = "large_requests_15s" if len(products) >= large_minimum else "small_requests_15s"
                totals[key] += 1
            if elapsed <= 20:
                totals["requests_20s"] += 1
    require(not csv_rows, "The timing CSV contains unmatched requests")
    return matching_pairs, counts


def verify():
    publication = json.loads((EVIDENCE / "publication.json").read_bytes())
    published_scores = json.loads((HERE / "results_summary.json").read_bytes())
    source = publication["original_git_history"]
    archive_path = checked_file(publication["timing_archive"])
    require(publication["timing_archive"] == published_scores["raw_timing_evidence"], "Different archive identity")
    require(source["scored_commit"] == published_scores["scored_commit"], "Different scored commit")
    with TemporaryDirectory(prefix="ans-mosaic-evidence-") as temp:
        scratch = Path(temp)
        recorded, references, timings, runs, file_count = restore_evidence(archive_path, scratch, published_scores)
        restore_source(scratch / "source", source, recorded)
        runner = scratch / "source" / RUNNER
        protocol_path = runner / "protocol.json"
        protocol = json.loads(protocol_path.read_bytes())
        for key, path in (("protocol_sha256", protocol_path), ("catalog_sha256", runner / "validation_catalog.json")):
            require(sha256(path.read_bytes()) == published_scores[key] == recorded[key], f"Changed {key}")
            require((HERE / path.name).read_bytes() == path.read_bytes(), f"Published {key} differs")
        work = scratch / "validation-scored"
        subprocess.run([sys.executable, str(runner / "validate.py"), "--inputs", str(scratch / "validation-input"),
                        "--output", str(work), "--score-only"], check=True, stdout=subprocess.DEVNULL)
        recomputed = json.loads((work / "decision.json").read_bytes())
        require(recomputed == recorded, "Original scorer did not reproduce the saved decision and intervals")
        require(recomputed["decision"] == published_scores["decision"]
                and recomputed["decisions"] == published_scores["policy_speed_gates"]
                and recomputed["metrics"] == published_scores["metrics"], "Published result differs from original")
        pairs, deadlines = verify_requests(runs, references, timings, protocol["large_request_min_products"])
        require(pairs == published_scores["output_pairs_matched_serial_reference"], "Incomplete image checksums")

    return {"result": "verified", "verification_commit": git(ROOT, "rev-parse", "HEAD").decode().strip(),
            "scored_commit": source["scored_commit"], "evidence_files_verified": file_count,
            "pairs_compared_with_recorded_reference_hashes": pairs, "recomputed": recomputed,
            "retrospective_deadline_counts": deadlines}


if __name__ == "__main__":
    try:
        print(json.dumps(verify(), indent=2))
    except (OSError, KeyError, ValueError, BadZipFile, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Published Mosaic evidence verification failed: {error}") from error
