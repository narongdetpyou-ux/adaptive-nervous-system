"""Synthetic-only checks for the four ARC-08 search families."""
import json

import compose08 as C


def _grid(*rows):
    return [list(map(int, row)) for row in rows]


def _fit(family, demos):
    original = json.dumps(demos)
    models, stats = C.search(family, demos, lambda: None)
    assert stats["accepted"] == len(models) <= 6
    assert stats["attempts"] == len(models) + sum(stats["reasons"].values())
    assert stats["cap"] == (len(models) == 6)
    assert len(set(map(C.signature, models))) == len(models)
    assert json.loads(json.dumps([models, stats])) == [models, stats]
    for p in models:
        assert p["family"] == family
        for x, y in demos:
            z = C.execute(p, x)
            assert z == y and z is not x
            assert not any(r is s for r in z for s in x)
    assert json.dumps(demos) == original
    return models


def run():
    checks = []
    g = _grid
    x = g("01000", "00000", "00020", "00000")
    y = g("11131", "01020", "23222", "01020")
    z = g("11141", "01020", "24222", "01020")
    q = g("600", "000", "007")
    lines = _fit("lines", [(x, y)])
    assert lines == _fit("lines", [(x, y)])
    assert len(lines) == 6 and lines[0]["rule"] == "shared"
    assert C.execute(lines[0], q) == g("663", "607", "377")
    checks.append("shared_crossing_and_deterministic_cap")
    other = _fit("lines", [(x, z)])
    assert C.signature(lines[0]) == C.signature(other[0])
    assert C.execute(other[0], q) == g("664", "607", "477")
    assert not _fit("lines", [(x, y), (x, z)])
    checks.append("refit_or_conflicting_labels")
    qy = g("665", "607", "577")
    joint = _fit("lines", [(x, y), (q, qy)])
    assert joint[0]["rule"] == "pair"
    assert C.execute(joint[0], g("800", "000", "009")) is None
    assert _fit("lines", [(x, y)])[0] == lines[0]
    checks.append("unordered_pair_unknown_abstains_and_fold_isolation")
    barrier = g("00020", "01020", "00000")
    ray = _fit("lines", [(barrier, g("00020", "01120", "00000"))])
    stop = next(p for p in ray if p["spec"] == ["points", "right", "block"])
    assert C.execute(stop, g("00002", "01002")) == g("00002", "01112")
    checks.append("point_direction_original_barrier")
    one = _fit("bridge", [(g("10002"), g("11322"))])
    two = _fit("bridge", [(g("100002"), g("113322"))])
    assert one[0]["spec"][2] == "nearest"
    assert two[0]["spec"][2] == "two_centres"
    assert C.execute(two[0], g("10000002")) == g("11133222")
    checks.append("bridge_one_or_two_centres")
    bend = _fit("bridge", [(g("100", "000", "002"), g("113", "002", "002"))])
    assert bend[0]["spec"][0] == "row_first"
    checks.append("bridge_two_anchors_elbow")
    src = g("00000", "01120", "03330", "00000")
    dst = g("6644", "6644", "6644", "6644", "6655", "6655")
    pipes = _fit("transform", [(src, dst)])
    assert any(p["select"] == ["crop"] and p["scale"] == ["zoom", 2, 2]
               and p["turn"] in ("90", "270") and p["map"] for p in pipes)
    checks.append("crop_turn_resize_recolour")
    pieces = g("007000", "000000", "110000", "120000")
    models = _fit("transform", [(pieces, g("11", "12"))])
    assert any(p["select"][0] == "component" for p in models)
    checks.append("component_selection")
    repeat = _fit("pattern", [(g("120212"), g("121212"))])
    periodic = next(p for p in repeat if p["period"] == [0, 2])
    assert C.execute(periodic, g("030343")) == g("434343")
    assert C.execute(periodic, g("130343")) is None
    checks.append("period_fill_and_inconsistent_donors")
    mirror = _fit("pattern", [(g("12000"), g("12021"))])
    assert mirror[0]["method"] == "lr"
    assert C.execute(mirror[0], g("4500")) == g("4554")
    checks.append("symmetry_fill")
    class Interrupted(Exception):
        pass
    def stop_search():
        raise Interrupted
    for family in C.FAMILIES:
        try:
            C.search(family, [(x, y)], stop_search)
        except Interrupted:
            continue
        raise AssertionError("search ignored its guard")
    checks.append("guard_propagates")
    return dict(ok=True, total=len(checks), checks=checks)


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
