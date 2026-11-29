"""Produce the net effect of consecutive regional changes at their publication boundary."""
import argparse
import gzip
from itertools import groupby
from pathlib import Path
import xml.etree.ElementTree as ET

from fetch_inputs import sequence_path

ORDER = {"node": 0, "way": 1, "relation": 2}


def merge(directory, first, last, output):
    if first > last:
        raise ValueError("Empty interval")
    final = {}
    for seq in range(first, last + 1):
        path = (directory / sequence_path(seq)).with_suffix(".osc.gz")
        with gzip.open(path) as stream:
            for block in ET.parse(stream).getroot():
                if block.tag not in ("create", "modify", "delete"):
                    raise ValueError(f"Unknown action in {path}: {block.tag}")
                for obj in block:
                    key = ORDER[obj.tag], int(obj.attrib["id"])
                    final[key] = (block.tag, obj)
    # Keep each object's last regional action, independent of version ties.
    # Sorting the survivors prepares the node/way/relation input order for osm2pgsql.
    with gzip.open(output, "wb", compresslevel=1) as out:
        out.write(b'<osmChange version="0.6" generator="ans-regional-replay">\n')
        for action, items in groupby((final[k] for k in sorted(final)), key=lambda x: x[0]):
            tag = action.encode("ascii")
            out.write(b"<" + tag + b">\n")
            for _, obj in items:
                out.write(ET.tostring(obj, encoding="utf-8"))
            out.write(b"</" + tag + b">\n")
        out.write(b"</osmChange>\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("first", type=int)
    parser.add_argument("last", type=int)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    merge(args.directory, args.first, args.last, args.output)
