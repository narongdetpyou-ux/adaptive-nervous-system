"""Replay arms on a split, and the development grid with static_best selection.

  python stage_measure.py replay SPLIT ARM      -> results/SPLIT-ARM.json.gz
  python stage_measure.py develop               -> development grid, selection.json (fixed splits only)
"""
import argparse
import concurrent.futures as cf
import gzip
import json
import os
from pathlib import Path

import numpy as np

import stage_engine as eng

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / 'results'
C = eng.CHALLENGE
FAMILIES = list(C['workload']['families'])
_STATE = {}


def workloads():
    return json.loads(gzip.decompress((ROOT / 'workloads.json.gz').read_bytes()))


def profile_and_unit():
    profile = json.loads((ROOT / 'profile.json').read_text())
    unit = json.loads((ROOT / 'calibration.json').read_text())['unit_per_tile']
    return profile, unit


def static_best():
    path = RESULTS / 'selection.json'
    return tuple(json.loads(path.read_text())['static_best']) if path.exists() else None


def file_name(split, arm):
    return RESULTS / f"{split}-{arm.replace(':', '-').replace(',', '-')}.json.gz"


def _init():
    _STATE['profile'], _STATE['unit'] = profile_and_unit()


def _one(args):
    key, stream, arm, best, keep = args
    return key, eng.replay(stream, arm, _STATE['profile'], _STATE['unit'], static_best=best, keep_trace=keep)


def run(split, arm, workers=None, keep_trace=False, write=True):
    streams = {k: v for k, v in workloads().items() if k.startswith(split + '/')}
    best = static_best() if arm == 'static_best' else None
    if arm == 'static_best' and best is None:
        raise SystemExit('Run the development selection first')
    jobs = [(k, v, arm, best, keep_trace) for k, v in sorted(streams.items())]
    workers = workers or int(os.environ.get('STAGE_REPLAY_WORKERS', '4'))
    with cf.ProcessPoolExecutor(workers, initializer=_init) as pool:
        records = dict(pool.map(_one, jobs, chunksize=1))
    if write:
        RESULTS.mkdir(exist_ok=True)
        file_name(split, arm).write_bytes(gzip.compress(json.dumps(records, separators=(',', ':')).encode(), mtime=0))
    return records


def metrics(values):
    v = np.asarray(values, dtype=float)
    return {'mean': float(v.mean()), 'p95': float(np.percentile(v, 95)), 'p99': float(np.percentile(v, 99)),
            'requests': int(v.size)}


def summary(records):
    families = {f: [] for f in FAMILIES}
    for key, rec in records.items():
        families[key.split('/')[1]].extend(rec['latency'])
    pooled = [x for vals in families.values() for x in vals]
    return {'pooled': metrics(pooled), 'families': {f: metrics(v) for f, v in families.items() if v},
            'moves': sum(len(r['moves']) for r in records.values())}


def grid():
    """Staff splits in multiples of 9 with every stage >= 18 (171 splits)."""
    return [(9.0 * i, 9.0 * j, 9.0 * (23 - i - j)) for i in range(2, 22) for j in range(2, 22) if 23 - i - j >= 2]


def develop(workers=None):
    """Fixed splits only: static, shared and the grid. Selects static_best and reports R1."""
    table = {}
    for arm in ('static', 'shared'):
        table[arm] = summary(run('development', arm, workers))
    for split in grid():
        arm = 'fixed:' + ','.join(f'{x:g}' for x in split)
        table[arm] = summary(run('development', arm, workers, write=False))
        print(arm, round(table[arm]['pooled']['mean'], 3), flush=True)
    candidates = [arm for arm in table if arm.startswith('fixed:')]
    best = min(candidates, key=lambda a: (table[a]['pooled']['mean'], table[a]['pooled']['p95'], eng.parse_split(a)))
    best_split = eng.parse_split(best)
    ratio = table[best]['pooled']['mean'] / table['static']['pooled']['mean']
    selection = {
        'rule': C['static_best_selection'], 'static_best': list(best_split), 'static_best_arm': best,
        'cpu_limits': [round(x, 4) for x in eng.limits(best_split)],
        'R1': {'statement': C['relevance_hypothesis']['R1'], 'ratio_static_best_to_static': ratio,
               'threshold': 0.85, 'supported': bool(ratio <= 0.85)},
        'development': {arm: table[arm] for arm in ('static', 'shared', best)},
        'grid_pooled_mean': {arm: table[arm]['pooled']['mean'] for arm in candidates},
    }
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / 'selection.json').write_text(json.dumps(selection, indent=1) + '\n')
    run('development', 'static_best', workers)
    print(json.dumps({k: selection[k] for k in ('static_best', 'cpu_limits', 'R1')}, indent=1))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=['replay', 'develop'])
    p.add_argument('split', nargs='?')
    p.add_argument('arm', nargs='?')
    p.add_argument('--trace', action='store_true')
    a = p.parse_args()
    if a.action == 'develop':
        develop()
    else:
        print(a.split, a.arm, summary(run(a.split, a.arm, keep_trace=a.trace))['pooled'], flush=True)
