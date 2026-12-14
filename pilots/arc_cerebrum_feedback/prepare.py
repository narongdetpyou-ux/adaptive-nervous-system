"""Materialize only the 393 public training inputs listed in the manifest."""
from pathlib import Path
import sys,json,hashlib
def collect(folder,answers=False):
    seq=json.loads(Path('locks/dev.json').read_text())
    out={}
    for row in seq:
        doc=json.loads((Path(folder)/(row['source_id']+'.json')).read_bytes())
        item=dict(d=[[p['input'],p['output']] for p in doc['train']],q=[p['input'] for p in doc['test']])
        raw=json.dumps(item,sort_keys=True,separators=(',',':')).encode()
        assert hashlib.sha256(raw).hexdigest()==row['input_digest']
        if answers:
            out[row['task_token']]=[p['output'] for p in doc['test']]
        else:
            Path('raw_dev').mkdir(exist_ok=True)
            with open('raw_dev/'+row['task_token'],'xb') as f:f.write(raw)
    return out
if __name__=='__main__':collect(sys.argv[1])
