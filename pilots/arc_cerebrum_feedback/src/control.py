"""Finite, task-local queue. Policy never reads query predictions or labels."""
import engine08 as E
from solver import digest,unseal
import cerebrum
from fractions import Fraction
NEW=('b.rel','b.delta','b.repair')
def schedule(i):
    s='XACD';return s[i%4:]+s[:i%4]
def units(arm):
    return E.STEPS+(list(NEW) if arm in 'CD' else [])
def group(k):
    if k in NEW or k in E.FAMS:return k
    if k.startswith('syn.'):return 'early' if k=='syn.fast' else k[-1]
    return E.category(k)
def shape(x):return (len(x),len(x[0]))
def rank(pool,nq,arm):
    if arm not in 'CD' or not pool or any(t['full'] for t in pool):return E.choose_both(pool,nq)
    # Zero exact demonstration hits: use leave-one-out geometry and support before lexical ties.
    def key(e):return (-sum(e['votes']),-e['sizes'],-Fraction(*e['support']),e['length'],e['unit'])
    order=sorted(pool,key=key);a=order[0]
    ans=[]
    for j in range(nq):
        rest=[e for e in order if e['images'][j]!=a['images'][j]]
        b=min(rest,key=E.primary,default=a);c=min(rest,key=lambda t:E.second(t,a),default=a)
        ans.append([a['unit'],b['unit'],c['unit']])
    return ans
class Queue:
    def __init__(self,arm,d):
        self.arm=arm;self.todo=units(arm)[:];self.n=len(d);self.history={};self.robust=set()
        self.adapt=arm in 'AD';self.spent=0;self.last=0;self.delay=0
        if self.adapt:
            self.same=all(shape(x)==shape(y) for x,y in d)
            self.add=self.same and all(a==b or not a for x,y in d for r,s in zip(x,y) for a,b in zip(r,s))
    def take(self,now):
        if not self.adapt:return self.todo[0],'fixed'
        i=len(units(self.arm))-len(self.todo)
        if not i:return self.todo[0],'start'
        if self.arm=='D' and i<=3:
            order= ('b.delta','b.rel','b.repair') if self.add else NEW
            return order[i-1],'independent' if i<3 else 'review'
        if i>=13 and len(self.robust)>=2:return None,'corroborated'
        if now+max(self.delay,1)>=5000000000:return None,'reserve'
        if i%5==0:return self.todo[0],'oldest'
        def priority(k):
            g=group(k)
            if self.add: preferred=('lines','bridge','pattern','P','early')
            elif self.same:preferred=('P','pattern','T','early')
            else:preferred=('O','R','transform','T','early')
            hit,support,cost=self.history.get(g,(0,0,0))
            return (int(g in preferred)+hit+support)/(1+cost/1000000)
        return max(self.todo,key=priority),'progress'
    def observe(self,k,e,dt):
        self.todo.remove(k)
        if not self.adapt:return
        g=group(k);hits=partial=0
        for s in e['slots']:
            hits=max(hits,s['full']/self.n)
            partial=max(partial,(s['support'][0]/s['support'][1])/self.n)
            if self.n>1 and s['full']==self.n==sum(s['votes']):self.robust.add(g)
        h,p,c=self.history.get(g,(0,0,0))
        self.history[g]=(max(h,hits),max(p,partial),dt if not c else (c+dt)//2)
def block(k,d,q,guard,lock):
    global TRACE
    extra=True
    count=6 if extra else 1
    withheld=[];summaries=[]
    for i,(x,_) in enumerate(d) if len(d)>1 else []:
        TRACE=[k,'fold',i];guard()
        ps,info=cerebrum.fit(k,d[:i]+d[i+1:],guard)
        preds=[cerebrum.predict(p,x) for p in ps]
        withheld.append([pack(h) for h in preds]+[None]*(count-len(preds)))
        summaries.append(info)
    # No withheld target has been used for scoring or program selection before lock.
    seal=lock(dict(unit=k,images=withheld,stats=summaries))
    TRACE=[k,'fit',None];guard()
    models,stats=cerebrum.fit(k,d,guard)
    result=[]
    for j,p in enumerate(models):
        guard()
        name=k+'.'+str(j+1) if extra else k
        votes=[];sizes=0;support=Fraction()
        for i,row in enumerate(withheld):
            hit,match,v=evidence(unpack(row[j]),d[i][1])
            votes.append(hit);sizes+=match;support+=v
        hits=sum(score(cerebrum.predict(p,x),y) for x,y in d) if p is not None else 0
        if p is not None:assert hits==len(d)
        outputs=[cerebrum.predict(p,x) for x in q] if p is not None else []
        eligible=bool(outputs) and all(map(valid,outputs))
        length=5
        entry=dict(unit=name,full=hits,votes=votes,sizes=sizes,support=[support.numerator,support.denominator],length=length,
                   allowed=eligible,model=digest(p),answer=digest(outputs),images=[pack(x) for x in outputs] if eligible else [])
        if hits==len(d) and p is not None:entry['program']=p
        result.append(entry)
    return dict(unit=k,fold=seal,stats=stats,slots=result)
pack,unpack,evidence,valid,score=E.pack,E.unpack,E.evidence,E.valid,E.score
def predict(k,p,x):
    return cerebrum.predict(p,x) if k in NEW else E.predict(k,p,x)
def attempt(raw,arm,control,lock,checkpoint,guard,cpu):
    if arm=='X':return E.attempt(raw,arm,control,lock,checkpoint,guard,cpu)
    demos,queries=unseal(raw)
    t=cpu();queue=Queue(arm,demos);pool=[];prev='0'*64;i=0
    while queue.todo:
        guard();now=cpu();k,reason=queue.take(now)
        if k is None:
            E.TRACE=['halt',reason,now,queue.delay];return
        i+=1;E.TRACE=[k,'begin',None]
        begin=cpu()
        e=(block if k in NEW else E.block)(k,demos,queries,guard,lock)
        end=cpu()
        queue.observe(k,e,end-begin)
        after=cpu()
        e['control']=dict(reason=reason,at=now,ans_ns=(begin-t+after-end if queue.adapt else 0),work_ns=end-begin,reserve=queue.delay)
        pool.extend(s for s in e['slots'] if s['allowed'])
        e.update(picks=rank(pool,len(queries),arm),previous=prev,i=i)
        prev=digest(e)
        checkpoint(dict(i=i,event=e,hash=prev))
        t=cpu();queue.delay=max(queue.delay,t-after)
        E.TRACE=None
