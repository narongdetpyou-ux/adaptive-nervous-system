"""Frozen 12-operator interpreter. Functions fit/render run in clean restricted namespaces."""
import hashlib, json, time, types, resource, os, builtins
ROSTER="identity flip_lr flip_ud transpose anti_transpose rotate_90 rotate_180 rotate_270 crop_nonzero color_map tile zoom".split()
def encode(o): return json.dumps(o,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()
def sha(b):return hashlib.sha256(b).hexdigest()
def digest(o):return sha(encode(o))
def fit(k,ds):
    if k=='color_map':
        m={}
        for x,y in ds:
            if len(x)!=len(y) or len(x[0])!=len(y[0]):return None
            for a,b in zip(x,y):
                for i,j in zip(a,b):
                    if m.setdefault(i,j)!=j:return None
        return m
    if k in ('tile','zoom'):
        p=None
        for x,y in ds:
            h,r=divmod(len(y),len(x));w,s=divmod(len(y[0]),len(x[0]))
            if r or s or min(h,w)<1 or max(h,w)==1 or (p and p!=(h,w)):return None
            p=(h,w)
        return p
    return ()
def render(k,p,x):
    if p is None:return None
    if k=='identity':return x
    if k=='flip_lr':return [r[::-1] for r in x]
    if k=='flip_ud':return x[::-1]
    if k=='rotate_180':return [r[::-1] for r in x[::-1]]
    if k=='transpose':return [list(r) for r in zip(*x)]
    if k=='anti_transpose':return [list(r) for r in list(zip(*x[::-1]))[::-1]]
    if k=='rotate_90':return [list(r) for r in zip(*x[::-1])]
    if k=='rotate_270':return [list(r) for r in list(zip(*x))[::-1]]
    if k=='crop_nonzero':
        pts=[(i,j) for i,row in enumerate(x) for j,c in enumerate(row) if c!=0]
        if not pts:return None
        a,b=zip(*pts)
        return [r[min(b):max(b)+1] for r in x[min(a):max(a)+1]]
    if k=='color_map':return [[p.get(c,c) for c in row] for row in x]
    if k in ('tile','zoom'):
        h,w=p
        if h*len(x)>30 or w*len(x[0])>30:return None
        if k=='tile':return [r*w for r in x]*h
        return [[c for c in r for _ in range(w)] for r in x for _ in range(h)]
    raise ValueError(k)
def valid(g):
    return isinstance(g,list) and 1<=len(g)<=30 and 1<=len(g[0])<=30 and all(len(r)==len(g[0]) and all(type(c)==int and 0<=c<=9 for c in r) for r in g)
def score(x,y):return int(valid(x) and x==y)
def clean(f):
    safe={k:getattr(builtins,k) for k in ('len','list','tuple','min','max','enumerate','zip','range','divmod','ValueError')}
    return types.FunctionType(f.__code__,{'__builtins__':safe})
def blind(k,demo_bytes,input_bytes):
    # No label, recipe selection, full fit or state from earlier folds is passed.
    p=clean(fit)(k,json.loads(demo_bytes))
    return clean(render)(k,p,json.loads(input_bytes)),digest(p)
def fold(k,d,i,lock):
    db=encode(d[:i]+d[i+1:]);xb=encode(d[i][0])
    g,p=blind(k,db,xb)
    record=dict(recipe_id=k,fold_id=i,allowed_demo_digest=sha(db),initial_state_digest=digest([k,{},sha(db),sha(xb)]),parameters_hash=p,locked_prediction_digest=digest(g))
    receipt=lock(record) # sink records a commitment BEFORE comparing to the withheld value
    hit=score(g,d[i][1])
    status='invalid' if not valid(g) else ('hit' if hit else 'miss')
    return hit, [receipt,hit,status,digest([receipt,hit,status])]
def choose(options,nq):
    if not options:return [],[]
    opts=sorted(options,key=lambda a:a[0]);out=[];ids=[]
    for i in range(nq):
        a=opts[0];b=next((r for r in opts[1:] if r[2][i]!=a[2][i]),a)
        out.append([a[2][i],b[2][i]]);ids.append([a[1],b[1]])
    return out,ids
def unseal(raw):
    obj=json.loads(raw)
    if set(obj)!={'d','q'} or not obj['q'] or not obj['d']:raise ValueError('unexpected fields')
    if not all(valid(x) and valid(y) for x,y in obj['d']) or not all(valid(x) for x in obj['q']):raise ValueError('grid')
    return obj['d'],obj['q']
def attempt(raw,arm,control,lock,checkpoint,guard,cpu):
    d,q=unseal(raw); n=len(d); opts=[]; chain='0'*64;full_digest=digest(d)
    for ordinal,k in enumerate(ROSTER,1):
        guard()
        loo=None;checks=[]
        if arm=='C' and n>=2:
            loo=0
            for i in range(n):
                guard();hit,receipt=fold(k,d,i,lock)
                loo+=hit;checks.append(receipt)
        p=clean(fit)(k,d)
        h=sum(score(render(k,p,x),y) for x,y in d) if p is not None else 0
        base=[n-h,1,k]; rank=base if loo is None else [n-h,n-loo,1,k]
        grids=[render(k,p,x) for x in q] if p is not None else []
        eligible=bool(grids) and all(valid(g) for g in grids)
        if eligible:opts.append((rank,k,grids))
        out,ids=choose(opts,len(q))
        event={'i':ordinal,'ids':ids,'out':out}
        if control:event['audit']=[k,base,eligible,digest(grids)]
        if arm!='A':
            record=dict(recipe_id=k,recipe_ordinal=ordinal,fit_input_hash=full_digest,parameters_hash=digest(p),full_hits=h,base_rank_key=base,query_output_hashes=[digest(g) for g in grids],previous_event_digest=chain,query_eligibility=eligible,ineligibility_reason=None if eligible else ('fit' if p is None else 'render'),completed_status='processed',recipe_end_cpu_ns=cpu())
            if arm=='C':record.update(loo_hits=loo,loo_status='blind' if loo is not None else 'n<2',final_rank_key=rank,fold_receipts_and_hits=checks)
            chain=digest(record);event['log']=record;event['event_hash']=chain
        checkpoint(event)

