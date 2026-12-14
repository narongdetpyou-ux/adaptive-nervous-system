"""ABC-07 line and intersection fallback. No access to a query during fit.

One simultaneous expansion of the original grid. A colour is a single
layer. The source is never overwritten, and no generated pixel emits rays.
"""


def geometry(grid):
    """Return the common canvas, blank-cell crossings, and any refusal."""
    h, w = len(grid), len(grid[0])
    points = {}
    for i, row in enumerate(grid):
        for j, c in enumerate(row):
            if c:
                points.setdefault(c, []).append((i, j))
    rows = [[] for _ in range(h)]
    cols = [[] for _ in range(w)]
    for c, pos in points.items():
        # Positions are unique and in scan order. Endpoints and length
        # suffice for a horizontal run. A column must also share one x.
        i, j = pos[0]
        a, b = pos[-1]
        if len(pos) == 1:
            rows[i].append(c)
            cols[j].append(c)
        elif i == a and b - j + 1 == len(pos):
            rows[i].append(c)
        elif i != a and a - i + 1 == len(pos) and all(x == j for _, x in pos):
            cols[j].append(c)
        else:
            return None, [], "shape"
    canvas = [row[:] for row in grid]
    crossings = []
    for i, row in enumerate(grid):
        for j, c in enumerate(row):
            if c:
                continue
            r, s = rows[i], cols[j]
            if len(r) + len(s) > 2:
                return None, [], "three_or_more"
            if len(r) > 1 or len(s) > 1:
                return None, [], "same_axis"
            if r and s:
                # A single colour can emit on both axes only at its seed,
                # which is non-blank and was skipped above.
                crossings.append((i, j, r[0], s[0]))
            elif r or s:
                canvas[i][j] = (r or s)[0]
    return canvas, crossings, "ok"


def fill(canvas, crossings, mode, color):
    """Render a fixed program, including when no intersection occurs."""
    image = [row[:] for row in canvas]
    for i, j, horizontal, vertical in crossings:
        if mode == "mix":
            if color in (horizontal, vertical):
                return None
            image[i][j] = color
        else:
            image[i][j] = horizontal if mode == "H" else vertical
    return image


def render(program, grid):
    canvas, crossings, reason = geometry(grid)
    info = dict(crossings=len(crossings), used=0, reason=reason)
    if canvas is None:
        return None, info
    mode = program["mode"]
    image = fill(canvas, crossings, mode, program["color"])
    if image is None:
        info["reason"] = "mix_equals_line"
    elif mode == "mix":
        info["used"] = len(crossings)
    return image, info


def fallback(arm, demos, guard, meta):
    """Try H then V, and only for M learn one shared collision colour.

    'trials' tracks fallback modes reached, including a failed H preflight
    or failed colour inference. 'comparisons' counts fallback whole-grid
    comparisons with demonstrations, up to the first mismatch per mode.
    It does not count the frozen fast generator's internal work.
    """
    assert arm in ("L", "M") and demos

    def refuse(reason):
        meta["reason"] = reason
        return None, meta

    prepared = []
    meta["trials"].append("H")
    for x, y in demos:
        guard()
        if len(x) != len(y) or len(x[0]) != len(y[0]):
            return refuse("size")
        canvas, crossings, reason = geometry(x)
        if canvas is None:
            return refuse(reason)
        prepared.append((canvas, crossings, y))
        meta["crossings"] += len(crossings)

    for mode in (("H", "V", "mix") if arm == "M" else ("H", "V")):
        guard()
        if mode != "H":
            meta["trials"].append(mode)
        color = None
        if mode == "mix":
            for _, crossings, y in prepared:
                for i, j, horizontal, vertical in crossings:
                    value = y[i][j]
                    if value not in range(1, 10):
                        return refuse("mix_background")
                    if value in (horizontal, vertical):
                        return refuse("mix_equals_line")
                    if color is not None and color != value:
                        return refuse("conflict")
                    color = value
            if color is None:
                return refuse("no_crossing")
        for canvas, crossings, y in prepared:
            guard()
            image = fill(canvas, crossings, mode, color)
            meta["comparisons"] += 1
            if image != y:
                break
        else:
            meta.update(kind=mode, color=color, reason="matched")
            return dict(op="line13", mode=mode, color=color), meta
    return refuse("mismatch")
