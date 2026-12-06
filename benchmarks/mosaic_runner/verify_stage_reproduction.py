"""Reproduce the real-input CPU evidence case announced in ANS issue #48."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from manifest import file_sha256, require
from validate import fetch_frame


HERE = Path(__file__).resolve().parent
CASE = 'mixed-burst-1'
POLICY = 'oldest-ready'
ARCHIVE_DIR = HERE / 'evidence' / 'source-reproduction-47441349931'


def oracle(summary):
    return {
        request['id']: [(item['product'], item['sha256']) for item in request['products']]
        for request in summary['completed']
    }


def reproduce(output):
    provenance = json.loads((ARCHIVE_DIR / 'manifest.json').read_text(encoding='utf-8'))
    archive = provenance['archived_member']
    archive_path = ARCHIVE_DIR / archive['name']
    require(archive_path.stat().st_size == archive['size_bytes']
            and file_sha256(archive_path) == archive['sha256'], 'Mosaic archive digest differs')
    with ZipFile(archive_path) as saved:
        catalog_bytes = saved.read('validation_catalog.json')
        require(catalog_bytes == (HERE / 'validation_catalog.json').read_bytes(), 'FITS catalog differs')
        catalog = json.loads(catalog_bytes)
        planned = json.loads(saved.read(f'blocks/{CASE}.json'))
        expected = oracle(json.loads(saved.read(f'{CASE}/{POLICY}/summary.json')))

    frame_names = {Path(frame).name for product in planned['products'].values() for frame in product['frames']}
    rows = [row for row in catalog['frames'] if row['path'] in frame_names]
    require(len(rows) == 17 and {row['path'] for row in rows} == frame_names, 'Expected 17 archived FITS frames')
    require(len(expected) == 20 and sum(map(len, expected.values())) == 59, 'Unexpected archived workload')
    for product in planned['products'].values():
        product['frames'] = [f'inputs/{Path(frame).name}' for frame in product['frames']]
    output.mkdir(parents=True, exist_ok=False)
    inputs = output / 'inputs'
    inputs.mkdir()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda row: fetch_frame(inputs, row), rows))

    manifest = output / 'jobs.json'
    manifest.write_text(json.dumps(planned, indent=2) + '\n', encoding='utf-8')
    results = output / 'run'
    evidence_cli = [sys.executable, str(HERE / 'stage_evidence.py')]
    subprocess.run([*evidence_cli, 'record', str(manifest), '--output', str(results),
                    '--policy', POLICY, '--workers', '4'], check=True)
    check = subprocess.run([*evidence_cli, 'verify', str(manifest), '--output', str(results)],
                           check=True, capture_output=True, text=True)
    current = json.loads((results / 'summary.json').read_text(encoding='utf-8'))
    require(oracle(current) == expected, 'Output images or areas differ from the archived oracle')

    evidence = json.loads((results / 'stage-evidence.json').read_text(encoding='utf-8'))
    counts = Counter(event['stage'] for event in evidence['stages'])
    require(counts == {'projection': 319, 'background': 59, 'coadd': 59}, 'Unexpected stage counts')
    require(evidence['backend'] == 'CPU' and evidence['gpu_status'] == 'NOT_EVALUATED',
            'Expected a CPU-only physical evidence run')
    evidence_files = (results / 'stage-evidence.json', results / 'run.json', results / 'summary.json')
    proof = {
        'case': CASE, 'policy': POLICY, 'logical_cpu_workers': 4,
        'inputs_hash_verified': len(rows), 'requests_completed': len(expected),
        'fits_and_area_pairs_matching_archive': sum(map(len, expected.values())),
        'stage_events': len(evidence['stages']), 'counts_by_stage': dict(counts),
        'gpu': evidence['gpu_status'],
        'archive_workflow': provenance['workflow_run'],
        'input_manifest_sha256': file_sha256(manifest),
        'evidence_sha256': {file.name: file_sha256(file) for file in evidence_files},
    }
    summary = json.dumps(proof, indent=2) + '\n'
    (output / 'proof.json').write_text(summary, encoding='utf-8')
    print(check.stdout, end='')
    print(summary, end='')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New output directory for this run')
    reproduce(parser.parse_args().output.resolve())
