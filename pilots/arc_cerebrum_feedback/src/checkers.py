"""Independent equality implementations. Each returns per-query hits for top 1 and top 2."""
def direct(pred,ref):
    if pred==[]:return [0]*len(ref),[0]*len(ref)
    assert len(pred)==len(ref)
    def ok(g,t):
        return (isinstance(g,list) and len(g)==len(t) and all(
            isinstance(row,list) and len(row)==len(true) and all(type(a) is int and a==b for a,b in zip(row,true))
            for row,true in zip(g,t)))
    return ([int(ok(p[0],t)) for p,t in zip(pred,ref)],
            [int(ok(p[0],t) or ok(p[1],t)) for p,t in zip(pred,ref)])
def packed(pred,ref):
    def token(g):
        if type(g)!=list or not g or type(g[0])!=list:return None
        h,w=len(g),len(g[0])
        v=bytearray([h,w])
        for r in g:
            if type(r)!=list or len(r)!=w:return None
            for x in r:
                if type(x)!=int or x not in range(10):return None
                v.append(x)
        return bytes(v)
    a=[];b=[]
    for i,t in enumerate(ref):
        gold=token(t);assert gold
        pair=[token(p) for p in pred[i]] if pred else []
        a.append(int(pair[:1]==[gold]));b.append(int(gold in pair))
    return a,b
def checked(pred,ref):
    u=direct(pred,ref);v=packed(pred,ref)
    if u!=v:raise ValueError('checker disagreement')
    return u
