import run as R
from run import read,digest,encode,hashfile,seq,P,utc
import feedback,random
import gzip,sys,json,csv,io,collections,statistics
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from checkers import checked
from control import rank
from engine08 import unpack
def stream():
 f=R.frozen();start=read('locks/start.json');close=read('locks/close.json')
 assert close['start']==digest(start) and start['freeze']==digest(f)==read('qa/pass.json')['freeze']
 for j,n,c in start['jobs']:
    name='part'+str(j)
    h=read('locks/'+name+'.head.json');end=read('locks/'+name+'.end.json')
    assert h['start']==digest(start) and close['ends'][j]==digest(end)
    key=Ed25519PublicKey.from_public_bytes(bytes.fromhex(h['public']))
    key.verify(bytes.fromhex(end.pop('signature')),encode(end))
    prev=digest(h);path='evidence/'+name+'.jsonl.gz'
    assert end['file']==hashfile(path)
    with gzip.open(path) as fd:
     for i in R.indices(j,n):
      for arm in ("RF" if i%2 else "FR"):
        r=json.loads(next(fd));receipt=r.pop('receipt');sig=r.pop('signature')
        assert r["arm"]==arm and digest(r)==receipt and r['previous']==prev and i==r['index'] and r['input']==seq[i]['input_digest']
        key.verify(bytes.fromhex(sig),bytes.fromhex(receipt));prev=receipt
        yield i,r
     assert not fd.read() and end['tail']==prev

def audit():
    from engine08 import evidence
    seen=set()
    count=0
    for i,r in stream():
        assert (i,r['arm']) not in seen
        seen.add((i,r['arm']))
        assert r['status'] in ('cpu','wall','complete') and r['exc'] is None,(i,r['exc'])
        assert r['counts']==R.cuts(r['stamps'])
        assert len(r['stamps'])==len(r['events'])<=len(r['folds'])<=len(r['events'])+1
        x=read('raw_dev/'+seq[i]['task_token'])
        assert digest(x)==r['input']
        d,q=x['d'],x['q']
        last='0'*64
        pool=[]
        steps=set()
        hits=False
        prior=0
        for e,f,(j,c,w,m) in zip(r['events'],r['folds'],r['stamps']):
            count+=1
            k=e['unit']
            assert k==f['unit'] and e['fold']==digest(f) and e['previous']==last
            assert j==e['i'] and prior<=c<=r['cpu_ns'] and w<=r['wall_ns'] and m<=r['peak']
            last=digest(e)
            prior=c
            if k=='loop':
                assert not hits and steps==set(R.units('D'))
                assert sum(e['stats']['used'].values())==e['stats']['turns']
                for s in e['slots']:
                    assert s['votes']==[int(unpack(a[0])==y) for a,(_,y) in zip(f['images'],d)]
                    assert s['full']==len(d) and all(feedback.execute(s['program'],g)==y for g,y in d)
                    if s['allowed']:
                        assert [feedback.execute(s['program'],g) for g in q]==list(map(unpack,s['images']))
            else:
                assert k not in steps and k in R.units('D')
                steps.add(k)
            for s in e['slots']:
                hits |= s['full']==len(d)
                if s['allowed']:
                    assert len(s['images'])==len(q)
                    assert digest([unpack(g) for g in s['images']])==s['answer']
                    pool.append(s)
            assert e['picks']==rank(pool,len(q),'D')
        assert last==r['tail']
    assert len(seen)==786
    return dict(receipts=len(seen),checkpoints=count,close=hashfile('locks/close.json'))


def measure(r,n,nd,gold):
    pool={}
    correct=[]
    picks=[]
    fits=0
    st={}
    for e in r['events'][:n]:
        picks=e['picks']
        if e['unit']=='loop':
            st=e['stats']
        for s in e['slots']:
            if not s['allowed']:continue
            pool[s['unit']]=s['images']
            if s['full']==nd:
                fits+=1
                if all(checked([[unpack(g)]*2 for g in s['images']],gold)[0]):
                    correct.append(s['unit'])
    pred=[[unpack(pool[k][j]) for k in (a,c)] for j,(a,b,c) in enumerate(picks)]
    top,two=checked(pred,gold)
    return dict(joint=int(bool(correct)),top=int(all(top)),two=int(all(two)),fit=int(bool(fits)),
                selected=picks[0][0] if picks else '',turns=st.get('turns',0),
                attempts=st.get('attempts',0),changes=st.get('changes',0),
                last=st['last'][0] if st else '',submitted=digest(pred))


def score(labels):
    rows=[]
    for i,r in stream():
        t=seq[i]['task_token']
        nd=len(read('raw_dev/'+t)['d'])
        prefix=sum(e['unit']!='loop' for e in r['events'])
        for sec,n in zip([2,5],r['counts']):
            orig=measure(r,min(prefix,n),nd,labels[t])
            row=dict(index=i,id=seq[i]['source_id'],arm=r['arm'],seconds=sec,
                     cpu_ns=r['cpu_ns'],wall_ns=r['wall_ns'],peak=r['peak'],stop=r['status'],
                     base_units=prefix,units=n,base_ns=r['stamps'][prefix-1][1] if prefix else 0)
            row.update(measure(r,n,nd,labels[t]))
            row.update({'D_'+k:orig[k] for k in ('joint','top','two','fit')})
            rows.append(row)
    rows.sort(key=lambda r:(r['seconds'],r['index'],r['arm']))
    buf=io.StringIO()
    w=csv.DictWriter(buf,fieldnames=list(rows[0]),lineterminator='\n')
    w.writeheader()
    w.writerows(rows)
    path=P('evidence/scores.csv')
    if path.exists():assert path.read_bytes()==buf.getvalue().encode()
    else:path.write_bytes(buf.getvalue().encode())
    for sec in (2,5):
        a=[r for r in rows if r['seconds']==sec]
        for arm in 'FR':
            subset=[r for r in a if r['arm']==arm]
            print(sec,arm,{k:sum(x[k] for x in subset) for k in ('joint','top','two','fit','D_joint','D_top','D_two','D_fit','cpu_ns','turns')})
        delta=[v['joint']-u['joint'] for u,v in zip(a[::2],a[1::2])]
        rng=random.Random(20261213)
        reps=sorted(sum(rng.choices(delta,k=393)) for _ in range(10000))
        print('R-F',collections.Counter(delta),'pp',100*sum(delta)/393,'CI',[100*reps[j]/393 for j in (249,9749)])
if __name__=='__main__':
    log=audit()
    print('verified',log,flush=True)
    if sys.argv[1]=='open':
        R.dump('locks/verified.json',dict(**log,time=utc()))
        source=P(sys.argv[2])
        if source.is_dir():
            from prepare import collect
            labels=collect(source,True)
        else:
            labels=read(source)
        assert digest(labels)=='e225aefee7aeefc52dfce4ba252c53e1dc8ae4f7c3737de5c747de3823ac92e8'
        R.dump('targets.json',labels)
        R.dump('locks/reveal.json',dict(utc=utc(),targets=digest(labels)))
    assert read('locks/reveal.json')['targets']==hashfile('targets.json')
    score(read('targets.json'))
