"""Two separate #59 probes on the public Mosaic development queues."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shlex
import sys
import zlib

import cpu_remaining_audit as audit
import khamq_mosaic_trial as mosaic
import khamq_switch_trial as trial
from buffer_gate_trial import REGIME_COUNTS, canonical_json
from cpu_remaining_audit import ARM, require
from evaluate import summarize
from khamq_mosaic_policies import CpuFirst, NoPriority
from khamq_repeat import Anchored, NoRepeat, RecordedFull
from khamq_switch import Switch
from workload import UPSTREAM, digest, fit, load_inputs, split

PLAN = 'https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/59'
BASE = '00b0f4e79b6593fe046975913afb7698947d68ee'
AUDIT_HASH = '92cf6a7230608f5e0c5977fee1d117c3897c0978b9772aa151643008a8a6eb53'
EVENT_HASH = '111e378d64080d51932591405a4191f11fe98d358a61eb1e8682df6d8194a624'
ARMS = {'cpu_first': CpuFirst, 'no_priority': NoPriority, 'full': RecordedFull, ARM: Switch,
        'no_repeat': NoRepeat}
CLASSES = ('immediate', 'prepare', 'publish_only', 'publish_then_repeat')


def references(folder, cpu_folder):
    require(digest(Path(audit.__file__)) == AUDIT_HASH, 'CPU audit source differs from #58')
    queues, records = audit.read_reference(folder)
    with gzip.open(cpu_folder / 'episodes.json.gz') as stream:
        events = json.load(stream)
    require(sha256(canonical_json(events)).hexdigest() == EVENT_HASH, 'Event archive differs from #58')
    require(list(audit.collect(queues, records)) == events, '#55 replay or #58 anchors differ')
    return queues, {(row['set'], row['id']): row for row in events}


class PhaseLog:
    """Use only starts and observed finishes for retrospective comparisons."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.log = []
        self.running = {}

    def start(self, phase, work):
        super().start(phase, work)
        event = {'phase': phase, 'group': work.job.id, 'start_s': self.now}
        self.running[work.job.id] = event
        self.log.append(event)

    def finish(self, work):
        self.running.pop(work.job.id)['end_s'] = self.now
        super().finish(work)


MODELS = {name: type('Logged' + cls.__name__, (PhaseLog, cls), {})
          for name, cls in {**ARMS, 'anchored': Anchored}.items()}


def simulate(name, args, outage, staging, **kwargs):
    if name == ARM:
        kwargs['config'] = ARM
    model = MODELS[name](*args, outage, staging_mib=staging, **kwargs)
    result = model.run()
    require({key: r['gpu_eligible'] for key, r in result['requests'].items()} == model.parts.eligible,
            'Request accounting differs')
    phases = model.log
    gpu = [p for p in phases if p['phase'] == 'gpu']
    result.update(groups=model.group_results(), complete=True, phases=phases,
                  gpu_gap_s=sum(b['start_s'] - a['end_s'] for a, b in zip(gpu, gpu[1:])))
    if isinstance(model, RecordedFull):
        require(not model.pending and not model.protected, 'Unresolved CPU protection or preparation')
        require(sum(p['started'] for p in model.permissions) == result['priority_preparations'],
                'Priority counts differ')
        result['permissions'] = model.permissions
        result['vetoes'] = sum(p['reason'] == 'repeat_denied' for p in model.permissions)
        if name == 'anchored':
            require(model.matched, 'Original full overtake was not reached')
        if name == 'no_repeat':
            heads = [p['head'] for p in model.permissions if p['started']]
            require(len(set(heads)) == len(heads), 'Repeated priority start above same CPU group')
    if name == ARM:
        result['permissions'] = model.decisions
    return result


def check_prefix(full, changed):
    veto = next((p for p in changed['permissions'] if p['reason'] == 'repeat_denied'), None)
    if not veto:
        require(full == changed, 'Unchanged policy path differs without a veto')
        return None
    index = veto['index']
    require(full['phases'][:index] == changed['phases'][:index], 'Start sequence changed before veto')
    event = full['phases'][index]
    require((event['phase'], event['start_s'], event['group']) == ('prepare', veto['at_s'], veto['feeder']),
            'Veto did not correspond to a full priority start')
    require(any(p['started'] and p['index'] == index and p['head'] == veto['head']
                for p in full['permissions']), 'Wrong full CPU head at veto')
    return veto


def cpu_phase(run, group):
    return next(p for p in run['phases'] if p['phase'] == 'cpu' and p['group'] == group)


def release(run, index, slots):
    phases = run['phases']
    at = phases[index]['start_s']
    ends = [p['end_s'] for p in phases[:index+1] if p['phase'] in ('cpu', 'prepare', 'publish')
            and p['end_s'] > at]
    return at if len(ends) < slots else min(ends)


def head_pair(full, changed, anchor, slots):
    index, group = anchor['index'], anchor['head']
    request = full['groups'][group]['request']
    require(full['phases'][:index+1] == changed['phases'][:index+1], 'Original reservation changed')
    returned = release(full, index, slots)
    require(returned == release(changed, index, slots), 'Different first CPU release')
    left, right = cpu_phase(full, group), cpu_phase(changed, group)
    repeats = [p for p in full['permissions'] if p['index'] > index and p['head'] == group and p['started']]
    next_event = next(p for p in full['phases'][index+1:]
                      if p['phase'] in ('cpu', 'prepare', 'publish') and p['start_s'] == returned)
    category = {'cpu': 'immediate', 'prepare': 'prepare',
                'publish': 'publish_then_repeat' if repeats else 'publish_only'}[next_event['phase']]
    before, after = left['start_s'] - returned, right['start_s'] - returned
    require(min(before, after) >= 0, 'CPU started before the first available slot')
    return {'group': group, 'request': request, 'index': index, 'release_s': returned,
            'class': category, 'full_repeats': len(repeats), 'full_wait_s': before,
            'treatment_wait_s': after, 'wait_gain_s': before - after,
            'start_gain_s': left['start_s'] - right['start_s'], 'end_gain_s': left['end_s'] - right['end_s'],
            'delivery_gain_s': full['requests'][request]['seconds'] - changed['requests'][request]['seconds']}


def comparison(full, changed, slots, anchor=None):
    veto = check_prefix(full, changed)
    pair = None
    if anchor is not None:
        pair = head_pair(full, changed, anchor, slots)
        require(pair['full_wait_s'] == anchor['after_free_s'], 'Original #58 wait changed')
        require(bool(pair['full_repeats']) == bool(veto), 'Anchored control mismatch')
        require(all(p['index'] > anchor['index'] and p['head'] == anchor['head']
                    for p in changed['permissions'] if p['reason'] == 'repeat_denied'), 'Off-anchor veto')
    elif veto:
        # Retrospective pairing only. The whole-queue scheduler has no anchor.
        initial = next(p for p in full['permissions'] if p['head'] == veto['head'] and p['started'])
        pair = head_pair(full, changed, initial, slots)
    return {'head': pair, 'first_veto': veto, 'gpu_gap_gain_s': full['gpu_gap_s'] - changed['gpu_gap_s'],
            'request_gain_s': {k: v['seconds'] - changed['requests'][k]['seconds']
                               for k, v in full['requests'].items()}}


def simulate_rows(episodes, freeze, fixture, protocol, staging, original=None):
    sources = {block['id']: block for block in fixture['blocks']}
    profile = fit(fixture)
    rows = []
    for ep in episodes:
        args = (protocol, freeze, split(ep['requests'], sources), profile)
        runs = {arm: simulate(arm, args, ep['outage'], staging) for arm in ARMS}
        row = {'id': ep['id'], 'regime': ep['regime'], 'runs': runs}
        slots = protocol['resources']['cpu_slots']
        row['whole'] = comparison(runs['full'], runs['no_repeat'], slots)
        if ep['outage']:
            row['without_outage'] = {arm: simulate(arm, args, None, staging)
                                     for arm in ARMS if arm != 'cpu_first'}
        if original is not None:
            old = original[ep['id']]
            for arm in ('full', ARM):
                require(all(runs[arm][k] == old[arm][k] for k in ('requests', 'phases', 'gpu_gap_s')),
                        'Nominal comparison differs from #58')
            row['anchored'] = None
            if old['first']:
                probe = simulate('anchored', args, ep['outage'], staging, anchor=old['first'])
                row['anchored'] = comparison(runs['full'], probe, slots, old['first'])
                row['anchored']['run'] = probe
        rows.append(row)
    return rows


def changes(values):
    return {'faster': sum(v > 0 for v in values), 'same': values.count(0),
            'slower': sum(v < 0 for v in values), 'sum_s': sum(values) if values else None}


def head_summary(pairs):
    return {'heads': len(pairs), 'full_repeats': sum(h['full_repeats'] for h in pairs),
            'still_waiting': sum(h['treatment_wait_s'] > 0 for h in pairs),
            'full_wait_s': sum(h['full_wait_s'] for h in pairs) if pairs else None,
            'treatment_wait_s': sum(h['treatment_wait_s'] for h in pairs) if pairs else None,
            **{key: changes([h[key] for h in pairs]) for key in
               ('wait_gain_s', 'start_gain_s', 'end_gain_s', 'delivery_gain_s')}}


def paired_summary(rows, mode):
    included = [r for r in rows if r[mode] is not None]
    full = [r['runs']['full'] for r in included]
    runs = [r['anchored']['run'] if mode == 'anchored' else r['runs']['no_repeat'] for r in included]
    pairs = [r[mode]['head'] for r in included if r[mode]['head']]
    result = {
        'compared_queues': len(included), 'queues_with_veto': sum(bool(run['vetoes']) for run in runs),
        'vetoes': sum(run['vetoes'] for run in runs),
        'full_priority_starts': sum(run['priority_preparations'] for run in full),
        'priority_starts': sum(run['priority_preparations'] for run in runs),
        'heads': head_summary(pairs),
        'by_full_event': {kind: head_summary([h for h in pairs if h['class'] == kind]) for kind in CLASSES},
        'gpu_gap_gain_s': changes([r[mode]['gpu_gap_gain_s'] for r in included]),
    }
    for eligible, tag in [(False, 'cpu'), (True, 'gpu')]:
        result[tag + '_delivery_gain_s'] = changes([
            r[mode]['request_gain_s'][key] for r in included
            for key, req in r['runs']['full']['requests'].items() if req['gpu_eligible'] == eligible])
    return result


def stats(rows, freeze, budgets):
    arms = {}
    for arm in ARMS:
        runs = [row['runs'][arm] for row in rows]
        arms[arm] = {'metrics': summarize(runs, freeze['thresholds']),
                     'within_caps': all(mosaic.within_caps(run, budgets) for run in runs),
                     'gpu_gap_total_s': sum(run['gpu_gap_s'] for run in runs),
                     'waits': mosaic.wait_summary(runs),
                     'rerouted': sum(len(r['requests_rerouted_by_cap']) for r in runs)
                     if all('requests_rerouted_by_cap' in r for r in runs) else None}
    return arms


def evaluate(plan, original, freeze, fixture, protocol):
    rows = simulate_rows(plan['episodes'], freeze, fixture, protocol, 64, original)
    budgets = mosaic.caps(protocol, freeze, 64)
    gates = {arm: mosaic.gate(rows, arm, freeze, budgets) for arm in ARMS if arm != 'cpu_first'}
    data = {'gates': gates, 'budgets': budgets, 'regimes': {}, 'exploration': {}}
    for regime in REGIME_COUNTS:
        group = [row for row in rows if row['regime'] == regime]
        data['regimes'][regime] = {'queues': len(group), 'arms': stats(group, freeze, budgets),
                                   'anchored': paired_summary(group, 'anchored'),
                                   'whole': paired_summary(group, 'whole')}
    burst = [ep for ep in plan['episodes'] if ep['regime'] == 'burst']
    require(plan['compressed_burst'] == mosaic.compress(burst, freeze), 'Cadence differs from #52')
    evidence = {'nominal': rows, 'exploration': {}}
    for cadence, episodes in [('original', burst), ('compressed', plan['compressed_burst'])]:
        for staging in (64, 32):
            key = f'{cadence}-{staging}mib'
            if key == 'original-64mib':
                cell = [r for r in rows if r['regime'] == 'burst']
            else:
                cell = simulate_rows(episodes, freeze, fixture, protocol, staging)
                evidence['exploration'][key] = cell
            if staging == 64:
                reference = cell
            mosaic.routing_changes(cell, reference)
            caps = mosaic.caps(protocol, freeze, staging)
            data['exploration'][key] = {'budgets': caps, 'arms': stats(cell, freeze, caps),
                                        'whole': paired_summary(cell, 'whole')}
    return data, evidence


def replay(args):
    metadata = trial.metadata()
    require(sha256(canonical_json(metadata['source_sha256'])).hexdigest() == audit.INPUTS,
            'Frozen inputs differ from #55')
    plans, original = references(args.reference, args.cpu_reference)
    freeze, fixture = load_inputs()
    protocol = json.loads((UPSTREAM / 'protocol.json').read_text())
    results, traces = {}, {}
    for label in trial.DEVELOPMENT:
        baseline = {key: row for (s, key), row in original.items() if s == label}
        results[label], traces[label] = evaluate(plans[label], baseline, freeze, fixture, protocol)
    statuses = [v['gates']['no_repeat']['decision'] for v in results.values()]
    decision = ('NOT_EVALUATED' if 'NOT_EVALUATED' in statuses else 'FAIL' if 'FAIL' in statuses else 'PASS')
    trace = args.output / 'episodes.json.gz'
    with gzip.GzipFile(trace, 'wb', mtime=0, compresslevel=3) as stream:
        stream.write(canonical_json(traces))
    return {'protocol': PLAN, 'base': BASE, 'simulation': True, 'stage': 'development',
            'decision': decision, 'confirmation': 'NOT_EVALUATED', 'results': results,
            'metadata': metadata, 'queue_manifests_sha256': audit.QUEUES, 'reference_sha256': audit.RUNS,
            'cpu_reference_sha256': EVENT_HASH, 'episodes_sha256': digest(trace),
            'added_sources': {p.name: digest(p) for p in (Path(__file__), Path(__file__).with_name('khamq_repeat.py'))},
            'command': shlex.join([sys.executable, *sys.argv])}


def render(record):
    lines = ['# ค้ำคิว · จำกัดสิทธิ์แซงซ้ำในแบบจำลอง', '',
             f'[เกณฑ์ #59]({PLAN}) · ผลพัฒนาตลอดคิว **{record["decision"]}** · ยืนยันใหม่ **NOT EVALUATED**',
             '', 'ผลเฉพาะจุดใช้จุดเดิมจาก #58 ผลตลอดคิวจับคู่หัวแรกที่เกิดการปฏิเสธซ้ำ '
             'ค่าบวกคือเร็วขึ้นเมื่อเทียบกับเต็มกฎ หน่วยวินาที ขีดหมายถึงไม่มีคู่', '']
    for label, data in record['results'].items():
        lines.extend([f'## {label}', '', '| ช่วง | วิธี | หัวที่เทียบ | เร็ว / เท่า / ช้า | '
                      'ลดรอรวมหลังคืนช่อง | รอรวมที่เหลือ | แซงจริงตลอดคิวที่เทียบ | ปฏิเสธซ้ำ |',
                      '|---|---|---:|---:|---:|---:|---:|---:|'])
        for regime, info in data['regimes'].items():
            for mode, name in [('anchored', 'เฉพาะจุด'), ('whole', 'ตลอดคิว')]:
                sample = info[mode]
                h = sample['heads']
                d = h['wait_gain_s']
                lines.append(f'| {regime} | {name} | {h["heads"]}/{info["queues"]} | '
                             f'{d["faster"]}/{d["same"]}/{d["slower"]} | {audit.number(d["sum_s"])} | '
                             f'{audit.number(h["treatment_wait_s"])} | {sample["priority_starts"]} | {sample["vetoes"]} |')
        lines.extend(['', '### สภาพเดิมช่วงกระชาก · ตัดสินจากทุกช่วงเทียบ CPU-first', '',
                      '| วิธี | GPU P99 | CPU P95 | เวลา GPU ว่างรวม | ผล | ข้อที่ตก |',
                      '|---|---:|---:|---:|---|---|'])
        for arm, state in data['regimes']['burst']['arms'].items():
            metrics = state['metrics']
            gate = data['gates'].get(arm)
            status = f'{gate["decision"]} | {trial.failed(gate)}' if gate else 'ฐาน | —'
            lines.append(f'| {arm} | {metrics["gpu_p99"]:.6f} | {metrics["cpu_p95"]:.6f} | '
                         f'{state["gpu_gap_total_s"]:.6f} | {status} |')
        lines.extend(['', '### สำรวจแยกจากคำตัดสิน · ช่วงกระชาก', '',
                      '| จังหวะและพื้นที่พัก | วิธี | GPU P99 | CPU P95 | CPU เกิน 8 วินาที | ในเพดาน |',
                      '|---|---|---:|---:|---:|---|'])
        for key, cell in data['exploration'].items():
            for arm, state in cell['arms'].items():
                m = state['metrics']
                lines.append(f'| {key} | {arm} | {m["gpu_p99"]:.6f} | {m["cpu_p95"]:.6f} | '
                             f'{m["cpu_deadline_misses"]} | {"ใช่" if state["within_caps"] else "เกิน"} |')
        lines.append('')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True, help='#55 switch-development directory')
    parser.add_argument('--cpu-reference', type=Path, required=True, help='#58 cpu-remaining directory')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Use a fresh output directory')
    args.output.mkdir(parents=True)
    try:
        data = replay(args)
    except (ValueError, OSError, KeyError, RuntimeError, EOFError, zlib.error, StopIteration) as exc:
        data = {'protocol': PLAN, 'decision': 'NOT_EVALUATED', 'reason': str(exc)}
        summary = f'NOT_EVALUATED · {exc}\n'
    else:
        summary = render(data)
    (args.output / 'result.json').write_text(json.dumps(data, indent=2, allow_nan=False) + '\n')
    (args.output / 'report.md').write_text(summary)
    print(summary)
    return 2 if data['decision'] == 'NOT_EVALUATED' else 0


if __name__ == '__main__':
    raise SystemExit(main())
