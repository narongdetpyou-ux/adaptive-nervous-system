"""Recompute the published BTS and OSM scores and print a verification report."""

from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_run_manifest import REPO_ROOT, verify


BTS = Path("docs/decline-guard-bts-validation")
BTS_RECOVERY = BTS / "recovery-signal-audit"
OSM = Path("benchmarks/osm_pregrant")
OSM_TIMING = OSM / "timing"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run_python(script, *arguments):
    return subprocess.check_output(
        [sys.executable, "-X", "utf8", script, *arguments], cwd=REPO_ROOT, encoding="utf-8",
    )


def recompute_bts():
    return json.loads(run_python(BTS / "verify_published_scores.py"))


def recompute_bts_recovery():
    return json.loads(run_python(BTS / "verify_recovery_audit.py"))


def recompute_osm():
    october = OSM_TIMING / "october"
    with TemporaryDirectory(prefix="ans-osm-score-") as directory:
        result = Path(directory) / "score.json"
        run_python(
            OSM / "verify_timing.py", "score", october, OSM_TIMING,
            "--freeze", OSM_TIMING / "freeze.json", "--write", result,
        )
        if result.read_bytes() != (REPO_ROOT / october / "score.json").read_bytes():
            raise ValueError("OSM recomputed score.json differs from the published bytes")
        scores = read_json(result)
    return {
        "score_matches_published_bytes": True,
        "correct_runs": scores["correct_runs"],
        "total_runs": scores["total_runs"],
        "decision": scores["decision"],
    }


def verify_run(manifest_path, recompute):
    manifest = read_json(REPO_ROOT / manifest_path)
    integrity = verify(REPO_ROOT / manifest_path, REPO_ROOT)
    actual = recompute()
    for key, expected in manifest["verification"]["expected"].items():
        if actual.get(key) != expected:
            raise ValueError(
                f"{manifest['run_id']}: {key} expected {expected!r}, got {actual.get(key)!r}"
            )
    return {
        **integrity,
        "manifest": manifest_path.as_posix(),
        "evidence_commit": manifest["evidence_commit"],
        "recomputed": actual,
    }


def main():
    try:
        bts = verify_run(BTS / "run_manifest.json", recompute_bts)
        recovery = verify_run(BTS_RECOVERY / "run_manifest.json", recompute_bts_recovery)
        osm = verify_run(OSM_TIMING / "run_manifest.json", recompute_osm)
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, encoding="utf-8",
        ).strip()
        report = {
            "result": "verified",
            "verification_commit": commit,
            "verified_at_utc": datetime.now(timezone.utc).isoformat(),
            "environment": {"python": platform.python_version(), "psycopg": version("psycopg")},
            "runs": {"bts": bts, "bts_recovery_development": recovery, "osm": osm},
        }
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Published evidence verification failed: {error}") from error
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
