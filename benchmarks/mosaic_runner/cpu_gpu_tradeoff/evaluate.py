"""Score the announced trade-off protocol without changing its cutoffs."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path

import numpy as np

from scheduler import Dispatch
from workload import FREEZE, HERE, UPSTREAM, fit, load_inputs, materialize, split
from replay import MIB

ARMS = ('reference', 'guarded')
MEMORY_BUDGETS = (
    ('host_bytes', 'host_mib', 'RAM รวมสูงสุด'),
    ('vram_bytes', 'vram_mib', 'VRAM สูงสุด'),
    ('staged_bytes', 'staging_mib', 'RAM พักข้อมูล GPU สูงสุด'),
)


def summarize(runs, thresholds):
    cpu = []
    eligible = []
    peaks = Counter()
    cpu_seconds = products = priorities = 0
    for run in runs:
        for req in run['requests'].values():
            (eligible if req['gpu_eligible'] else cpu).append(req['seconds'])
        for key, value in run['peaks'].items():
            peaks[key] = max(peaks[key], value)
        cpu_seconds += run['cpu_seconds']
        products += run['correct_simulated_products']
        priorities += run['priority_preparations']
    return {
        'cpu_n': len(cpu), 'gpu_eligible_n': len(eligible), 'products': products,
        'cpu_deadline_misses': sum(s > thresholds['cpu_deadline_seconds'] for s in cpu),
        'cpu_p95': float(np.percentile(cpu, 95)),
        'gpu_p99': float(np.percentile(eligible, 99)),
        'gpu_on_time': sum(s <= thresholds['gpu_deadline_seconds'] for s in eligible),
        'cpu_seconds_per_image': cpu_seconds / products,
        'peaks': dict(peaks), 'priority_preparations': priorities,
    }


def memory_overage(peak_bytes, limit_mib):
    return max(0, peak_bytes - limit_mib * MIB)


def compare(episode_runs, freeze):
    limits = freeze['thresholds']
    budgets = freeze['service']
    nominal = {}
    for regime in ('normal', 'burst'):
        blocks = [row for row in episode_runs if row['regime'] == regime]
        metrics = {arm: summarize([row[arm] for row in blocks], limits) for arm in ARMS}
        reference, guarded = metrics['reference'], metrics['guarded']
        differences = {
            'cpu_p95_change': guarded['cpu_p95'] - reference['cpu_p95'],
            'cpu_seconds_per_image_change_fraction': guarded['cpu_seconds_per_image'] / reference['cpu_seconds_per_image'] - 1,
            'gpu_p99_gain': reference['gpu_p99'] - guarded['gpu_p99'],
            'gpu_on_time_change': guarded['gpu_on_time'] - reference['gpu_on_time'],
        }
        checks = {
            'simulation_completed_without_leaks': all(row['guarded']['released'] for row in blocks),
            'memory_budgets': not any(
                memory_overage(guarded['peaks'].get(peak_key, 0), budgets[budget_key])
                for peak_key, budget_key, _ in MEMORY_BUDGETS
            ),
            'cpu_deadline': guarded['cpu_deadline_misses'] == 0,
            'cpu_p95': differences['cpu_p95_change'] <= limits['max_cpu_p95_increase_seconds'],
            'cpu_cost': differences['cpu_seconds_per_image_change_fraction'] <= limits['max_cpu_seconds_per_image_increase_fraction'],
        }
        if regime == 'burst':
            checks['gpu_p99_gain'] = differences['gpu_p99_gain'] >= limits['min_burst_gpu_p99_gain_seconds']
            checks['gpu_on_time'] = differences['gpu_on_time_change'] >= 0
        nominal[regime] = {'metrics': metrics, 'differences': differences, 'checks': checks}

    fault_rows = [row for row in episode_runs if row['regime'] == 'fault']
    gpu_diffs = [
        result['seconds'] - row['guarded_without_outage']['requests'][request_id]['seconds']
        for row in fault_rows for request_id, result in row['guarded']['requests'].items()
        if result['gpu_eligible']
    ]
    fault = {
        'blocks': len(fault_rows),
        'checks': {
            'release_after_fault': all(row['guarded']['released'] for row in fault_rows),
            'gpu_resumed': all(row['guarded']['gpu_compute_starts_after_recovery'] > 0 for row in fault_rows),
            'outage_exercised': all(row['guarded']['fault_deferred_starts'] > 0 for row in fault_rows),
        },
        'cpu_only_starts_during_fault': sum(row['guarded']['cpu_only_starts_during_fault'] for row in fault_rows),
        'gpu_extra_delay_p95': float(np.percentile(gpu_diffs, 95)),
    }
    passed = all(all(section['checks'].values()) for section in nominal.values()) and all(fault['checks'].values())
    return {'decision': 'PASS' if passed else 'FAIL', 'nominal': nominal, 'fault': fault}


def render(result, budgets):
    lines = [
        '# ANS · ผลตามเกณฑ์ CPU/GPU ที่ประกาศล่วงหน้า', '',
        f"**{result['decision']} ในแบบจำลอง** · เกณฑ์ `{result['protocol_commit']}` · "
        f"commit ที่รัน `{result['checkout_sha']}`",
        '',
        'ทุกคำขอมาจากคิวจำลองใหม่ เวลาให้บริการตั้งต้นจากผล CPU รอบก่อน ผลตรวจความถูกต้องในรอบนี้อยู่ที่ลำดับขั้น '
        'ความครบถ้วนและเอกลักษณ์ของผลจำลอง การตรวจพิกเซลบน GPU จริงจะใช้หลักฐานอีกชุด',
        '',
        '| ช่วง | ตัววัด | ตัวอ้างอิง | ตัวทดลอง | ผล |',
        '|---|---|---:|---:|---|',
    ]
    for regime, label in (('normal', 'ปกติ'), ('burst', 'งานกระชาก')):
        data = result['nominal'][regime]
        left, right = data['metrics']['reference'], data['metrics']['guarded']
        rows = [
            ('cpu_deadline_misses', 'งาน CPU เกิน 8 วินาที', 'cpu_deadline', 0),
            ('cpu_p95', 'P95 งาน CPU วินาที', 'cpu_p95', 3),
            ('cpu_seconds_per_image', 'เวลา CPU ต่อภาพ วินาที', 'cpu_cost', 4),
        ]
        if regime == 'burst':
            rows.extend([('gpu_p99', 'P99 งานที่ใช้ GPU ได้ วินาที', 'gpu_p99_gain', 3),
                         ('gpu_on_time', 'งานกลุ่ม GPU ทัน 16 วินาที', 'gpu_on_time', 0)])
        for key, metric, check, digits in rows:
            status = 'ผ่าน' if data['checks'][check] else 'ไม่ผ่าน'
            lines.append(f"| {label} | {metric} | {left[key]:.{digits}f} | {right[key]:.{digits}f} | {status} |")
        for peak_key, budget_key, metric in MEMORY_BUDGETS:
            limit_mib = budgets[budget_key]
            reference_peak = left['peaks'].get(peak_key, 0)
            candidate_peak = right['peaks'].get(peak_key, 0)
            overage = memory_overage(candidate_peak, limit_mib)
            status = f'ไม่ผ่าน (+{overage:,} ไบต์)' if overage else 'ผ่าน'
            lines.append(
                f'| {label} | {metric} (MiB, เพดาน {limit_mib:g}) | '
                f'{reference_peak / MIB:.2f} | {candidate_peak / MIB:.2f} | {status} |'
            )
    fault = result['fault']
    lines.extend([
        '',
        f"ชุดขัดข้อง {fault['blocks']} คิว · คืนทรัพยากรและกลับมารับงาน "
        f"{'ผ่าน' if all(fault['checks'].values()) else 'ไม่ผ่าน'} · "
        f"CPU ล้วนเริ่มงานระหว่างขัดข้อง {fault['cpu_only_starts_during_fault']} คำขอ",
        f"P95 ของเวลาที่เพิ่มในกลุ่มงานใช้ GPU ได้ช่วงขัดข้อง {fault['gpu_extra_delay_p95']:.3f} วินาที",
        '',
    ])
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    freeze, fixture = load_inputs()
    plan_path = HERE / 'holdout.json'
    plan = json.loads(plan_path.read_text())
    if plan != materialize(freeze, fixture):
        raise ValueError('Published holdout does not match its frozen generation rules')
    base_protocol = json.loads((UPSTREAM / 'protocol.json').read_text())
    service = freeze['service']
    assert base_protocol['resources']['cpu_slots'] == service['cpu_slots']
    assert base_protocol['resources']['gpu_slots'] == service['gpu_slots']
    assert base_protocol['resources']['cpu_reserved_slots'] == service['reserved_cpu_slots']
    assert service['host_mib'] * base_protocol['staging']['host_percent'] / 100 == service['staging_mib']
    sources = {block['id']: block for block in fixture['blocks']}
    profile = fit(fixture)
    runs = []
    for episode in plan['episodes']:
        parts = split(episode['requests'], sources)
        row = {key: episode[key] for key in ('id', 'regime')}
        for arm in ARMS:
            row[arm] = Dispatch(base_protocol, freeze, parts, profile, arm == 'guarded', episode['outage']).run()
        if episode['outage']:
            row['guarded_without_outage'] = Dispatch(base_protocol, freeze, parts, profile, True).run()
        runs.append(row)

    outcome = compare(runs, freeze)
    outcome.update(protocol_commit=freeze['protocol_commit'], checkout_sha=os.environ.get('ANS_TRADEOFF_SHA', 'local-development'),
                   freeze_sha256=sha256(FREEZE.read_bytes()).hexdigest(), holdout_sha256=sha256(plan_path.read_bytes()).hexdigest(),
                   episodes=runs)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'result.json').write_text(json.dumps(outcome, indent=2, allow_nan=False) + '\n')
    report = render(outcome, service)
    (args.output / 'report.md').write_text(report)
    print(report)


if __name__ == '__main__':
    main()
