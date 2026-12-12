"""Retrospective #57 audit of simulated CPU-slot estimates on public #55 queues."""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shlex
from statistics import mean, median
import sys
import zlib

import khamq_switch_trial as trial
from buffer_gate_trial import canonical_json
from khamq_mosaic_policies import FullPolicy
from khamq_switch import Switch
from scheduler import RESOURCE
from workload import UPSTREAM, digest, fit, load_inputs, split

PLAN = 'https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/57'
BASE = '85c4a43f3283fc831076f6e88979aee9b9477047'
ARM = 'p2-d1.00-a3.00'
PHASES = ('cpu_only', 'gpu_eligible_on_cpu', 'prepare', 'publish')
# Canonical projections of the public #55 artifact. The reference may also
# be a fresh replay, but these digests must still match the original.
INPUTS = '7d851332a255698ade491945e4d9ee742ee0d86357f72eb761a8b2ff9a2bc149'
QUEUES = 'e82a7e5522bc98e4fe160e89869e650047629ec7d5d3548bc32f4213ff870034'
RUNS = 'bdf14d173931d52c95f29c8930b8e291a4e2e9321114068eed151b51a1a7a4af'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_reference(folder):
    manifest = folder / 'queue-manifests.json'
    require(digest(manifest) == QUEUES, 'Queue manifest differs from #55')
    queues = json.loads(manifest.read_bytes())
    with gzip.open(folder / 'requests.json.gz') as stream:
        raw = json.load(stream)
    try:
        records = {label: [
            {'id': row['id'], 'regime': row['regime'], 'runs': {k: row['runs'][k] for k in ('full', ARM)}}
            for row in raw[label]['nominal']] for label in trial.DEVELOPMENT}
    except (KeyError, TypeError) as exc:
        raise ValueError('Malformed #55 nominal records') from exc
    require(sha256(canonical_json(records)).hexdigest() == RUNS, 'Nominal evidence differs from #55')
    return queues, records


class Observer:
    """Observe actual calls. Do not inspect event times, service labels or future arrivals."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls = []
        self.starts = []
        self.ends = {}

    def start(self, phase, work):
        self.starts.append((self.now, phase, work.job.id))
        super().start(phase, work)

    def finish(self, work):
        key = (work.phase, work.job.id)
        require(key not in self.ends, 'Duplicate phase completion')
        self.ends[key] = self.now
        super().finish(work)

    def phase_type(self, phase, group):
        if phase != 'cpu':
            return phase
        return 'gpu_eligible_on_cpu' if self.parts.eligible[self.parts.parents[group]] else 'cpu_only'

    def can_lend_cpu(self, feeder):
        active = [w for w in self.work if w.finished is None and w.started is not None]
        occupied = [
            {'group': w.job.id, 'phase': w.phase, 'kind': self.phase_type(w.phase, w.job.id),
             'started_s': w.started, 'estimate_s': w.estimated[w.phase],
             'remaining_s': self.estimated_remaining(w)}
            for w in active if RESOURCE[w.phase] == 'cpu'
        ]
        waiting = self.ordered('cpu')
        projected = self.cpu_projection(waiting, feeder.estimated['prepare'])[0] - self.cpu_projection(waiting)[0]
        call = {
            'at_s': self.now, 'start_index': len(self.starts), 'feeder': feeder.job.id,
            'cpu_head': waiting[0].job.id, 'cpu_waiting': len(waiting), 'projected_delay_s': projected,
            'free_slots': self.capacity['cpu_slots'] - len(occupied),
            'expired_slots': sum(slot['remaining_s'] == 0 for slot in occupied), 'slots': occupied,
            'preparing': self.prep_active, 'uploading': sum(w.phase == 'upload' for w in active),
            'ready_upload': len(self.ready['upload']), 'gpu_busy': bool(self.resource_use['gpu']),
        }
        allowed = super().can_lend_cpu(feeder)
        call['allowed'] = allowed
        if isinstance(self, Switch):
            call.update(full_would_allow=self.full_permission, reason=self.decision_reason)
        self.calls.append(call)
        return allowed

    def evidence(self, reference):
        result = self.run()
        result.update(groups=self.group_results(), complete=True)
        if isinstance(self, Switch):
            result['permissions'] = self.decisions
        # #55's exploratory 64-vs-64 route comparison adds an empty list
        # to nominal burst rows. All observed per-group routes are compared.
        observed = dict(reference)
        require(observed.pop('requests_rerouted_by_cap', []) == [], 'Invalid nominal rerouting record')
        require(result == observed, 'Observed replay differs from #55')
        require(sum(call['allowed'] for call in self.calls) == result['priority_preparations'],
                'Priority count does not match decisions')
        # Only after the replay completes, join each occupied phase with its
        # observed completion. All start/finish keys are unique within a queue.
        for call in self.calls:
            for slot in call['slots']:
                end = self.ends[slot['phase'], slot['group']]
                require(end > call['at_s'], 'Occupied phase did not span the decision')
                slot.update(end_s=end, error_s=end - call['at_s'] - slot['remaining_s'])
        phases = [{'start_s': t, 'phase': phase, 'group': group, 'end_s': self.ends[phase, group]}
                  for t, phase, group in self.starts]
        gpu = [p for p in phases if p['phase'] == 'gpu']
        requests = result['requests']
        return {'calls': self.calls, 'phases': phases, 'requests': requests,
                'gpu_gap_s': sum(b['start_s'] - a['end_s'] for a, b in zip(gpu, gpu[1:])),
                'worst_cpu_s': max(r['seconds'] for r in requests.values() if not r['gpu_eligible'])}


class ObserveFull(Observer, FullPolicy):
    pass


class ObserveSwitch(Observer, Switch):
    pass


def first_release(call, new_preparation):
    # The very reservation that takes the last free CPU can itself finish first.
    if call['free_slots'] > 1:
        return call['at_s'], ['already_free']
    ends = [(slot['end_s'], slot['kind']) for slot in call['slots']]
    ends.append((new_preparation['end_s'], 'new_prepare'))
    first = min(t for t, _ in ends)
    return first, [kind for t, kind in ends if t == first]


def first_difference(full, switch, parents):
    require(len(full['phases']) == len(switch['phases']), 'Different number of phase starts')

    def key(event):
        return event['start_s'], event['phase'], event['group']

    for index, (left, right) in enumerate(zip(full['phases'], switch['phases'], strict=True)):
        if key(left) == key(right):
            continue
        call, other = [next((c for c in path['calls'] if c['start_index'] == index
                             and c['at_s'] == event['start_s']), None)
                       for path, event in ((full, left), (switch, right))]
        require(call and other and call['allowed'] and not other['allowed']
                and call['at_s'] == other['at_s'] and call['feeder'] == other['feeder'] == left['group']
                and call['cpu_head'] == other['cpu_head'] == right['group']
                and left['phase'] == 'prepare' and right['phase'] == 'cpu',
                'First differing starts cannot be matched to a common decision')
        group = right['group']
        request = parents[group]
        later = next(p for p in full['phases'] if p['phase'] == 'cpu' and p['group'] == group)
        delay = later['start_s'] - right['start_s']
        release_at, released = first_release(call, left)
        until_free = release_at - call['at_s']
        on_release = [{'phase': p['phase'], 'group': p['group']} for p in full['phases'][index+1:]
                      if p['start_s'] == release_at and RESOURCE[p['phase']] == 'cpu']
        require(delay >= until_free, 'CPU head started before any slot returned')
        return {'index': index, 'at_s': call['at_s'], 'head': group, 'request': request,
                'feeder': call['feeder'], 'switch_reason': other['reason'],
                'free_slots': call['free_slots'], 'expired_slots': call['expired_slots'],
                'projected_delay_s': call['projected_delay_s'], 'start_delta_s': delay,
                'until_free_s': until_free, 'after_free_s': delay - until_free, 'first_release': released,
                'started_at_release': on_release,
                'finish_delta_s': later['end_s'] - right['end_s'],
                'delivery_delta_s': full['requests'][request]['seconds'] - switch['requests'][request]['seconds']}
    return None


def collect(queues, records):
    freeze, fixture = load_inputs()
    protocol = json.loads((UPSTREAM / 'protocol.json').read_text())
    profile = fit(fixture)
    sources = {block['id']: block for block in fixture['blocks']}
    for label in trial.DEVELOPMENT:
        for episode, ref in zip(queues[label]['episodes'], records[label], strict=True):
            require(all(episode[k] == ref[k] for k in ('id', 'regime')), 'Queue identity mismatch')
            parts = split(episode['requests'], sources)
            args = protocol, freeze, parts, profile, episode['outage']
            full = ObserveFull(*args, staging_mib=64).evidence(ref['runs']['full'])
            switch = ObserveSwitch(*args, staging_mib=64, config=ARM).evidence(ref['runs'][ARM])
            yield {'set': label, 'id': episode['id'], 'regime': episode['regime'], 'full': full, ARM: switch,
                   'first': first_difference(full, switch, parts.parents),
                   'gpu_gap_delta_s': full['gpu_gap_s'] - switch['gpu_gap_s'],
                   'worst_cpu_delta_s': full['worst_cpu_s'] - switch['worst_cpu_s']}


def middle(values):
    return median(values) if values else None


def phase_stats(rows, arm):
    buckets = {(kind, stale): [] for kind in PHASES for stale in (True, False)}
    for row in rows:
        for call in row[arm]['calls']:
            for slot in call['slots']:
                buckets[slot['kind'], slot['remaining_s'] == 0].append((row['id'], slot))
    stats = []
    for (kind, expired), entries in buckets.items():
        errors = [slot['error_s'] for _, slot in entries]
        groups = {(queue, slot['group']) for queue, slot in entries}
        stats.append({'kind': kind, 'expired': expired, 'pairs': len(entries), 'groups': len(groups),
                      'median_error_s': middle(errors), 'mae_s': mean(map(abs, errors)) if errors else None,
                      'median_abs_error_s': middle(list(map(abs, errors)))})
    return stats


def summarize(rows):
    firsts = [r['first'] for r in rows if r['first']]
    summary = {
        'queues': len(rows), 'diverged': len(firsts),
        'after_free_positive': sum(f['after_free_s'] > 0 for f in firsts),
        'after_free_longer': sum(f['after_free_s'] > f['until_free_s'] for f in firsts),
        'first_releases': dict(Counter(kind for f in firsts for kind in f['first_release'])),
        'starts_at_release': dict(Counter(p['phase'] for f in firsts for p in f['started_at_release'])),
        'starts_before_head': dict(Counter(p['phase'] for f in firsts if f['after_free_s'] > 0
                                           for p in f['started_at_release'])),
        'sums': {key: sum(f[key] for f in firsts) if firsts else None
                 for key in ('start_delta_s', 'until_free_s', 'after_free_s')},
        'median': {key: middle([f[key] for f in firsts]) for key in
                   ('projected_delay_s', 'start_delta_s', 'until_free_s', 'after_free_s',
                    'finish_delta_s', 'delivery_delta_s')},
    }
    for key in ('gpu_gap_delta_s', 'worst_cpu_delta_s'):
        values = [r[key] for r in rows]
        summary[key] = {'median': middle(values), 'positive': sum(t > 0 for t in values),
                        'negative': sum(t < 0 for t in values), 'same': values.count(0)}
    for arm in ('full', ARM):
        events = [(r['id'], c) for r in rows for c in r[arm]['calls']]
        info = {'calls': len(events), 'allowed': sum(c['allowed'] for _, c in events),
                'phases': phase_stats(rows, arm)}
        if arm == ARM:
            denied = [(q, c) for q, c in events if c['full_would_allow'] and c['reason'] == 'expired_slot_estimate']
            info.update(expired_denials=len(denied), denied_groups=len({(q, c['feeder']) for q, c in denied}))
        for label, calls in [('allowed', [c for _, c in events if c['allowed']]),
                             ('denied', [c for _, c in events if not c['allowed']])]:
            info[label + '_with_pipeline'] = sum(bool(c['preparing'] or c['uploading'] or c['ready_upload'])
                                                 for c in calls)
        summary[arm] = info
    return summary


def number(value):
    return '—' if value is None else f'{value:.6f}'


def report(results):
    lines = ['# เวลาคงเหลือของช่อง CPU · ตรวจย้อนหลังชุดพัฒนาในแบบจำลอง',
             '', f'[วิธีตรวจ #57]({PLAN}) · ส่วนต่างเท่ากับเต็มกฎลบสวิตช์ `{ARM}` หน่วยวินาที',
             '', 'ใช้จุดเริ่มต่างครั้งแรกต่อคิว ผลรวมก่อนและหลังคืนช่องบวกกันได้ก่อนปัดเศษ '
             'มัธยฐานแต่ละค่าคำนวณแยกกัน ขีดหมายถึงไม่มีตัวอย่าง', '']
    for label, regimes in results.items():
        lines.extend([f'## {label}', '',
                      '| ช่วง | คิวต่าง / ทั้งหมด | มัธยฐานคาดช้า | มัธยฐานเริ่มช้า | รอต่อ (คิว) | '
                      'รวมจนคืนช่อง | รวมหลังคืนช่อง | รวมรอ |',
                      '|---|---:|---:|---:|---:|---:|---:|---:|'])
        for regime, data in regimes.items():
            med, sums = data['median'], data['sums']
            lines.append(f'| {regime} | {data["diverged"]} / {data["queues"]} | '
                         f'{number(med["projected_delay_s"])} | {number(med["start_delta_s"])} | '
                         f'{data["after_free_positive"]} | {number(sums["until_free_s"])} | '
                         f'{number(sums["after_free_s"])} | {number(sums["start_delta_s"])} |')
        lines.extend(['', 'ตัวเลขสามช่องท้ายแยกจำนวนคิวที่เต็มกฎมีเวลามากกว่า / เท่ากัน / น้อยกว่าสวิตช์ '
                      'หรือนับตามขั้นที่เริ่มเมื่อมีช่องคืนครั้งแรก', '',
                      '| ช่วง | คาดหมดแล้วปิดทั้งที่กฎเดิมจะให้แซง (ครั้ง) | ช่องว่าง GPU | CPU ช้าที่สุด | '
                      'เริ่ม cpu / prepare / publish |', '|---|---:|---:|---:|---:|'])
        for regime, data in regimes.items():
            counts = [' / '.join(str(data[key][sign]) for sign in ('positive', 'same', 'negative'))
                      for key in ('gpu_gap_delta_s', 'worst_cpu_delta_s')]
            starts = ' / '.join(str(data['starts_at_release'].get(p, 0)) for p in ('cpu', 'prepare', 'publish'))
            lines.append(f'| {regime} | {data[ARM]["expired_denials"]} | {counts[0]} | {counts[1]} | {starts} |')
        lines.extend(['', 'ค่าบวกหมายถึงคาดสั้นไป เมื่อยังครองช่องและคาดเหลือศูนย์ '
                      'ค่าคลาดเคลื่อนจะเป็นบวกตามนิยาม กลุ่มเดิมอาจถูกสังเกตหลายครั้ง', '',
                      '| ช่วง | วิธี | ประเภท | คาดหมด | คู่จังหวะกับช่อง | กลุ่มไม่ซ้ำ | '
                      'มัธยฐานค่าคลาดเคลื่อน | ค่าเฉลี่ยค่าสัมบูรณ์ |',
                      '|---|---|---|---|---:|---:|---:|---:|'])
        for regime, data in regimes.items():
            for arm in ('full', ARM):
                for part in data[arm]['phases']:
                    lines.append(f'| {regime} | {"เต็มกฎ" if arm == "full" else "สวิตช์"} | {part["kind"]} | '
                                 f'{"ใช่" if part["expired"] else "ยัง"} | {part["pairs"]} | {part["groups"]} | '
                                 f'{number(part["median_error_s"])} | {number(part["mae_s"])} |')
        lines.append('')
    lines.append('การเทียบสองเส้นทางรวมผลการจัดคิวภายหลังด้วย ผลพัฒนา #55 ยังเป็น FAIL '
                 'การยืนยันใหม่ยัง NOT EVALUATED\n')
    return '\n'.join(lines)


def audit(reference, output):
    source = trial.metadata()
    require(sha256(canonical_json(source['source_sha256'])).hexdigest() == INPUTS, 'Source differs from #55')
    rows = list(collect(*read_reference(reference)))
    results = {label: {regime: summarize([r for r in rows if r['set'] == label and r['regime'] == regime])
                       for regime in trial.prior.REGIME_COUNTS} for label in trial.DEVELOPMENT}
    events = output / 'episodes.json.gz'
    with gzip.GzipFile(events, 'wb', mtime=0) as stream:
        stream.write(canonical_json(rows))
    return {'protocol': PLAN, 'simulation': True, 'stage': 'retrospective_development',
            'base': BASE, 'reference_matched': True, 'arm': ARM, 'metadata': source,
            'queue_manifests_sha256': QUEUES, 'nominal_reference_sha256': RUNS,
            'audit_source_sha256': digest(Path(__file__)), 'episodes_sha256': digest(events),
            'command': shlex.join([sys.executable, *sys.argv]), 'results': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Use a fresh output directory')
    args.output.mkdir(parents=True)
    try:
        data = audit(args.reference, args.output)
    except (ValueError, OSError, KeyError, RuntimeError, EOFError, zlib.error) as exc:
        data = {'protocol': PLAN, 'status': 'NOT_EVALUATED', 'reason': str(exc)}
        summary = f'NOT_EVALUATED · {exc}\n'
    else:
        summary = report(data['results'])
    (args.output / 'result.json').write_text(json.dumps(data, indent=2, allow_nan=False) + '\n')
    (args.output / 'report.md').write_text(summary)
    print(summary)
    return 0 if data.get('reference_matched') else 2


if __name__ == '__main__':
    raise SystemExit(main())
