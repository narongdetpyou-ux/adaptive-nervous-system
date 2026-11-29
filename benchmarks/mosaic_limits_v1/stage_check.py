"""Independent recomputation of results/decision.json -> results/independent_check.json.

Written separately from stage_evaluate.py: plain-Python statistics, its own expected output
lists, and fresh replays of one scoring stream per family for the gated arms.
"""
import gzip
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / 'results'
C = json.loads((ROOT / 'challenge.json').read_text())


def percentile(values, q):
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100.0
    lo = math.floor(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def stats(values):
    return {'mean': math.fsum(values) / len(values), 'p95': percentile(values, 95), 'p99': percentile(values, 99)}


def load(name):
    return json.loads(gzip.decompress((RESULTS / name).read_bytes()))


def close(a, b):
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def main():
    decision = json.loads((RESULTS / 'decision.json').read_text())
    workloads = json.loads(gzip.decompress((ROOT / 'workloads.json.gz').read_bytes()))
    profile = json.loads((ROOT / 'profile.json').read_text())
    unit = json.loads((ROOT / 'calibration.json').read_text())['unit_per_tile']
    best = json.loads((RESULTS / 'selection.json').read_text())['static_best']
    families = list(C['workload']['families'])
    files = {'static': 'scoring-static.json.gz', 'static_best': 'scoring-static_best.json.gz', 'v6_full': 'scoring-v6_full.json.gz'}
    raw = {arm: load(name) for arm, name in files.items()}
    pooled, per_family = {}, {}
    for arm, records in raw.items():
        pooled[arm] = stats([x for key in sorted(records) for x in records[key]['latency']])
        per_family[arm] = {f: stats([x for key in sorted(records) if key.split('/')[1] == f for x in records[key]['latency']])
                           for f in families}
    g = C['gates']
    gates = {
        'replay_mean_vs_static_max': pooled['v6_full']['mean'] / pooled['static']['mean'] <= g['replay_mean_vs_static_max'],
        'replay_p95_vs_static_max': pooled['v6_full']['p95'] / pooled['static']['p95'] <= g['replay_p95_vs_static_max'],
        'replay_mean_vs_static_best_max': pooled['v6_full']['mean'] / pooled['static_best']['mean'] <= g['replay_mean_vs_static_best_max'],
    }
    for f in families:
        gates[f'{f}_mean_vs_static'] = per_family['v6_full'][f]['mean'] / per_family['static'][f]['mean'] <= g['each_family_mean_vs_static_max']
        gates[f'{f}_p99_vs_static'] = per_family['v6_full'][f]['p99'] / per_family['static'][f]['p99'] <= g['each_family_p99_vs_static_max']
    live = C['splits']['live']
    live_latency, live_ok = {}, True
    for arm in ('static', 'v6_full'):
        values = []
        for family in live['families']:
            d = json.loads((RESULTS / f'live-{family}-{arm}.json').read_text())
            jobs = workloads[f'live/{family}/{live["seed"]}']['jobs']
            want = []
            for j, (_, tiles) in enumerate(jobs):
                for k, name in enumerate(tiles):
                    want.append([j, k, name] + profile[name]['reference'] + profile[name]['delivery_reference'])
            live_ok &= d['complete'] and sorted(d['checks']) == sorted(want) and len(d['latency']) == len(jobs)
            values += d['latency']
        live_latency[arm] = stats(values)
    gates['live_mean_vs_static_max'] = live_latency['v6_full']['mean'] / live_latency['static']['mean'] <= g['live_mean_vs_static_max']
    gates['live_p95_vs_static_max'] = live_latency['v6_full']['p95'] / live_latency['static']['p95'] <= g['live_p95_vs_static_max']
    agree = all(gates[k] == decision['gates'][k]['pass'] for k in gates) and set(gates) == set(decision['gates'])
    numbers = all(close(pooled[arm][m], decision['scoring'][arm]['pooled'][m]) for arm in pooled for m in ('mean', 'p95', 'p99'))
    numbers &= all(close(live_latency[arm][m], decision['live'][arm][m]) for arm in live_latency for m in ('mean', 'p95'))
    status = ('FAIL' if not all(gates.values()) else 'PASS') if live_ok else 'NOT_EVALUATED'
    # Fresh replays: the first scoring seed of every family for the gated arms must match byte for byte.
    import stage_engine as eng
    seed = C['splits']['scoring']['seeds'][0]
    replays_identical = True
    for arm in files:
        for f in families:
            key = f'scoring/{f}/{seed}'
            again = eng.replay(workloads[key], arm, profile, unit, static_best=best if arm == 'static_best' else None)
            replays_identical &= again['latency'] == raw[arm][key]['latency'] and again['moves'] == raw[arm][key]['moves']
    result = {'gates_agree': agree, 'numbers_agree': numbers, 'live_outputs_and_completeness': bool(live_ok),
              'status_recomputed': status, 'status_matches': status == decision['status'],
              'fresh_replays_identical': replays_identical, 'pooled': pooled, 'live': live_latency}
    (RESULTS / 'independent_check.json').write_text(json.dumps(result, indent=1) + '\n')
    print(json.dumps({k: result[k] for k in ('gates_agree', 'numbers_agree', 'live_outputs_and_completeness',
                                            'status_recomputed', 'status_matches', 'fresh_replays_identical')}, indent=1))
    raise SystemExit(0 if agree and numbers and status == decision['status'] and replays_identical else 1)


if __name__ == '__main__':
    main()
