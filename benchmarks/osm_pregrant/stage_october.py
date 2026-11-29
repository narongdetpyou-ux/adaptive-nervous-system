"""Stage only files in the frozen October validation window."""

import argparse
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from experiment import OCTOBER_END
from fetch_inputs import fetch
from inputs import LAST, Replication, digest, require
from verify_timing import verify_freeze


def stage(september, october, freeze):
    verify_freeze(freeze)
    october.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(september / "manifest.json", october / "manifest.json")
    inputs = Replication(october, LAST, OCTOBER_END)
    base = inputs.snapshots[LAST]
    base_file = october / base["file"]
    if not base_file.exists():
        source = september / base["file"]
        try:
            base_file.hardlink_to(source)
        except OSError:
            shutil.copyfile(source, base_file)
    tasks = [(row["state_url"], inputs.path(seq, ".state.txt"), row["state_sha256"])
             for seq, row in inputs.states.items()]
    tasks += [(row["url"], inputs.path(seq, ".osc.gz"), row["sha256"])
              for seq, row in inputs.states.items() if seq > LAST]
    end = inputs.snapshots[OCTOBER_END]
    tasks.append((end["url"], october / end["file"], end["sha256"]))

    def download(item):
        url, path, sha256 = item
        require(digest(fetch(url, path)) == sha256, f"Unexpected download bytes: {path}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(download, tasks))
    inputs.verify_range(LAST, OCTOBER_END)
    print(f"Verified {len(tasks)} October downloads against the frozen manifest", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("september", type=Path)
    parser.add_argument("october", type=Path)
    parser.add_argument("freeze", type=Path)
    args = parser.parse_args()
    stage(args.september, args.october, args.freeze)
