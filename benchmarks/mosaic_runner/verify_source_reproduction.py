"""Recompute the saved GitHub Actions Mosaic experiment from recorded runs."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from manifest import file_sha256, require


HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence" / "source-reproduction-47441349931"


def verify():
    manifest = json.loads((EVIDENCE / "manifest.json").read_text(encoding="utf-8"))
    archived_member = manifest["archived_member"]
    archive_path = EVIDENCE / archived_member["name"]
    require(archive_path.stat().st_size == archived_member["size_bytes"]
            and file_sha256(archive_path) == archived_member["sha256"],
            "Archived Mosaic reproduction does not match its SHA-256 or size")

    with TemporaryDirectory(prefix="ans-mosaic-source-evidence-") as directory:
        scratch = Path(directory)
        output = scratch / "validation"
        with ZipFile(archive_path) as archive:
            for name in ("protocol.json", "validation_catalog.json"):
                require(archive.read(name) == (HERE / name).read_bytes(), f"{name} differs from the repository")
            environment = json.loads(archive.read("environment.json"))
            require(environment["repository_commit"] == manifest["workflow_checkout"]
                    and environment["baseline_commit"] == manifest["baseline_commit"],
                    "Archived source or V5 baseline commit differs from its manifest")
            recorded = json.loads(archive.read("decision.json"))
            archive.extractall(output)
        subprocess.run(
            [sys.executable, str(HERE / "validate.py"), "--inputs", str(scratch / "inputs"),
             "--output", str(output), "--score-only"],
            check=True, stdout=subprocess.DEVNULL,
        )
        recomputed = json.loads((output / "decision.json").read_text(encoding="utf-8"))
        require(recomputed == recorded, "Recomputed Mosaic scores or decision differ from the archive")

    return {
        "result": "verified",
        "workflow_run": manifest["workflow_run"],
        "source_commit": environment["repository_commit"],
        "baseline_commit": environment["baseline_commit"],
        "blocks": recomputed["blocks"],
        "requests_per_arm": recomputed["requests_per_arm"],
        "decisions": recomputed["decisions"],
        "decision": recomputed["decision"],
    }


if __name__ == "__main__":
    try:
        print(json.dumps(verify(), indent=2))
    except (OSError, KeyError, ValueError, BadZipFile, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Mosaic source reproduction verification failed: {error}") from error
