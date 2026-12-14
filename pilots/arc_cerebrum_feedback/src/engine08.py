"""Pilot 08. No file access or cross-task state. Ranking inputs come from locked folds."""
import base64
from fractions import Fraction
import compose08 as comp
import study as orig
import extension as ext
from solver import digest, unseal, score, valid, ROSTER
ARMS='MX'
FAMS=('lines','bridge','transform','pattern')
PREFIX=orig.PREFIX+orig.PILOT+orig.FIXED
STEPS=PREFIX+['syn.'+str(j)+k for j in [2,3] for k in orig.FAMILIES]+list(FAMS)
TAGS={e['id']:e['family'] for e in ext.NEW}
TRACE=None
def schedule(i):return 'XM' if i%2 else 'MX'
def category(key):
    if key in TAGS:return 'fixed.'+TAGS[key]
    if key.startswith('syn.'):return 'synth.'+('fast' if key=='syn.fast' else key[-1])
    if key in ROSTER:return 'base.'+(key if key in ('identity','crop_nonzero','color_map','tile','zoom') else 'orientation')
    return 'extra.'+key.split('.')[0]
def pack(g):
    if g is None:return None
    if not valid(g):return {"invalid":digest(g)}
    return base64.b64encode(bytes([len(g),len(g[0])])+b''.join(map(bytes,g))).decode()
def unpack(v):
    if v is None or isinstance(v,dict):return None
    b=base64.b64decode(v,validate=True);h,w=b[:2]
    assert h*w+2==len(b) and 1<=h<=30 and 1<=w<=30 and max(b[2:])<10
    return [list(b[k:k+w]) for k in range(2,len(b),w)]
def evidence(h,y):
    if h is None or len(h)!=len(y) or len(h[0])!=len(y[0]):return 0,0,0
    intersection=union=0
    for row,ref in zip(h,y):
        for a,b in zip(row,ref):
            if a or b:
                intersection+=a==b;union+=1
    return int(h==y),1,Fraction(intersection,union) if union else 1
def primary(e):
    return (-e['full'],-sum(e['votes']),e['length'],e['unit'])
def second(e,winner):
    return (-e['full'],-sum(e['votes']),-e['sizes'],-Fraction(*e['support']),int(category(e['unit'])==category(winner['unit'])),e['length'],e['unit'])
def choose_both(pool,nq):
    if not pool:return []
    a=min(pool,key=primary);result=[]
    for j in range(nq):
        others=[e for e in pool if e['images'][j]!=a['images'][j]]
        b=min(others,key=primary,default=a)
        c=min(others,key=lambda e:second(e,a),default=a)
        result.append([a['unit'],b['unit'],c['unit']])
    return result
def predict(k,p,x):
    if p is None:return None
    if k in FAMS:return comp.execute(p,x)
    return orig.predict(k,p,x)
def fit(k,d,guard):
    if k in FAMS:
        progs,stats=comp.search(k,d,guard)
        assert len(progs)<=6 and len(progs)==len(set(map(comp.signature,progs)))
        return progs,stats
    if k=='syn.fast':p,stats=orig.learn13('M',d,guard)
    else:p,stats=orig.learn(k,d,guard),None
    return [p],stats
def block(k,d,q,guard,lock):
    global TRACE
    extra=k in FAMS
    count=6 if extra else 1
    withheld=[];summaries=[]
    for i,(x,_) in enumerate(d) if len(d)>1 else []:
        TRACE=[k,'fold',i];guard()
        ps,info=fit(k,d[:i]+d[i+1:],guard)
        preds=[predict(k,p,x) for p in ps]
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
        hits=sum(score(predict(k,p,x),y) for x,y in d) if p is not None else 0
        if (extra or k.startswith('syn.')) and p is not None:assert hits==len(d)
        outputs=[predict(k,p,x) for x in q] if p is not None else []
        eligible=bool(outputs) and all(map(valid,outputs))
        length=5 if extra else (4 if k.startswith('syn.') else ext.LENGTH.get(k,1))
        entry=dict(unit=name,full=hits,votes=votes,sizes=sizes,support=[support.numerator,support.denominator],length=length,
                   allowed=eligible,model=digest(p),answer=digest(outputs),images=[pack(x) for x in outputs] if eligible else [])
        if hits==len(d) and p is not None:entry['program']=p
        result.append(entry)
    return dict(unit=k,fold=seal,stats=stats,slots=result)
def attempt(raw,arm,control,lock,checkpoint,guard,cpu):
    global TRACE
    TRACE=None
    assert arm in ARMS and tuple(comp.FAMILIES)==FAMS
    demos,queries=unseal(raw)
    pool=[];prev='0'*64
    for i,k in enumerate(PREFIX if arm=='M' else STEPS,1):
        guard()
        event=block(k,demos,queries,guard,lock)
        pool.extend(e for e in event['slots'] if e['allowed'])
        picks=choose_both(pool,len(queries))
        event.update(picks=picks,previous=prev,i=i)
        # Every referenced prediction is already in this or a prior acknowledged block.
        prev=digest(event);TRACE=[k,'stamp',None]
        checkpoint(dict(i=i,event=event,hash=prev))
        TRACE=None
