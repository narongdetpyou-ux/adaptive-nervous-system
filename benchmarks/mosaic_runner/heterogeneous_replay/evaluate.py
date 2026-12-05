"""Score equal-hardware policies across modeled CPU, GPU, host RAM and VRAM."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random

import numpy as np

from replay import MIB, Replay, assumptions, decode, train

HERE = Path(__file__).resolve().parent


def measure(rows, protocol):
    seconds = []
    large = []
    cpu_seconds = products = gpu_requests = 0
    peaks = Counter()
    wait_checks = cpu_while_paused = 0
    for jobs, row in rows:
        seconds.extend(row['seconds'])
        large.extend(
            value for job, value in zip(jobs, row['seconds'], strict=True)
            if job.payload.products >= protocol['large_request_min_products']
        )
        cpu_seconds += row['cpu_seconds']
        products += row['products']
        gpu_requests += row['gpu_requests']
        wait_checks += row['gpu_prep_wait_checks']
        cpu_while_paused += row['cpu_dispatched_while_paused']
        for resource, value in row['peaks'].items():
            peaks[resource] = max(peaks[resource], value)
    return {
        'requests': len(seconds), 'large_requests': len(large), 'products': products,
        'p95': float(np.percentile(seconds, 95)), 'large_p99': float(np.percentile(large, 99)),
        'cpu_seconds_per_image': cpu_seconds / products,
        'within_deadline': sum(value <= protocol['deadline_seconds'] for value in seconds),
        'gpu_requests': gpu_requests, 'peaks': dict(peaks),
        'gpu_prep_wait_checks': wait_checks, 'cpu_dispatched_while_paused': cpu_while_paused,
    }


def contrast(arms, protocol):
    candidate = protocol['candidate']
    keys = protocol['max_ratios']
    references = [name for name in protocol['policies'] if name != candidate]
    best = {key: min(references, key=lambda name: arms[name][key]) for key in keys}
    best['within_deadline'] = max(references, key=lambda name: arms[name]['within_deadline'])
    ratios = {key: arms[candidate][key] / arms[best[key]][key] for key in keys}
    ratios['within_deadline'] = arms[candidate]['within_deadline'] - arms[best['within_deadline']]['within_deadline']
    return best, ratios


def summarize(plan, protocol):
    return {policy: measure([(jobs, rows[policy]) for jobs, rows in plan], protocol)
            for policy in protocol['policies']}


def score(blocks, protocol, engine, primary):
    all_runs = {}
    families = {family: [] for family in protocol['families']}
    for meta, jobs, profile in blocks:
        runs = {name: Replay(protocol, engine, name, profile).run(jobs) for name in protocol['policies']}
        all_runs[meta['id']] = jobs, runs
        families[meta['family']].append(meta['id'])
    metrics = summarize(all_runs.values(), protocol)
    best, point = contrast(metrics, protocol)
    per_gate = {key: value <= protocol['max_ratios'][key]
                for key, value in point.items() if key in protocol['max_ratios']}
    per_gate['within_deadline'] = point['within_deadline'] >= 0
    result = {
        'scenario': engine.key,
        'render_speedup': engine.render_speedup,
        'bandwidth_mib_per_second': engine.bandwidth_mib_per_second,
        'host_mib': engine.host_mib, 'vram_mib': engine.vram_mib,
        'metrics': metrics, 'best_references': best, 'contrasts': point, 'point_gates': per_gate,
        'point_decision': 'PASS' if all(per_gate.values()) else 'FAIL',
    }
    if not primary:
        return result
    generator = random.Random(protocol['seed'])
    draws = []
    for _ in range(protocol['bootstrap_draws']):
        sample = [all_runs[key] for keys in families.values()
                  for key in generator.choices(keys, k=len(keys))]
        draws.append(contrast(summarize(sample, protocol), protocol)[1])
    intervals = {key: np.percentile([draw[key] for draw in draws], [2.5, 97.5]).tolist()
                 for key in point}
    uncertainty = {key: intervals[key][1] <= bound for key, bound in protocol['max_ratios'].items()}
    uncertainty['within_deadline'] = intervals['within_deadline'][0] >= 0
    decisions = {key: 'FAIL' if not passed else 'INCONCLUSIVE' if not uncertainty[key] else 'PASS'
                 for key, passed in per_gate.items()}
    result.update(
        intervals_95=intervals, decisions=decisions,
        decision=next(status for status in ('FAIL', 'INCONCLUSIVE', 'PASS') if status in decisions.values()),
        blocks=len(all_runs),
    )
    return result


def evidence(fixture, protocol):
    blocks = {row['id']: decode(row) for row in fixture['blocks']}
    if len(blocks) != 12 or len({row['id'] for row in fixture['blocks']}) != len(fixture['blocks']):
        raise ValueError('Expected the 12 frozen replay blocks')
    for jobs in blocks.values():
        if (len(jobs) != 20 or len({job.id for job in jobs}) != len(jobs)
                or [job.arrival for job in jobs] != sorted(job.arrival for job in jobs)
                or any(job.cpu_service <= 0 for job in jobs)):
            raise ValueError('Unexpected source request profile')
    family_counts = Counter(row['family'] for row in fixture['blocks'])
    if family_counts != dict.fromkeys(protocol['families'], 4):
        raise ValueError('The source family counts must be balanced')
    return [(row, blocks[row['id']], train(blocks, row['id'])) for row in fixture['blocks']]


def primary_matches(engine, selection):
    return (engine.memory == selection['memory']
            and engine.render_speedup == selection['render_speedup']
            and engine.bandwidth_mib_per_second == selection['bandwidth_mib_per_second'])


def make_report(result, protocol):
    primary = result['primary']
    references = primary['best_references']
    policies = protocol['policies']
    deadline = protocol['deadline_seconds']
    lines = [
        '# ANS · ทดลองทรัพยากรผสมด้วย GPU และ RAM จำลอง', '',
        f"**{primary['decision']} ตามเกณฑ์ในแบบจำลองอ้างอิง**",
        f"สี่ CPU, หนึ่ง GPU · host RAM {primary['host_mib']} MiB · VRAM {primary['vram_mib']} MiB · "
        f"ตัวเร่ง {primary['render_speedup']}× เฉพาะเฟสคำนวณ · ลิงก์ {primary['bandwidth_mib_per_second']} MiB/s",
        '',
        f"ข้อมูลตั้งต้นจาก 12 คิว 240 คำขอใน [PR #40]({result['source_run']}) "
        "ใช้ช่วงเวลาของงาน CPU ที่เคยรันจริง ส่วนบริการ GPU และหน่วยความจำเป็นสมมติฐาน",
        '',
        '| ตัวชี้วัด | ' + ' | '.join(policies) + ' | เทียบวิธีดีที่สุด | ผล |',
        '|---|' + '---:|' * len(policies) + '---|---|',
    ]
    for key, label in (
        ('p95', 'P95 รวม วินาที'), ('large_p99', 'P99 งานใหญ่ วินาที'),
        ('cpu_seconds_per_image', 'CPU ต่อภาพ วินาทีจำลอง'),
        ('within_deadline', f'ทัน {deadline:g} วินาที งาน'),
    ):
        values = [primary['metrics'][policy][key] for policy in policies]
        point = primary['contrasts'][key]
        low, high = primary['intervals_95'][key]
        if key == 'within_deadline':
            rendered = [str(value) for value in values]
            delta = f'{point:+d} งาน ({low:+.0f}, {high:+.0f})'
        else:
            rendered = [f'{value:.3f}' for value in values]
            delta = f'{(point - 1)*100:+.2f}% ({(low - 1)*100:+.2f}%, {(high - 1)*100:+.2f}%)'
        lines.append('| ' + ' | '.join([
            label, *rendered, f'{references[key]} {delta}', primary['decisions'][key],
        ]) + ' |')
    peak = lambda policy: primary['metrics'][policy]['peaks'].get('staged_bytes', 0) / MIB
    lines.extend([
        '',
        f"ยอดจองบัฟเฟอร์สูงสุดของ ANS {peak('ans-bounded'):.2f} MiB "
        f"คู่เทียบ eft-normalized {peak('eft-normalized'):.2f} MiB",
        f"ผ่านครบทุกเกณฑ์ตามค่ากลาง {result['sensitivity_point_passes']}/{result['scenario_count']} สมมติฐาน "
        "ช่วงความไม่แน่นอนประเมินจากคิวจับคู่เฉพาะแบบจำลองอ้างอิง",
        '',
        'ผลรอบนี้วัดพฤติกรรมการจัดคิวและการจองทรัพยากรจำลอง การตัดสินเพื่อใช้งานบน GPU จริงต้องอาศัยเวลาที่วัดจากเครื่องจริงและผลตรวจภาพของเส้นทาง GPU',
    ])
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    raw_protocol = (HERE / 'protocol.json').read_bytes()
    raw_fixture = (HERE / 'cpu_calibration.json').read_bytes()
    protocol, fixture = json.loads(raw_protocol), json.loads(raw_fixture)
    fixture_hash = sha256(raw_fixture).hexdigest()
    if fixture_hash != protocol['fixture_sha256']:
        raise ValueError('CPU timing calibration differs from the frozen input')
    blocks = evidence(fixture, protocol)
    results = []
    primary = None
    for engine in assumptions(protocol):
        selected = primary_matches(engine, protocol['primary'])
        row = score(blocks, protocol, engine, selected)
        results.append(row)
        if selected:
            primary = row
    if primary is None:
        raise ValueError('The primary configuration was absent')
    result = {
        'source_run': fixture['source_run'], 'source_checkout': fixture['source_checkout'],
        'source_shards': fixture['source_shards'], 'fixture_sha256': fixture_hash,
        'protocol_sha256': sha256(raw_protocol).hexdigest(),
        'primary': primary, 'scenario_count': len(results),
        'sensitivity_point_passes': sum(row['point_decision'] == 'PASS' for row in results),
        'scenarios': results,
    }
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'result.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    report = make_report(result, protocol)
    (args.output / 'report.md').write_text(report)
    print(report)


if __name__ == '__main__':
    main()
