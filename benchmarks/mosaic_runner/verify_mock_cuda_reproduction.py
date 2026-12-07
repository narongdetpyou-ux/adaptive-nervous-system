"""Compare all archived 2MASS products through Mock CUDA to the CPU oracle."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

from cuda_queue import Limits
from cuda_runner import run
from manifest import file_sha256, require
from test_cuda_background import MockCuda, make_backend
from verify_stage_reproduction import ARCHIVE_DIR, CASE, POLICY, oracle


LIMITS = Limits(cpu_slots=4, cpu_reserved=1, host_bytes=1024 * 2**20,
                cpu_reserved_bytes=128 * 2**20, vram_bytes=512 * 2**20,
                staging_bytes=64 * 2**20, staging_groups=8, waiting_requests=32,
                wait_seconds=120, retries=1, recovery_seconds=0.05)


def verify(inputs, output):
    archive = json.loads((ARCHIVE_DIR / 'manifest.json').read_text())['archived_member']
    path = ARCHIVE_DIR / archive['name']
    require(path.stat().st_size == archive['size_bytes'] and file_sha256(path) == archive['sha256'],
            'Mosaic archive digest differs')
    with ZipFile(path) as saved:
        planned = json.loads(saved.read(f'blocks/{CASE}.json'))
        catalog = {frame['path']: frame['sha256']
                   for frame in json.loads(saved.read('validation_catalog.json'))['frames']}
        expected = oracle(json.loads(saved.read(f'{CASE}/{POLICY}/summary.json')))

    input_hashes = {}
    for product in planned['products'].values():
        names = [Path(frame).name for frame in product['frames']]
        product['frames'] = [str(inputs / name) for name in names]
        product['frame_sha256'] = [catalog[name] for name in names]
        input_hashes.update(zip(names, product['frame_sha256'], strict=True))
    require(len(input_hashes) == 17 and all(file_sha256(inputs / name) == digest
                                            for name, digest in input_hashes.items()),
            'Archived input FITS do not match the catalog')
    for request in planned['requests']:
        request.update(at_seconds=0, gpu_eligible=True)

    output.mkdir(parents=True, exist_ok=False)
    manifest = output / 'jobs.json'
    manifest.write_text(json.dumps(planned, indent=2) + '\n')
    mock = MockCuda()
    result = run(manifest, output / 'run', LIMITS, 'khamq',
                 backend=lambda: make_backend(mock), host_bytes=lambda: 0, evidence_kind='mock-cuda')
    require(all(row['status'] == 'published' and row['route'] == 'cuda' for row in result['requests']),
            'The Mock CUDA route did not publish all requests')
    actual = {row['id']: [(item['product'], item['sha256']) for item in row['products']]
              for row in result['requests']}
    pairs = sum(map(len, expected.values()))
    require(actual == expected and len(actual) == 20 and pairs == 59,
            'Mock CUDA FITS or area hashes differ from archived CPU results')
    launches = sum(event['event'] == 'kernel' for event in result['events'])
    require(launches == 319, 'Unexpected number of mocked kernel launches')
    require(not any(result['final_reservations'].values()), 'Reservations did not return to zero')
    proof = {
        'case': CASE, 'evidence_kind': 'mock-cuda', 'arrival_mode': 'all-at-zero',
        'archive_sha256': archive['sha256'], 'fits_inputs_verified': len(input_hashes),
        'requests_published': len(actual), 'fits_and_area_pairs_matching_archive': pairs,
        'output_pair_hashes_sha256': sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest(),
        'mock_kernel_launches': launches, 'final_reservations': result['final_reservations'],
        'physical_gpu_performance': 'NOT_EVALUATED',
    }
    document = json.dumps(proof, indent=2, sort_keys=True) + '\n'
    (output / 'proof.json').write_text(document)
    print(document, end='')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    verify(args.inputs.resolve(), args.output.resolve())
