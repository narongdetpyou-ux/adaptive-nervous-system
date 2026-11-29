"""Stage the September inputs using the original ZIP and the two Geofabrik extracts."""

import argparse
from pathlib import Path
from shutil import copyfile, copyfileobj
from zipfile import ZipFile

from fetch_inputs import fetch, sequence_path
from inputs import ARCHIVE, ARCHIVE_SHA, FIRST, LAST, September, digest, require

STYLE = Path("/usr/share/osm2pgsql/default.style")


def stage(archive, directory):
    require(digest(archive) == ARCHIVE_SHA, "Unexpected September ZIP")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ARCHIVE
    if archive.resolve() != target.resolve():
        copyfile(archive, target)

    with ZipFile(target) as bundle:
        (directory / "manifest.json").write_bytes(bundle.read("benchmark/manifest.json"))
        for seq in range(FIRST, LAST + 1):
            seq_path = "replication/" + sequence_path(seq)
            suffixes = [".state.txt"] if seq == FIRST else [".state.txt", ".osc.gz"]
            for suffix in suffixes:
                path = directory / (seq_path + suffix)
                path.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open("data/" + seq_path + suffix) as source, path.open("wb") as out:
                    copyfileobj(source, out)

    inputs = September(directory)
    for row in inputs.snapshots.values():
        fetch(row["url"], directory / row["file"])
    print(inputs.verify(STYLE))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    stage(args.archive, args.directory)
