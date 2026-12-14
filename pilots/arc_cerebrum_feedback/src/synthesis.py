"""Small, typed, deterministic program synthesizer for ARC grids.

Only infer() sees paired demonstrations. execute() needs one frozen JSON program
and a single input. No file, question output, or cross-problem memory.
"""
from collections import Counter
from itertools import product
import extension as E
import solver as B

D4=('id','lr','ud','90','180','270','t','at')
def size(g):
    return len(g),len(g[0])
def turn(g,t):
    return g if t=='id' else E.transform(t,g)
def ok(g):
    return bool(g) and B.valid(g)
def bbox(g,pts):
    return E.crop(g,pts) if pts else None
def coords(g):
    return [(i,j,v) for i,row in enumerate(g) for j,v in enumerate(row)]
def apply_map(g,mapping):
    if not mapping:return g
    return [[mapping[v] for v in row] for row in g]
def mapping(gs,ys):
    # Require one consistent mapping across all examples. Preserve unseen colours.
    m=[-1]*10
    for g,y in zip(gs,ys,strict=True):
        if size(g)!=size(y):return None
        for r,t in zip(g,y):
            for v,w in zip(r,t):
                if m[v] not in (-1,w):return None
                m[v]=w
    z=[v if w<0 else w for v,w in enumerate(m)]
    return [] if z==list(range(10)) else z

def split(g,axis,n,gap):
    h,w=size(g)
    length=(h,w)[axis]
    m,r=divmod(length-gap*(n-1),n)
    if r or m<1:return None
    offsets=[k*(m+gap) for k in range(n)]
    return [g[a:a+m] for a in offsets] if axis==0 else [[r[a:a+m] for r in g] for a in offsets]
def maskcodes(layers):
    return [[sum((v!=0)<<k for k,v in enumerate(vs)) for vs in zip(*rows)] for rows in zip(*layers)]
def combine(layers,kind):
    if isinstance(kind,int):return layers[kind]
    seq=layers if kind=='front' else layers[::-1]
    return [[next((v for v in vs if v),0) for vs in zip(*rows)] for rows in zip(*seq)]
def panel_program(d,guard):
    # Derive panel width, orientation and truth table from the example shapes and outputs.
    for axis in (0,1):
        for n,gap in product((2,3,4),(0,1)):
            if not all(size(x)[axis]==n*size(y)[axis]+gap*(n-1) and size(x)[1-axis]==size(y)[1-axis] for x,y in d):continue
            guard()
            layers=[split(x,axis,n,gap) for x,y in d]
            for kind in list(range(n))+['front','back']:
                if all(combine(u,kind)==y for u,(_,y) in zip(layers,d)):
                    yield dict(op='panel',axis=axis,n=n,gap=gap,kind=kind)
            lut=[-1]*(1<<n)
            valid=True
            for u,(x,y) in zip(layers,d):
                for codes,target in zip(maskcodes(u),y):
                    for code,v in zip(codes,target):
                        if lut[code] not in (-1,v):valid=False;break
                        lut[code]=v
                    if not valid:break
                if not valid:break
            if valid:
                yield dict(op='panel',axis=axis,n=n,gap=gap,kind='lookup',table=[max(0,v) for v in lut])

def mosaic_program(d,guard):
    # Learn one transform for each output tile, shared across all demonstrations.
    x,y=d[0]; nr,ry=divmod(len(y),len(x)); nc,rx=divmod(len(y[0]),len(x[0]))
    if ry or rx or not (2<=nr*nc<=16):return
    if not all(size(y)==(len(x)*nr,len(x[0])*nc) for x,y in d):return
    tiles=[]
    for i,j in product(range(nr),range(nc)):
        guard()
        for t in D4+('blank',):
            for x,y in d:
                h,w=size(x)
                z=turn(x,t) if t!='blank' else E.blank(x)
                if z!=[r[w*j:w*(j+1)] for r in y[h*i:h*(i+1)]]:break
            else:
                tiles.append(t)
                break
        else:return
    yield dict(op='mosaic',rows=nr,cols=nc,tiles=tiles)

def select(g,spec,cache=None):
    tag=spec[0]
    if tag=='raw':return g
    if tag=='crop':return E.box(g)
    if tag=='fixed':
        _,i,j,h,w=spec
        return [r[j:j+w] for r in g[i:i+h]] if len(g)>=i+h and len(g[0])>=j+w else None
    if tag=='colour':
        _,c,mode=spec
        pts=[(i,j) for i,row in enumerate(g) for j,v in enumerate(row) if v==c]
        if not pts:return None
        t,b,l,r=E.rect(pts)
        if mode=='inside':
            return [row[l+1:r-1] for row in g[t+1:b-1]] if b-t>2 and r-l>2 else None
        if mode=='omit':
            return E.box([[v if v!=c else 0 for v in row] for row in g])
        if mode=='mask':
            return bbox([[v if v==c else 0 for v in row] for row in g],pts)
        return bbox(g,pts)
    if tag=='component':
        _,conn,mono,key,which,output=spec
        key0=id(g),conn,mono
        if cache is not None and key0 in cache:
            parts=cache[key0]
        else:
            parts=E.components(g,conn==8,mono)
            if cache is not None:cache[key0]=parts
        if not parts:return None
        def rank(q):
            t,b,l,r=E.rect(q)
            if key=='count':return len(q)
            if key=='area':return (b-t)*(r-l)
            if key=='colours':return len({g[i][j] for i,j in q})
            if key=='gaps':return (b-t)*(r-l)-len(q)
            if key=='top':return t
            return l
        if which=='unique':
            counts=Counter(rank(q) for q in parts)
            p=next((q for q in parts if counts[rank(q)]==1),None)
        else:p=(max if which=='max' else min)(parts,key=rank)
        if not p:return None
        if output=='mask':
            z=E.blank(g)
            for i,j in p:z[i][j]=g[i][j]
            return bbox(z,p)
        if output=='inside':
            z=bbox(g,p)
            return [r[1:-1] for r in z[1:-1]] if len(z)>2 and len(z[0])>2 else None
        return bbox(g,p)
    if tag=='old':
        return E.render(spec[1],(),g)
    if tag=='slice':
        _,axis,n,gap,k=spec
        s=split(g,axis,n,gap)
        return s[k] if s else None
    raise ValueError(spec)
def scale(g,how):
    kind,v,h=how
    if kind=='same':return g
    if kind=='sub':
        if len(g)%v or len(g[0])%h:return None
        return [r[::h] for r in g[::v]]
    if len(g)*v>30 or len(g[0])*h>30:return None
    if kind=='tile':return [r*h for r in g]*v
    return [[c for c in row for _ in range(h)] for row in g for _ in range(v)]
def resize_options(a,b):
    h,w=a;u,v=b
    if a==b:return [['same',1,1]]
    if u%h==v%w==0:return [[k,u//h,v//w] for k in ('zoom','tile')]
    if h%u==w%v==0:return [['sub',h//u,w//v]]
    return []
def feature(g,kind):
    # One latent label per pixel. Learning never stores absolute per-pixel labels.
    h,w=size(g)
    a=[[-1]*w for _ in range(h)]
    if kind=='interior':
        for i,j in E.holes(g):a[i][j]=1
    elif kind.startswith('part'):
        _,conn,mono,key=kind.split('.')
        parts=E.components(g,conn=='8',mono=='mono')
        biggest=max(map(len,parts),default=0)
        for p in parts:
            t,b,l,r=E.rect(p)
            values={'size':len(p),'largest':int(len(p)==biggest),'frame':int(t==0 or l==0 or b==h or r==w),
                    'width':r-l,'height':b-t,'square':int(r-l==b-t),'filled':int(len(p)==(r-l)*(b-t)),
                    'gap':(b-t)*(r-l)-len(p),'colors':len({g[i][j] for i,j in p})}
            v=values[key]
            for i,j in p:a[i][j]=v
    elif kind.startswith('near'):
        directions=[(1,0),(-1,0),(0,1),(0,-1)]
        if '8' in kind:directions+=[(1,1),(1,-1),(-1,1),(-1,-1)]
        for i,j,v in coords(g):
            ns=[g[i+di][j+dj] for di,dj in directions if 0<=i+di<h and 0<=j+dj<w]
            a[i][j]=ns.count(v) if 'same' in kind else sum(bool(q) for q in ns)
    else:
        rows=[sum(bool(v) for v in row) for row in g]
        cols=[sum(bool(v) for v in col) for col in zip(*g)]
        ct=Counter(c for r in g for c in r)
        for i,j,c in coords(g):
            if kind=='row':a[i][j]=rows[i]
            elif kind=='col':a[i][j]=cols[j]
            elif kind=='freq':a[i][j]=ct[c]
            elif kind=='border':a[i][j]=int(i==0 or i==h-1 or j==0 or j==w-1)
            elif kind=='cross':a[i][j]=int(bool(rows[i]) and bool(cols[j]))
            else:raise ValueError(kind)
    return a
def paint(g,a,use_color,lut):
    return [[lut.get((c if use_color else int(bool(c)),q),c) for c,q in zip(row,f)] for row,f in zip(g,a)]
def execute(p,g):
    op=p['op']
    if op=='panel':
        layers=split(g,p['axis'],p['n'],p['gap'])
        if layers is None:return None
        if p['kind']=='lookup':
            return [[p['table'][c] for c in row] for row in maskcodes(layers)]
        return combine(layers,p['kind'])
    if op=='mosaic':
        h,w=size(g)
        if h*p['rows']>30 or w*p['cols']>30:return None
        z=[]
        for i in range(p['rows']):
            ts=p['tiles'][i*p['cols']:(i+1)*p['cols']]
            parts=[E.blank(g) if t=='blank' else turn(g,t) for t in ts]
            if any(size(a)!=(h,w) for a in parts):return None
            z.extend([sum(row,[]) for row in zip(*parts)])
        return z
    if op=='paint':
        return paint(g,feature(g,p['feature']),p['use_color'],{(v,f):y for v,f,y in p['lut']})
    if op=='pipe':
        z=select(g,p['select'])
        if not ok(z):return None
        z=scale(turn(z,p['turn']),p['scale'])
        if not ok(z):return None
        return apply_map(z,p['map'])
    raise ValueError(op)

def paint_programs(d,guard):
    if not all(size(x)==size(y) for x,y in d):return
    kinds=['interior','near4.same','near8.same','near4','near8','border','cross','row','col','freq']
    kinds+=['part.'+str(n)+'.'+m+'.'+f for n,m,f in product((4,8),('mono','all'),('largest','size','frame','filled','square','gap','colors','width','height'))]
    for k in kinds:
        guard()
        data=[(g,y,feature(g,k)) for g,y in d]
        for color in [False,True]:
            lut={};valid=True
            for g,y,a in data:
                for row,output,features in zip(g,y,a):
                    for v,t,f in zip(row,output,features):
                        key=(v if color else int(bool(v)),f)
                        if lut.setdefault(key,t)!=t:valid=False;break
                    if not valid:break
                if not valid:break
            # Bound dictionary complexity, independent of input dimensions.
            if valid and len(lut)<=20:
                yield dict(op='paint',feature=k,use_color=color,lut=[[v,f,z] for (v,f),z in sorted(lut.items())])

def selectors(d):
    yield ['raw']
    for k in ['p_empty','p_compress','o_color_max','o_color_min','o_most','o_least','o_most_fg','o_least_fg','o_keep_big','o_keep_small','o_keep_max','o_keep_min','r_down','r_up','r_left','r_right','r_boxes','r_diag','s_fill_lr','s_fill_ud','s_fill_rot','s_fill_diag','p_self','p_stamp']:
        yield ['old',k]
    for conn,mono in product((4,8),(True,False)):
        for key,mode in product(('count','area','colours','gaps','top','left'),('max','min','unique')):
            for output in ('box','mask','inside'):
                yield ['component',conn,mono,key,mode,output]
    colors=sorted(set.intersection(*({c for r in x for c in r} for x,y in d)))
    for c,mode in product(colors,('box','inside','mask','omit')):
        yield ['colour',c,mode]
    for axis,n,gap in product((0,1),(2,3,4),(0,1)):
        for k in range(n):yield ['slice',axis,n,gap,k]
    # A constant window requires common demonstrated dimensions and an exact occurrence in all examples.
    x,y=d[0]; h,w=size(y)
    if all(size(a)==size(x) and size(b)==size(y) for a,b in d):
        for i in range(len(x)-h+1):
            for j in range(len(x[0])-w+1):
                if x[i][j:j+w]==y[0] and all([r[j:j+w] for r in a[i:i+h]]==b for a,b in d):
                    yield ['fixed',i,j,h,w]

def pipelines(d,specs,guard):
    # Forward execution plus backward constraint from all demonstrated output sizes.
    ys=[y for x,y in d]
    wanted=list(map(size,ys))
    seen=set();cache={}
    for spec in specs:
        guard()
        gs=[]
        for x,y in d:
            z=select(x,spec,cache)
            if not ok(z):break
            gs.append(z)
        if len(gs)!=len(d):continue
        key=tuple(tuple(bytes(r) for r in z) for z in gs)
        if key in seen:continue
        seen.add(key)
        for rot in D4:
            swap=rot in ('t','at','90','270')
            sizes=[size(z)[::-1] if swap else size(z) for z in gs]
            for how in resize_options(sizes[0],wanted[0]):
                if not all(how in resize_options(a,b) for a,b in zip(sizes,wanted)):continue
                guard()
                zs=[scale(turn(g,rot),how) for g in gs]
                m=mapping(zs,ys)
                if m is not None:
                    yield dict(op='pipe',select=spec,turn=rot,scale=how,map=m)

def programs(d,stage,guard):
    if stage=='fast':
        yield from panel_program(d,guard)
        yield from mosaic_program(d,guard)
        if all(len(y)<=len(x) and len(y[0])<=len(x[0]) for x,y in d) and any(size(x)!=size(y) for x,y in d):
            yield from pipelines(d,[['crop']],guard)
        if all(size(x)==size(y) for x,y in d):
            for k in ('row','col','cross','diag','boxes'):
                guard()
                if all(E.lines(k,x)==y for x,y in d):
                    yield dict(op='pipe',select=['old','r_'+k],turn='id',scale=['same',1,1],map=[])
            # Synthesise a palette for enclosed cells while retaining other cells.
            if all(all(u==v or u==0 for rx,ry in zip(x,y) for u,v in zip(rx,ry)) for x,y in d):
                guard()
                gs=[[[1 if (i,j) in holes else 0 for j in range(len(x[0]))] for i in range(len(x))] for x,y in d for holes in [E.holes(x)]]
                lut={};consistent=True
                for (x,y),a in zip(d,gs):
                    for row,target,flag in zip(x,y,a):
                        for v,b,t in zip(row,target,flag):
                            key=(v,1 if t else -1)
                            if lut.setdefault(key,b)!=b:consistent=False;break
                        if not consistent:break
                    if not consistent:break
                if consistent:
                    yield dict(op='paint',feature='interior',use_color=True,lut=[[v,f,z] for (v,f),z in sorted(lut.items())])
    elif stage=='deep':
        yield from paint_programs(d,guard)
        yield from pipelines(d,[['crop']],guard)
        yield from pipelines(d,selectors(d),guard)
    else:raise ValueError(stage)

def infer(d,stage,guard=lambda:None):
    # The first complete and exact explanation is fixed without any query input.
    for p in programs(d,stage,guard):
        guard()
        if all(execute(p,x)==y for x,y in d):return p
    return None
