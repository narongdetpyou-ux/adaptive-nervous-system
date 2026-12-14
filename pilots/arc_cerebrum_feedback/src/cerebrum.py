"""Three bounded generators. Memory, observations and residuals are per fit."""
from collections import Counter

import solver as B
import extension as E
import synthesis as S

UNITS = ('b.rel', 'b.delta', 'b.repair')
DIRS = ('down', 'up', 'left', 'right')


def _rings(x, mode):
    h,w = S.size(x)
    values = [None]*((min(h,w)+1)//2)
    def depth(i,j):
        return min(i,j,h-i-1,w-j-1)
    for i,row in enumerate(x):
        for j,v in enumerate(row):
            k = depth(i,j)
            if values[k] not in (None,v):
                return None
            values[k] = v
    if mode == 'reverse':
        values.reverse()
    elif mode == 'inside':
        values = values[-1:]+values[:-1]
    elif mode == 'outside':
        values = values[1:]+values[:1]
    else:
        return [values] if mode == 'read' else [values[::-1]]
    return [[values[depth(i,j)] for j in range(w)] for i in range(h)]


def _sym(g, kind):
    if kind == 'any':
        return any(g == S.turn(g,k) for k in ('ud','lr','at','t'))
    return g == S.turn(g,kind)


def _roles(x, name):
    h,w = S.size(x)
    if name == 'flat':
        return E.blank(x)
    if name == 'hole':
        inner = E.holes(x)
        return [[int((i,j) in inner) for j in range(w)] for i in range(h)]
    if name == 'depth':
        return [[min(i,j,h-i-1,w-j-1) for j in range(w)] for i in range(h)]
    if name == 'edge':
        # A cell belongs to the outline if any axial neighbour is different.
        return [[int(i==0 or j==0 or i==h-1 or j==w-1 or
                     x[i-1][j]!=v or x[i+1][j]!=v or row[j-1]!=v or row[j+1]!=v)
                 for j,v in enumerate(row)] for i,row in enumerate(x)]
    if name.startswith('part:'):
        a = E.blank(x)
        parts = E.components(x,False,True)
        counts = Counter(map(len,parts))
        for part in parts:
            t,b,l,r = E.rect(part)
            role = name[5:]
            if role == 'rare':
                label = counts[len(part)]==1
            elif role == 'solid':
                label = len(part)==(b-t)*(r-l)
            elif role == 'axis':
                label = ((b-t)>(r-l))-((b-t)<(r-l))
            else:
                mask = [[0]*(r-l) for _ in range(b-t)]
                for i,j in part:
                    mask[i-t][j-l] = 1
                label = _sym(mask,role)
            for i,j in part:
                a[i][j] = 2+int(label)
        return a
    return S.feature(x,name)


def _learn(grids, ys, role, use_colour, features):
    # A sparse edit table is derived from changed cells only. Full replay
    # rejects proposed edits if they also overwrite any already-correct cell.
    table = {}
    for g,y,labels in zip(grids,ys,features):
        for row,target,roles in zip(g,y,labels):
            for c,t,a in zip(row,target,roles):
                if c == t:
                    continue
                key = (c if use_colour else int(bool(c)), a)
                if table.setdefault(key,t) != t:
                    return None
    if not table or len(table)>20:
        return None
    return dict(role=role,colour=use_colour,edits=[[c,a,v] for (c,a),v in sorted(table.items())])


def _rel(d, guard):
    for mode in ('reverse','inside','outside','read','read_reverse'):
        yield dict(op='rings',mode=mode)
    if all(S.size(y)==(1,1) for x,y in d):
        for crop in (False,True):
            for kind in ('lr','ud','180','t','at','90','any'):
                guard()
                labels = {}
                for x,y in d:
                    g = E.box(x) if crop else x
                    if not g:
                        break
                    key = int(_sym(g,kind))
                    if labels.setdefault(key,y[0][0]) != y[0][0]:
                        break
                else:
                    if len(set(labels.values()))==2:
                        yield dict(op='classify',kind=kind,crop=crop,labels=[labels[0],labels[1]])
    if all(S.size(x)==S.size(y) for x,y in d):
        xs,ys = zip(*d)
        for kind in ('solid','rare','axis','lr','ud','180','any','t','at'):
            guard()
            name = 'part:'+kind
            roles = [_roles(x,name) for x in xs]
            for colour in (False,True):
                patch = _learn(xs,ys,name,colour,roles)
                if patch:
                    yield dict(op='roles',**patch)


def _move(x, direction, bg, wall):
    vertical = direction in ('up','down')
    out = []
    for row in E.trans(x) if vertical else x:
        new = []
        segment = []
        for c in row+[None]:
            if c is None or c==wall:
                colors = [v for v in segment if v!=bg]
                spaces = [bg]*(len(segment)-len(colors))
                new.extend(colors+spaces if direction in ('up','left') else spaces+colors)
                if c is not None:
                    new.append(c)
                segment = []
            else:
                segment.append(c)
        out.append(new)
    return E.trans(out) if vertical else out


def _compress(g, axis, mode):
    a = E.trans(g) if axis else g
    if mode == 'drop':
        result = [r for r in a if any(r)]
    elif mode == 'constant':
        result = [r for r in a if len(set(r))>1]
    elif mode == 'runs':
        result = [r for i,r in enumerate(a) if not i or r!=a[i-1]]
    elif mode == 'unique':
        result = []
        for row in a:
            if row not in result:
                result.append(row)
    else:
        result = [[v for j,v in enumerate(r) if (not j or v!=r[j-1])
                   and (v or mode=='cells')] for r in a]
    if not result or not result[0] or len(set(map(len,result)))!=1:
        return None
    return E.trans(result) if axis else result


def _counts(g):
    return Counter(v for row in g for v in row)


def _delta(d, guard):
    if all(len(y)<=len(x) and len(y[0])<=len(x[0]) for x,y in d):
        for mode in ('drop','runs','constant','unique','cells','ink'):
            for axes in ([0],[1],[0,1],[1,0]):
                guard()
                yield dict(op='compress',mode=mode,axes=axes)
    if not all(S.size(x)==S.size(y) and _counts(x)==_counts(y) for x,y in d):
        return
    # Identify possible background and fixed obstacles from displacement.
    changed = set()
    vectors = set()
    common = None
    for x,y in d:
        guard()
        colors = set(_counts(x))
        common = colors if common is None else common & colors
        before,after = {},{}
        for i,row in enumerate(x):
            for j,a in enumerate(row):
                b = y[i][j]
                if a!=b:
                    changed.update((a,b))
                before.setdefault(a,(i,j))
                after.setdefault(b,(i,j))
        for c,(i,j) in before.items():
            r,s = after[c]
            if i!=r or j!=s:
                vectors.add((r-i,s-j))
    for bg in sorted(changed):
        for direction in DIRS:
            for wall in [None]+sorted(common-changed):
                yield dict(op='gravity',direction=direction,bg=bg,wall=wall)
        for di,dj in sorted(vectors):
            yield dict(op='shift',di=di,dj=dj,bg=bg)


def _base(name, params, x):
    if name in B.ROSTER:
        return B.render(name,params,x)
    return E.render(name,params,x)


def _repair(d, guard, stats):
    ys = [y for _,y in d]
    total = sum(len(y)*len(y[0]) for y in ys)
    ranked = []
    seen = set()
    for order,name in enumerate(E.ALL):
        guard()
        # Colour-map fits are either exact already or undefined.
        if name=='color_map' or name.startswith('p_map_'):
            continue
        p = (B.fit if name in B.ROSTER else E.fit)(name,d)
        if p is None:
            continue
        p = list(p) if isinstance(p,tuple) else p
        outputs = []
        errors = 0
        for x,y in d:
            g = _base(name,p,x)
            if not g or S.size(g)!=S.size(y):
                break
            errors += sum(a!=b for r,t in zip(g,y) for a,b in zip(r,t))
            outputs.append(g)
        if len(outputs)!=len(d) or not 0<errors<total:
            continue
        key = tuple(tuple(map(bytes,g)) for g in outputs)
        if key in seen:
            stats['seed_duplicates'] += 1
            continue
        seen.add(key)
        ranked.append((errors,order,name,p,outputs))
    # Prioritize low residual, ties by library order. Use only local seeds.
    for errors,_,name,p,gs in sorted(ranked)[:10]:
        stats['seeds'] += 1
        for role in ('flat','hole','edge','border','cross','part:solid','part:axis',
                     'part:rare','part.4.mono.largest','near4.same','near8.any','depth'):
            guard()
            roles = [_roles(g,role) for g in gs]
            for colour in (False,True):
                patch = _learn(gs,ys,role,colour,roles)
                if patch:
                    yield dict(op='repair',base=name,params=p,**patch)


def predict(program,x):
    if not program:
        return None
    p = program
    op = p['op']
    if op=='rings':
        g = _rings(x,p['mode'])
    elif op=='classify':
        v = E.box(x) if p['crop'] else x
        g = [[p['labels'][int(_sym(v,p['kind']))]]] if v else None
    elif op=='compress':
        g = x
        for axis in p['axes']:
            g = _compress(g,axis,p['mode'])
            if not g:
                return None
    elif op=='gravity':
        g = _move(x,p['direction'],p['bg'],p['wall'])
    elif op=='shift':
        h,w = S.size(x)
        g = [[p['bg']]*w for _ in range(h)]
        for i,row in enumerate(x):
            for j,c in enumerate(row):
                if c!=p['bg']:
                    a,b = i+p['di'],j+p['dj']
                    if not (0<=a<h and 0<=b<w):
                        return None
                    g[a][b] = c
    elif op in ('repair','roles'):
        z = x if op=='roles' else _base(p['base'],p['params'],x)
        if not B.valid(z):
            return None
        g = S.paint(z,_roles(z,p['role']),p['colour'],{(a,b):c for a,b,c in p['edits']})
    else:
        raise ValueError(op)
    return [r[:] for r in g] if B.valid(g) else None


def fit(k,d,guard):
    if k not in UNITS or not d:
        raise ValueError('unit or demonstrations')
    guard()
    stats = dict(attempts=0,repairs=0,accepted=0,duplicates=0,seeds=0,
                 seed_duplicates=0,reasons=dict(mismatch=0,invalid=0))
    if k=='b.rel':
        proposals = _rel(d,guard)
    elif k=='b.delta':
        proposals = _delta(d,guard)
    else:
        proposals = _repair(d,guard,stats)
    result = []
    seen = set()
    for p in proposals:
        guard()
        key = B.encode(p)
        if key in seen:
            stats['duplicates'] += 1
            continue
        seen.add(key)
        stats['attempts'] += 1
        stats['repairs'] += int(k=='b.repair')
        for x,y in d:
            guard()
            z = predict(p,x)
            if z!=y:
                stats['reasons']['invalid' if z is None else 'mismatch'] += 1
                break
        else:
            result.append(p)
            stats['accepted'] += 1
            if len(result)==6:
                break
    return result, stats
