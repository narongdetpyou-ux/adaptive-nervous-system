"""Rebuild the compact replay inputs from the four verified PR #40 artifacts."""

import argparse
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
CPU_SOURCE_CHECKOUT = 'a2b02d4bf13096c8919a669c652c494c8cf09ce9'
CPU_SOURCE_RUN = 'https://github.com/narongdetpyou-ux/adaptive-nervous-system/actions/runs/47547122216'
SHARD_ZIP_SHA256 = {
    'shard-0': 'fad0db9938a078b13ee898d50acb6cce12c2aa9c097d8c40b0877b377fe99dc1',
    'shard-1': '95e70e0de178e72468d4f33d8e2e404e3878b35001ca6444480458e1d31c022e',
    'shard-2': '1e2f0382b6cd2ec77dc93ac71957e096508a05dab6454d58ba267bc19468385a',
    'shard-3': '084a0b56edd53ae3e9bd369a0e89d4b21d206204f3c3d07600b809001390f927',
}


def prepare(inputs):
    catalog = json.loads((HERE.parent / 'validation_catalog.json').read_text())
    frame_bytes = {entry['path']: entry['size_bytes'] for entry in catalog['frames']}
    shards = {}
    blocks = []
    for index in range(4):
        artifact = inputs / f'shard-{index}.json'
        content = artifact.read_bytes()
        data = json.loads(content)
        if data['source_commit'] != CPU_SOURCE_CHECKOUT or data['shard'] != index:
            raise ValueError(f'Source checkout or shard mismatch in {artifact.name}')
        shards[artifact.stem] = {
            'json_sha256': hashlib.sha256(content).hexdigest(),
            'zip_sha256': SHARD_ZIP_SHA256[artifact.stem],
        }
        for block in data['blocks']:
            manifest = block['manifest']
            service = block['arms']['cpu-fifo']['completed']
            jobs = []
            for request, measured in zip(manifest['requests'], service, strict=True):
                if request['id'] != measured['id']:
                    raise ValueError('Request IDs differ')
                names = [p['product'] for p in measured['products']]
                if request['products'] != names:
                    raise ValueError('Request products differ')
                elapsed = measured['finished_seconds'] - measured['first_projection_seconds']
                if elapsed <= 0:
                    raise ValueError('Nonpositive CPU service proxy')
                jobs.append([request['id'], request['at_seconds'], measured['first_projection_seconds'],
                             measured['finished_seconds'], request['products']])
            products = {
                key: [product['pixels'], len(product['frames']),
                      sum(frame_bytes[Path(name).name] for name in product['frames'])]
                for key, product in manifest['products'].items()
            }
            blocks.append({'id': block['block'], 'family': block['family'], 'products': products, 'jobs': jobs})
    return {
        'source_run': CPU_SOURCE_RUN, 'source_checkout': CPU_SOURCE_CHECKOUT,
        'source_shards': shards, 'blocks': sorted(blocks, key=lambda row: row['id']),
        'job_columns': ['request_id', 'arrival_s', 'first_cpu_projection_s', 'cpu_request_ready_s', 'products'],
        'product_columns': ['output_side_pixels', 'source_frame_count', 'source_fits_bytes'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(prepare(args.inputs), indent=2) + '\n')


if __name__ == '__main__':
    main()
