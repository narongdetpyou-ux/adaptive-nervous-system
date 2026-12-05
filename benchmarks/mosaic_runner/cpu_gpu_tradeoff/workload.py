"""Materialize the prespecified simulated arrivals before measuring the policies."""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys

HERE = Path(__file__).resolve().parent
UPSTREAM = HERE.parent / 'heterogeneous_replay'
sys.path.insert(0, str(UPSTREAM))
from replay import Job, decode, train

PUBLISHED = HERE.parents[2] / 'docs/protocols/ANS_CPU_GPU_TRADEOFF_PROTOCOL_TH.md'
FREEZE = HERE / 'freeze.json'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load_inputs():
    freeze = json.loads(FREEZE.read_text())
    paths = {
        'protocol_sha256': PUBLISHED,
        'replay_sha256': UPSTREAM / 'replay.py',
        'replay_protocol_sha256': UPSTREAM / 'protocol.json',
        'cpu_fixture_sha256': UPSTREAM / 'cpu_calibration.json',
    }
    for key, path in paths.items():
        if digest(path) != freeze[key]:
            raise ValueError(f'Frozen input changed: {path.name}')
    fixture = json.loads(paths['cpu_fixture_sha256'].read_text())
    return freeze, fixture


@dataclass(frozen=True)
class Parts:
    jobs: list[Job]
    parents: dict[str, str]
    eligible: dict[str, bool]
    product_tokens: dict[str, tuple[str, ...]]


def split(request_rows, sources):
    jobs, parents, eligible, product_tokens = [], {}, {}, {}
    for tid, arrival, source_block, source_request, can_use_gpu in request_rows:
        source = sources[source_block]
        original_row = next(job for job in source['jobs'] if job[0] == source_request)
        _, at, first, end, products = original_row
        payload = decode({'products': source['products'], 'jobs': [original_row]})[0].payload
        eligible[tid] = can_use_gpu
        for i in range(0, len(products), 2):
            names = products[i:i+2]
            group_id = f'{tid}/{i}'
            group = decode({'products': source['products'], 'jobs': [
                [group_id, at, first, end, names]
            ]})[0]
            group = replace(group, arrival=arrival,
                            cpu_service=(end-first)*group.payload.normalization_bytes/payload.normalization_bytes)
            jobs.append(group)
            parents[group_id] = tid
            product_tokens[group_id] = tuple(f'{tid}/{i+k}:{name}' for k, name in enumerate(names))
    return Parts(jobs, parents, eligible, product_tokens)


def fit(fixture):
    development = {}
    for block in fixture['blocks']:
        requests = [(row[0], row[1], block['id'], row[0], len(row[-1]) >= 4)
                    for row in block['jobs']]
        development[block['id']] = split(requests, {block['id']: block}).jobs
    return train(development, 'new-queue-holdout')


def materialize(freeze, fixture):
    pool = {False: [], True: []}
    for block in fixture['blocks']:
        for row in block['jobs']:
            pool[len(row[-1]) >= 4].append((block['id'], row[0]))
    jitter = freeze['holdout']['arrival_jitter_seconds']
    episodes = []
    for regime in ('normal', 'burst', 'fault'):
        parameters = freeze['holdout'][regime]
        rng = Random(parameters['seed'])
        for i in range(parameters['blocks']):
            requests = []
            for gpu in (False, True):
                label = 'gpu' if gpu else 'cpu'
                count = parameters['gpu_eligible' if gpu else 'cpu_only']
                spacing = parameters[f'{label}_spacing']
                offset = rng.uniform(0.0, spacing)
                for ordinal, (block, request) in enumerate(rng.sample(pool[gpu], count)):
                    arrival = round(max(0, offset+ordinal*spacing+rng.uniform(-jitter,jitter)), 6)
                    requests.append([f'{label}-{ordinal:02}', arrival, block, request, gpu])
            requests.sort(key=lambda row: (row[1], row[0]))
            episodes.append({
                'id': f'{regime}-{i+1:02}', 'regime': regime,
                'outage': [parameters['gpu_intake_stops_at_seconds'], parameters['gpu_intake_restarts_at_seconds']]
                if regime == 'fault' else None,
                'requests': requests,
            })
    return {'format': 1, 'protocol_commit': freeze['protocol_commit'], 'episodes': episodes}


def main():
    if len(sys.argv) != 2:
        raise SystemExit('usage: workload.py output_manifest.json')
    freeze, fixture = load_inputs()
    Path(sys.argv[1]).write_text(json.dumps(materialize(freeze, fixture), indent=2) + '\n')


if __name__ == '__main__':
    main()
