"""Run and compare local Montage workloads with the existing Mosaic policies."""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import fcntl
import json
import os
from pathlib import Path
import resource
import shutil
import sys
from tempfile import TemporaryDirectory
import time

from manifest import file_sha256, read_manifest, require

BENCHMARKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCHMARKS / 'mosaic_v1'))
os.environ.setdefault('ANS_SOURCE', str(BENCHMARKS.parent / 'simulation'))
import queue_engine
import science
import manifest as input_format

POLICIES = {'ans': 'size_600_0.03', 'v5': 'current_v5', 'oldest-ready': 'oldest_ready'}
PROGRAMS = ('mImgtbl', 'mProjExec', 'mOverlaps', 'mDiffExec', 'mFitExec', 'mBgModel', 'mBgExec', 'mAdd')
OUTPUTS = ('m.fits', 'm_area.fits')


def atomic_json(path, value):
    pending = path.with_suffix('.tmp')
    pending.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
    pending.replace(path)


def files_match(folder, expected):
    return all(file_sha256(folder / name) == digest for name, digest in zip(OUTPUTS, expected, strict=True))


def completed_records(destination, requests):
    records = {}
    for request in requests:
        folder = destination / request.id
        if not folder.exists():
            continue
        record = json.loads((folder / 'request.json').read_text())
        require(record['id'] == request.id and len(record['products']) == len(request.products),
                f'Incomplete saved request {request.id}')
        for index, (name, item) in enumerate(zip(request.products, record['products'], strict=True)):
            require(name == item['product'] and files_match(folder / str(index), item['sha256']),
                    f'Invalid saved files for {request.id}/{index}')
        records[request.id] = record
    return records


def prepare(root, products):
    prepared = root / 'prepared'
    references = {}
    for name, product in products.items():
        science.prepare_product(prepared / product.key, product.frames,
                                product.ra, product.dec, product.pixels, product.width, normalize_names=True)
        work = root / 'reference'
        references[name] = science.reference(product.key, work, prepared=prepared)
        shutil.rmtree(work)
    return prepared, references


def execute(task, key, work, prepared, origin):
    started = time.monotonic() - origin
    _, _, stage, frame = task
    if stage == 0:
        science.project(key, work, frame, prepared=prepared)
    elif stage == 1:
        science.background(key, work, prepared=prepared)
    else:
        return started, science.finish(key, work, prepared=prepared)
    return started, None


def run_pending(root, destination, workers, arm, products, requests, records, prepared, references):
    names = dict.fromkeys(name for request in requests for name in request.products)
    counts = {products[name].key: len(products[name].frames) for name in names}
    jobs = [(request.at, [products[name].key for name in request.products]) for request in requests]
    queue = queue_engine.Queue(jobs, counts, arm)
    starts = {}
    outputs = {}
    futures = {}

    origin = time.monotonic()
    with ThreadPoolExecutor(workers) as pool:
        while len(queue.ends) < len(requests):
            now = time.monotonic() - origin
            queue.advance(now)
            for future in tuple(futures):
                if not future.done():
                    continue
                task, work = futures.pop(future)
                index, product_index, stage, _ = task
                request = requests[index]
                name = request.products[product_index]
                try:
                    start, hashes = future.result()
                    if stage == 0:
                        starts[index] = min(start, starts.get(index, start))
                    if hashes is not None:
                        require(hashes == references[name], f'FITS differs from serial reference: {name}')
                        record = outputs.setdefault(index, [])
                        record.append({'product': name, 'sha256': hashes})
                        folder = root / 'publish' / request.id
                        folder.mkdir(parents=True, exist_ok=True)
                        (work / 'final').replace(folder / str(product_index))
                        shutil.rmtree(work)
                        if len(record) == len(request.products):
                            finished = time.monotonic() - origin
                            result = {'id': request.id, 'at_seconds': request.at,
                                      'first_projection_seconds': starts[index],
                                      'finished_seconds': finished,
                                      'latency_seconds': finished - request.at, 'products': record}
                            atomic_json(folder / 'request.json', result)
                            folder.replace(destination / request.id)
                            records[request.id] = result
                except (OSError, RuntimeError, ValueError) as exc:
                    raise RuntimeError(f'{request.id}/{product_index} stage {stage}: {exc}') from exc
                queue.complete(task, now)
            if len(queue.ends) == len(requests):
                break
            queue.admit(now)
            if now >= 60 * queue.tick:
                queue.sample()
            while len(futures) < workers:
                task = queue.pop()
                if task is None:
                    break
                index, product_index, stage, frame = task
                request = requests[index]
                product = products[request.products[product_index]]
                work = root / 'work' / str(index) / str(product_index)
                if stage == 0 and frame == 0:
                    science.make_work(work)
                futures[pool.submit(execute, task, product.key, work, prepared, origin)] = (task, work)
            wake = 60 * queue.tick
            if queue.next_job < len(requests):
                wake = min(wake, requests[queue.next_job].at)
            delay = max(0, wake - (time.monotonic() - origin))
            if futures:
                wait(futures, timeout=delay, return_when=FIRST_COMPLETED)
            else:
                time.sleep(delay)
    return time.monotonic() - origin


def child_cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def run(manifest, output, policy, workers):
    products, requests, identity = read_manifest(manifest)
    require(0 < workers <= len(os.sched_getaffinity(0)), 'workers must fit the available logical CPUs')
    fingerprint = {}
    for name in PROGRAMS:
        executable = shutil.which(name)
        require(executable is not None, f'Montage program missing from PATH: {name}')
        fingerprint[name] = file_sha256(Path(executable))
    identity.update(policy=policy, workers=workers, montage_sha256=fingerprint)
    identity['implementation_sha256'] = {
        source.name: file_sha256(source)
        for source in (Path(__file__), Path(input_format.__file__), Path(science.__file__), Path(queue_engine.__file__))
    }
    output.mkdir(parents=True, exist_ok=True)
    with (output / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        configuration = output / 'run.json'
        if configuration.exists():
            require(json.loads(configuration.read_text()) == identity,
                    'Output belongs to different inputs, tools or policy. Choose a new output directory.')
        else:
            require(not any(path.name != '.lock' for path in output.iterdir()), 'Choose an empty output directory')
            atomic_json(configuration, identity)
        destination = output / 'requests'
        destination.mkdir(exist_ok=True)
        records = completed_records(destination, requests)
        reused = list(records)
        pending = [request for request in requests if request.id not in records]
        error = None
        wall_seconds = None
        cpu_seconds = 0 if not pending else None
        affinity = os.sched_getaffinity(0)
        try:
            science.init_cpu(workers)
            with TemporaryDirectory(prefix='.attempt-', dir=output) as directory:
                if pending:
                    root = Path(directory)
                    used = dict.fromkeys(name for request in pending for name in request.products)
                    prepared, references = prepare(root, {name: products[name] for name in used})
                    cpu_before = child_cpu()
                    wall_seconds = run_pending(root, destination, workers, POLICIES[policy],
                                               products, pending, records, prepared, references)
                    cpu_seconds = child_cpu() - cpu_before
        except (OSError, ValueError, RuntimeError) as exc:
            error = str(exc)
        finally:
            os.sched_setaffinity(0, affinity)
        summary = {'policy': policy, 'workers': workers, 'cpus': sorted(affinity)[:workers],
                   'completed': [records[request.id] for request in requests if request.id in records],
                   'pending': [request.id for request in requests if request.id not in records],
                   'reused': reused, 'wall_seconds': wall_seconds,
                   'montage_cpu_seconds': cpu_seconds, 'error': error}
        atomic_json(output / 'summary.json', summary)
        if error is not None:
            raise RuntimeError(error)
        return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--policy', default='ans', choices=POLICIES)
    parser.add_argument('--workers', default=4, type=int)
    args = parser.parse_args()
    try:
        report = run(args.manifest.resolve(), args.output.resolve(), args.policy, args.workers)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        parser.exit(1, f'{parser.prog}: {exc}\n')
    print(f"{len(report['completed'])} requests complete ({len(report['reused'])} reused). "
          f"Report: {args.output / 'summary.json'}")


if __name__ == '__main__':
    main()
