"""Per-task error-directed reset. No task IDs, external state, or query feedback."""
from collections import Counter
from itertools import permutations
from fractions import Fraction
from math import gcd

import control
import engine08 as engine
import extension as ext
import reset
from solver import digest, valid, unseal
from synthesis import size, turn, D4

PAIRS = tuple(a for a, _ in reset.partitions('split'))
MENU = PAIRS + ('ratio', 'H2','W2','H3','W3','H4','W4')
KEY = 'loop'


def profile(preds, targets):
    """Errors for A structure, B colour, C position, D dimensions, H/W cuts."""
    counts = Counter()
    for g, y in zip(preds, targets):
        h, w = size(g)
        a, b = size(y)
        if (h,w) != (a,b):
            counts['D'] += h*w+a*b
            if h != a:
                counts['H'] += h*w+a*b
            if w != b:
                counts['W'] += h*w+a*b
            continue
        miss = [(i,j) for i in range(h) for j in range(w) if g[i][j]!=y[i][j]]
        if not miss:
            continue
        for i,j in miss:
            if g[i][j] and y[i][j]:
                counts['B'] += 1
            else:
                counts['A'] += 1
            counts['C'] += int(any(0<=i+u<h and 0<=j+v<w and
                g[i+u][j+v]==y[i][j] and y[i][j] for u,v in ((0,1),(0,-1),(1,0),(-1,0))))
        for axis,n in [('H',h),('W',w)]:
            for k in (2,3,4):
                if k>n:continue
                bins=Counter(p[axis=='W']*k//n for p in miss)
                counts[axis+str(k)] += max(bins.values())*k-len(miss)
    return dict(counts)


def loss(preds, targets):
    """Symmetric penalty for different extents, then exact pixel mismatches."""
    total=0
    for x,y in zip(preds,targets):
        h,w=size(x)
        a,b=size(y)
        total += h*w+a*b-2*min(h,a)*min(w,b)
        total += sum(v!=t for r,s in zip(x,y) for v,t in zip(r,s))
    return total


def priority(key, errors):
    if key in PAIRS:
        return sum(errors.get(c,0) for c in key)/len(key)
    if key=='ratio':
        return (errors.get('D',0)+errors.get('A',0))/2
    return errors.get(key,0)+errors.get(key[0],0)


def parcel(x, axis, n, numerator, reversed_side):
    z=ext.trans(x) if axis else x
    cut=len(z)*numerator//n
    if not 0<cut<len(z):
        return None
    a,b=z[:cut],z[cut:]
    out=(b,a)[reversed_side] if reversed_side<2 else b+a
    return ext.trans(out) if axis else out


def labels(g, key, level):
    """Role keys for local residual edits. Level extends the spatial context."""
    h,w=size(g)
    freq=Counter(c for r in g for c in r)
    cols=[ord(c)-65 for c in key]
    for i,row in enumerate(g):
        for j,c in enumerate(row):
            hood=tuple(g[i+di][j+dj] if 0<=i+di<h and 0<=j+dj<w else -1
                       for di,dj in ((0,1),(1,0),(0,-1),(-1,0)))
            shape=(sum(t==c for t in hood),sum(t>0 for t in hood))
            values=[shape,c,(i*(2+level%3)//h,j*(2+level%3)//w),freq[c]]
            yield tuple(values[z] for z in cols)


def key_string(q):
    return repr(q)


def execute(program,x):
    g=x
    for op in program:
        name=op[0]
        if name=='object':
            g=reset.predict(op[1],g)
        elif name=='turn':
            g=turn(g,op[1])
        elif name=='cut':
            g=parcel(g,*op[1:])
        elif name=='panel':
            _,axis,n,gap,order,join=op
            parts=reset.panel(g,axis,n,gap)
            g=reset.place(parts,axis,order,join) if parts else None
        elif name=='edit':
            _,key,level,table=op
            it=labels(g,key,level)
            g=[[table.get(key_string(next(it)),v) for v in r] for r in g]
        elif name=='map':
            g=[[op[1][v] for v in r] for r in g]
        else:
            raise ValueError(name)
        if not valid(g):
            return None
    return g


def tables(xs,ys,key,level):
    if any(size(x)!=size(y) for x,y in zip(xs,ys)):
        return
    tally={}
    for x,y in zip(xs,ys):
        lab=labels(x,key,level)
        for r,s in zip(x,y):
            for c,t in zip(r,s):
                k=key_string(next(lab))
                tally.setdefault(k,Counter())[t]+=1
    if len(tally)<=64:
        yield ['edit',key,level,{k:v.most_common(1)[0][0] for k,v in tally.items()}]


def recolour(gs,ys):
    table=list(range(10))
    seen=set()
    for g,y in zip(gs,ys):
        if size(g)!=size(y):
            return
        for r,s in zip(g,y):
            for v,t in zip(r,s):
                if v in seen and table[v]!=t:
                    return
                table[v]=t
                seen.add(v)
    if table!=list(range(10)):
        return ['map',table]


def propose(key,level,xs,ys,guard):
    if key in PAIRS or key=='ratio':
        if key!='ratio':
            yield from tables(xs,ys,key,level)
        mode=level%3
        feats=[reset.features(g,mode) for g in xs]
        if any(len(f)<2 for f in feats):
            return
        kind='ratio' if key=='ratio' else 'split'
        masks=[{k:v for k,v in reset.masks(f,kind) if k[0]==key} for f in feats]
        seen=set()
        for spec in masks[0]:
            guard()
            ids=tuple(m.get(spec) for m in masks)
            if not all(ids) or ids in seen:
                continue
            seen.add(ids)
            for action in ('crop','label','isolate','keep','count'):
                yield ['object',[kind,mode,list(spec),action,0]]
            if all(size(x)==size(y) for x,y in zip(xs,ys)):
                palette={y[i][j] for y,f,sel in zip(ys,feats,ids) for a in sel for i,j in f[a][0]}
                if len(palette)==1:
                    yield ['object',[kind,mode,list(spec),'paint',min(palette)]]
        return
    axis=int(key[0]=='W')
    n=int(key[1])
    for a in range(1,n):
        if gcd(a,n)==1:
            for side in range(3):
                yield ['cut',axis,n,a,side]
    for gap in (0,1):
        if not all(reset.panel(x,axis,n,gap) for x in xs):
            continue
        for length in range(1,n+1):
            for order in permutations(range(n),length):
                for join in ('stack','side','over'):
                    if join!='over' or length>1:
                        yield ['panel',axis,n,gap,list(order),join]


class Search:
    """An independent session per training subset, including every held-out fold."""
    def __init__(self,d,adaptive,guard):
        self.xs,self.ys=zip(*d)
        self.adaptive=adaptive
        self.guard=guard
        self.best=list(self.xs)
        self.path=[]
        self.err=profile(self.best,self.ys)
        self.score=loss(self.best,self.ys)
        self.turns=0
        self.hits=[]
        self.agenda=[]
        self.level=-1
        self.attempts=0
        self.changed=0
        self.used=Counter()
        self.replans=0
        self.prev=None

    def round(self):
        if self.hits:
            return None
        self.guard()
        if not self.agenda:
            self.agenda=list(MENU)
            self.level+=1
        key=max(self.agenda,key=lambda k:priority(k,self.err)) if self.adaptive else self.agenda[0]
        self.agenda.remove(key)
        self.used[key]+=1
        self.turns+=1
        before=self.score
        errors=self.err.copy()
        # Rebase from the best remaining error, with periodic restarts from raw input.
        use_best=self.path and self.level%3!=1 and len(self.path)<9
        prefix=list(self.path) if use_best else []
        xs=self.best if use_best else self.xs
        # Deeper cycles diversify the initial view (axis, cut fraction, orientation).
        if self.level>=3:
            z=self.level-3
            axis=z%2
            denom=2+(z//2)%29
            numerator=1+((z//58)%(denom-1))
            view=[['turn',D4[(z//2)%8]],['cut',axis,denom,numerator,2]]
            alt=[execute(view,x) for x in xs]
            if all(alt):
                prefix+=view
                xs=alt
        best_error=None
        best_score=None
        for op in propose(key,self.level,xs,self.ys,self.guard):
            self.guard()
            self.attempts+=1
            gs=[execute([op],x) for x in xs]
            if not all(gs):
                continue
            path=prefix+[op]
            s=loss(gs,self.ys)
            if s==0:
                self.hits.append(path)
                break
            patch=recolour(gs,self.ys)
            if patch:
                self.hits.append(path+[patch])
                break
            if best_score is None or s<best_score:
                best_score=s
                best_error=gs
            if s<self.score:
                self.best,self.path,self.score=gs,path,s
        self.changed+=int(self.score<before)
        self.err=profile(best_error if best_error is not None else self.best,self.ys)
        if self.prev is not None and errors!=self.err:
            self.replans+=1
        self.prev=key
        return [key,before,0 if self.hits else self.score,errors,best_score]


def attempt(raw,arm,configured,lock,checkpoint,guard,cpu):
    assert arm in ('R','F')
    demos,queries=unseal(raw)
    parent=[]
    pool=[]
    fits=[]
    def record(rec):
        e=rec['event']
        parent[:]=[e['i'],rec['hash']]
        fits.extend(t for t in e['slots'] if t['full']==len(demos))
        pool.extend(t for t in e['slots'] if t['allowed'])
        checkpoint(rec)
    control.attempt(raw,'D',configured,lock,record,guard,cpu)
    if fits:
        return
    adaptive=arm=='R'
    engine.TRACE=['loop','begin']
    folds=[Search(demos[:j]+demos[j+1:],adaptive,guard) for j in range(len(demos))] if len(demos)>1 else []
    full=Search(demos,adaptive,guard)
    trace=[]
    last=cpu()
    while not full.hits:
        guard()
        for fold in folds:
            fold.round()
        rec=full.round()
        if len(trace)<8 or rec[1]!=rec[2]:
            trace.append(rec)
        if not full.hits and cpu()-last<100000000:
            continue
        images=[[engine.pack(execute(fold.hits[0],x) if fold.hits else None)]
                for fold,(x,y) in zip(folds,demos)]
        seal=lock(dict(unit=KEY,images=images,steps=[f.turns for f in folds]))
        candidates=[]
        for path in full.hits:
            assert all(execute(path,x)==y for x,y in demos)
            values=[engine.evidence(engine.unpack(im[0]),y) for im,(x,y) in zip(images,demos)]
            supp=sum((v[2] for v in values),Fraction())
            outs=[execute(path,q) for q in queries]
            ok=all(map(valid,outs))
            candidates.append(dict(unit=KEY,full=len(demos),votes=[v[0] for v in values],
                length=6+len(path),sizes=sum(v[1] for v in values),support=[supp.numerator,supp.denominator],
                allowed=ok,program=path,model=digest(path),answer=digest(outs),
                images=[engine.pack(x) for x in outs] if ok else []))
        i=parent[0]+1
        options=pool+[s for s in candidates if s['allowed']]
        stats=dict(turns=full.turns,attempts=full.attempts,improvements=full.changed,
                   used=dict(full.used),changes=full.replans,sample=trace,last=rec)
        event=dict(i=i,unit=KEY,fold=seal,previous=parent[1],stats=stats,slots=candidates,
                   picks=control.rank(options,len(queries),'D'))
        record(dict(i=i,event=event,hash=digest(event)))
        trace=[]
        last=cpu()
    engine.TRACE=None
