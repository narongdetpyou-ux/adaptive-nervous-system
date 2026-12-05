"""Execute the prototype's CPU FIFO route against the existing Montage workload."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run as shared


def one_request(index, request, products, references, prepared, root, origin):
    folder = root / request.id
    folder.mkdir()
    first = None
    completed = []
    for product_index, name in enumerate(request.products):
        product = products[name]
        work = folder / f'work-{product_index}'
        shared.science.make_work(work)
        for frame_index in range(len(product.frames)):
            started, _ = shared.execute(
                (index, product_index, 0, frame_index), product.key, work, prepared, origin,
            )
            if first is None:
                first = started
        shared.execute((index, product_index, 1, 0), product.key, work, prepared, origin)
        _, hashes = shared.execute((index, product_index, 2, 0), product.key, work, prepared, origin)
        shared.require(hashes == references[name], f'FITS differs from serial reference: {name}')
        (work / 'final').replace(folder / str(product_index))
        shutil.rmtree(work)
        completed.append({'product': name, 'sha256': hashes})
    return folder, first, completed


def dispatch(requests, products, references, prepared, root, destination, workers):
    """Hold one CPU slot for the complete request and publish atomically."""
    origin = time.monotonic()
    pending = {}
    records = {}
    next_request = 0
    peak = 0
    with ThreadPoolExecutor(workers) as pool:
        while next_request < len(requests) or pending:
            while next_request < len(requests) and len(pending) < workers:
                request = requests[next_request]
                if request.at > time.monotonic() - origin:
                    break
                future = pool.submit(
                    one_request, next_request, request, products, references,
                    prepared, root, origin,
                )
                pending[future] = request
                next_request += 1
                peak = max(peak, len(pending))
            if not pending:
                if next_request < len(requests):
                    time.sleep(max(0, requests[next_request].at - (time.monotonic() - origin)))
                continue
            until_arrival = None
            if next_request < len(requests) and len(pending) < workers:
                until_arrival = max(0, requests[next_request].at - (time.monotonic() - origin))
            completed, _ = wait(pending, timeout=until_arrival, return_when=FIRST_COMPLETED)
            for future in completed:
                request = pending.pop(future)
                folder, first, products_done = future.result()
                finished = time.monotonic() - origin
                record = {
                    'id': request.id,
                    'at_seconds': request.at,
                    'first_projection_seconds': first,
                    'finished_seconds': finished,
                    'latency_seconds': finished - request.at,
                    'products': products_done,
                }
                shared.atomic_json(folder / 'request.json', record)
                folder.replace(destination / request.id)
                records[request.id] = record
    shared.require(not pending and len(records) == len(requests), 'Outstanding or unaccounted CPU request')
    return [records[request.id] for request in requests], time.monotonic() - origin, peak


def run(manifest, output, workers):
    products, requests, identity = shared.read_manifest(manifest)
    affinity = os.sched_getaffinity(0)
    shared.require(0 < workers <= len(affinity), 'workers must fit the available logical CPUs')
    tools = {name: shutil.which(name) for name in shared.PROGRAMS}
    shared.require(all(tools.values()), 'Montage executables are required')
    identity.update(
        policy='cpu-fifo', workers=workers,
        montage_sha256={name: shared.file_sha256(Path(path)) for name, path in tools.items()},
        implementation_sha256={
            Path(path).name: shared.file_sha256(Path(path))
            for path in (__file__, shared.__file__, shared.science.__file__, shared.input_format.__file__)
        },
    )
    output.mkdir(parents=True, exist_ok=False)
    shared.atomic_json(output / 'run.json', identity)
    destination = output / 'requests'
    destination.mkdir()
    try:
        shared.science.init_cpu(workers)
        with TemporaryDirectory(prefix='.attempt-', dir=output) as directory:
            root = Path(directory)
            prepared, references = shared.prepare(root, products)
            work = root / 'publish'
            work.mkdir()
            started = shared.child_cpu()
            records, elapsed, peak = dispatch(
                requests, products, references, prepared, work, destination, workers,
            )
            cpu = shared.child_cpu() - started
    finally:
        os.sched_setaffinity(0, affinity)
    summary = {
        'policy': 'cpu-fifo', 'workers': workers, 'cpus': sorted(affinity)[:workers],
        'completed': records, 'pending': [], 'reused': [], 'wall_seconds': elapsed,
        'montage_cpu_seconds': cpu, 'error': None,
        'peak_cpu_leases': peak, 'remaining_cpu_leases': 0,
    }
    shared.atomic_json(output / 'summary.json', summary)
    return summary
