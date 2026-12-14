"""Trusted receiver. No access to the target key. Write-once capture and receipts."""
import subprocess,os,sys,time,json,datetime,platform,math,gzip,signal
from pathlib import Path as P
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
sys.path.insert(0,str(P("src").resolve()))
from solver import encode,digest,sha,ROSTER
def utc():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def read(path):return json.loads(P(path).read_bytes())
def dump(path,x):
    with P(path).open('xb') as f:f.write(encode(x))
def hashfile(path):return sha(P(path).read_bytes())
def system():
    return dict(python=sys.version,os=platform.platform(),clock=str(time.get_clock_info('process_time')),affinity=sorted(os.sched_getaffinity(0)),cpu_model=next((l.split(':')[-1].strip() for l in P('/proc/cpuinfo').read_text().splitlines() if 'model name' in l),'unknown'))
def code():
    return {f.name:hashfile(f) for f in sorted(P('src').glob('*.py'))}
def admitted(c,w,r,b):return c<b['cpu_ns'] and w<b['wall_ns'] and r<b['bytes']
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0,str(P('src').resolve()))
from control import schedule,units
from engine08 import STEPS,PREFIX,FAMS
import cryptography
if not __debug__:raise RuntimeError('run with assertions')

B=read('locks/budget.json')
seq=read('locks/dev.json')
WARM=encode({'d':[[[[1,2]],[[2,1]]],[[[3,4]],[[4,3]]]],'q':[[[1,3]]]})
def cuts(stamps):
    return [sum(c<t and w<B['wall_ns'] and m<B['bytes'] for _,c,w,m in stamps) for t in (B['early_ns'],B['cpu_ns'])]
class Receiver:
    def __init__(self):
        env=dict(PYTHONHASHSEED='0',LC_ALL='C.UTF-8',PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
        self.ps=subprocess.Popen([sys.executable,'-B','src/launch_feedback.py'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,env=env,close_fds=True)
    def send(self,b):self.ps.stdin.write(b);self.ps.stdin.flush()
    def get(self):
        s=self.ps.stdout.readline()
        if not s:raise RuntimeError('worker pipe closed')
        self.size+=len(s)
        return json.loads(s)
    def finish(self):self.ps.stdin.close();assert self.ps.wait(timeout=15)==0
    def run(self,raw,arm,limit=None):
        begin=time.process_time_ns()
        self.size=0;self.send(b'!');ready,pid=self.get();assert ready=='ready'
        self.send(encode([arm,True,limit or B['cpu_ns'],B['wall_ns'],B['bytes']])+b'\n')
        assert self.get()==['input']
        start=utc();self.size=0;self.send(raw+b'\n')
        folds=[];events=[];stamps=[];prev='0'*64;offer=None
        while True:
            msg=self.get();tag=msg[0]
            if tag=='fold':
                _,rec,h=msg
                assert digest(rec)==h and len(folds)==len(stamps) and rec['unit'] in units('D')+['loop']
                folds.append(rec);self.send(b'+')
            elif tag=='offer':
                offer=msg[1];e=offer['event']
                assert e['i']==offer['i']==len(stamps)+1==len(folds)
                assert e['previous']==prev and digest(folds[-1])==e['fold'] and digest(e)==offer['hash']
                prev=offer['hash'];self.send(b'+')
            elif tag=='stamp':
                _,i,c,w,m=msg;assert i==offer['i']
                stamps.append(msg[1:]);events.append(offer['event']);offer=None
            elif tag=='done':
                _,status,c,w,peak,exc,usage,ptime,trace=msg;break
            else:raise ValueError(tag)
        assert offer is None
        logbytes=self.size
        assert self.get()==['reaped',0]
        return dict(start=start,locked=utc(),arm=arm,pid=pid,events=events,folds=folds,stamps=stamps,
            counts=cuts(stamps),tail=prev,log_bytes=logbytes,status=status,cpu_ns=c,wall_ns=w,peak=peak,
            receiver_ns=time.process_time_ns()-begin,rusage_ns=usage,process_ns=ptime,exc=exc,trace=trace,input=sha(raw))
def indices(j,n):return [i for i in range(393) if i%n==j]
def shard(job):
    j,n,core=job
    os.sched_setaffinity(0,{core})
    sign=Ed25519PrivateKey.generate()
    name='part'+str(j)
    head=dict(utc=utc(),start=hashfile('locks/start.json'),shard=j,core=core,public=sign.public_key().public_bytes_raw().hex())
    dump('locks/'+name+'.head.json',head)
    prev=digest(head);slots=0
    path='evidence/'+name+'.jsonl.gz'
    runner=Receiver()
    try:
        with gzip.open(path,'xb',compresslevel=2) as out:
            for i in indices(j,n):
                order='RF' if i%2 else 'FR'
                if (i//n)%6==0:
                    for a in order:assert runner.run(WARM,a)['status']=='complete'
                raw=P('raw_dev',seq[i]['task_token']).read_bytes()
                assert sha(raw)==seq[i]['input_digest']
                for a in order:
                    rec=runner.run(raw,a)
                    rec.update(index=i,previous=prev)
                    prev=digest(rec)
                    rec.update(receipt=prev,signature=sign.sign(bytes.fromhex(prev)).hex())
                    out.write(encode(rec)+b'\n');slots+=1
                    if rec['status']!='complete':print('STOP',i,a,rec['counts'],rec['status'],rec['exc'],flush=True)
                if slots%10==0:
                    out.flush();print(name,slots//2,'sets',utc(),flush=True)
    finally:runner.finish()
    foot=dict(utc=utc(),head=digest(head),tail=prev,slots=slots,file=hashfile(path))
    foot['signature']=sign.sign(encode(foot)).hex()
    dump('locks/'+name+'.end.json',foot)
    print('closed',name,slots,utc(),flush=True)
    return digest(foot)
def dev():
    f=frozen();q=read('qa/pass.json')
    assert q['ok'] and q['freeze']==digest(f) and not P('targets.json').exists()
    jobs=[[j,len(f['cores']),c] for j,c in enumerate(f['cores'])]
    start=dict(utc=utc(),jobs=jobs,qa=digest(q),freeze=digest(f),budget=B)
    dump('locks/start.json',start)
    with ProcessPoolExecutor(max_workers=len(jobs)) as pool:ends=list(pool.map(shard,jobs))
    dump('locks/close.json',dict(utc=utc(),start=digest(start),ends=ends))
    print('SEALED',utc(),flush=True)
def frozen():
    f=read('locks/freeze.json')
    assert code()==f['source'] and all(hashfile(k)==v for k,v in f['files'].items())
    return f
def qa():
    assert not P('targets.json').exists()
    assert hashfile('plans/parent.json')=='fd57d0e6d21beac06fe2408ad5b04a73ccf6c341bd4089ccfe217a94cf8b6632'
    old=read('plans/parent.json')
    assert all(code()[k]==v for k,v in old['source'].items())
    assert digest(seq)==old['files']['locks/dev.json'] and len(seq)==393
    assert all(hashfile('raw_dev/'+t['task_token'])==t['input_digest'] for t in seq)
    assert hashfile('locks/budget.json')==old['files']['locks/budget.json']
    assert hashfile('plans/roster.json')==old['files']['plans/roster.json']
    files=['run.py','review.py','prepare.py','test_feedback.py','locks/dev.json','locks/budget.json']+sorted(map(str,P('plans').glob('*')))
    dump('locks/freeze.json',dict(utc=utc(),cores=system()['affinity'][:8],host=system(),source=code(),files={x:hashfile(x) for x in files}))
    import test_feedback
    result=test_feedback.qa()
    runner=Receiver()
    try:
        for arm in 'FR':
            rr=runner.run(WARM,arm)
            assert rr['status']=='complete' and rr['exc'] is None,rr['exc']
            trial=encode(dict(d=[[[[1,2,1]],[[3,4,5]]],[[[1,2,1]],[[6,7,8]]]],q=[[[1,2,1]]]))
            probe=runner.run(trial,arm,500000000)
            assert probe['status']=='cpu' and probe['exc'] is None, probe['exc']
            assert any(ev['unit']=='loop' and ev['stats']['turns']>1 for ev in probe['events'])
    finally:runner.finish()
    dump('qa/pass.json',dict(utc=utc(),freeze=digest(frozen()),ok=True,tests=result))
    print('QA PASS',digest(frozen()),utc(),flush=True)
if __name__=='__main__':{'qa':qa,'dev':dev}[sys.argv[1]]()
