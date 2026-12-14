"""Supplement to the pre-run verifier. No solver search or access to reserved sets."""
import base64
import csv
import json
from collections import Counter
from fractions import Fraction
from pathlib import Path
from run import B, read, sha, hashfile, encode, seq, digest
from review import stream
import control
import engine08
import feedback
from solver import valid


def pack(g):
    return base64.b64encode(bytes([len(g),len(g[0])])+b''.join(bytes(r) for r in g)).decode()


def fold_scores(pred, target):
    if not isinstance(pred,str):
        return 0,0,Fraction()
    b = base64.b64decode(pred, validate=True)
    if tuple(b[:2]) != (len(target),len(target[0])):
        return 0,0,Fraction()
    truth=b''.join(bytes(row) for row in target)
    assert len(b)==2+len(truth)
    union=[(v,w) for v,w in zip(b[2:],truth) if v or w]
    support=Fraction(sum(v==w for v,w in union),len(union)) if union else Fraction(1)
    return int(b[2:]==truth),1,support


def rank(pool,nq):
    if not pool:
        return []
    def primary(x):
        return (-x['full'],-sum(x['votes']),x['length'],x['unit'])
    def second(x):
        return (primary(x)[:2],-x['sizes'],-Fraction(*x['support']),
                engine08.category(x['unit'])==engine08.category(winner['unit']),primary(x)[2:])
    winner=min(pool,key=primary)
    if winner['full']==0:
        winner=min(pool,key=lambda t:(-sum(t['votes']),-t['sizes'],-Fraction(*t['support']),primary(t)[2:]))
    picks=[]
    for j in range(nq):
        rest=[s for s in pool if s['images'][j]!=winner['images'][j]]
        picks.append([t['unit'] for t in (winner,min(rest,key=primary,default=winner),
                                         min(rest,key=second,default=winner))])
    return picks


def grade(events,n,truth):
    pool={s['unit']:s for e in events for s in e['slots'] if s['allowed']}
    fitted=[s['images'] for s in pool.values() if s['full']==n]
    answers=rank(pool.values(),len(truth))
    if events:
        assert answers==events[-1]['picks']
    first=bool(answers) and all(pool[a]['images'][j]==truth[j] for j,(a,b,c) in enumerate(answers))
    two=bool(answers) and all(truth[j] in (pool[a]['images'][j],pool[c]['images'][j])
                              for j,(a,b,c) in enumerate(answers))
    return dict(joint=int(truth in fitted),top=int(first),two=int(two),fit=int(bool(fitted)))


def check():
    totals=Counter()
    scores={(int(r['index']),r['arm'],int(r['seconds'])):r
            for r in csv.DictReader(open('evidence/scores.csv'))}
    targets=read('targets.json')
    assert digest(targets)==read('locks/reveal.json')['targets']=='e225aefee7aeefc52dfce4ba252c53e1dc8ae4f7c3737de5c747de3823ac92e8'
    assert len(scores)==1572
    start=read('locks/start.json')
    close=read('locks/close.json')
    assert start['qa']==hashfile('qa/pass.json') and start['budget']==B
    assert read('locks/freeze.json')['utc']<=read('qa/pass.json')['utc']<=start['utc']<close['utc']
    assert close['utc']<=read('locks/verified.json')['time']<=read('locks/reveal.json')['utc']
    assert read('locks/verified.json')['close']==digest(close)
    details=[]
    workload={}
    for j,n,c in start['jobs']:
        head=read(f'locks/part{j}.head.json')
        foot=read(f'locks/part{j}.end.json')
        assert head['core']==c and head['shard']==j and foot['head']==digest(head)
        assert start['utc']<=head['utc']<=foot['utc']<=close['utc']
        workload[j]=[head['utc'],foot['utc'],foot['slots']]
    for i,r in stream():
        a=r['arm']
        limits=workload[i%len(workload)]
        assert limits[0]<=r['start']<=r['locked']<=limits[1]
        limits[0]=r['locked']
        limits[2]-=1
        tok=seq[i]['task_token']
        inputs=read('raw_dev/'+tok)
        assert digest(inputs)==r['input']
        d,q=inputs['d'],inputs['q']
        truth=[pack(g) for g in targets[tok]]
        queue=control.Queue('D',d)
        cpu=wall=memory=rounds=0
        keys={}
        first=None
        divergence=0
        for j,(e,f,stamp) in enumerate(zip(r['events'],r['folds'],r['stamps']),1):
            idx,c,w,m=stamp
            assert idx==j and cpu<=c<=r['cpu_ns'] and wall<=w<=r['wall_ns'] and memory<=m<=r['peak']
            cpu,wall,memory=c,w,m
            k=e['unit']
            if k!='loop':
                meta=e['control']
                queue.delay=meta['reserve']
                assert queue.take(meta['at'])==(k,meta['reason'])
                queue.observe(k,e,meta['work_ns'])
                totals['D_units']+=1
            else:
                assert not queue.todo
                info=e['stats']
                assert rounds<info['turns']
                rounds=info['turns']
                totals['loop_receipts']+=1
                if first is None:
                    first=info['sample'][0][0]
                    assert first==('AB' if a=='F' else max(feedback.MENU,key=lambda key:feedback.priority(key,info['sample'][0][3])))
            for pos,s in enumerate(e['slots']):
                assert s['unit'] not in keys
                keys[s['unit']]=s
                assert len(f['images'])==(len(d) if len(d)>1 else 0)
                values=[fold_scores(z[pos],y) for z,(x,y) in zip(f['images'],d)]
                assert s['votes']==[v[0] for v in values]
                assert s['sizes']==sum(v[1] for v in values)
                assert Fraction(*s['support'])==sum(v[2] for v in values)
                if s['full']==len(d):
                    p=s['program']
                    if k=='color_map' or k.startswith('p_map_'):
                        p={int(c):v for c,v in p.items()}
                    assert digest(p)==s['model']
                    def run(g):
                        return feedback.execute(p,g) if k=='loop' else control.predict(k,p,g)
                    assert all(run(g)==y for g,y in d)
                    out=[run(g) for g in q]
                    assert all(map(valid,out))==s['allowed']
                    if s['allowed']:
                        assert [pack(g) for g in out]==s['images']
                    totals['replayed_programs']+=1
        if queue.todo and r['status']=='complete':
            tag,why,now,delay=r['trace']
            queue.delay=delay
            assert tag=='halt' and queue.take(now)==(None,why)
        if r['status']=='cpu':
            assert r['cpu_ns']>=B['cpu_ns']
        if r['status']=='wall':
            assert r['wall_ns']>=B['wall_ns']
        for sec in [2,5]:
            subset=[e for e,(_,c,w,m) in zip(r['events'],r['stamps'])
                    if c<sec*10**9 and w<10**10 and m<256*2**20]
            row=scores[i,a,sec]
            base=[e for e in subset if e['unit']!='loop']
            for pref,events in [('',subset),('D_',base)]:
                for metric,val in grade(events,len(d),truth).items():
                    assert val==int(row[pref+metric]),(row['id'],metric)
            totals['states']+=1
            if sec==5:
                steps=[e for e in subset if e['unit']=='loop']
                ps=[s for e in steps for s in e['slots']]
                assert len(ps)<=1
                raw_fit=any(s['full']==len(d) for e in base for s in e['slots'])
                entered=bool(steps or (r['trace'] and r['trace'][0]=='loop'))
                details.append(dict(id=row['id'],arm=a,entered=int(entered),stamped=int(bool(steps)),
                    first=first if steps else '',D_raw_fit=int(raw_fit),hit=int(bool(ps)),
                    eligible=int(any(s['allowed'] for s in ps)),
                    path=ps[0]['program'] if ps else [],matched=int(row['joint'])-int(row['D_joint'])))
    assert all(v[-1]==0 for v in workload.values())
    assert totals['states']==1572 and len(details)==786
    return dict(verified=dict(totals),details=sorted(details,key=lambda x:(x['id'],x['arm'])))


if __name__=='__main__':
    results=check()
    print(results['verified'])
    path=Path('evidence/audit.json')
    if path.exists():
        assert read(path)==results
    else:
        path.write_bytes(encode(results))
