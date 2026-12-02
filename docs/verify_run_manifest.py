"""Check the published files listed in an ANS run manifest."""

import argparse
import hashlib
import json
from pathlib import Path
import re


REPO_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_ARTIFACTS = {"protocol", "source_manifest", "decision"}


def verify(manifest_path, repo_root):
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["schema_version"] != 1:
        raise ValueError("unsupported manifest schema version")

    artifacts = manifest["artifacts"]
    if not isinstance(artifacts, dict) or not REQUIRED_ARTIFACTS.issubset(artifacts):
        raise ValueError("manifest must list the protocol, source manifest and decision")

    verified_files = {}
    for artifact in artifacts.values():
        relative_path = Path(artifact["path"])
        path = (repo_root / relative_path).resolve()
        if relative_path.is_absolute() or not path.is_relative_to(repo_root):
            raise ValueError(f"{relative_path}: artifact path must stay inside the checkout")
        expected = artifact["sha256"]
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError(f"{relative_path}: invalid SHA-256")
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"{relative_path}: SHA-256 mismatch (expected {expected}, got {actual})")
        verified_files[artifact["path"]] = path

    decision_path = verified_files[artifacts["decision"]["path"]]
    decision = json.loads(decision_path.read_text(encoding="utf-8"))["decision"]
    if decision != manifest["published_decision"]:
        raise ValueError(f"{decision_path.name}: published decision does not match the manifest")

    return {
        "run_id": manifest["run_id"],
        "result": "verified",
        "files_verified": len(verified_files),
        "published_decision": decision,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="+", type=Path)
    args = parser.parse_args()
    for manifest in args.manifests:
        try:
            result = verify(manifest, REPO_ROOT)
        except (OSError, ValueError, TypeError, KeyError) as error:
            parser.exit(1, f"{manifest}: {error}\n")
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
