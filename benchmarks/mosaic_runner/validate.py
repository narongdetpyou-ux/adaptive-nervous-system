"""Download the pinned validation data, run paired blocks and score the result."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
from itertools import permutations
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from urllib.request import urlopen

import numpy as np

from manifest import file_sha256, require

HERE = Path(__file__).resolve().parent
PROTOCOL_PATH = HERE / 'protocol.json'
CATALOG_PATH = HERE / 'validation_catalog.json'


def fetch_frame(inputs, row):
    path = inputs / row['path']
    if path.exists() and file_sha256(path) == row['sha256']:
        return
    with urlopen(row['url'], timeout=90) as response:
        data = gzip.decompress(response.read())
    require(len(data) == row['size_bytes'] and hashlib.sha256(data).hexdigest() == row['sha256'],
            f'Atlas frame fails integrity check: {path}')
    path.write_bytes(data)


def prepare_blocks(root, inputs, protocol, catalog):
    data = root / 'blocks'
    data.mkdir(parents=True, exist_ok=True)
    policies = list(permutations(protocol['policies']))
    for family_index, family in enumerate(protocol['families']):
        for repeat in range(protocol['blocks_per_family']):
            index = family_index * protocol['blocks_per_family'] + repeat
            seed = protocol['seed'] + index
            generator = random.Random(seed)
            fields = generator.sample(sorted(catalog['fields']), 3)
            products = {}
            for field in fields:
                ra, dec = catalog['fields'][field]
                frames = [os.path.relpath(inputs / row['path'], data)
                          for row in catalog['frames'] if row['field'] == field]
                for pixels in protocol['pixels']:
                    products[f'{field}-{pixels}'] = dict(ra_deg=ra, dec_deg=dec, pixels=pixels,
                                                           width_deg=protocol['width_deg'], frames=frames)
            requests = []
            lengths = [generator.choice((4, 5)) for _ in range(10)]
            lengths += [generator.choice((1, 2)) for _ in range(10)]
            if family != 'large-first':
                generator.shuffle(lengths)
            for n, length in enumerate(lengths):
                at = n * 0.25 if family == 'steady' else n // 5
                names = generator.choices(sorted(products), k=length)
                requests.append(dict(id=f'r{n:02}', at_seconds=at, products=names))
            require(len(requests) == protocol['requests_per_block'], 'Unexpected requests per block')
            block = f'{family}-{repeat+1}'
            path = data / f'{block}.json'
            path.write_text(json.dumps(dict(version=1, products=products, requests=requests), indent=2) + '\n')
            yield family, path, policies[index % len(policies)]


def read_arm(path, manifest, policy, workers, catalog):
    if not path.exists():
        raise ValueError(f'Missing evidence: {path}')
    summary = json.loads(path.read_text())
    identity = json.loads(path.with_name('run.json').read_text())
    planned = json.loads(manifest.read_text())
    manifest_hash = hashlib.sha256(json.dumps(planned, sort_keys=True).encode()).hexdigest()
    require(identity['manifest_sha256'] == manifest_hash, f'Unmatched manifest: {path}')
    pinned = {item['path']: item['sha256'] for item in catalog['frames']}
    for key, product in planned['products'].items():
        expected = [pinned[Path(name).name] for name in product['frames']]
        require(identity['input_sha256'][key] == expected, f'Unmatched inputs: {path}')
    require(summary['policy'] == policy and summary['workers'] == workers
            and not (summary['pending'] or summary['error'] or summary['reused']),
            f'Arm was not completed as a fresh run: {path}')
    request_ids = [item['id'] for item in planned['requests']]
    require(request_ids == [item['id'] for item in summary['completed']], f'Request IDs disagree: {path}')
    for expected, actual in zip(planned['requests'], summary['completed'], strict=True):
        require(expected['products'] == [product['product'] for product in actual['products']],
                f'Request products disagree: {path}')
    summary['identity'] = {key: identity[key] for key in ('implementation_sha256', 'montage_sha256')}
    return summary


def accuracy(arms):
    return len({
        tuple(tuple(tuple(product['sha256']) for product in request['products']) for request in arm['completed'])
        for arm in arms.values()
    }) == 1


def metrics(blocks, policy, minimum_large):
    rows = [row for arm in blocks for row in arm[policy]['completed']]
    durations = [row['latency_seconds'] for row in rows]
    large = [row['latency_seconds'] for row in rows if len(row['products']) >= minimum_large]
    products = sum(len(row['products']) for row in rows)
    return {'p95': float(np.percentile(durations, 95)), 'large_p99': float(np.percentile(large, 99)),
            'cpu_per_mosaic': sum(block[policy]['montage_cpu_seconds'] for block in blocks) / products}


def compare(blocks, protocol):
    minimum_large = protocol['large_request_min_products']
    arms = {arm: metrics(blocks, arm, minimum_large) for arm in protocol['policies']}
    baseline = {key: min(('v5', 'oldest-ready'), key=lambda arm: arms[arm][key]) for key in arms['ans']}
    ratios = {key: arms['ans'][key] / arms[baseline[key]][key] for key in baseline}
    return arms, baseline, ratios


def score(groups, protocol):
    blocks = [block for family in protocol['families'] for block in groups[family]]
    if not all(map(accuracy, blocks)):
        return {'decision': 'FAIL', 'reason': 'FITS/area mismatch between policies'}
    keys = {(json.dumps(arm['identity'], sort_keys=True), tuple(arm['cpus']))
            for block in blocks for arm in block.values()}
    require(len(keys) == 1, 'Arms used different executables, implementation or affinity')
    central, baseline, ratios = compare(blocks, protocol)
    generator = random.Random(protocol['seed'])
    draws = []
    for _ in range(protocol['bootstrap_draws']):
        sample = [block for family in protocol['families']
                  for block in generator.choices(groups[family], k=len(groups[family]))]
        draws.append(compare(sample, protocol)[2])
    intervals = {key: np.percentile([draw[key] for draw in draws], [2.5, 97.5]).tolist() for key in ratios}
    limits = protocol['max_ratios']
    decisions = {}
    for key, ratio in ratios.items():
        if ratio > limits[key]:
            decisions[key] = 'FAIL'
        elif intervals[key][1] > limits[key]:
            decisions[key] = 'INCONCLUSIVE'
        else:
            decisions[key] = 'PASS'
    decision = next(outcome for outcome in ('FAIL', 'INCONCLUSIVE', 'PASS') if outcome in decisions.values())
    sample = [row for block in blocks for row in block['ans']['completed']]
    return {'decision': decision, 'decisions': decisions, 'ratios': ratios, 'max_ratios': limits,
            'intervals_95': intervals, 'best_baselines': baseline, 'metrics': central,
            'per_family_metrics': {family: {arm: metrics(arms, arm, protocol['large_request_min_products'])
                                            for arm in protocol['policies']} for family, arms in groups.items()},
            'blocks': len(blocks), 'requests_per_arm': len(sample),
            'large_requests_per_arm': sum(len(row['products']) >= protocol['large_request_min_products'] for row in sample),
            'mosaics_per_arm': sum(len(row['products']) for row in sample),
            'protocol_sha256': file_sha256(PROTOCOL_PATH), 'catalog_sha256': file_sha256(CATALOG_PATH),
            'provenance': next(iter(blocks[0].values()))['identity'], 'cpus': blocks[0]['ans']['cpus']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--score-only', action='store_true')
    args = parser.parse_args()
    root, inputs = args.output.resolve(), args.inputs.resolve()
    protocol = json.loads(PROTOCOL_PATH.read_text())
    catalog = json.loads(CATALOG_PATH.read_text())
    if not args.score_only:
        inputs.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(lambda row: fetch_frame(inputs, row), catalog['frames']))
    groups = {family: [] for family in protocol['families']}
    for family, manifest, order in prepare_blocks(root, inputs, protocol, catalog):
        arms = {}
        for policy in order:
            output = root / manifest.stem / policy
            summary = output / 'summary.json'
            if not args.score_only and not summary.exists():
                subprocess.run([sys.executable, str(HERE/'run.py'), str(manifest), '--output', str(output),
                                '--policy', policy, '--workers', str(protocol['workers'])], check=True)
            arms[policy] = read_arm(summary, manifest, policy, protocol['workers'], catalog)
        groups[family].append(arms)
        print(f'Paired block complete: {manifest.stem}', flush=True)
    result = score(groups, protocol)
    (root / 'decision.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
