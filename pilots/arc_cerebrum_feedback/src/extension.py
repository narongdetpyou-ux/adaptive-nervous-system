"""Additional, fixed, image-to-image templates for Issue #65. No per-task identifiers."""
from collections import Counter
from itertools import groupby
import solver as base
import json
from pathlib import Path
NEW=json.loads((Path(__file__).resolve().parent.parent/'plans/roster.json').read_bytes())
LENGTH={o['id']:o['length'] for o in NEW}
ALL=base.ROSTER+list(LENGTH)
assert len(ALL)==len(set(ALL))==92
D4={'lr':'flip_lr','ud':'flip_ud','t':'transpose','at':'anti_transpose','90':'rotate_90','180':'rotate_180','270':'rotate_270'}
SPLIT=('or','and','xor','nor','nand','xnor','ab','ba','first','second')
def trans(x):return [list(r) for r in zip(*x)]
def lr(x):return [r[::-1] for r in x]
def blank(x):return [[0]*len(x[0]) for _ in x]
def rect(points):
    ii,jj=zip(*points)
    return min(ii),max(ii)+1,min(jj),max(jj)+1
def crop(x,points):
    if not points:return None
    t,b,l,r=rect(points)
    return [row[l:r] for row in x[t:b]]
def components(x,diag,colors):
    h,w=len(x),len(x[0])
    left={(i,j) for i,row in enumerate(x) for j,v in enumerate(row) if v}
    steps=((-1,0),(1,0),(0,-1),(0,1))
    if diag:steps+=((-1,-1),(-1,1),(1,-1),(1,1))
    out=[]
    for i in range(h):
        for j in range(w):
            if (i,j) not in left:continue
            v=x[i][j];q=[(i,j)];left.remove((i,j))
            for a,b in q:
                for u,z in steps:
                    pos=(a+u,b+z)
                    if pos in left and (not colors or x[a+u][b+z]==v):
                        left.remove(pos);q.append(pos)
            out.append(q)
    return out
def objects(k,x):
    if k.startswith(('most','least','color_','keep_max','keep_min')):
        count=Counter(c for row in x for c in row)
        if k not in ('most','least'):count.pop(0,None)
        if not count:return None
        sign=1 if k.startswith('least') or k.endswith('_min') else -1
        c=min(count,key=lambda v:(sign*count[v],v))
        if k.startswith(('most','least')):return [[c]]
        if k.startswith('keep'):return [[v if v==c else 0 for v in row] for row in x]
        return crop(x,[(i,j) for i,r in enumerate(x) for j,v in enumerate(r) if v==c])
    parts=components(x,'8' in k,not (k.startswith('blob') or k=='colorful'))
    if not parts:return None
    if k=='unique_size':
        counts=Counter(map(len,parts))
        return crop(x,next((q for q in parts if counts[len(q)]==1),None))
    if k=='colorful':return crop(x,max(parts,key=lambda q:len({x[i][j] for i,j in q})))
    q=(min if k.endswith(('min','small')) else max)(parts,key=len)
    if k.startswith('keep'):
        out=blank(x)
        for i,j in q:out[i][j]=x[i][j]
        return out
    return crop(x,q)
def holes(x):
    h,w=len(x),len(x[0])
    z={(i,j) for i,r in enumerate(x) for j,c in enumerate(r) if not c}
    q=[(i,j) for i,j in z if i in (0,h-1) or j in (0,w-1)]
    z.difference_update(q)
    for i,j in q:
        for t in [(i+1,j),(i-1,j),(i,j+1),(i,j-1)]:
            if t in z:z.remove(t);q.append(t)
    return z
def lines(k,x):
    h,w=len(x),len(x[0]);out=[r[:] for r in x]
    by={}
    for i,row in enumerate(x):
        for j,v in enumerate(row):
            if v:by.setdefault(v,[]).append((i,j))
    for c,pts in sorted(by.items()):
        if k=='boxes':
            t,b,l,r=rect(pts)
            for i in range(t,b):
                for j in range(l,r):out[i][j]=out[i][j] or c
        else:
            directions={'row':[(0,1)],'col':[(1,0)],'cross':[(0,1),(1,0)],'diag':[(1,1),(1,-1)]}[k]
            for di,dj in directions:
                groups={}
                for i,j in pts:groups.setdefault(dj*i-di*j,[]).append((i,j))
                for q in groups.values():
                    i,j=q[0]
                    while (i,j)!=q[-1]:
                        out[i][j]=out[i][j] or c;i+=di;j+=dj
    return out
def gravity(k,x):
    if k in ('down','up'):return trans(gravity('right' if k=='down' else 'left',trans(x)))
    out=[]
    for row in x:
        a=[c for c in row if c];z=[0]*(len(row)-len(a))
        out.append(a+z if k=='left' else z+a)
    return out
def halves(axis,x):
    if axis==1:
        n=len(x[0])//2
        if n:return [r[:n] for r in x],[r[-n:] for r in x]
    else:
        n=len(x)//2
        if n:return x[:n],x[-n:]
    return None
def mask(k,a,b):
    if k=='first':return a or b
    if k=='second':return b or a
    u,v=bool(a),bool(b)
    return int({'and':u and v,'or':u or v,'xor':u!=v,'xnor':u==v,'nor':not (u or v),'nand':not (u and v),'ab':u and not v,'ba':v and not u}[k])
def halves_fit(k,ds):
    for axis in (0,1):
        pairs=[]
        for x,y in ds:
            p=halves(axis,x)
            if not p or (len(p[0]),len(p[0][0]))!=(len(y),len(y[0])):break
            pairs.append((*p,y))
        if len(pairs)!=len(ds):continue
        if k in ('first','second'):return (axis,[])
        colors=[None,None]
        for a,b,y in pairs:
            for u,v,r in zip(a,b,y):
                for ca,cb,cv in zip(u,v,r):
                    i=mask(k,ca,cb)
                    if colors[i] not in (None,cv):return None
                    colors[i]=cv
        return axis,[i if c is None else c for i,c in enumerate(colors)]
    return None
def sym(k,x):
    if k.startswith('fill_'):
        if k=='fill_diag' and len(x)!=len(x[0]):return None
        y={'fill_lr':lambda:lr(x),'fill_ud':lambda:x[::-1],'fill_rot':lambda:lr(x[::-1]),'fill_diag':lambda:trans(x)}[k]()
        return [[c or d for c,d in zip(a,b)] for a,b in zip(x,y)]
    if k in ('rd','ru','ld','lu'):
        return sym('down' if k[1]=='d' else 'up',sym('right' if k[0]=='r' else 'left',x))
    if k.startswith('rot_'):
        other=lr(x[::-1]);d=k[-1]
        if d in 'du':return x+other if d=='d' else other+x
        return [a+b if d=='r' else b+a for a,b in zip(x,other)]
    side=k.split('_')[0];j=int(k.endswith('_join'))
    if side in ('up','down'):
        return x+x[::-1][j:] if side=='down' else x[::-1]+x[j:]
    return [r+r[::-1][j:] if side=='right' else r[::-1]+r[j:] for r in x]
def transform(k,x):
    return base.render(D4[k],(),x)
def box(x):return base.render('crop_nonzero',(),x)
def fit(name,ds):
    k=name[2:]
    if name=='r_holes':
        if any((len(x),len(x[0]))!=(len(y),len(y[0])) for x,y in ds):return None
        v={b for x,y in ds for r,t in zip(x,y) for a,b in zip(r,t) if a!=b}
        return next(iter(v)) if len(v)==1 and 0 not in v else None
    if name.startswith('r_') and k in SPLIT:return halves_fit(k,ds)
    if name.startswith('p_map_'):
        return base.fit('color_map',[(transform(k[4:],x),y) for x,y in ds])
    if name in ('p_crop_zoom','p_crop_tile'):
        a=[(box(x),y) for x,y in ds]
        return base.fit(k[5:],a) if all(x for x,y in a) else None
    return ()
def render(name,p,x):
    if p is None:return None
    family,k=name[0],name[2:]
    if family=='o':return objects(k,x)
    if family=='r':
        if k in ('left','right','down','up'):return gravity(k,x)
        if k=='holes':
            out=[r[:] for r in x]
            for i,j in holes(x):out[i][j]=p
            return out
        if k in SPLIT:
            axis,c=p;v=halves(axis,x)
            if not v:return None
            return [[c[mask(k,i,j)] if c else mask(k,i,j) for i,j in zip(a,b)] for a,b in zip(*v)]
        return lines(k,x)
    if family=='s':return sym(k,x)
    if k.startswith('crop_'):
        z=box(x)
        if not z:return None
        op=k[5:]
        return base.render(op,p,z) if op in ('zoom','tile') else transform(op,z)
    if k.startswith('map_'):return base.render('color_map',p,transform(k[4:],x))
    if k in ('self','stamp'):
        if len(x)**2>30 or len(x[0])**2>30:return None
        return [[(v if k=='self' else c) if v and c else 0 for c in outer for v in inner] for outer in x for inner in x]
    if k in ('empty','compress'):
        def reduce(a):return [r for r in a if any(r)] if k=='empty' else [r for r,_ in groupby(a)]
        y=trans(reduce(trans(reduce(x))))
        return y or None
    raise ValueError(name)
