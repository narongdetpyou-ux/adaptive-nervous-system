"""Issue #54 development replay. Only the two previously public plans are accepted."""

import argparse
from dataclasses import asdict
import gzip
import json
from pathlib import Path
import shlex
import sys

import buffer_gate_trial as prior
import khamq_mosaic_trial as mosaic
from evaluate import summarize
from khamq_switch import CONFIGS, Switch
from workload import HERE, UPSTREAM, digest, fit, load_inputs, materialize, split

PROTOCOL = 'https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/54'
BASE = '24ed93b786057978a0c86ccb0f05ec08e6e5a55d'
PINNED = {
    'khamq_mosaic_policies.py': '3541c734e5ec3e1c227e691b72d72015ebf3c9eed12d8a9fff035772ee6df821',
    'khamq_mosaic_trial.py': 'f9511ca81d9ff2b9d84d2c103f62160c72a4b853fa5b0f8a6b662165a7b53896',
    'buffer_gate_trial.py': 'd4fcbdd24e669bb910dc478288d963d57c42fd846d54348ded0d89c065e598f9',
    'evaluate.py': 'b4dc2f2795dcfab0d4732057de38cda40b019c1054526bce6c9f144e5f095f25',
}
DEVELOPMENT = ('historical-28', 'public-development-56')


def metadata():
    data = mosaic.input_metadata()
    root = Path(mosaic.git('rev-parse', '--show-toplevel'))
    for name in (*PINNED, 'khamq_switch.py', 'khamq_switch_trial.py'):
        path = HERE / name
        value = digest(path)
        if name in PINNED and value != PINNED[name]:
            raise ValueError(f'Pinned source differs from #53: {name}')
        data['source_sha256'][path.relative_to(root).as_posix()] = value
    data['trial_sources_dirty'] = bool(mosaic.git('status', '--porcelain', '--untracked-files=all'))
    return {**data, 'baseline_commit': BASE, 'development_seeds': prior.PUBLIC_SEEDS,
            'settings': {name: asdict(config) for name, config in CONFIGS.items()},
            'command': shlex.join([sys.executable, *sys.argv])}


def simulate(model):
    try:
        result = model.run()
        eligibility = {key: row['gpu_eligible'] for key, row in result['requests'].items()}
        if (eligibility != model.parts.eligible or
                result['correct_simulated_products'] != sum(map(len, model.parts.product_tokens.values()))):
            raise RuntimeError('Input and simulated output accounting differ')
        result['complete'] = True
    except (RuntimeError, ValueError) as exc:
        result = {'complete': False, 'error': str(exc), 'peaks': dict(model.high)}
    return {**result, 'groups': model.group_results(), 'permissions': model.decisions}


def run_queues(episodes, freeze, fixture, protocol, staging):
    # Keep all three #53 comparators as-is. Add the adaptive variants to
    # exactly the same rows, including matched no-outage controls.
    rows = mosaic.run_episodes(episodes, freeze, fixture, protocol, staging)
    sources = {block['id']: block for block in fixture['blocks']}
    profile = fit(fixture)
    for episode, row in zip(episodes, rows, strict=True):
        parts = split(episode['requests'], sources)
        for name in CONFIGS:
            for key in ('runs', 'without_outage'):
                if key in row:
                    outage = episode['outage'] if key == 'runs' else None
                    model = Switch(protocol, freeze, parts, profile, outage, staging_mib=staging, config=name)
                    row[key][name] = simulate(model)
    return rows


def paired_metrics(rows, freeze, budgets):
    stats = {}
    for arm in (*mosaic.ARMS, *CONFIGS):
        runs = [row['runs'][arm] for row in rows]
        complete = all(run['complete'] for run in runs)
        stats[arm] = {
            'complete': complete,
            'within_caps': all(mosaic.within_caps(run, budgets) for run in runs),
            'metrics': summarize(runs, freeze['thresholds']) if complete else None,
            'waits': mosaic.wait_summary(runs),
            'rerouted_by_cap': (sum(len(run['requests_rerouted_by_cap']) for run in runs)
                                if all('requests_rerouted_by_cap' in run for run in runs) else None),
        }
    for name in CONFIGS:
        variant = stats[name]
        variant['paired'] = {}
        for arm in mosaic.ARMS:
            base = stats[arm]
            ref, candidate = base['metrics'], variant['metrics']
            if not ref or not candidate or not base['within_caps']:
                variant['paired'][arm] = None
                continue
            variant['paired'][arm] = {
                'gpu_p99_gain': ref['gpu_p99'] - candidate['gpu_p99'],
                'cpu_p95_change': candidate['cpu_p95'] - ref['cpu_p95'],
                'gpu_on_time_change': candidate['gpu_on_time'] - ref['gpu_on_time'],
                'cpu_cost_fraction': candidate['cpu_seconds_per_image'] / ref['cpu_seconds_per_image'] - 1,
            }
    return stats


def score(rows, freeze, protocol, parity_error):
    budgets = mosaic.caps(protocol, freeze, freeze['service']['staging_mib'])
    gates = {}
    for arm in ('no_priority', 'full', *CONFIGS):
        gate = (mosaic.gate(rows, arm, freeze, budgets) if not parity_error else
                {'decision': 'NOT_EVALUATED', 'reason': parity_error})
        if all(row['runs'][arm]['complete'] for row in rows):
            gate['priority_starts'] = sum(row['runs'][arm]['priority_preparations'] for row in rows)
        gates[arm] = gate
    by_regime = {regime: paired_metrics([r for r in rows if r['regime'] == regime], freeze, budgets)
                 for regime in prior.REGIME_COUNTS}
    return {'budgets': budgets, 'gates': gates, 'by_regime': by_regime, 'parity_error': parity_error}


def select(scores):
    ranking = []
    for name in CONFIGS:
        gates = [scores[label]['gates'][name] for label in DEVELOPMENT]
        if any(gate['decision'] == 'NOT_EVALUATED' for gate in gates):
            return {'decision': 'NOT_EVALUATED', 'selected': None}
        if all(gate['decision'] == 'PASS' for gate in gates):
            gains = [gate['nominal']['burst']['differences']['gpu_p99_gain'] for gate in gates]
            ranking.append({'name': name, 'min_gain_s': min(gains),
                            'priority_starts': sum(gate['priority_starts'] for gate in gates)})
    ranking.sort(key=lambda item: (-item['min_gain_s'], item['priority_starts'], item['name']))
    return {'decision': 'PASS' if ranking else 'FAIL', 'eligible': ranking,
            'selected': ranking[0]['name'] if ranking else None}


def explore(plan, rows, freeze, fixture, protocol):
    burst = [episode for episode in plan['episodes'] if episode['regime'] == 'burst']
    nominal = freeze['service']['staging_mib']
    tight = next(memory for memory in protocol['matrix']['memory'] if memory['name'] == 'tight')
    reduced = tight['host_mib'] * protocol['staging']['host_percent'] // 100
    cells, traces = {}, {}
    plan['compressed_burst'] = mosaic.compress(burst, freeze)
    for cadence, episodes in [('original', burst), ('compressed', plan['compressed_burst'])]:
        for staging in (nominal, reduced):
            label = f'{cadence}-{staging}mib'
            if cadence == 'original' and staging == nominal:
                cell = [row for row in rows if row['regime'] == 'burst']
            else:
                cell = run_queues(episodes, freeze, fixture, protocol, staging)
                traces[label] = cell
            if staging == nominal:
                reference = cell
            mosaic.routing_changes(cell, reference)
            budgets = mosaic.caps(protocol, freeze, staging)
            cells[label] = {'budgets': budgets, 'arms': paired_metrics(cell, freeze, budgets)}
    return cells, traces


def failed(gate):
    if 'reason' in gate:
        return gate['reason']
    failures = [f'{regime}.{key}' for regime, section in (*gate['nominal'].items(), ('fault', gate['fault']))
                for key, passed in section['checks'].items() if not passed]
    if not gate['within_caps_all_runs']:
        failures.append('resource_caps')
    return ', '.join(failures) or '—'


def render(record):
    selection = record['selection']
    lines = ['# ค้ำคิว · สลับสิทธิ์แซงในแบบจำลอง · ชุดพัฒนา',
             '', f'[กติกา #54]({PROTOCOL}) · `{record["metadata"]["checkout_commit"]}`',
             '', f'คัดรุ่น **{selection["decision"]}** · '
             f'{selection["selected"] or "ยังไม่มีรุ่นเข้ายืนยัน"} · ชุดยืนยันใหม่ **NOT EVALUATED**', '']
    for label, data in record['results'].items():
        stats = data['by_regime']['burst']
        waits = stats['cpu_first']['waits']
        lines.extend([f'## {label}', ''])
        if waits:
            lines.extend([f'กลุ่ม GPU ที่รอใน CPU-first {waits["gpu_eligible_requests_waiting"]}'
                          f'/{waits["gpu_eligible_requests"]} คำขอ', ''])
        lines.extend(['| วิธี | GPU P99 กระชาก (s) | CPU P95 กระชาก (s) | แซงทุกช่วง | ผล | ข้อที่ตก |',
                      '| --- | ---: | ---: | ---: | --- | --- |'])
        for arm, info in stats.items():
            metrics = info['metrics']
            timing = f'{metrics["gpu_p99"]:.6f} | {metrics["cpu_p95"]:.6f}' if metrics else '— | —'
            gate = data['gates'].get(arm)
            if gate:
                starts = gate.get('priority_starts', '—')
                if arm in CONFIGS and starts == 0:
                    starts = '0 (ยังไม่พบการใช้สวิตช์)'
                outcome = f'{starts} | {gate["decision"]} | {failed(gate)}'
            else:
                outcome = '0 | ตัวอ้างอิง | —' if metrics and info['within_caps'] else '— | ใช้เทียบไม่ได้ | —'
            lines.append(f'| {arm} | {timing} | {outcome} |')
        lines.extend(['', '### สำรวจช่วงกระชาก · จำนวนงาน CPU เกิน 8 วินาที แยกจากการคัดรุ่น', '',
                      '| วิธี | เดิม 64 MiB | เดิม 32 MiB | เร่ง 64 MiB | เร่ง 32 MiB |',
                      '| --- | ---: | ---: | ---: | ---: |'])
        for arm in stats:
            metrics = [cell['arms'][arm]['metrics'] for cell in data['exploration'].values()]
            misses = [str(item['cpu_deadline_misses']) if item else '—' for item in metrics]
            lines.append(f'| {arm} | ' + ' | '.join(misses) + ' |')
        lines.append('')
    return '\n'.join(lines)


def replay(output):
    data = metadata()
    freeze, fixture = load_inputs()
    protocol = json.loads((UPSTREAM / 'protocol.json').read_text())
    historical = json.loads((HERE / 'holdout.json').read_text())
    if historical != materialize(freeze, fixture):
        raise ValueError('Historical public queues differ from frozen generator')
    plans = {DEVELOPMENT[0]: historical, DEVELOPMENT[1]: prior.plan(freeze, fixture, prior.PUBLIC_SEEDS)}
    results, traces = {}, {}
    for label, plan in plans.items():
        episodes = plan['episodes']
        rows = run_queues(episodes, freeze, fixture, protocol, freeze['service']['staging_mib'])
        parity_error = mosaic.parity(rows, episodes, freeze, fixture, protocol)
        results[label] = score(rows, freeze, protocol, parity_error)
        traces[label] = {'nominal': rows}
    selection = select(results)
    for label, plan in plans.items():
        cells, extra = explore(plan, traces[label]['nominal'], freeze, fixture, protocol)
        results[label]['exploration'] = cells
        traces[label]['exploration'] = extra

    manifests = output / 'queue-manifests.json'
    manifests.write_bytes(prior.canonical_json(plans))
    trace = output / 'requests.json.gz'
    with gzip.GzipFile(trace, 'wb', compresslevel=3, mtime=0) as stream:
        stream.write(json.dumps(traces, separators=(',', ':'), allow_nan=False).encode())
    data.update(queue_manifests_sha256=digest(manifests), requests_sha256=digest(trace))
    return {'protocol': PROTOCOL, 'stage': 'development', 'simulation': True, 'metadata': data,
            'selection': selection, 'confirmation': 'NOT_EVALUATED', 'results': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    output = parser.parse_args().output
    if output.exists():
        parser.error('Output directory already exists')
    output.mkdir(parents=True)
    try:
        record = replay(output)
    except (ValueError, OSError) as exc:
        record = {'protocol': PROTOCOL, 'selection': {'decision': 'NOT_EVALUATED'}, 'reason': str(exc)}
        report = f'NOT_EVALUATED · {exc}\n'
    else:
        report = render(record)
    (output / 'result.json').write_text(json.dumps(record, indent=2, allow_nan=False) + '\n')
    (output / 'report.md').write_text(report)
    print(report)
    return 2 if record['selection']['decision'] == 'NOT_EVALUATED' else 0


if __name__ == '__main__':
    raise SystemExit(main())
