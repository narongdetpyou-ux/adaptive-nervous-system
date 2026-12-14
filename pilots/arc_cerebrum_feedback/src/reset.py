"""Local hypothesis reset. Indices A shape, B colour, C location, D size."""
from collections import Counter
from itertools import permutations
from fractions import Fraction
import extension as E
import solver,control as K,engine08 as B
from synthesis import size
from solver import digest,valid
NAMES=['whole','split','space','ratio']
PARTS=['AB','AC','AD','A','B','C','D']
def features(x,mode):
    h,w=size(x)
    parts=E.components(x,mode==1,True)
    if mode==2:
        groups={}
        for u in parts:groups.setdefault(x[u[0][0]][u[0][1]],[]).extend(u)
        parts=list(groups.values())
    out=[]
    for u in parts:
        t,b,l,r=E.rect(u);m,n=b-t,r-l
        c=x[u[0][0]][u[0][1]]
        shape=tuple(sorted((i-t,j-l) for i,j in u))
        edge=(int(t==0),int(b==h),int(l==0),int(r==w))
        sym=(all((i,n-1-j) in setshape for setshape in [set(shape)] for i,j in shape),
             all((m-1-i,j) in setshape for setshape in [set(shape)] for i,j in shape))
        out.append((u,[shape,c,(t,l),len(u)], [ (m*n==len(u),sym),c,edge,(m,n)],
                    [Fraction(m,n),Fraction(n,m),Fraction(len(u),m*n),Fraction(m*n,len(u)),Fraction(len(u),h*w),Fraction(m,h),Fraction(n,w)]))
    return out
def partitions(k):
    if k=='whole':yield 'ABCD',''
    else:
        for p in PARTS:
            q=''.join(i for i in 'ABCD' if i not in p)
            yield p,q
            yield q,p
def selectors(f,k):
    if not f:return
    if k=='ratio':
        for i in range(7):
            v=[a[3][i] for a in f]
            yield ('ratio',i),v
        return
    for key,other in partitions(k):
        for v in [1,2]:
            vals=[tuple(o[v][ord(j)-65] for j in key) for o in f]
            yield (key,other,v),vals
def masks(f,k):
    for spec,vals in selectors(f,k):
        freq=Counter(vals)
        if k=='split' and 1<len(freq)<len(f):
            cols=[ord(j)-65 for j in spec[1]]
            groups={}
            for i,v in enumerate(vals):groups.setdefault(v,[]).append(i)
            other=[tuple(o[spec[2]][j] for j in cols) for o in f]
            for tag,fn in [('within_min',min),('within_max',max)]:
                targets={v:fn(other[i] for i in ids) for v,ids in groups.items()}
                sel=tuple(i for i,x in enumerate(vals) if other[i]==targets[x])
                if len(sel)<len(f):yield (*spec,tag),sel
        if len(freq)<2:continue
        for tag,v in [('min',min(vals)),('max',max(vals))]:
            yield (*spec,tag),tuple(i for i,x in enumerate(vals) if x==v)
        if len(set(freq.values()))>1:
            for tag,m in [('rare',min(freq.values())),('common',max(freq.values()))]:
                yield (*spec,tag),tuple(i for i,x in enumerate(vals) if freq[x]==m)
        if k=='ratio':
            for tag,g in [('unit',lambda x:x==1),('below',lambda x:x<1),('above',lambda x:x>1)]:
                ids=tuple(i for i,x in enumerate(vals) if g(x))
                if ids and len(ids)<len(vals):yield (*spec,tag),ids
def render(x,f,ids,op,colour):
    if not ids:return None
    pts=[p for i in ids for p in f[i][0]]
    if op=='label':
        colors={x[i][j] for i,j in pts}
        return [[min(colors)]] if len(colors)==1 else None
    if op=='count':return [[len(ids)]] if len(ids)<=9 else None
    if op=='crop':return E.crop(x,pts)
    y=E.blank(x) if op in ('keep','isolate') else [r[:] for r in x]
    for i,j in pts:y[i][j]=x[i][j] if op in ('keep','isolate') else colour
    return E.crop(y,pts) if op=='isolate' else y
def panel(x,axis,n,gap):
    z=E.trans(x) if axis else x
    width,rem=divmod(len(z)-gap*(n-1),n)
    if rem or width<1:return None
    return [z[j*(width+gap):j*(width+gap)+width] for j in range(n)]
def place(parts,axis,order,join):
    chosen=[parts[i] for i in order]
    if join=='stack':out=[r for g in chosen for r in g]
    elif join=='side':out=[sum(r,[]) for r in zip(*chosen)]
    else:out=[[next((v for v in cells if v),0) for cells in zip(*rows)] for rows in zip(*chosen)]
    return E.trans(out) if axis else out
def space(d,guard):
    for axis in (0,1):
        for n in (2,3,4):
            for gap in (0,1):
                guard()
                ps=[panel(x,axis,n,gap) for x,y in d]
                if not all(ps):continue
                for join in ('stack','side','over'):
                    for length in range(1,n+1):
                        if join=='over' and length<2:continue
                        if any(size(place(p,axis,list(range(length)),join))!=size(y) for p,(_,y) in zip(ps,d)):continue
                        for order in permutations(range(n),length):
                            if all(place(p,axis,order,join)==y for p,(_,y) in zip(ps,d)):
                                yield ['space',axis,n,gap,list(order),join]
def objects(k,d,guard):
    for mode in (0,1,2):
        guard()
        fs=[features(x,mode) for x,y in d]
        if any(len(f)<2 for f in fs):continue
        ms=[dict(masks(f,k)) for f in fs]
        seen=set()
        for key in ms[0]:
            guard()
            ids=tuple(m.get(key) for m in ms)
            if not all(ids) or ids in seen:continue
            seen.add(ids)
            ops=[('label',0),('count',0),('keep',0),('crop',0),('isolate',0)]
            if all(size(x)==size(y) for x,y in d):
                colours={y[i][j] for (_,y),f,sel in zip(d,fs,ids) for a in sel for i,j in f[a][0]}
                if len(colours)==1:ops.append(('paint',min(colours)))
            for op,c in ops:
                if all(render(x,f,sel,op,c)==y for (x,y),f,sel in zip(d,fs,ids)):
                    yield [k,mode,list(key),op,c]
def predict(p,x):
    if p[0]=='space':
        _,a,n,gap,order,join=p
        ps=panel(x,a,n,gap)
        return place(ps,a,order,join) if ps else None
    k,mode,key,op,c=p
    f=features(x,mode)
    return render(x,f,dict(masks(f,k)).get(tuple(key)),op,c)
def fit(k,d,guard):
    stream=space(d,guard) if k=='space' else objects(k,d,guard)
    ps=[]
    for p in stream:
        ps.append(p)
        if len(ps)==6:break
    return ps,dict(accepted=len(ps))
def block(k,d,q,guard,lock):
    global TRACE
    extra=True
    count=6 if extra else 1
    withheld=[];summaries=[]
    for i,(x,_) in enumerate(d) if len(d)>1 else []:
        TRACE=[k,'fold',i];guard()
        ps,info=fit(k,d[:i]+d[i+1:],guard)
        preds=[predict(p,x) for p in ps]
        withheld.append([pack(h) for h in preds]+[None]*(count-len(preds)))
        summaries.append(info)
    # No withheld target has been used for scoring or program selection before lock.
    seal=lock(dict(unit=k,images=withheld,stats=summaries))
    TRACE=[k,'fit',None];guard()
    models,stats=fit(k,d,guard)
    result=[]
    for j,p in enumerate(models):
        guard()
        name=k+'.'+str(j+1) if extra else k
        votes=[];sizes=0;support=Fraction()
        for i,row in enumerate(withheld):
            hit,match,v=evidence(unpack(row[j]),d[i][1])
            votes.append(hit);sizes+=match;support+=v
        hits=sum(score(predict(p,x),y) for x,y in d) if p is not None else 0
        if p is not None:assert hits==len(d)
        outputs=[predict(p,x) for x in q] if p is not None else []
        eligible=bool(outputs) and all(map(valid,outputs))
        length=6
        entry=dict(unit=name,full=hits,votes=votes,sizes=sizes,support=[support.numerator,support.denominator],length=length,
                   allowed=eligible,model=digest(p),answer=digest(outputs),images=[pack(x) for x in outputs] if eligible else [])
        if hits==len(d) and p is not None:entry['program']=p
        result.append(entry)
    return dict(unit=k,fold=seal,stats=stats,slots=result)
pack,unpack,evidence,valid,score=B.pack,B.unpack,B.evidence,B.valid,B.score
def attempt(raw,arm,control,lock,checkpoint,guard,cpu):
    pool=[];last=[0,'0'*64];d,q=solver.unseal(raw);fits=[]
    def record(rec):
        e=rec['event']
        fits.extend(t for t in e['slots'] if t['full']==len(d))
        pool.extend(t for t in e['slots'] if t['allowed'])
        last[:]=[e['i'],rec['hash']]
        checkpoint(rec)
    K.attempt(raw,'D',control,lock,record,guard,cpu)
    if fits:return
    for k in NAMES:
        guard();B.TRACE=[k,'reset']
        e=block(k,d,q,guard,lock)
        i=last[0]+1
        nextpool=pool+[t for t in e['slots'] if t['allowed']]
        e.update(i=i,previous=last[1],picks=K.rank(nextpool,len(q),'D'))
        record(dict(i=i,event=e,hash=digest(e)))
        B.TRACE=None
