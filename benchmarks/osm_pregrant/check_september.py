import gzip
import json
import sys
import xml.etree.ElementTree as ET
from hashlib import sha256
from zipfile import ZipFile


def check(ok, message):
    if not ok:
        raise SystemExit("CHECK FAILED: " + message)


with ZipFile(sys.argv[1]) as bundle:
    def read_json(name):
        return json.loads(bundle.read(name))

    manifest = read_json("benchmark/manifest.json")
    states = {row["sequence"]: row for row in manifest["states"]}
    actions = []
    sizes = []
    for seq in range(4879, 4909):
        entry = states[seq]
        member = "data/replication/000/004/%03d.osc.gz" % (seq % 1000)
        raw = bundle.read(member)
        check(len(raw) == entry["bytes"], member)
        check(sha256(raw).hexdigest() == entry["sha256"], member)
        sizes.append(len(raw))
        for block in ET.fromstring(gzip.decompress(raw)):
            for obj in block.findall("node"):
                if obj.get("id") == "2598501705":
                    actions.append((seq, block.tag, obj.get("version"),
                                    obj.get("timestamp")))

    check(len(actions) == 2, "example event count")
    check([(seq, action) for seq, action, _, _ in actions] ==
          [(4880, "modify"), (4885, "delete")], "example order")
    check(actions[0][2:] == actions[1][2:], "example version and time")
    print("September files, bytes:", len(sizes), sum(sizes))
    print("Example sequence, action, version, timestamp:", actions)
    tables = {"planet_osm_point", "planet_osm_line", "planet_osm_polygon",
              "planet_osm_roads"}
    reference = read_json("evidence/october_direct/summary.json")
    for name, expected in [("september_comparison", (80, 0)),
                           ("one_file_comparison", (0, 0)),
                           ("ordered_comparison", (0, 0))]:
        result = read_json("evidence/" + name + ".json")
        check(set(result) == set(reference) == tables, name + " tables")
        check(all(row["reference"] == reference[t] for t, row in result.items()),
              name + " reference")
        counts = tuple(sum(row[field] for row in result.values())
                       for field in ("extra", "missing"))
        check(counts == expected, name + " counts")
        if expected == (0, 0):
            check(all(row["actual"] == reference[t] for t, row in result.items()),
                  name + " row counts and digests")
        print(name, "extra/missing", counts)
