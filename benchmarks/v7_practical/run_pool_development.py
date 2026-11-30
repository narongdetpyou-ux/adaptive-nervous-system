"""Compare original FIFO, reused-worker FIFO, and adaptive V7 on development pages."""

import argparse
from contextlib import contextmanager
from functools import cache
import heapq
from importlib.metadata import entry_points
import json
import multiprocessing
import os
from pathlib import Path
import resource
import subprocess
import sys
from time import monotonic, process_time, sleep

import numpy as np

from cgroup_ocr import CPU_COUNT
from pool_policy import RemainingWorkPolicy


ARMS = ('cli_fifo', 'pool_fifo', 'v7_pool')
BATCHES = {
    'short': ('PPN749899069', 'PPN799145335', 'PPN879249315', 'PPN781556694'),
    'long': ('PPN735780412',),
}


@cache
def processor(name):
    entry, = entry_points(group='console_scripts', name=name)
    return entry.load()


@contextmanager
def log_stage(path):
    # OCR-D and native libraries can retain their original stdout/stderr streams.
    # Redirect the file descriptors so their logs also follow the current page.
    saved_fds = [os.dup(fd) for fd in (1, 2)]
    with path.open('wb') as output:
        try:
            for fd in (1, 2):
                os.dup2(output.fileno(), fd)
            yield
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            for fd, saved in enumerate(saved_fds, start=1):
                os.dup2(saved, fd)
                os.close(saved)


def worker_stage(directory, stage, reuse):
    from run_ocr_development import STAGES

    name, command, group_in, group_out, parameters = STAGES[stage]
    args = ['-m', 'mets.xml', '-I', group_in, '-O', group_out, *parameters]
    started = process_time()
    child_seconds_before = children_cpu_seconds()
    previous_directory = Path.cwd()
    try:
        os.chdir(directory)
        with log_stage(directory / f'{name}.log'):
            if reuse:
                status = processor(command).main(args=args, prog_name=command, standalone_mode=False)
                if status not in (None, 0):
                    raise RuntimeError(f'{command} returned {status}')
            else:
                subprocess.run([command, *args], check=True, timeout=900)
    except (Exception, SystemExit) as error:
        raise RuntimeError(f'{name} failed for {directory}: {error}') from error
    finally:
        os.chdir(previous_directory)
    return process_time() - started + children_cpu_seconds() - child_seconds_before


def children_cpu_seconds():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def run_batch(arm, pages, directories, reference, timeout):
    from run_live_development import finish_page
    from run_ocr_development import STAGES

    queues = [list(range(len(pages))), [], []]
    running = [{}, {}, {}]
    done = {}
    events = []
    policy = RemainingWorkPolicy(len(pages)) if arm == 'v7_pool' else None

    with multiprocessing.get_context('fork').Pool(CPU_COUNT) as workers:
        origin = monotonic()
        while len(done) < len(pages):
            for stage, active in enumerate(running):
                for index, (result, started) in tuple(active.items()):
                    if not result.ready():
                        continue
                    seconds = result.get()
                    finished = monotonic() - origin
                    events.append({'page_index': index, 'stage': stage, 'start': started,
                                   'finish': finished, 'cpu_seconds': seconds})
                    del active[index]
                    if policy is not None:
                        policy.observe(stage, seconds)
                    if stage + 1 < len(STAGES):
                        heapq.heappush(queues[stage + 1], index)
                    else:
                        page = pages[index]
                        verified = finish_page(directories[index], page, reference[page['ppn'], page['page']])
                        done[index] = {
                            'ppn': page['ppn'], 'page': page['page'], **verified,
                            'seconds': monotonic() - origin,
                        }

            if monotonic() - origin > timeout:
                raise TimeoutError('Incomplete pooled OCR batch')
            while sum(map(len, running)) < CPU_COUNT and any(queues):
                if policy is None:
                    stage = min((i for i, queue in enumerate(queues) if queue),
                                key=lambda i: (queues[i][0], -i))
                else:
                    stage = policy.select(queues, list(map(len, running)))
                index = heapq.heappop(queues[stage])
                started = monotonic() - origin
                result = workers.apply_async(worker_stage, (directories[index], stage, arm != 'cli_fifo'))
                running[stage][index] = result, started
            if len(done) < len(pages):
                sleep(.02)

    rows = [done[index] for index in range(len(pages))]
    elapsed = [row['seconds'] for row in rows]
    return {
        'arm': arm, 'pages': rows, 'stage_events': events,
        'cpu_seconds': sum(event['cpu_seconds'] for event in events),
        'p95_seconds': float(np.quantile(elapsed, .95, method='linear')),
        'p99_seconds': float(np.quantile(elapsed, .99, method='linear')),
        'makespan_seconds': max(elapsed),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('development', 'tessdata', 'output', 'reference'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--batch', choices=BATCHES, required=True)
    parser.add_argument('--arm', choices=ARMS, required=True)
    parser.add_argument('--timeout', type=int, default=1800)
    args = parser.parse_args()
    data, tessdata, output, reference = (
        args.development.resolve(), args.tessdata.resolve(), args.output.resolve(), args.reference.resolve())
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != CPU_COUNT:
        parser.error('Set affinity to exactly four logical CPUs for all methods and the reference')
    os.environ.update(TESSDATA_PREFIX=str(tessdata), OMP_THREAD_LIMIT='1', OMP_NUM_THREADS='1',
                      OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1')
    # tesserocr resolves its default data directory when the module is imported.
    from run_live_development import initialize_pages, read_independent_reference
    from run_ocr_development import ROOT, digest, verify_manifest

    manifest, works = verify_manifest(data)
    models = {file.name: digest(file) for file in sorted(tessdata.glob('*.traineddata'))}
    profile = json.loads((ROOT / 'development_ocr_summary.json').read_text())
    if models != profile['ocr_environment']['model_sha256']:
        raise ValueError('The model hashes differ from the development reference')
    pages = [page for ppn in BATCHES[args.batch] for page in sorted(works[ppn], key=lambda p: p['page'])]
    expected, reference_sha256 = read_independent_reference(reference, manifest, pages, models)
    output.mkdir(parents=True)
    directories = initialize_pages(data, output, pages)
    receipt = run_batch(args.arm, pages, directories, expected, args.timeout)
    receipt.update({
        'batch': args.batch, 'cpu_affinity': cpus, 'works': list(BATCHES[args.batch]),
        'archive_sha256': manifest['archive_sha256'], 'validation_members_read': 0,
        'reference_summary_sha256': reference_sha256,
    })
    (output / 'timing.json').write_text(json.dumps(receipt, allow_nan=False) + '\n')
    print(json.dumps({k: receipt[k] for k in ('batch', 'arm', 'cpu_seconds', 'p95_seconds',
                                             'p99_seconds', 'makespan_seconds')}), flush=True)


if __name__ == '__main__':
    main()
