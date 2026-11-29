"""Decision for V6 Full on Mosaic Stage Limits v1 (challenge.json gates) -> results/decision.json.

Also writes descriptive tables for every arm, the live runs, and replay-versus-live error.
"""
import gzip
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

import stage_engine as eng
import stage_measure as meas

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / 'results'
C = eng.CHALLENGE
G = C['gates']
LIVE = C['splits']['live']
SCORING_STREAMS = len(C['workload']['families']) * len(C['splits']['scoring']['seeds'])
QUOTA_TOLERANCE_US = 1


def read(split, arm):
    path = meas.file_name(split, arm)
    return json.loads(gzip.decompress(path.read_bytes())) if path.exists() else None


def complete_scoring(records, wl):
    keys = sorted(k for k in wl if k.startswith('scoring/'))
    return (records is not None and sorted(records) == keys and len(keys) == SCORING_STREAMS and
            all(len(records[k]['latency']) == len(wl[k]['jobs']) and min(records[k]['latency']) > 0 for k in keys))


def live_integrity(family, arm, wl, profile, best):
    """Return (latencies or None, list of integrity problems)."""
    path = RESULTS / f'live-{family}-{arm}.json'
    if not path.exists():
        return None, ['missing']
    d = json.loads(path.read_text())
    problems = []
    jobs = wl[f'live/{family}/{LIVE["seed"]}']['jobs']
    if not d['complete'] or d['latency'] is None or len(d['latency']) != len(jobs):
        problems.append('incomplete')
    expected = sorted([j, k, name, *profile[name]['reference'], *profile[name]['delivery_reference']]
                      for j, (_, tiles) in enumerate(jobs) for k, name in enumerate(tiles))
    if d['checks'] != expected:
        problems.append('output hashes')
    faults = wl[f'live/{family}/{LIVE["seed"]}']['faults']
    for row, trace in zip(d['ledger'], d['trace']):
        factors = eng.fault_factors(faults, row['tick'])
        want = (np.asarray(trace['staff']) * 4 / 207 * np.asarray(factors)).tolist()
        if trace['tick'] != row['tick'] or np.max(np.abs(np.asarray(row['limits']) - want)) > 1e-9:
            problems.append(f"limits tick {row['tick']}")
        if row['written_us'] != row['read_back_us'] or any(
                abs(w - round(1e5 * x)) > QUOTA_TOLERANCE_US for w, x in zip(row['written_us'], row['limits'])):
            problems.append(f"quota write tick {row['tick']}")
    if len(d['ledger']) != len(d['trace']):
        problems.append('ledger length')
    if arm == 'static_best' and tuple(d['static_best']) != tuple(best):
        problems.append('static_best split')
    return (d['latency'] if not problems else None), sorted(set(problems))


def usage_check(d):
    """CPU used per stage per tick against its quota (cpuacct), as evidence the limits held."""
    worst = 0.0
    for a, b in zip(d['ledger'], d['ledger'][1:]):
        seconds = b['at'] - a['at']
        if seconds <= 0:
            continue
        for s in range(3):
            used = (b['usage_ns'][s] - a['usage_ns'][s]) / 1e9
            allowed = a['limits'][s] * seconds
            worst = max(worst, used / allowed if allowed > 0 else 0.0)
    return worst


def main():
    wl = meas.workloads()
    profile, _ = meas.profile_and_unit()
    selection = json.loads((RESULTS / 'selection.json').read_text())
    best = tuple(selection['static_best'])
    freeze = subprocess.run([sys.executable, 'stage_freeze.py', '--verify'], cwd=ROOT, capture_output=True, text=True)
    scoring = {arm: read('scoring', arm) for arm in eng.ARMS}
    missing = [arm for arm in ('static', 'static_best', 'v6_full') if not complete_scoring(scoring[arm], wl)]
    stats = {arm: meas.summary(r) for arm, r in scoring.items() if complete_scoring(r, wl)}
    live = {}
    live_problems = {}
    for arm in LIVE['arms']:
        lat, problems = [], {}
        for family in LIVE['families']:
            values, issues = live_integrity(family, arm, wl, profile, best)
            if issues:
                problems[family] = issues
            else:
                lat.extend(values)
        live[arm] = meas.metrics(lat) if not problems else None
        if problems:
            live_problems[arm] = problems
    gates = {}

    def check(label, a, b, limit):
        gates[label] = {'candidate': a, 'reference': b, 'ratio': a / b, 'max': limit, 'pass': bool(a / b <= limit)}

    if not missing:
        v6, st, sb = stats['v6_full'], stats['static'], stats['static_best']
        check('replay_mean_vs_static_max', v6['pooled']['mean'], st['pooled']['mean'], G['replay_mean_vs_static_max'])
        check('replay_p95_vs_static_max', v6['pooled']['p95'], st['pooled']['p95'], G['replay_p95_vs_static_max'])
        check('replay_mean_vs_static_best_max', v6['pooled']['mean'], sb['pooled']['mean'], G['replay_mean_vs_static_best_max'])
        for f in C['workload']['families']:
            check(f'{f}_mean_vs_static', v6['families'][f]['mean'], st['families'][f]['mean'], G['each_family_mean_vs_static_max'])
            check(f'{f}_p99_vs_static', v6['families'][f]['p99'], st['families'][f]['p99'], G['each_family_p99_vs_static_max'])
    if live.get('v6_full') and live.get('static'):
        check('live_mean_vs_static_max', live['v6_full']['mean'], live['static']['mean'], G['live_mean_vs_static_max'])
        check('live_p95_vs_static_max', live['v6_full']['p95'], live['static']['p95'], G['live_p95_vs_static_max'])
    integrity = {'freeze_verify_returncode': freeze.returncode, 'freeze_verify': freeze.stdout.strip()[-400:],
                 'missing_scoring': missing, 'live_problems': live_problems}
    evidence_complete = not missing and not live_problems and freeze.returncode == 0 and len(gates) == 3 + 2 * 7 + 2
    failed = [k for k, v in gates.items() if not v['pass']]
    status = 'NOT_EVALUATED' if not evidence_complete else ('FAIL' if failed else 'PASS')
    live_detail = {}
    for family in LIVE['families']:
        for arm in LIVE['arms']:
            path = RESULTS / f'live-{family}-{arm}.json'
            if path.exists():
                d = json.loads(path.read_text())
                replayed = read('live', arm)
                key = f'live/{family}/{LIVE["seed"]}'
                live_detail[f'{family}/{arm}'] = {
                    'complete': d['complete'], 'wall_seconds': d['wall_seconds'],
                    'live': meas.metrics(d['latency']) if d['latency'] else None,
                    'replay_same_stream': meas.metrics(replayed[key]['latency']) if replayed else None,
                    'moves': len(d['moves']), 'max_cpu_use_vs_quota': usage_check(d)}
    decision = {'status': status, 'failed': failed, 'gates': gates, 'integrity': integrity,
                'R1': selection['R1'], 'static_best': list(best), 'scoring': stats, 'live': live, 'live_runs': live_detail}
    (RESULTS / 'decision.json').write_text(json.dumps(decision, indent=1) + '\n')
    print(json.dumps({'status': status, 'failed': failed, 'R1': selection['R1']}, indent=1))


if __name__ == '__main__':
    main()
