"""Reproduce the predeclared ANS Buffer gate in GitHub issue #46."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess

import numpy as np

from buffer_gate_policy import BufferGatePolicy
from evaluate import compare
from scheduler import Dispatch
from workload import HERE, UPSTREAM, digest, fit, load_inputs, materialize, split


PROTOCOL = 'https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/46'
REFERENCE = '9c860cadc7d67eada74287a29d0e74ee32cd1487'
REGIME_COUNTS = {'normal': 24, 'burst': 24, 'fault': 8}
PUBLIC_SEEDS = {'normal_seed': 202612060401, 'burst_seed': 202612060402, 'fault_seed': 202612060403}
SEED_COMMITMENTS = {
    'A': '7bcfb45b5a3f7d716fe6ff55bfda23d0eb17bb7cc5519c80eafd3c200188cf96',
    'B': 'be1d94d3a2eb4172269ccc8b85a15f46ec487d505d96b4fe8113135b60d6bf2c',
    'C': '594e7549932ccbdc8d08f5fc1cabb8a20444bf5bd4d0023512d48336345548d9',
}
BASELINE_FILES = {
    'scheduler.py': '68d299aec9c8bff889486acecd1bc8a30ca688032aac406589dc413b6e621b32',
    'workload.py': '920b0b0e95682d74e85a25303c9874c209206c38fc5c9eb3778cc912afb8c4da',
    'freeze.json': '76218f24689e9eba7bca47809c71e45ef8099031bdc0893ebeb10549a363315f',
    'holdout.json': 'b7ec354ff37e5e6b4afbf5cd706043e133f92e2e3c1f0903a29e2c37701813a7',
}
SCORER_VERSIONS = {
    'b4dc2f2795dcfab0d4732057de38cda40b019c1054526bce6c9f144e5f095f25',  # 9c860ca
    '474170e890037edcd45d67ca20138f535eaf34ac3ed810c0b250fd0d3c86df11',  # PR #45
}


def canonical_json(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')


def seed_pack(path):
    seeds = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(seeds, dict) or seeds.keys() != {'pack', *PUBLIC_SEEDS}:
        raise ValueError('A seed pack must contain pack, normal_seed, burst_seed and fault_seed')
    if any(type(seeds[key]) is not int or not 0 <= seeds[key] < 2**64 for key in PUBLIC_SEEDS):
        raise ValueError('Every seed must be an unsigned 64-bit integer')
    label = seeds['pack']
    commitment = SEED_COMMITMENTS.get(label) if isinstance(label, str) else None
    if commitment is None or sha256(canonical_json(seeds)).hexdigest() != commitment:
        raise ValueError('Seed pack does not match the commitment published in issue #46')
    return seeds, commitment


def plan(freeze, fixture, seeds):
    settings = deepcopy(freeze)
    for regime, count in REGIME_COUNTS.items():
        settings['holdout'][regime].update(seed=seeds[f'{regime}_seed'], blocks=count)
    return materialize(settings, fixture)


def run_plan(freeze, fixture, protocol, episodes):
    sources = {block['id']: block for block in fixture['blocks']}
    profile = fit(fixture)
    runs = []
    for episode in episodes:
        parts = split(episode['requests'], sources)
        outage = episode['outage']
        row = {key: episode[key] for key in ('id', 'regime')}
        reference = Dispatch(protocol, freeze, parts, profile, False, outage).run()
        candidate = BufferGatePolicy(protocol, freeze, parts, profile, outage).run()
        expected_products = sum(len(group) for group in parts.product_tokens.values())
        expected_requests = parts.eligible
        row['reference'], row['guarded'] = reference, candidate
        if outage:
            row['guarded_without_outage'] = BufferGatePolicy(protocol, freeze, parts, profile).run()
        for arm in row.keys() - {'id', 'regime'}:
            result = row[arm]
            observed_requests = {key: value['gpu_eligible'] for key, value in result['requests'].items()}
            if observed_requests != expected_requests or result['correct_simulated_products'] != expected_products:
                raise ValueError(f"{episode['id']} {arm} did not complete the paired workload")
        runs.append(row)

    outcome = compare(runs, freeze)
    # Dispatch checks these caps on every resource change. Report their bounds
    # for each arm and regime, including faults and the no-outage comparison.
    caps = {
        'host_bytes': freeze['service']['host_mib'] * 1024**2,
        'vram_bytes': freeze['service']['vram_mib'] * 1024**2,
        'staged_bytes': freeze['service']['staging_mib'] * 1024**2,
        'staged_jobs': protocol['staging']['max_jobs'],
    }
    resource_checks = {}
    for regime in REGIME_COUNTS:
        resource_checks[regime] = {}
        for arm in ('reference', 'guarded', 'guarded_without_outage'):
            matching = [row[arm] for row in runs if row['regime'] == regime and arm in row]
            if matching:
                peaks = {key: max(result['peaks'].get(key, 0) for result in matching) for key in caps}
                resource_checks[regime][arm] = {
                    'peaks': peaks,
                    'pass': all(peaks[key] <= limit for key, limit in caps.items()),
                }
    within_caps = all(arm['pass'] for arms in resource_checks.values() for arm in arms.values())
    if not within_caps:
        outcome['decision'] = 'FAIL'
    return {**outcome, 'resource_caps': caps, 'resource_checks': resource_checks, 'episodes': runs}


def metadata():
    names = ('buffer_gate_policy.py', 'buffer_gate_trial.py', 'evaluate.py', *BASELINE_FILES)
    files = {name: digest(HERE / name) for name in names}
    for name, expected in BASELINE_FILES.items():
        if files[name] != expected:
            raise ValueError(f'Pinned reference or evaluator changed: {name}')
    if files['evaluate.py'] not in SCORER_VERSIONS:
        raise ValueError('Scorer is outside the audited versions: evaluate.py')
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=HERE, text=True).strip()
    dirty = bool(subprocess.check_output(
        ['git', 'status', '--porcelain', '--untracked-files=all', '--', *names], cwd=HERE, text=True,
    ).strip())
    return {'reference_commit': REFERENCE, 'checkout_commit': head, 'trial_sources_dirty': dirty,
            'python': platform.python_version(), 'numpy': np.__version__, 'sha256': files}


def summary(results):
    lines = ['# ANS Buffer · ผลในแบบจำลองตาม Issue #46', '',
             '| ชุด | คิว | P99 GPU ช่วงกระชาก ตัวเทียบ → ตัวทดลอง (วินาที) | ลดลง (วินาที) | คำตัดสิน |',
             '|---|---:|---:|---:|---|']
    for label, data in results.items():
        burst = data['nominal']['burst']
        before = burst['metrics']['reference']['gpu_p99']
        after = burst['metrics']['guarded']['gpu_p99']
        lines.append(f"| {label} | {len(data['episodes'])} | {before:.6f} → {after:.6f} | "
                     f"{burst['differences']['gpu_p99_gain']:.6f} | {data['decision']} |")
    for label, data in results.items():
        lines.extend(['', f'## {label}', ''])
        for regime, values in data['nominal'].items():
            metrics = values['metrics']['guarded']
            diff = values['differences']
            lines.append(f"- {regime} · CPU-only พลาดเส้นตาย {metrics['cpu_deadline_misses']} · "
                         f"P95 ต่าง {diff['cpu_p95_change']:+.6f} วินาที · "
                         f"ต้นทุน CPU ต่อผลภาพต่าง {diff['cpu_seconds_per_image_change_fraction']:+.3%}")
        failed = [f'{regime}.{key}' for regime, section in (*data['nominal'].items(), ('fault', data['fault']))
                  for key, passed in section['checks'].items() if not passed]
        failed.extend(f'{regime}.{arm}.resource_caps' for regime, arms in data['resource_checks'].items()
                      for arm, stats in arms.items() if not stats['pass'])
        if failed:
            lines.append('- เกณฑ์ที่ตก · ' + ', '.join(failed))
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seed-pack', type=Path, help='A revealed and committed issue #46 seed pack')
    args = parser.parse_args()

    run_metadata = metadata()
    freeze, fixture = load_inputs()
    protocol = json.loads((UPSTREAM / 'protocol.json').read_text(encoding='utf-8'))
    if args.seed_pack is not None:
        if run_metadata['trial_sources_dirty']:
            parser.error('Confirmation requires a committed candidate and evaluator')
        seeds, commitment = seed_pack(args.seed_pack)
        inputs = {seeds['pack']: plan(freeze, fixture, seeds)}
        run_metadata.update(seed_pack=seeds, seed_commitment_sha256=commitment)
    else:
        historical = json.loads((HERE / 'holdout.json').read_text(encoding='utf-8'))
        if historical != materialize(freeze, fixture):
            raise ValueError('Published historical queues do not match the frozen generator')
        inputs = {'historical-28': historical, 'public-development-56': plan(freeze, fixture, PUBLIC_SEEDS)}
        run_metadata.update(development_seeds=PUBLIC_SEEDS)

    results = {label: run_plan(freeze, fixture, protocol, manifest['episodes']) for label, manifest in inputs.items()}
    evidence = {'protocol': PROTOCOL, 'simulation': True, 'metadata': run_metadata, 'results': results}
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'queue-manifests.json').write_bytes(canonical_json(inputs))
    evidence['metadata']['queue_manifests_sha256'] = digest(args.output / 'queue-manifests.json')
    (args.output / 'result.json').write_text(json.dumps(evidence, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    report = summary(results)
    (args.output / 'report.md').write_text(report, encoding='utf-8')
    print(report, end='')
    return 0 if all(result['decision'] == 'PASS' for result in results.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
