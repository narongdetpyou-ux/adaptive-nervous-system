"""Run paired CPU-only promotion blocks and independently aggregate their decision."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import random
import subprocess
import sys

import numpy as np

import cpu_fifo

HERE = Path(__file__).resolve().parent
PROTOCOL = HERE / 'protocol.json'
sys.path.insert(0, str(HERE.parent))
from manifest import file_sha256, require
import validate


def plans(root, inputs, protocol, catalog):
    policies = protocol['policies']
    repeats = protocol['blocks_per_family']
    for index, (family, manifest, _) in enumerate(validate.prepare_blocks(root, inputs, protocol, catalog)):
        shard = index % repeats
        order = policies[shard:] + policies[:shard]
        yield shard, family, manifest, order


def download(inputs, catalog):
    inputs.mkdir()
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda row: validate.fetch_frame(inputs, row), catalog['frames']))


def run_shard(output, shard, protocol, catalog):
    require(0 <= shard < protocol['blocks_per_family'], 'Unknown evaluation shard')
    root = output / 'work'
    root.mkdir()
    inputs = root / 'inputs'
    download(inputs, catalog)
    blocks = []
    for owner, family, manifest, order in plans(root, inputs, protocol, catalog):
        if owner != shard:
            continue
        arms = {}
        for policy in order:
            target = root / manifest.stem / policy
            if policy == protocol['candidate']:
                cpu_fifo.run(manifest, target, protocol['workers'])
            else:
                subprocess.run(
                    [sys.executable, str(HERE.parent / 'run.py'), str(manifest),
                     '--output', str(target), '--policy', policy,
                     '--workers', str(protocol['workers'])],
                    check=True,
                )
            arms[policy] = validate.read_arm(
                target / 'summary.json', manifest, policy, protocol['workers'], catalog,
            )
            # FITS are verified before publication. Keep the compact proof for aggregation.
            for request in (target / 'requests').iterdir():
                for product in request.iterdir():
                    if product.is_dir():
                        for image in product.glob('*.fits'):
                            image.unlink()
        blocks.append({
            'family': family, 'block': manifest.stem, 'order': order, 'arms': arms,
            'manifest': json.loads(manifest.read_text()),
        })
        print(f'Completed {manifest.stem} with four policies', flush=True)
    require(len(blocks) == len(protocol['families']), 'Incomplete evaluation shard')
    result = {
        'shard': shard, 'blocks': blocks,
        'source_commit': os.environ['ANS_PROMOTION_COMMIT'],
        'baseline_commit': os.environ['ANS_BASELINE_COMMIT'],
        'incumbent_commit': os.environ['ANS_INCUMBENT_COMMIT'],
        'image': os.environ['ANS_PROMOTION_IMAGE'],
        'packages': subprocess.check_output(
            ['dpkg-query', '-W', '-f=${Package}=${Version}\n', 'montage',
             'libwcstools1t64', 'libcfitsio10t64'], text=True,
        ).splitlines(),
        'protocol_sha256': file_sha256(PROTOCOL),
        'catalog_sha256': file_sha256(validate.CATALOG_PATH),
        'cpu_model': next(
            (line.split(':', 1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines()
             if line.startswith('model name')), 'unknown',
        ),
    }
    (output / f'shard-{shard}.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')


def metrics_for(blocks, protocol):
    measures = {}
    for policy in protocol['policies']:
        metrics = validate.metrics(blocks, policy, protocol['large_request_min_products'])
        metrics['within_deadline'] = sum(
            row['latency_seconds'] <= protocol['deadline_seconds']
            for block in blocks for row in block[policy]['completed']
        )
        measures[policy] = metrics
    return measures


def contrast(measures, protocol):
    candidate = protocol['candidate']
    limits = protocol['max_ratios']
    references = [policy for policy in protocol['policies'] if policy != candidate]
    best = {metric: min(references, key=lambda key: measures[key][metric]) for metric in limits}
    best['within_deadline'] = max(references, key=lambda key: measures[key]['within_deadline'])
    values = {metric: measures[candidate][metric] / measures[best[metric]][metric] for metric in limits}
    values['within_deadline'] = measures[candidate]['within_deadline'] - measures[best['within_deadline']]['within_deadline']
    return best, values


def reduction(groups, protocol):
    blocks = [block for family in protocol['families'] for block in groups[family]]
    if not all(validate.accuracy(block) for block in blocks):
        return {'decision': 'FAIL', 'reason': 'Candidate and reference FITS hashes differ'}
    generator = random.Random(protocol['seed'])
    metrics = metrics_for(blocks, protocol)
    best, point = contrast(metrics, protocol)
    draws = []
    for _ in range(protocol['bootstrap_draws']):
        selected = [block for family in protocol['families']
                    for block in generator.choices(groups[family], k=len(groups[family]))]
        draws.append(contrast(metrics_for(selected, protocol), protocol)[1])
    intervals = {key: np.percentile([draw[key] for draw in draws], [2.5, 97.5]).tolist()
                 for key in point}
    decisions = {}
    for key, bound in protocol['max_ratios'].items():
        decisions[key] = ('FAIL' if point[key] > bound else
                          'INCONCLUSIVE' if intervals[key][1] > bound else 'PASS')
    key = 'within_deadline'
    decisions[key] = 'FAIL' if point[key] < 0 else 'INCONCLUSIVE' if intervals[key][0] < 0 else 'PASS'
    outcome = next(status for status in ('FAIL', 'INCONCLUSIVE', 'PASS') if status in decisions.values())
    candidate = protocol['candidate']
    return {
        'decision': outcome, 'decisions': decisions, 'metrics': metrics,
        'best_references': best, 'contrasts': point, 'intervals_95': intervals,
        'limits': protocol['max_ratios'], 'deadline_seconds': protocol['deadline_seconds'],
        'blocks': len(blocks),
        'requests_per_arm': sum(len(block[candidate]['completed']) for block in blocks),
        'products_per_arm': sum(len(row['products']) for block in blocks for row in block[candidate]['completed']),
        'large_requests_per_arm': sum(
            len(row['products']) >= protocol['large_request_min_products']
            for block in blocks for row in block[candidate]['completed']
        ),
        'max_cpu_leases': max(block[candidate]['peak_cpu_leases'] for block in blocks),
    }


def verify_block(row, protocol):
    arms = row['arms']
    require(set(arms) == set(protocol['policies']), 'Unexpected comparison arms')
    require(len({(tuple(arm['cpus']), json.dumps(arm['identity']['montage_sha256'], sort_keys=True))
                 for arm in arms.values()}) == 1, 'Paired arms used different executable bytes or CPU affinity')
    controls = [arm for key, arm in arms.items() if key != protocol['candidate']]
    require(all(arm['identity'] == controls[0]['identity'] for arm in controls), 'Reference code differs across arms')
    candidate = arms[protocol['candidate']]
    require(all(candidate['identity']['implementation_sha256'][key] == digest
                for key, digest in controls[0]['identity']['implementation_sha256'].items()
                if key != 'queue_engine.py'),
            'Candidate used different FITS processing or input validation')
    require(candidate['remaining_cpu_leases'] == 0
            and 0 < candidate['peak_cpu_leases'] <= protocol['workers'], 'CPU reservation constraint failed')
    for policy, arm in arms.items():
        require(arm['policy'] == policy and arm['workers'] == protocol['workers']
                and not (arm['reused'] or arm['pending'] or arm['error']), 'Incomplete or resumed arm')
        require([request['id'] for request in arm['completed']]
                == [request['id'] for request in row['manifest']['requests']], 'Request sequence differs')


def aggregate(input_dir, output, protocol, catalog):
    paths = sorted(input_dir.rglob('shard-*.json'))
    require(len(paths) == protocol['blocks_per_family'], 'Expected all paired shard artifacts')
    shards = [json.loads(path.read_text()) for path in paths]
    require({item['shard'] for item in shards} == set(range(protocol['blocks_per_family'])), 'Duplicate or missing shard')
    require(len({(item['source_commit'], tuple(item['packages'])) for item in shards}) == 1,
            'Shards used different checkout commits or package versions')
    require(len({json.dumps(arm['identity']['montage_sha256'], sort_keys=True)
                 for item in shards for row in item['blocks'] for arm in row['arms'].values()}) == 1,
            'Shards used different Montage executable bytes')
    groups = {family: [] for family in protocol['families']}
    output.mkdir(parents=True, exist_ok=False)
    expected = {
        manifest.stem: (shard, family, json.loads(manifest.read_text()), order)
        for shard, family, manifest, order in plans(output, output / 'inputs', protocol, catalog)
    }
    for item in sorted(shards, key=lambda row: row['shard']):
        require(item['baseline_commit'] == protocol['v5_commit']
                and item['incumbent_commit'] == protocol['incumbent_commit'], 'Baseline or incumbent changed')
        require(item['protocol_sha256'] == file_sha256(PROTOCOL)
                and item['catalog_sha256'] == file_sha256(validate.CATALOG_PATH), 'Protocol or catalog changed')
        for row in item['blocks']:
            require(expected.pop(row['block']) == (item['shard'], row['family'], row['manifest'], row['order']),
                    'Inputs or arm order differ from the frozen plan')
            verify_block(row, protocol)
            groups[row['family']].append(row['arms'])
    require(not expected, 'Missing required blocks')
    source = shards[0]['source_commit']
    require(source == os.environ.get('ANS_PROMOTION_COMMIT', source), 'Score checkout differs from measured checkout')
    result = reduction(groups, protocol)
    result.update(source_commit=source, incumbent_commit=protocol['incumbent_commit'],
                  baseline_commit=protocol['v5_commit'], protocol_sha256=file_sha256(PROTOCOL),
                  catalog_sha256=file_sha256(validate.CATALOG_PATH),
                  cpu_models=[item['cpu_model'] for item in shards],
                  images=[item['image'] for item in shards], packages=shards[0]['packages'],
                  input_artifact_sha256={path.name: file_sha256(path) for path in paths})
    (output / 'decision.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    report = [
        '# ANS · คำตัดสินการแทนตัวจัดคิวด้วย CPU ล้วน', '',
        f"**{result['decision']}** · ซอร์สทดสอบ `{source}`", '',
    ]
    if 'metrics' in result:
        report.extend([
            f"ภาพจริง 36 เฟรม · {result['blocks']} คิวที่กำหนดขึ้น · {result['requests_per_arm']} คำขอต่อวิธี",
            f"FITS และภาพพื้นที่ตรงกันทุกวิธี · {result['products_per_arm']} ผลภาพต่อวิธี", '',
            '| ตัววัด | ' + ' | '.join(protocol['policies']) + ' | ผลต่างกับคู่เทียบดีที่สุด | คำตัดสิน |',
            '|---|' + '---:|' * (len(protocol['policies']) + 1) + '---|',
        ])
        for key, label in (('p95', 'P95 วินาที'), ('large_p99', 'P99 งานใหญ่ วินาที'),
                           ('cpu_per_mosaic', 'CPU ต่อภาพ วินาที'), ('within_deadline', 'ทัน 20 วินาที งาน')):
            row = [label, *(f"{result['metrics'][policy][key]:.3f}" for policy in protocol['policies'])]
            value = result['contrasts'][key]
            low, high = result['intervals_95'][key]
            delta = f'{value:+d} งาน ({low:+.0f}, {high:+.0f})' if key == 'within_deadline' else (
                f'{(value - 1) * 100:+.2f}% ({(low - 1) * 100:+.2f}%, {(high - 1) * 100:+.2f}%)'
            )
            row += [f"{result['best_references'][key]} {delta}", result['decisions'][key]]
            report.append('| ' + ' | '.join(row) + ' |')
    else:
        report.append(result['reason'])
    body = '\n'.join(report) + '\n'
    (output / 'report.md').write_text(body)
    print(body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('run', 'score'))
    parser.add_argument('--shard', type=int)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path)
    args = parser.parse_args()
    protocol = json.loads(PROTOCOL.read_text())
    catalog = json.loads(validate.CATALOG_PATH.read_text())
    if args.mode == 'run':
        run_shard(args.output, args.shard, protocol, catalog)
    else:
        aggregate(args.inputs, args.output, protocol, catalog)


if __name__ == '__main__':
    main()
