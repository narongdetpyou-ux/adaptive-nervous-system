"""Finite ARC-08 grammar. All constants and ordering are independent of task IDs.

search() sees demonstration pairs only. A proposal can fail a necessary
condition before instantiation. Each yielded failure or candidate counts once,
not once per pixel. Exact fits are replayed on all demos. No global fit cache.
"""
import json
from itertools import product

import extension as E
import synthesis as S
from solver import valid


FAMILIES = ("lines", "bridge", "transform", "pattern")
LIMIT = 6


def signature(program):
    """Structural identity, retaining the policies but not fitted paint values."""
    structure = {k: v for k, v in program.items() if k not in ("palette", "map")}
    return json.dumps(structure, separators=(",", ":"), sort_keys=True)


def _objects(grid):
    # 4-connected monochromatic components in row-major seed order.
    result = []
    for cells in E.components(grid, False, True):
        top, bottom, left, right = E.rect(cells)
        if len(cells) == 1:
            shape = "point"
        elif top+1 == bottom:
            shape = "row"
        elif left+1 == right:
            shape = "col"
        else:
            shape = "object"
        result.append((shape, cells))
    return result


_AXES = {
    "row": ((0,-1), (0,1)),
    "col": ((-1,0), (1,0)),
    "plus": ((0,-1), (0,1), (-1,0), (1,0)),
    "down": ((1,0),), "up": ((-1,0),),
    "right": ((0,1),), "left": ((0,-1),),
    "slash": ((-1,1), (1,-1)), "backslash": ((-1,-1), (1,1)),
    "diagonals": ((-1,1), (1,-1), (-1,-1), (1,1)),
}


def _add(out, cell, color):
    stack = out.setdefault(cell, [])
    if color not in stack:
        stack.append(color)


def _rays(g, parts, spec):
    # Opaque stops use the original image only. Opposite rays are simultaneous.
    selector, axis, stop = spec
    h, w = S.size(g)
    out = {}
    if selector == "largest" and parts:
        parts = [max(parts, key=lambda item: len(item[1]))]
    for kind, cells in parts:
        if selector == "points" and kind != "point":
            continue
        if selector == "bars" and kind not in ("row", "col"):
            continue
        if axis == "auto":
            if kind == "object":
                continue
            directions = _AXES["plus" if kind == "point" else kind]
        else:
            directions = _AXES[axis]
        for i, j in cells:
            c = g[i][j]
            for di, dj in directions:
                a, b = i+di, j+dj
                if 0 <= a < h and 0 <= b < w and g[a][b] == c:
                    continue  # extend only from the exposed boundary
                steps = 0
                while 0 <= a < h and 0 <= b < w:
                    if g[a][b]:
                        if stop == "block":
                            break
                    else:
                        _add(out, (a,b), c)
                    steps += 1
                    if stop == steps:
                        break
                    a += di
                    b += dj
    return out


def _pairs(g, parts, spec):
    """Aligned nearest endpoints, or two component anchors via one elbow."""
    axis, relation = spec
    if axis in ("row_first", "col_first"):
        if len(parts) != 2:
            return
        def center(cells):
            # An actual foreground cell closest to the rectangle's centre.
            t,b,l,r = E.rect(cells)
            return min(cells, key=lambda p: (abs(2*p[0]-t-b+1)+abs(2*p[1]-l-r+1), p))
        i,j = center(parts[0][1])
        a,b = center(parts[1][1])
        if i == a or j == b:
            return
        corner = (i, b) if axis == "row_first" else (a, j)
        points = []
        for (r,c),(u,v) in [((i,j),corner), (corner,(a,b))]:
            di = (u > r) - (u < r)
            dj = (v > c) - (v < c)
            while (r,c) != (u,v):
                points.append((r,c))
                r += di
                c += dj
        yield g[i][j], g[a][b], points[1:]
        return
    # Each direction visits an occupied line in increasing coordinate order.
    axes = {"row":((0,1),), "col":((1,0),), "plus":((0,1),(1,0)),
            "diag":((1,1),(1,-1)), "all":((0,1),(1,0),(1,1),(1,-1))}
    points = sorted(pt for _, cells in parts for pt in cells)
    for di,dj in axes[axis]:
        last = {}
        for i,j in points:
            label = dj*i - di*j
            if label in last:
                r,c = last[label]
                first, second = g[r][c], g[i][j]
                n = max(i-r, abs(j-c))
                if n > 1 and (relation == "any" or (relation == "same") == (first == second)):
                    yield first, second, [(r+k*di,c+k*dj) for k in range(1,n)]
            last[label] = (i,j)


def _bridge(g, parts, spec):
    axis, relation, policy = spec
    ink = {}
    for first, second, path in _pairs(g, parts, (axis, relation)):
        for k, (i,j) in enumerate(path, 1):
            if g[i][j]:
                continue
            twice, span = 2*k, len(path)+1
            if policy == "first":
                colors = (first,)
            elif policy == "second":
                colors = (second,)
            elif twice == span or (policy == "two_centres" and abs(twice-span) == 1):
                colors = (first,second)
            else:
                colors = (first if twice < span else second,)
            for v in colors:
                _add(ink, (i,j), v)
    return ink


def _paint(grid, ink, rule, palette):
    out = [r[:] for r in grid]
    lut = {tuple(k): v for k,v in palette}
    for (i,j), stack in ink.items():
        if rule == "uniform":
            color = lut[()]
        elif rule == "first":
            color = stack[0]
        elif rule == "last":
            color = stack[-1]
        elif len(stack) == 1:
            color = stack[0]
        elif rule == "shared":
            color = lut[()]
        elif rule == "pair":
            color = lut.get(tuple(sorted(stack)))
            if color is None:
                return None
        else:
            return None  # no training evidence for a collision
        out[i][j] = color
    return out


def _palettes(inks, demos):
    """Fit common or unordered colour-set labels only at actual collisions."""
    targets, grouped = set(), {}
    fixed = True
    for ink, (_,y) in zip(inks, demos):
        for (i,j), colors in ink.items():
            v = y[i][j]
            targets.add(v)
            if len(colors) == 1:
                fixed &= colors[0] == v
            else:
                grouped.setdefault(tuple(sorted(colors)), set()).add(v)
    if fixed:
        if not grouped:
            yield "plain", []
        else:
            yield "first", []
            yield "last", []
            labels = set().union(*grouped.values())
            if len(labels) == 1:
                yield "shared", [[[], min(labels)]]
            if len(grouped) > 1 and len(labels) > 1 and all(len(s)==1 for s in grouped.values()):
                yield "pair", [[list(k), min(v)] for k,v in sorted(grouped.items())]
    if len(targets) == 1 and (not fixed or grouped):
        yield "uniform", [[[], min(targets)]]


def _line_specs():
    for source in ("all", "points", "bars", "largest"):
        axes = list(_AXES)
        if source in ("all", "bars"):
            axes.insert(0, "auto")
        for axis in axes:
            for stop in ("edge","block",1,2):
                yield [source,axis,stop]


def _bridge_specs():
    for axis in ("row", "col", "plus", "diag", "all", "row_first", "col_first"):
        relations = ("any",) if axis.endswith("_first") else ("any", "same", "different")
        for relation in relations:
            for policy in ("nearest", "two_centres", "first", "second"):
                yield [axis,relation,policy]


def _strokes(family, demos, guard):
    prepared = []
    for x,y in demos:
        guard()
        if S.size(x) != S.size(y):
            yield None, "size"
            return
        changed = set()
        for i,row in enumerate(x):
            for j,v in enumerate(row):
                if v != y[i][j]:
                    if v:
                        yield None, "source_changed"
                        return
                    changed.add((i,j))
        prepared.append((x, _objects(x), changed))
    if not any(ch for _,_,ch in prepared):
        yield None, "no_extension"
        return
    draw, specs = (_rays, _line_specs()) if family == "lines" else (_bridge, _bridge_specs())
    for spec in specs:
        guard()
        inks = []
        for x,parts,changed in prepared:
            ink = draw(x, parts, spec)
            if ink.keys() != changed:
                break
            inks.append(ink)
        if len(inks) != len(demos):
            yield None, "support"
            continue
        found = False
        for rule, palette in _palettes(inks, demos):
            found = True
            yield dict(family=family, op="stroke", spec=spec, rule=rule, palette=palette), None
        if not found:
            yield None, "palette"


def _selectors(demos):
    yield ["raw"]
    yield ["crop"]
    for conn, mono in ((4,True), (4,False), (8,True), (8,False)):
        for key,which in (("count","max"), ("count","min"), ("count","unique"),
                          ("area","max"), ("gaps","max"), ("colours","max")):
            for output in ("box","mask","inside"):
                yield ["component",conn,mono,key,which,output]
    colors = set.intersection(*({v for row in x for v in row} for x,_ in demos))
    for c in sorted(colors):
        for mode in ("box","inside","mask","omit"):
            yield ["colour",c,mode]
    for axis, n, gap in product((0,1), (2,3,4), (0,1)):
        for k in range(n):
            yield ["slice",axis,n,gap,k]


def _transforms(demos, guard):
    ys = [y for _,y in demos]
    want = [S.size(y) for y in ys]
    cache = {}
    # Reuse only segmentations within this single fit. Distinct selectors
    # stay distinct even if their training crops happen to agree.
    for spec in _selectors(demos):
        guard()
        gs = []
        for x,_ in demos:
            g = S.select(x, spec, cache)
            if not S.ok(g):
                break
            gs.append(g)
        if len(gs) != len(demos):
            yield None, "selection"
            continue
        for turn in S.D4:
            swap = turn in ("t", "at", "90", "270")
            sizes = [S.size(g)[::-1] if swap else S.size(g) for g in gs]
            options = [opt for opt in S.resize_options(sizes[0], want[0])
                       if all(opt in S.resize_options(a,b) for a,b in zip(sizes,want))]
            if not options:
                yield None, "dimensions"
            for how in options:
                guard()
                zs = [S.scale(S.turn(g,turn),how) for g in gs]
                mapping = S.mapping(zs,ys)
                if mapping is None:
                    yield None, "palette"
                else:
                    yield dict(family="transform", op="pipe", select=spec,
                               turn=turn, scale=how, map=mapping), None


def _complete(g, hole, method, period):
    h,w = S.size(g)
    out = [row[:] for row in g]
    if method == "period":
        dy,dx = period
        if (dy and dy >= h) or (dx and dx >= w):
            return None
        lookup = {}
        missing = []
        for i,row in enumerate(g):
            for j,v in enumerate(row):
                key = (i % (dy or h), j % (dx or w))
                if v == hole:
                    missing.append((i,j,key))
                elif lookup.setdefault(key,v) != v:
                    return None
        for i,j,key in missing:
            out[i][j] = lookup.get(key,hole)
        return out
    turns = {"both":("lr","ud","180"), "rot4":("90","180","270")}.get(method, (method,))
    if h != w and any(t in ("t","at","90","270") for t in turns):
        return None
    reflected = [S.turn(g,t) for t in turns]
    for i,row in enumerate(g):
        for j,v in enumerate(row):
            if v == hole:
                donors = {s[i][j] for s in reflected if s[i][j] != hole}
                if len(donors) > 1:
                    return None
                if donors:
                    out[i][j] = min(donors)
    return out


def _patterns(demos, guard):
    if any(S.size(x)!=S.size(y) for x,y in demos):
        yield None, "size"
        return
    holes = {v for x,y in demos for i,row in enumerate(x)
             for j,v in enumerate(row) if v != y[i][j]}
    if len(holes) != 1:
        yield None, "mask"
        return
    hole = min(holes)
    for method in ("lr", "ud", "180", "both", "t", "at", "90", "270", "rot4"):
        yield dict(family="pattern", op="complete", hole=hole, method=method, period=[]), None
    # Every known residue has one label. A conflicting shifted output
    # rules out that period in at least one demonstration.
    def periods(gs):
        for step in range(1, min(map(len,gs))):
            guard()
            if all(g[step:] == g[:-step] for g in gs):
                yield step
    py = list(periods([y for _,y in demos]))
    px = list(periods([list(zip(*y)) for _,y in demos]))
    for dy,dx in ([(0,n) for n in px] + [(m,0) for m in py] + list(product(py,px))):
        yield dict(family="pattern", op="complete", hole=hole,
                   method="period", period=[dy,dx]), None
    if not px and not py:
        yield None, "no_period"


def execute(program, grid):
    """Apply one locked JSON program independently without any search."""
    family = program["family"]
    if family in ("lines", "bridge"):
        draw = _rays if family == "lines" else _bridge
        ink = draw(grid, _objects(grid), program["spec"])
        result = _paint(grid, ink, program["rule"], program["palette"])
    elif family == "transform":
        result = S.execute(program, grid)
    elif family == "pattern":
        result = _complete(grid, program["hole"], program["method"], program["period"])
    else:
        raise ValueError(family)
    if result is None or not valid(result):
        return None
    return [r[:] for r in result]


def search(family, demos, guard):
    if family not in FAMILIES or not demos:
        raise ValueError("expected a declared family and nonempty demonstrations")
    guard()
    if family in ("lines", "bridge"):
        proposals = _strokes(family,demos,guard)
    elif family == "transform":
        proposals = _transforms(demos,guard)
    else:
        proposals = _patterns(demos,guard)
    programs, seen, reasons = [], set(), {}
    attempts = 0
    for program, reason in proposals:
        guard()
        attempts += 1
        if program is not None:
            for x,y in demos:
                guard()
                if execute(program,x) != y:
                    reason = "mismatch"
                    break
            else:
                key = signature(program)
                if key not in seen:
                    seen.add(key)
                    programs.append(program)
                    if len(programs) == LIMIT:
                        break
                    continue
                reason = "duplicate"
        reasons[reason] = reasons.get(reason, 0) + 1
    return programs, dict(attempts=attempts, reasons=reasons, accepted=len(programs),
                          cap=len(programs)==LIMIT)
