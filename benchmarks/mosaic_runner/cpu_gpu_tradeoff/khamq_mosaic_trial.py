"""Run the predeclared three-policy Mosaic simulation in GitHub issue #52."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

import numpy as np

import buffer_gate_trial as prior
from evaluate import compare, summarize
from khamq_mosaic_policies import CpuFirst, FullPolicy, NoPriority
from replay import MIB
from workload import HERE, PUBLISHED, UPSTREAM, digest, fit, load_inputs, materialize, split


PROTOCOL = 'https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/52'
PACK_LABEL = 'issue-52-confirmation'
POLICY = '694bfcadcd17868f154f658f91ff5e706fd9a714'
POLICY_SHA256 = '3eb62bca9ade8e63bb1353f6228f9cb9e2e9441bb67c9e83629fd87aac3188c6'
ARMS = {'cpu_first': CpuFirst, 'no_priority': NoPriority, 'full': FullPolicy}


def git(*args):
    return subprocess.check_output(['git', *args], cwd=HERE, text=True).strip()


def read_pack(path, expected_hash, expected_commit, freeze):
    if not re.fullmatch(r'[0-9a-f]{40}', expected_commit) or git('rev-parse', 'HEAD') != expected_commit:
        raise ValueError('Confirmation requires the exact, previously frozen full commit SHA')
    if git('status', '--porcelain', '--untracked-files=all'):
        raise ValueError('Confirmation requires a clean checkout')
    if path.resolve().is_relative_to(Path(git('rev-parse', '--show-toplevel'))):
        raise ValueError('Keep the reserved seed pack outside the repository checkout')
    if not re.fullmatch(r'[0-9a-f]{64}', expected_hash):
        raise ValueError('Confirmation requires the previously published SHA-256')
    seeds = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(seeds, dict) or seeds.keys() != {'pack', *prior.PUBLIC_SEEDS}:
        raise ValueError('Seed pack fields must be pack, normal_seed, burst_seed and fault_seed')
    if seeds['pack'] != PACK_LABEL or any(type(seeds[key]) is not int or not 0 <= seeds[key] < 2**64
                                         for key in prior.PUBLIC_SEEDS):
        raise ValueError('Expected an issue-52-confirmation pack with unsigned 64-bit integer seeds')
    a_seeds, _ = prior.seed_pack(HERE / 'validation/seed-pack-a.json')
    used = {*prior.PUBLIC_SEEDS.values(), *(a_seeds[key] for key in prior.PUBLIC_SEEDS),
            *(freeze['holdout'][regime]['seed'] for regime in prior.REGIME_COUNTS)}
    chosen = {seeds[key] for key in prior.PUBLIC_SEEDS}
    if len(chosen) != len(prior.PUBLIC_SEEDS) or chosen & used:
        raise ValueError('Each regime requires a different seed unused by the public workloads')
    if sha256(prior.canonical_json(seeds)).hexdigest() != expected_hash:
        raise ValueError('Seed pack does not match the published commitment')
    return seeds


def input_metadata():
    metadata = prior.metadata()
    if metadata['sha256']['buffer_gate_policy.py'] != POLICY_SHA256:
        raise ValueError('The frozen #47 policy changed')
    root = Path(git('rev-parse', '--show-toplevel'))
    inputs = (Path(__file__), HERE / 'khamq_mosaic_policies.py', PUBLISHED,
              UPSTREAM / 'replay.py', UPSTREAM / 'protocol.json', UPSTREAM / 'cpu_calibration.json')
    sources = {path.relative_to(root).as_posix(): digest(path) for path in inputs}
    sources.update({(HERE / name).relative_to(root).as_posix(): value
                    for name, value in metadata.pop('sha256').items()})
    return {**metadata, 'source_sha256': sources, 'full_policy_commit': POLICY}


def run_arm(arm, protocol, freeze, parts, profile, outage, staging_mib):
    model = ARMS[arm](protocol, freeze, parts, profile, outage, staging_mib=staging_mib)
    try:
        result = model.run()
        expected_outputs = sum(map(len, parts.product_tokens.values()))
        eligibility = {key: value['gpu_eligible'] for key, value in result['requests'].items()}
        if eligibility != parts.eligible or result['correct_simulated_products'] != expected_outputs:
            raise RuntimeError('Request eligibility or output accounting differs from the frozen input')
        return {**result, 'groups': model.group_results(), 'complete': True}
    except (RuntimeError, ValueError) as exc:
        return {'error': str(exc), 'groups': model.group_results(), 'complete': False,
                'peaks': dict(model.high), 'expected_outputs': sum(map(len, parts.product_tokens.values())),
                'outputs_published': sum(model.published_tokens.values())}


def run_episodes(episodes, freeze, fixture, protocol, staging_mib):
    sources = {block['id']: block for block in fixture['blocks']}
    profile = fit(fixture)
    rows = []
    for episode in episodes:
        parts = split(episode['requests'], sources)
        outage = episode['outage']
        row = {key: episode[key] for key in ('id', 'regime')}
        row['runs'] = {arm: run_arm(arm, protocol, freeze, parts, profile, outage, staging_mib) for arm in ARMS}
        if outage:
            row['without_outage'] = {arm: run_arm(arm, protocol, freeze, parts, profile, None, staging_mib)
                                     for arm in ('no_priority', 'full')}
        rows.append(row)
    return rows


def parity(rows, episodes, freeze, fixture, protocol):
    try:
        old = prior.run_plan(freeze, fixture, protocol, episodes)
    except (ValueError, RuntimeError) as exc:
        return f'Original trial unavailable: {exc}'
    for row, reference in zip(rows, old['episodes'], strict=True):
        runs = {'reference': row['runs']['cpu_first'], 'guarded': row['runs']['full']}
        if 'without_outage' in row:
            runs['guarded_without_outage'] = row['without_outage']['full']
        for arm, result in runs.items():
            if not result['complete'] or {key: result[key] for key in reference[arm]} != reference[arm]:
                return f"{row['id']} {arm} disagrees with the old trial"
    return None


def caps(protocol, freeze, staging_mib):
    service = freeze['service']
    return {'host_bytes': service['host_mib'] * MIB, 'vram_bytes': service['vram_mib'] * MIB,
            'staged_bytes': staging_mib * MIB, 'staged_jobs': protocol['staging']['max_jobs']}


def within_caps(run, budgets):
    return all(run['peaks'].get(key, 0) <= limit for key, limit in budgets.items())


def gate(rows, arm, freeze, budgets):
    base_valid = all(row['runs']['cpu_first']['complete'] and within_caps(row['runs']['cpu_first'], budgets)
                     for row in rows)
    if not base_valid:
        return {'decision': 'NOT_EVALUATED', 'reason': 'reference incomplete or outside budget'}
    comparisons = []
    for row in rows:
        candidate = row['runs'][arm]
        comparison = {'regime': row['regime'], 'reference': row['runs']['cpu_first'], 'guarded': candidate}
        if 'without_outage' in row:
            comparison['guarded_without_outage'] = row['without_outage'][arm]
        comparisons.append(comparison)
    candidate_runs = [result for row in comparisons for key, result in row.items() if key.startswith('guarded')]
    if any(not result['complete'] for result in candidate_runs):
        return {'decision': 'FAIL', 'reason': 'candidate did not complete the workload'}
    result = compare(comparisons, freeze)
    result['within_caps_all_runs'] = all(within_caps(run, budgets) for run in candidate_runs)
    if not result['within_caps_all_runs']:
        result['decision'] = 'FAIL'
    return result


def gpu_latencies(rows, arm):
    return np.asarray([[request['seconds'] for request in row['runs'][arm]['requests'].values()
                        if request['gpu_eligible']] for row in rows])


def ablation(rows):
    if not all(row['runs'][arm]['complete'] for row in rows for arm in ('no_priority', 'full')):
        return None
    no_priority = gpu_latencies(rows, 'no_priority')
    full = gpu_latencies(rows, 'full')
    draws = np.random.default_rng(261207).integers(len(rows), size=(2000, len(rows)))
    bootstrapped = [np.percentile(latencies[draws].reshape(len(draws), -1), 99, axis=1, method='linear')
                    for latencies in (no_priority, full)]
    return {
        'no_priority_minus_full_gpu_p99_s': float(np.percentile(no_priority, 99, method='linear')
                                                  - np.percentile(full, 99, method='linear')),
        'interval_95_s': np.percentile(bootstrapped[0] - bootstrapped[1], [2.5, 97.5], method='linear').tolist(),
        'bootstrap_seed': 261207,
        'bootstrap_draws': len(draws),
    }


def choice(gates, gain, threshold):
    statuses = [gates[arm]['decision'] for arm in ('no_priority', 'full')]
    if 'NOT_EVALUATED' in statuses:
        return 'NOT_EVALUATED'
    if statuses == ['PASS', 'FAIL']:
        return 'no_priority'
    if statuses == ['FAIL', 'PASS']:
        return 'full'
    if statuses == ['FAIL', 'FAIL']:
        return 'neither_passed'
    low, high = gain['interval_95_s']
    if gain['no_priority_minus_full_gpu_p99_s'] >= threshold and low > 0:
        return 'full'
    if high < threshold:
        return 'no_priority'
    return 'insufficient_evidence'


def wait_summary(runs):
    if any(not run['complete'] for run in runs):
        return None
    phase_waits = {phase: [] for phase in ('cpu', 'prepare', 'upload', 'gpu', 'download', 'publish')}
    eligible_total = eligible_waiting = 0
    for run in runs:
        eligible = {key for key, result in run['requests'].items() if result['gpu_eligible']}
        waiting = set()
        eligible_total += len(eligible)
        for group in run['groups'].values():
            if group['request'] in eligible:
                for phase, seconds in group['phase_wait_s'].items():
                    phase_waits[phase].append(seconds)
                    if seconds > 0:
                        waiting.add(group['request'])
        eligible_waiting += len(waiting)
    return {
        'gpu_eligible_requests': eligible_total,
        'gpu_eligible_requests_waiting': eligible_waiting,
        'waiting_fraction': eligible_waiting / eligible_total,
        'phase_group_waits': {
            phase: {'groups': len(waits), 'waiting': sum(wait > 0 for wait in waits),
                    'p95_s': float(np.percentile(waits, 95, method='linear')) if waits else None}
            for phase, waits in phase_waits.items()
        },
    }


def compress(episodes, freeze):
    normal, burst = (freeze['holdout'][regime] for regime in ('normal', 'burst'))
    factors = {False: burst['cpu_spacing'] / normal['cpu_spacing'],
               True: burst['gpu_spacing'] / normal['gpu_spacing']}
    return [{**episode, 'requests': sorted(
        ([key, time * factors[eligible], source, request, eligible]
         for key, time, source, request, eligible in episode['requests']),
        key=lambda request: (request[1], request[0]),
    )} for episode in episodes]


def routing_changes(rows, nominal):
    for row, original in zip(rows, nominal, strict=True):
        for arm, run in row['runs'].items():
            before = original['runs'][arm]
            if run['complete'] and before['complete']:
                affected = {group['request'] for key, group in run['groups'].items()
                            if group['route'] != before['groups'][key]['route']}
                run['requests_rerouted_by_cap'] = sorted(affected)


def stress(episodes, rows, freeze, fixture, protocol):
    nominal_rows = [row for row in rows if row['regime'] == 'burst']
    nominal_episodes = [episode for episode in episodes if episode['regime'] == 'burst']
    cells = {}
    manifests = {}
    tight = next(memory for memory in protocol['matrix']['memory'] if memory['name'] == 'tight')
    tight_staging = tight['host_mib'] * protocol['staging']['host_percent'] // 100
    nominal_staging = freeze['service']['staging_mib']
    for cadence, workload in [('original', nominal_episodes), ('compressed', compress(nominal_episodes, freeze))]:
        nominal = nominal_rows
        for staging in (nominal_staging, tight_staging):
            name = f'{cadence}-{staging}mib'
            cell = nominal_rows if cadence == 'original' and staging == nominal_staging else run_episodes(
                workload, freeze, fixture, protocol, staging,
            )
            if staging == nominal_staging:
                nominal = cell
            routing_changes(cell, nominal)
            budgets = caps(protocol, freeze, staging)
            arm_stats = {}
            for arm in ARMS:
                runs = [row['runs'][arm] for row in cell]
                complete = all(run['complete'] for run in runs)
                arm_stats[arm] = {
                    'complete': complete,
                    'within_caps': all(within_caps(run, budgets) for run in runs),
                    'queues_with_route_comparison': sum('requests_rerouted_by_cap' in run for run in runs),
                    'requests_rerouted_by_cap': sum(len(run.get('requests_rerouted_by_cap', ())) for run in runs),
                    'metrics': summarize(runs, freeze['thresholds']) if complete else None,
                    'waits': wait_summary(runs),
                }
            cells[name] = {'budgets': budgets, 'arms': arm_stats, 'rows': cell}
            manifests[name] = workload
    return cells, manifests


def trial(episodes, freeze, fixture, protocol, open_workload):
    staging = freeze['service']['staging_mib']
    rows = run_episodes(episodes, freeze, fixture, protocol, staging)
    budgets = caps(protocol, freeze, staging)
    gates = {arm: gate(rows, arm, freeze, budgets) for arm in ('no_priority', 'full')}
    burst = [row for row in rows if row['regime'] == 'burst']
    baseline = [row['runs']['cpu_first'] for row in burst]
    waits = wait_summary(baseline)
    if waits is not None:
        waits['gpu_delivery_p99_s'] = summarize(baseline, freeze['thresholds'])['gpu_p99']
    gain = ablation(burst)
    cells, cases = stress(episodes, rows, freeze, fixture, protocol)
    reason = 'suitable' if waits and waits['gpu_eligible_requests_waiting'] else 'no_gpu_queue_wait'
    parity_issue = parity(rows, episodes, freeze, fixture, protocol) if open_workload else None
    if parity_issue:
        gates = {arm: {'decision': 'NOT_EVALUATED', 'reason': parity_issue} for arm in gates}
    result = {
        'budgets': budgets,
        'base_burst_waits': waits,
        'queue_wait_evidence': reason if waits is not None else 'reference_incomplete',
        'decisions_vs_cpu_first': gates,
        'ablation': gain,
        'observed_choice': choice(gates, gain, freeze['thresholds']['min_burst_gpu_p99_gain_seconds']),
        'open_workload_parity': not parity_issue if open_workload else None,
        'open_workload_parity_issue': parity_issue,
        'episodes': rows,
        'stress': cells,
    }
    return result, cases


def render(metadata, results):
    stage = 'ชุดพัฒนา' if metadata['stage'] == 'development' else 'ชุดยืนยัน'
    lines = [f'# ค้ำคิว · Mosaic ในแบบจำลอง · {stage}', '',
             f'[เกณฑ์ล่วงหน้า #52]({PROTOCOL}) · โค้ด `{metadata.get("checkout_commit", "ไม่ทราบ")}`',
             f'แฮชบัญชีคิว `{metadata["queue_manifests_sha256"]}`', '']
    if results.get('decision') == 'NOT_EVALUATED':
        return '\n'.join([*lines, 'ยังประเมินไม่ได้', '', results['reason'], ''])

    names = {'cpu_first': 'CPU-first', 'no_priority': 'ปิดสิทธิ์แซง', 'full': 'เต็มกฎ'}
    for label, data in results.items():
        lines.extend([f'## {label}', '', '| วิธีค้ำคิว | ผลตาม #46 | P99 กลุ่ม GPU ช่วงกระชาก วินาที | CPU ล้วนพลาดเส้นตาย ปกติ/กระชาก |',
                      '| --- | --- | ---: | ---: |'])
        for arm, gate_result in data['decisions_vs_cpu_first'].items():
            if 'nominal' in gate_result:
                metrics = [gate_result['nominal'][regime]['metrics']['guarded'] for regime in ('normal', 'burst')]
                misses = ' / '.join(str(item['cpu_deadline_misses']) for item in metrics)
                lines.append(f'| {names[arm]} | {gate_result["decision"]} | {metrics[1]["gpu_p99"]:.3f} | {misses} |')
            else:
                lines.append(f'| {names[arm]} | {gate_result["decision"]} | — | — |')
        lines.append('')
        for arm, gate_result in data['decisions_vs_cpu_first'].items():
            faulty = [f'{regime}.{key}' for regime, values in gate_result.get('nominal', {}).items()
                      for key, passed in values['checks'].items() if not passed]
            faulty.extend(f'fault.{key}' for key, passed in gate_result.get('fault', {}).get('checks', {}).items()
                          if not passed)
            if gate_result.get('within_caps_all_runs') is False:
                faulty.append('resource_caps')
            reason = gate_result.get('reason') or ', '.join(faulty)
            if reason:
                lines.append(f'- {names[arm]} · {reason}')
        waits = data['base_burst_waits']
        if waits:
            lines.append(f'- CPU-first ช่วงกระชากมีงานกลุ่ม GPU ที่รอ {waits["gpu_eligible_requests_waiting"]}/'
                         f'{waits["gpu_eligible_requests"]} คำขอ · P99 ส่งมอบ {waits["gpu_delivery_p99_s"]:.3f} วินาที')
        gain = data['ablation']
        if gain:
            low, high = gain['interval_95_s']
            lines.append(f'- ส่วนต่าง P99 ปิดสิทธิ์แซง − เต็มกฎ {gain["no_priority_minus_full_gpu_p99_s"]:.3f}'
                         f' วินาที · ช่วง 95% [{low:.3f}, {high:.3f}]')
        selected = data['observed_choice']
        choices = {**names, 'NOT_EVALUATED': 'ยังประเมินไม่ได้', 'neither_passed': 'ทั้งสองวิธีไม่ผ่าน',
                   'insufficient_evidence': 'หลักฐานยังไม่พอเลือก'}
        lines.extend([f'- ตัวเลือกตามผล{stage}นี้ · {choices[selected]}', '',
                      '| จังหวะ / RAM พัก | วิธี | P99 กลุ่ม GPU วินาที | CPU ล้วนพลาดเส้นตาย | คำขอเปลี่ยนเส้นทางเมื่อบีบพื้นที่ |',
                      '| --- | --- | ---: | ---: | ---: |'])
        for key, cell in data['stress'].items():
            for arm, stats in cell['arms'].items():
                metrics = stats['metrics']
                if metrics:
                    lines.append(f'| {key} | {names[arm]} | {metrics["gpu_p99"]:.3f} '
                                 f'| {metrics["cpu_deadline_misses"]} | {stats["requests_rerouted_by_cap"]} |')
                else:
                    lines.append(f'| {key} | {names[arm]} | — | — | — |')
        lines.append('')
    return '\n'.join(lines)


def write_evidence(output, metadata, plans, results):
    output.mkdir(parents=True, exist_ok=False)
    (output / 'queue-manifests.json').write_bytes(prior.canonical_json(plans))
    metadata['queue_manifests_sha256'] = digest(output / 'queue-manifests.json')
    evidence = {'protocol': PROTOCOL, 'simulation': True, 'metadata': metadata, 'results': results}
    (output / 'result.json').write_text(json.dumps(evidence, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    (output / 'report.md').write_text(render(metadata, results), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seed-pack', type=Path)
    parser.add_argument('--seed-sha256')
    parser.add_argument('--expected-commit')
    args = parser.parse_args()
    provided = [args.seed_pack is not None, args.seed_sha256 is not None, args.expected_commit is not None]
    if any(provided) and not all(provided):
        parser.error('Supply the seed pack, its published SHA-256 and the frozen commit together')
    if args.output.exists():
        parser.error('Output directory already exists')
    metadata = {'command': shlex.join([sys.executable, *sys.argv]),
                'stage': 'confirmation' if all(provided) else 'development'}
    try:
        metadata.update(input_metadata())
        freeze, fixture = load_inputs()
        protocol = json.loads((UPSTREAM / 'protocol.json').read_text(encoding='utf-8'))
        historical = json.loads((HERE / 'holdout.json').read_text(encoding='utf-8'))
        if historical != materialize(freeze, fixture):
            raise ValueError('Published historical queues do not match the frozen generator')
    except (ValueError, OSError) as exc:
        write_evidence(args.output, metadata, {}, {'decision': 'NOT_EVALUATED', 'reason': str(exc)})
        parser.exit(2, f'NOT_EVALUATED: {exc}\n')
    if all(provided):
        try:
            seeds = read_pack(args.seed_pack, args.seed_sha256, args.expected_commit, freeze)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        metadata.update(seed_pack=seeds, seed_commitment_sha256=args.seed_sha256)
        plans = {PACK_LABEL: prior.plan(freeze, fixture, seeds)}
    else:
        metadata['development_seeds'] = prior.PUBLIC_SEEDS
        plans = {'historical-28': historical, 'public-development-56': prior.plan(freeze, fixture, prior.PUBLIC_SEEDS)}
    results = {}
    for label, plan in plans.items():
        result, cases = trial(plan['episodes'], freeze, fixture, protocol, open_workload=not all(provided))
        results[label] = result
        plan['stress'] = cases
        decisions = result['decisions_vs_cpu_first']
        print(f"{label}: no priority {decisions['no_priority']['decision']}, full {decisions['full']['decision']}, "
              f"observed choice {result['observed_choice']}")
    write_evidence(args.output, metadata, plans, results)
    return 2 if any(value['open_workload_parity_issue'] for value in results.values()) else 0


if __name__ == '__main__':
    raise SystemExit(main())
