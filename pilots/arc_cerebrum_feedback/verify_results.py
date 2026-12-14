"""Rebuild the public scorecard without inputs, answers or third-party packages."""
import csv
import hashlib
import json
import math
import random
from collections import Counter
from pathlib import Path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def dist(values):
    x=sorted(values)
    return dict(n=len(x),total=sum(x),median=x[(len(x)-1)//2] if x else None,
                p95=x[math.ceil(.95*len(x))-1] if x else None)


def pairs(a,b,metric='joint',other=None,bootstrap=False):
    ab=[(int(x[metric]),int(y[other or metric])) for x,y in zip(a,b,strict=True)]
    assert len(ab)==393
    d=[u-v for u,v in ab]
    out=dict(both=ab.count((1,1)),neither=ab.count((0,0)),gain=d.count(1),loss=d.count(-1),
             points=round(100*sum(d)/393,5),gains=[r['id'] for r,v in zip(a,d) if v>0],
             losses=[r['id'] for r,v in zip(a,d) if v<0])
    if bootstrap:
        rng=random.Random(20261213)
        reps=sorted(sum(rng.choices(d,k=393)) for _ in range(10000))
        out['ci95']=[round(100*reps[i]/393,5) for i in (249,9749)]
    return out


def build():
    manifest=read('locks/dev.json')
    assert len(manifest)==393 and len({v['family'] for v in manifest})==393
    with open('evidence/scores.csv',encoding='utf-8',newline='') as file:
        rows=list(csv.DictReader(file))
    idx={(int(r['seconds']),r['arm'],int(r['index'])):r for r in rows}
    assert len(idx)==len(rows)==1572
    audit=read('evidence/audit.json')
    assert audit['verified']['states']==len(rows)
    details={(r['arm'],r['id']):r for r in audit['details']}
    assert len(details)==len(audit['details'])==786
    metrics=['joint','top','two','fit']
    summary={}
    for t in (2,5):
        data={key:[idx[t,key,i] for i in range(393)] for key in 'FR'}
        group={}
        for key,arr in data.items():
            for i,row in enumerate(arr):
                assert row['id']==manifest[i]['source_id']
                for prefix in ('','D_'):
                    assert all(row[prefix+m] in ('0','1') for m in metrics)
                    assert row[prefix+'joint']<=row[prefix+'fit']
                    assert row[prefix+'top']<=row[prefix+'two']
                assert row['D_joint']<=row['joint']
                if t==5:
                    assert int(row['joint'])-int(row['D_joint'])==details[key,row['id']]['matched']
                    assert row['joint']>=idx[2,key,i]['joint']
            stats={m:sum(int(x[m]) for x in arr) for m in metrics+['D_'+m for m in metrics]}
            stats['vs_D']={m:pairs(arr,arr,m,'D_'+m) for m in metrics}
            stats['rounds']=dist([int(x['turns']) for x in arr if int(x['turns'])])
            stats['first_round_hit']=sum(int(x['turns'])==1 and x['joint']>x['D_joint'] for x in arr)
            stats['attempts']=sum(int(x['attempts']) for x in arr)
            if t==5:
                ds=[details[key,r['id']] for r in arr]
                stats['reset']={field:sum(x[field] for x in ds) for field in ('entered','stamped','D_raw_fit','hit','eligible','matched')}
                stats['first']=dict(Counter(x['first'] for x in ds if x['first']))
                stats['cost']={k:dist([int(r[k]) for r in arr]) for k in ('cpu_ns','wall_ns','peak','base_ns')}
                stats['overshoot']=sum(max(0,int(r['cpu_ns'])-5000000000) for r in arr)
                stats['stop']=dict(Counter(r['stop'] for r in arr))
            group[key]=stats
        group['R-F']={m:pairs(data['R'],data['F'],m,bootstrap=(m=='joint')) for m in metrics}
        group['D_disagreements']={m:sum(a['D_'+m]!=b['D_'+m] for a,b in zip(data['F'],data['R'])) for m in metrics}
        group['submitted_differences']=sum(a['submitted']!=b['submitted'] for a,b in zip(data['F'],data['R']))
        summary[str(t)]=group
    return summary


def verify():
    if not __debug__:
        raise RuntimeError('Run without -O')
    root=Path('evidence')
    if (root/'SHA256SUMS').exists():
        for line in (root/'SHA256SUMS').read_text().splitlines():
            expected,path=line.split('  ',1)
            assert sha(path)==expected,path
    assert sha(root/'freeze.json')=='4dcc8d5fa4e8c1d7490d551732acaf62110cd6689f888c68b8f14a59c48039ee'
    freeze=read(root/'freeze.json')
    for folder,mapping in (('src',freeze['source']),('.',freeze['files'])):
        for file,expected in mapping.items():
            assert sha(Path(folder)/file)==expected,file
    result=build()
    assert result==read(root/'summary.json')
    print('Verified 393 paired tasks at both deadlines.')
    print('R minus F at 5 s',result['5']['R-F']['joint'])


if __name__=='__main__':
    verify()
