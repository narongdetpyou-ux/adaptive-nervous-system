"""Record and verify CPU evidence from a fresh Mosaic queue run."""
import argparse
from collections import Counter
import fcntl
import json
from pathlib import Path
from threading import Lock
import time
from unittest.mock import patch

from manifest import file_sha256, number, read_manifest, require
import run as runner

STAGES = ('projection', 'background', 'coadd')
_RUNNER_LOCK = Lock()


class StageEvidence:
    def __init__(self):
        self.origin = None
        self.admitted = {}
        self.published = {}
        self.events = []
        self.lock = Lock()

    def measure(self, execute, request_id, task, key, work, prepared, origin):
        _, product, stage, frame = task
        start = time.monotonic() - origin
        status = 'failed'
        try:
            result = execute(task, key, work, prepared, origin)
            start = result[0]
            status = 'complete'
            return result
        finally:
            event = {'request_id': request_id, 'product_index': product, 'stage': STAGES[stage],
                     'frame_index': frame if stage == 0 else None, 'status': status,
                     'started_seconds': start, 'ended_seconds': time.monotonic() - origin}
            with self.lock:
                self.events.append(event)

    def report(self, requests, manifest_sha256, output, complete):
        summary_path = output / 'summary.json'
        configuration_path = output / 'run.json'
        return {
            'version': 1,
            'clock': 'monotonic_seconds_since_queue_start',
            'backend': 'CPU',
            'gpu_status': 'NOT_EVALUATED',
            'status': 'complete' if complete else 'incomplete',
            'manifest_sha256': manifest_sha256,
            'configuration_sha256': file_sha256(configuration_path) if configuration_path.exists() else None,
            'summary_sha256': file_sha256(summary_path) if summary_path.exists() else None,
            'requests': [{'id': request.id, 'at_seconds': request.at,
                          'admitted_seconds': self.admitted.get(request.id),
                          'published_seconds': self.published.get(request.id)} for request in requests],
            'stages': sorted(self.events, key=lambda event: event['started_seconds']),
        }


class QueueClock:
    """Capture the runner's queue origin without changing the scheduler's clock."""

    def __init__(self, evidence):
        self.evidence = evidence
        self.capture_origin = False

    def monotonic(self):
        now = time.monotonic()
        if self.capture_origin:
            self.evidence.origin = now
            self.capture_origin = False
        return now

    sleep = staticmethod(time.sleep)


def run_traced(manifest, output, policy, workers, requests, evidence):
    # The archived runner is byte-pinned. Keep the observers scoped to this CLI
    # run and leave the timing and output semantics of that runner alone.
    clock = QueueClock(evidence)
    execute = runner.execute

    class TracedQueue(runner.queue_engine.Queue):
        def __init__(self, *args):
            super().__init__(*args)
            clock.capture_origin = True

        def admit(self, now):
            previous = self.next_job
            super().admit(now)
            if self.next_job != previous:
                admitted = time.monotonic() - evidence.origin
                for request in requests[previous:self.next_job]:
                    evidence.admitted[request.id] = admitted

        def complete(self, task, now):
            super().complete(task, now)
            if task[0] in self.ends:
                # The runner publishes the request directory before this call.
                evidence.published[requests[task[0]].id] = time.monotonic() - evidence.origin

    def traced_execute(task, key, work, prepared, origin):
        require(origin == evidence.origin, 'Stage evidence lost the queue clock origin')
        return evidence.measure(execute, requests[task[0]].id, task, key, work, prepared, origin)

    with (patch.object(runner, 'time', clock), patch.object(runner, 'execute', traced_execute),
          patch.object(runner.queue_engine, 'Queue', TracedQueue)):
        return runner.run(manifest, output, policy, workers)


def record(manifest, output, policy, workers):
    _, requests, identity = read_manifest(manifest)
    output.mkdir(parents=True, exist_ok=False)
    evidence = StageEvidence()
    summary_path = output / 'summary.json'
    summary = None
    try:
        with _RUNNER_LOCK:
            summary = run_traced(manifest, output, policy, workers, requests, evidence)
    finally:
        with (output / '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            complete = summary is not None and not (summary['pending'] or summary['error'] or summary['reused'])
            if complete:
                actual = json.loads(summary_path.read_text())
                check(actual == summary, 'saved summary changed while recording')
                configuration = json.loads((output / 'run.json').read_text())
                check(configuration['manifest_sha256'] == identity['manifest_sha256'] and
                      configuration['input_sha256'] == identity['input_sha256'],
                      'input identity changed while recording')
            runner.atomic_json(output / 'stage-evidence.json', evidence.report(
                requests, identity['manifest_sha256'], output, complete,
            ))


def check(condition, message):
    require(condition, f'Stage evidence incomplete: {message}')


def event_intervals(events):
    intervals = {}
    for event in events:
        stage = event['stage']
        frame = event['frame_index']
        check(stage in STAGES and type(event['product_index']) is int and
              (type(frame) is int if stage == 'projection' else frame is None), 'invalid stage identity')
        key = (event['request_id'], event['product_index'], stage, frame)
        check(key not in intervals, f'duplicate stage {key}')
        start = number(event['started_seconds'], 'started_seconds')
        end = number(event['ended_seconds'], 'ended_seconds')
        check(event['status'] == 'complete' and 0 <= start <= end, f'failed or out-of-order stage {key}')
        intervals[key] = (start, end)
    return intervals


def verify(manifest, output):
    products, requests, identity = read_manifest(manifest)
    summary_path = output / 'summary.json'
    configuration_path = output / 'run.json'
    summary = json.loads(summary_path.read_text())
    configuration = json.loads(configuration_path.read_text())
    evidence = json.loads((output / 'stage-evidence.json').read_text())
    check(evidence['version'] == 1 and evidence['clock'] == 'monotonic_seconds_since_queue_start' and
          evidence['backend'] == 'CPU' and evidence['gpu_status'] == 'NOT_EVALUATED',
          'unknown CPU evidence format')
    check(evidence['status'] == 'complete' and not (summary['error'] or summary['pending'] or summary['reused']),
          'expected one fresh and successful run')
    check(evidence['manifest_sha256'] == identity['manifest_sha256'] and
          evidence['summary_sha256'] == file_sha256(summary_path), 'manifest or summary SHA-256 mismatch')
    check(configuration['manifest_sha256'] == identity['manifest_sha256'] and
          configuration['input_sha256'] == identity['input_sha256'], 'recorded input identity mismatch')
    check(evidence['configuration_sha256'] == file_sha256(configuration_path) and
          configuration['policy'] == summary['policy'] and configuration['workers'] == summary['workers'],
          'recorded configuration mismatch')
    expected_ids = [request.id for request in requests]
    for rows in (summary['completed'], evidence['requests']):
        check([row['id'] for row in rows] == expected_ids, 'requests differ from manifest')
    saved = runner.completed_records(output / 'requests', requests)
    check(set(saved) == set(expected_ids) and
          [saved[name] for name in expected_ids] == summary['completed'], 'saved requests differ from summary')

    intervals = event_intervals(evidence['stages'])
    counts = Counter()
    wall = number(summary['wall_seconds'], 'wall_seconds')
    for request, result, timestamps in zip(requests, summary['completed'], evidence['requests'], strict=True):
        name = request.id
        admitted = number(timestamps['admitted_seconds'], 'admitted_seconds')
        published = number(timestamps['published_seconds'], 'published_seconds')
        first = number(result['first_projection_seconds'], 'first_projection_seconds')
        finished = number(result['finished_seconds'], 'finished_seconds')
        check(request.at == timestamps['at_seconds'] == result['at_seconds'] and
              request.at <= admitted <= first <= finished <= published <= wall and
              number(result['latency_seconds'], 'latency_seconds') == finished - request.at,
              f'out-of-order request {name}')
        check(tuple(product['product'] for product in result['products']) == request.products,
              f'products differ from manifest for {name}')
        previous = admitted
        first_project = None
        for index, product in enumerate(request.products):
            def consume(stage, frame=None):
                key = (name, index, stage, frame)
                check(key in intervals, f'missing stage {key}')
                counts[stage] += 1
                return intervals.pop(key)

            projections = [consume('projection', frame) for frame in range(len(products[product].frames))]
            background = consume('background')
            coadd = consume('coadd')
            started = min(start for start, _ in projections)
            check(previous <= started and max(end for _, end in projections) <= background[0] and
                  background[1] <= coadd[0] and coadd[1] <= finished,
                  f'out-of-order stages for {name}/{index}')
            previous = coadd[1]
            if first_project is None:
                first_project = started
        check(first_project == first, f'first projection differs from summary for {name}')
    check(not intervals, 'unexpected stages remain')
    return {'status': 'PASS', 'backend': 'CPU', 'gpu_status': 'NOT_EVALUATED',
            'requests': len(requests), 'products': counts['coadd'],
            'stages': {stage: counts[stage] for stage in STAGES}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    recording = commands.add_parser('record', help='Record a fresh CPU run')
    verification = commands.add_parser('verify', help='Verify existing evidence without rerunning')
    for command in (recording, verification):
        command.add_argument('manifest', type=Path)
        command.add_argument('--output', type=Path, required=True)
    recording.add_argument('--policy', default='oldest-ready', choices=runner.POLICIES)
    recording.add_argument('--workers', default=4, type=int)
    args = parser.parse_args()
    try:
        if args.action == 'record':
            record(args.manifest, args.output, args.policy, args.workers)
        report = verify(args.manifest, args.output)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f'{parser.prog}: {exc}\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
