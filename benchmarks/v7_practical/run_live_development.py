"""Release genuine development pages into a live, CPU-constrained OCR-D pipeline."""

import argparse
import heapq
import json
import os
from pathlib import Path
import platform
import shutil
import signal
from time import monotonic, sleep

import numpy as np
from ocrd import Resolver

from audit_development_outputs import canonical_output
from cgroup_ocr import CPU_COUNT, StageGroups, quotas_for_staff
from controllers import make_controller
from probe_cpu_quota import scope
from quota_policy import propose
from run_ocr_development import ROOT, STAGES, digest, page_id, verify_manifest
from v4_environment import REGIME_CONFIGS, project_action


ENVIRONMENT = REGIME_CONFIGS['legacy_instant']
NO_CONTROLLER = {'static_equal', 'static_calibrated', 'static_best_dev', 'shared_fifo', 'v7_moves_off'}
OCR_CANONICALIZATION = 'page-xml-excluding-metadata-v1'


def read_independent_reference(directory, manifest, pages, models):
    summary_path = directory / 'summary.json'
    summary = json.loads(summary_path.read_text())
    if (summary['archive_sha256'] != manifest['archive_sha256'] or summary['validation_members_read'] != 0
            or summary['workspace_page_limit'] != 1 or summary['model_sha256'] != models
            or summary['host']['kernel'] != platform.release()
            or summary['host']['cpus'] != sorted(os.sched_getaffinity(0))):
        raise ValueError('Expected a per-page reference from this runner with the same inputs and models')
    expected_pages = {(page['ppn'], page['page']) for page in pages}
    expected = {}
    for work in summary['results_by_work']:
        for row in work['pages']:
            key = work['ppn'], row['page']
            if key not in expected_pages:
                continue
            path = directory / row['ocr_path']
            if key in expected or digest(path) != row['ocr_sha256']:
                raise ValueError(f'Duplicated or modified independent OCR result: {key}')
            expected[key] = canonical_output(path)
    if expected.keys() != expected_pages:
        raise ValueError('The independent OCR reference lacks requested pages')
    return expected, digest(summary_path)


def initialize_pages(data, output, pages):
    workspaces = []
    for page in pages:
        directory = output / page['ppn'] / page_id(page)
        workspace = Resolver().workspace_from_nothing(str(directory))
        (directory / 'OCR-D-IMG').mkdir()
        pid = page_id(page)
        filename = f'OCR-D-IMG/{pid}.tif'
        shutil.copyfile(data / page['tif']['file'], directory / filename)
        workspace.add_file('OCR-D-IMG', page_id=pid, file_id=f'OCR-D-IMG_{pid}',
                           local_filename=filename, mimetype='image/tiff')
        workspace.save_mets()
        workspaces.append(directory)
    return workspaces


def finish_page(directory, page, expected):
    workspace = Resolver().workspace_from_url(str(directory / 'mets.xml'))
    files = list(workspace.mets.find_files(fileGrp='OCR-D-OCR'))
    if len(files) != 1 or files[0].pageId != page_id(page):
        raise ValueError(f'OCR output does not match the page ID: {directory}')
    path = directory / files[0].local_filename
    canonical = canonical_output(path)
    if canonical != expected:
        evidence = directory / 'ocr-mismatch'
        evidence.mkdir()
        receipt = {
            'ppn': page['ppn'],
            'page': page['page'],
            'input_sha256': page['tif']['sha256'],
            'expected_canonical_sha256': expected,
            'actual_canonical_sha256': canonical,
            'actual_sha256': digest(path),
        }
        (evidence / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
        shutil.copyfile(path, evidence / 'ocr.xml')
        for name, *_ in STAGES:
            shutil.copyfile(directory / f'{name}.log', evidence / f'{name}.log')
        raise ValueError(f'Canonical OCR differs from the independent development reference: {receipt}')
    # The recorded completion comes after the result and METS are durable.
    for artifact in (path, directory / 'mets.xml'):
        with artifact.open('rb') as f:
            os.fsync(f.fileno())
    for folder in (path.parent, directory):
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return {'ocr_canonical_sha256': canonical, 'ocr_sha256': digest(path)}


def start_stage(groups, directory, stage):
    name, processor, group_in, group_out, config = STAGES[stage]
    command = [processor, '-m', 'mets.xml', '-I', group_in, '-O', group_out, *config]
    with (directory / f'{name}.log').open('wb') as log:
        return groups.launch(stage, command, directory, log)


def next_ready(queues, running, groups):
    if groups.shared:
        if sum(map(len, running)) >= CPU_COUNT:
            return None
        return min((i for i, q in enumerate(queues) if q), key=lambda i: (queues[i][0], -i), default=None)
    return next((i for i, q in enumerate(queues) if q and len(running[i]) < groups.capacity(i)), None)


def run_batch(groups, pages, workspaces, expected, arm, staff, unit, tick_seconds, policy_seed, timeout):
    controller = None
    if arm not in NO_CONTROLLER and arm != 'v7_candidate':
        uniforms = np.random.default_rng(policy_seed).random(int(timeout / tick_seconds) + 2)
        controller = make_controller(arm, ENVIRONMENT, uniforms=uniforms)
    queues = [list(range(len(pages))), [], []]
    running = [{}, {}, {}]
    done = {}
    flow = np.zeros(3)
    history = []
    samples = []
    decisions = []
    stage_events = []
    last_move = -10**9
    tick = 0
    groups.initialize(quotas_for_staff(staff, ENVIRONMENT))
    origin = monotonic()
    try:
        while len(done) < len(pages):
            for s, stages in enumerate(running):
                for index, (proc, launched) in tuple(stages.items()):
                    status = proc.poll()
                    if status is None:
                        continue
                    if status != 0:
                        raise RuntimeError(f'{STAGES[s][0]} exited {status} for {workspaces[index]}')
                    stage_events.append({'page_index': index, 'stage': s, 'start': launched,
                                         'finish': monotonic() - origin})
                    del stages[index]
                    flow[s] += unit
                    if s < 2:
                        heapq.heappush(queues[s + 1], index)
                    else:
                        p = pages[index]
                        checks = finish_page(workspaces[index], p, expected[p['ppn'], p['page']])
                        done[index] = {**checks, 'seconds': monotonic() - origin}
            now = monotonic() - origin
            if now > timeout:
                raise TimeoutError('Incomplete live batch')
            if now >= tick * tick_seconds:
                queue = np.array([len(q) + len(tasks) for q, tasks in zip(queues, running, strict=True)]) * unit
                ledger = groups.snapshot(tick, now)
                row = {'tick': tick, 'queue': queue.tolist(), 'flow': flow.tolist()}
                samples.append((ledger, row))
                delta = np.zeros(3)
                note = {'reason': 'fixed_or_shared'}
                if arm == 'v7_candidate':
                    delta, note = propose(ENVIRONMENT, samples, staff, last_move, closed_batch=True)
                elif controller is not None:
                    if tick > 0:
                        controller.observe(tick - 1, staff.copy(), flow.copy(), queue.copy())
                        history = (history + [queue.copy()])[-5:]
                    raw, note = controller.decide(tick, queue.copy(), history, staff.copy(),
                                                  len(pages) * unit if tick == 0 else 0)
                    delta = project_action(staff, raw, ENVIRONMENT)
                if np.any(delta):
                    groups.apply(quotas_for_staff(staff + delta, ENVIRONMENT))
                    staff = staff + delta
                    last_move = tick
                decisions.append({
                    'ledger_before': ledger, **row, 'delta': delta.tolist(), 'staff_after': staff.tolist(),
                    'read_back_after_us': groups.quotas.copy(), 'decision': note,
                })
                flow[:] = 0
                tick += 1
            while (stage := next_ready(queues, running, groups)) is not None:
                index = heapq.heappop(queues[stage])
                running[stage][index] = (start_stage(groups, workspaces[index], stage), monotonic() - origin)
            if len(done) < len(pages):
                sleep(0.02)
    finally:
        for tasks in running:
            for proc, _ in tasks.values():
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
    rows = [{**done[i], 'ppn': pages[i]['ppn'], 'page': pages[i]['page']} for i in range(len(pages))]
    elapsed = [r['seconds'] for r in rows]
    return {
        'status': 'DEVELOPMENT_COMPLETE', 'arm': arm, 'pages': rows, 'decisions': decisions,
        'stage_events': stage_events, 'p95_seconds': float(np.quantile(elapsed, 0.95, method='linear')),
        'p99_seconds': float(np.quantile(elapsed, 0.99, method='linear')),
        'makespan_seconds': max(elapsed),
        'applied_moves': sum(any(row['delta']) for row in decisions),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('development', 'tessdata', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--work', required=True, action='append', help='One or more complete development PPNs')
    parser.add_argument('--arm', required=True)
    parser.add_argument('--unit', required=True)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--staff', type=float, nargs=3, default=[69, 69, 69])
    parser.add_argument('--policy-seed', type=int, default=11)
    parser.add_argument('--timeout', type=int, default=1800)
    args = parser.parse_args()
    data, tessdata, output = (p.resolve() for p in (args.development, args.tessdata, args.output))
    manifest, works = verify_manifest(data)
    if len(set(args.work)) != len(args.work) or any(ppn not in works for ppn in args.work):
        parser.error('--work must select unique works in the declared development partition')
    protocol = json.loads((ROOT / 'protocol.json').read_text())
    supported = {row['id'] for row in protocol['historical_controllers']} | NO_CONTROLLER | {
        'capacity_balance', 'v7_candidate',
    }
    if args.arm not in supported:
        parser.error(f'Unsupported live arm: {args.arm}')
    if args.arm not in {'static_calibrated', 'static_best_dev'} and args.staff != [69, 69, 69]:
        parser.error('The declared initial staff is 69/69/69 for this arm')
    if len(os.sched_getaffinity(0)) != CPU_COUNT:
        raise ValueError('The live study requires four available logical CPUs')
    os.environ.update(TESSDATA_PREFIX=str(tessdata), OMP_THREAD_LIMIT='1', OMP_NUM_THREADS='1',
                      OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1')
    profile = json.loads((ROOT / 'development_ocr_summary.json').read_text())
    models = {file.name: digest(file) for file in sorted(tessdata.glob('*.traineddata'))}
    if models != profile['ocr_environment']['model_sha256']:
        raise ValueError('The model hashes differ from the development reference')
    pages = [page for ppn in args.work for page in sorted(works[ppn], key=lambda x: x['page'])]
    expected, reference_sha256 = read_independent_reference(args.reference, manifest, pages, models)
    output.mkdir(parents=True)
    workspaces = initialize_pages(data, output, pages)
    tick_seconds = protocol['controller_interface']['tick_seconds']
    mean_cpu = sum(profile['stage_cpu_seconds'].values()) / (3 * profile['pages_checked'])
    units_per_page = round(200 * mean_cpu * ENVIRONMENT.budget / (CPU_COUNT * tick_seconds))
    groups = StageGroups(scope(args.unit), args.arm == 'shared_fifo')
    try:
        result = run_batch(groups, pages, workspaces, expected, args.arm, np.array(args.staff), units_per_page,
                           tick_seconds, args.policy_seed, args.timeout)
    finally:
        groups.close()
    result.update({
        'archive_sha256': manifest['archive_sha256'], 'works': args.work, 'validation_members_read': 0,
        'ocr_canonicalization': OCR_CANONICALIZATION,
        'reference_summary_sha256': reference_sha256,
        'kernel': platform.release(), 'cpu_affinity': sorted(os.sched_getaffinity(0)), 'units_per_page': units_per_page,
        'policy_seed': args.policy_seed, 'tick_seconds': tick_seconds,
    })
    (output / 'timing.json').write_text(json.dumps(result, default=lambda x: x.item(), allow_nan=False) + '\n')
    print(json.dumps({k: result[k] for k in ('status', 'arm', 'works', 'p95_seconds', 'makespan_seconds', 'applied_moves')}))


if __name__ == '__main__':
    main()
