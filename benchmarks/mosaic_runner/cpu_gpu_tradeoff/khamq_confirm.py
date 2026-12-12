"""#61 public parity check or one precommitted NoRepeat confirmation in simulation."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import sys
import zlib

import numpy as np

import buffer_gate_trial as prior
import khamq_mosaic_trial as mosaic
import khamq_repeat_trial as repeat
import khamq_switch_trial as trial
from cpu_remaining_audit import require
from evaluate import summarize
from workload import HERE, UPSTREAM, digest, fit, load_inputs, materialize, split

PLAN = 'https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/61'
BASE = 'c78a2cc75639ea41aac42d3a9cb6e5bb05512228'
SOURCES = '183abb6f9257c352624ee473ee0b03300c0d025833f44a855f2c539b9a4874ec'
PACK = 'khamq-pr60-confirmation'
# #60 canonical [gates, traces] after removing the retrospective and head-pair annotations.
PARITY = {
    'historical-28': '184dd477f77ec1cb6c05e8eb90a3c8ccd3c6b5f7acb3358f0cd08d82256958df',
    'public-development-56': '020b5a975fbbbce7a0e70defbdd2aede3a1777238d1d3b1d97fbc5360f8884be',
}


def metadata():
    data = trial.metadata()
    hashes = data['source_sha256']
    for name in ('cpu_remaining_audit.py', 'khamq_repeat.py', 'khamq_repeat_trial.py'):
        hashes[(HERE / name).relative_to(HERE.parents[2]).as_posix()] = digest(HERE / name)
    require(len(hashes) == 18 and sha256(prior.canonical_json(hashes)).hexdigest() == SOURCES,
            'The 18 frozen #60 inputs do not match #61')
    return {**data, 'frozen_input_digest': SOURCES, 'runner_sha256': digest(Path(__file__)),
            'command': shlex.join([sys.executable, *sys.argv])}


def public_seeds(freeze):
    a, _ = prior.seed_pack(HERE / 'validation/seed-pack-a.json')
    used = {*prior.PUBLIC_SEEDS.values(), *(a[k] for k in prior.PUBLIC_SEEDS),
            *(freeze['holdout'][regime]['seed'] for regime in prior.REGIME_COUNTS),
            6096488406938749976, 11010431829238184331, 15294104500922139161}  # PR #53
    require(len(used) == 12, 'Public seed list changed')
    return used


def read_pack(path, commitment, commit, freeze):
    require(re.fullmatch('[0-9a-f]{40}', commit) and mosaic.git('rev-parse', 'HEAD') == commit,
            'Expected the frozen full commit SHA')
    require(not mosaic.git('status', '--porcelain', '--untracked-files=all'), 'Checkout must be clean')
    require(not path.resolve().is_relative_to(Path(mosaic.git('rev-parse', '--show-toplevel'))),
            'Pack must be outside the checkout')
    require(re.fullmatch('[0-9a-f]{64}', commitment), 'Expected published SHA-256')
    used = public_seeds(freeze)
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == commitment, 'Seed commitment mismatch')
    pack = json.loads(raw)
    require(isinstance(pack, dict) and pack.keys() == {'pack', *prior.PUBLIC_SEEDS}
            and pack['pack'] == PACK and raw == prior.canonical_json(pack), 'Invalid canonical #61 pack')
    seeds = [pack[key] for key in prior.PUBLIC_SEEDS]
    require(all(type(s) is int and 0 <= s < 2**64 for s in seeds)
            and len(set(seeds)) == 3 and not used.intersection(seeds), 'Need distinct unused uint64 seeds')
    return pack


def run_rows(episodes, freeze, fixture, protocol, staging):
    sources = {b['id']: b for b in fixture['blocks']}
    profile = fit(fixture)
    rows = []
    for ep in episodes:
        args = (protocol, freeze, split(ep['requests'], sources), profile)
        row = {'id': ep['id'], 'regime': ep['regime'], 'runs': {}}
        for arm in repeat.ARMS:
            for key, outage in [('runs', ep['outage']), ('without_outage', None)]:
                if key == 'without_outage' and (not ep['outage'] or arm == 'cpu_first'):
                    continue
                try:
                    run = repeat.simulate(arm, args, outage, staging)
                except (RuntimeError, ValueError) as exc:
                    run = {'complete': False, 'error': str(exc), 'peaks': {}}
                row.setdefault(key, {})[arm] = run
        rows.append(row)
    return rows


def sensitivity(burst):
    """Resample paired queues, pooling requests before taking each percentile."""
    arms = ('cpu_first', 'no_repeat')
    if not all(row['runs'][a]['complete'] for a in arms for row in burst):
        return None
    draws = np.random.default_rng(261207).integers(len(burst), size=(2000, len(burst)))
    result = {'bootstrap_seed': 261207, 'draws': len(draws), 'queues': len(burst)}
    for gpu, percentile, key in [(True, 99, 'gpu_p99_gain_s'), (False, 95, 'cpu_p95_change_s')]:
        values = []
        for arm in arms:
            times = np.array([[r['seconds'] for r in row['runs'][arm]['requests'].values()
                               if r['gpu_eligible'] == gpu] for row in burst])
            values.append(np.percentile(times[draws].reshape(len(draws), -1), percentile,
                                        axis=1, method='linear'))
        difference = values[0] - values[1] if gpu else values[1] - values[0]
        result[key] = np.percentile(difference, [2.5, 97.5], method='linear').tolist()
    return result


def metrics(rows, freeze, caps):
    stats = {}
    for arm in repeat.ARMS:
        runs = [row['runs'][arm] for row in rows]
        complete = all(run['complete'] for run in runs)
        stats[arm] = {
            'metrics': summarize(runs, freeze['thresholds']) if complete else None,
            'within_caps': all(mosaic.within_caps(run, caps) for run in runs) if complete else None,
            'gpu_gap_total_s': sum(run['gpu_gap_s'] for run in runs) if complete else None,
            'waits': mosaic.wait_summary(runs),
        }
    return stats


def evaluate(plan, freeze, fixture, protocol):
    rows = run_rows(plan['episodes'], freeze, fixture, protocol, 64)
    caps = mosaic.caps(protocol, freeze, 64)
    gates = {arm: mosaic.gate(rows, arm, freeze, caps) for arm in repeat.ARMS if arm != 'cpu_first'}
    by_regime = {k: [row for row in rows if row['regime'] == k] for k in prior.REGIME_COUNTS}
    result = {'gates': gates, 'budgets': caps,
              'regimes': {k: metrics(v, freeze, caps) for k, v in by_regime.items()},
              'sensitivity': sensitivity(by_regime['burst']), 'exploration': {}}
    traces = {'nominal': rows, 'exploration': {}}
    burst = [ep for ep in plan['episodes'] if ep['regime'] == 'burst']
    plan['compressed_burst'] = mosaic.compress(burst, freeze)
    for cadence, episodes in [('original', burst), ('compressed', plan['compressed_burst'])]:
        for staging in (64, 32):
            label = f'{cadence}-{staging}mib'
            if label == 'original-64mib':
                cell = by_regime['burst']
            else:
                cell = run_rows(episodes, freeze, fixture, protocol, staging)
                traces['exploration'][label] = cell
            if staging == 64:
                reference = cell
            mosaic.routing_changes(cell, reference)
            budgets = mosaic.caps(protocol, freeze, staging)
            result['exploration'][label] = {'budgets': budgets, 'arms': metrics(cell, freeze, budgets)}
    return result, traces


def verify_reference(folder, results, traces):
    gates = json.loads((folder / 'result.json').read_text())['results']
    with gzip.open(folder / 'episodes.json.gz') as stream:
        archived = json.load(stream)
    for label, expected in PARITY.items():
        data = archived[label]
        for rows in [data['nominal'], *data['exploration'].values()]:
            for row in rows:
                row.pop('anchored', None)
                row.pop('whole')
        require(sha256(prior.canonical_json([gates[label]['gates'], data])).hexdigest() == expected,
                f'Archive differs from #60 for {label}')
        require(data == traces[label] and gates[label]['gates'] == results[label]['gates'],
                f'Replay differs from #60 for {label}')


def replay(args):
    meta = metadata()
    freeze, fixture = load_inputs()
    protocol = json.loads((UPSTREAM / 'protocol.json').read_text())
    if args.reference:
        plans = {'historical-28': materialize(freeze, fixture),
                 'public-development-56': prior.plan(freeze, fixture, prior.PUBLIC_SEEDS)}
    else:
        pack = read_pack(args.seed_pack, args.seed_sha256, args.expected_commit, freeze)
        meta.update(seed_pack=pack, seed_commitment_sha256=args.seed_sha256)
        plans = {PACK: prior.plan(freeze, fixture, pack)}
    results, traces = {}, {}
    for label, plan in plans.items():
        results[label], traces[label] = evaluate(plan, freeze, fixture, protocol)
    if args.reference:
        verify_reference(args.reference, results, traces)
    manifest = args.output / 'queue-manifests.json'
    manifest.write_bytes(prior.canonical_json(plans))
    events = args.output / 'episodes.json.gz'
    with gzip.GzipFile(events, 'wb', mtime=0, compresslevel=3) as stream:
        stream.write(prior.canonical_json(traces))
    return {'protocol': PLAN, 'base': BASE, 'stage': 'public_replay' if args.reference else 'confirmation',
            'simulation': True, 'candidate': 'no_repeat', 'metadata': meta, 'results': results,
            'decision': 'NOT_EVALUATED' if args.reference else results[PACK]['gates']['no_repeat']['decision'],
            'public_parity': PARITY if args.reference else None,
            'queue_manifests_sha256': digest(manifest), 'episodes_sha256': digest(events)}


def render(data):
    title = ('ทวนสองชุดพัฒนาตรงกับ #60 · ยังไม่ได้เปิดชุดยืนยัน' if data['public_parity'] else
             f'ยืนยัน NoRepeat ในแบบจำลอง · {data["decision"]}')
    lines = [f'# {title}', '', f'[เกณฑ์ #61]({PLAN}) · `{data["metadata"]["checkout_commit"]}`', '']
    for label, group in data['results'].items():
        lines.extend([f'## {label}', '', '| วิธี | GPU P99 กระชาก (s) | CPU P95 กระชาก (s) | ผล | ข้อที่ตก |',
                      '|---|---:|---:|---|---|'])
        for name, info in group['regimes']['burst'].items():
            gate = group['gates'].get(name)
            m = info['metrics']
            times = f'{m["gpu_p99"]:.6f} | {m["cpu_p95"]:.6f}' if m else '— | —'
            status = f'{gate["decision"]} | {trial.failed(gate)}' if gate else 'ฐาน | —'
            lines.append(f'| {name} | {times} | {status} |')
        if group['sensitivity']:
            lines.append('')
            for key in ('gpu_p99_gain_s', 'cpu_p95_change_s'):
                low, high = group['sensitivity'][key]
                lines.append(f'- {key} ช่วง 95% จากการสุ่มซ้ำคิวคู่ [{low:.6f}, {high:.6f}]')
        lines.append('')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, help='Public #60 no-repeat folder for readiness only')
    parser.add_argument('--seed-pack', type=Path)
    parser.add_argument('--seed-sha256')
    parser.add_argument('--expected-commit')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    supplied = [arg is not None for arg in (args.seed_pack, args.seed_sha256, args.expected_commit)]
    if (args.reference and any(supplied)) or (not args.reference and not all(supplied)):
        parser.error('Use --reference alone or supply pack, commitment and commit together')
    if args.output.exists():
        parser.error('Use a fresh output directory')
    args.output.mkdir(parents=True)
    try:
        data = replay(args)
    except (ValueError, OSError, KeyError, RuntimeError, EOFError, zlib.error, TypeError) as exc:
        data = {'protocol': PLAN, 'decision': 'NOT_EVALUATED', 'reason': str(exc)}
        summary = f'NOT_EVALUATED · {exc}\n'
    else:
        summary = render(data)
    (args.output / 'result.json').write_text(json.dumps(data, allow_nan=False, indent=2) + '\n')
    (args.output / 'report.md').write_text(summary)
    print(summary)
    return 2 if data['decision'] == 'NOT_EVALUATED' and not data.get('public_parity') else 0


if __name__ == '__main__':
    raise SystemExit(main())
