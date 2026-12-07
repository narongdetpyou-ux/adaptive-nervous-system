"""Deterministic oldest-fit replay of the preregistered MIT Supercloud prefix."""

import argparse
from collections import Counter, defaultdict, deque
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import heapq
import json
from pathlib import Path
import platform
import subprocess


SOURCE_URL = (
    'https://mit-supercloud-dataset.s3.us-west-2.amazonaws.com/datacenter-challenge/202201/slurm-log.csv'
)
SOURCE_SIZE = 103_165_427
SOURCE_SHA256 = '27259e5b8e6daecd80b7853126af40ba759bc25edc9053fc174ef7a4f186aa01'
PROTOCOL_COMMIT = 'cd906d3050b8a9e6b5512ddfc7ac6cb319761c65'
PROTOCOL_PATH = 'docs/protocols/KHAMQ_MIT_CLUSTER_BASELINE_FREEZE_TH.md'
FIELDS = {
    'id_job', 'id_array_job', 'id_array_task', 'array_max_tasks', 'partition', 'constraints',
    'cpus_req', 'tres_req', 'tres_alloc', 'time_submit', 'time_eligible', 'time_start', 'time_end',
    'time_suspended', 'state', 'exit_code', 'derived_ec',
}
CONSTRAINTS = {'xeon-g6', 'xeon-g6&6248'}
NODE_COUNT = 224
NODE_CAPACITY = (40, 384_000, 2)
STANDALONE = 4_294_967_294


def boundary(month):
    return int(datetime(2021, month, 1, tzinfo=timezone.utc).timestamp())


START, DEV_START, CAL_START, HOLDOUT_START, HOLDOUT_END = map(boundary, (1, 2, 6, 8, 10))
WINDOWS = {'warmup': (START, DEV_START), 'dev': (DEV_START, CAL_START), 'cal': (CAL_START, HOLDOUT_START)}
REVIEWER_WINDOW = (HOLDOUT_START, HOLDOUT_END)


def window_of(submit):
    if submit < DEV_START:
        return 'warmup'
    if submit < CAL_START:
        return 'dev'
    return 'cal' if submit < HOLDOUT_START else 'holdout'


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


@dataclass(frozen=True)
class Request:
    job_id: int
    submit: int
    eligible: int
    demand: tuple[int, int, int]
    array_id: int | None


@dataclass(frozen=True)
class Scheduled:
    node: int
    start: int
    finish: int


def parse_tres(field):
    parsed = {}
    for token in field.split(','):
        resource, quantity = map(int, token.split('='))
        if resource in parsed or quantity < 0:
            raise ValueError('Duplicate resource or negative TRES quantity')
        parsed[resource] = quantity
    return parsed


def resources(tres):
    return tuple(tres.get(resource, 0) for resource in (1, 2, 4, 1001, 1002))


def requested_class(row):
    try:
        _, _, _, tesla, volta = resources(parse_tres(row['tres_req']))
    except (TypeError, ValueError):
        return 'unknown'
    if tesla:
        return 'unsupported_gpu'
    return 'v100' if volta else 'cpu'


def source_gate(row):
    if row['partition'] != 'normal' or row['constraints'] not in CONSTRAINTS:
        return 'outside_partition_or_constraints', None
    try:
        requested = resources(parse_tres(row['tres_req']))
        allocated = resources(parse_tres(row['tres_alloc']))
        cores, ram, nodes, tesla, volta = requested
        cpus_req = int(row['cpus_req'])
        submit, eligible, start, finish = (
            int(row[field]) for field in ('time_submit', 'time_eligible', 'time_start', 'time_end')
        )
    except (TypeError, ValueError):
        return 'unusable_record', None

    if (nodes != 1 or tesla != 0 or not 1 <= cores <= NODE_CAPACITY[0]
            or not 1 <= ram <= NODE_CAPACITY[1] or not 0 <= volta <= NODE_CAPACITY[2]):
        return 'unsupported_requested_resources', None
    if cores != cpus_req:
        return 'inconsistent_cpu_request', None
    if requested != allocated:
        return 'request_allocation_mismatch', None
    if (row['state'], row['exit_code'], row['derived_ec']) != ('3', '0', '0'):
        return 'source_outcome_not_successful', None
    if row['time_suspended'] != '0':
        return 'source_suspension', None
    if not 0 < submit <= eligible <= start < finish:
        return 'noncausal_timestamp', None
    return None, ((cores, ram, volta), eligible, finish - start)


def read_prefix(path, stop=HOLDOUT_START):
    if stop not in (CAL_START, HOLDOUT_START, HOLDOUT_END):
        raise ValueError('Requested date is not a registered cutoff')
    if path.stat().st_size != SOURCE_SIZE or digest(path) != SOURCE_SHA256:
        raise ValueError('Input is not the frozen MIT Supercloud slurm-log.csv')
    offered = Counter()
    exclusions = defaultdict(Counter)
    by_requested_class = defaultdict(Counter)
    exclusions_by_requested_class = defaultdict(Counter)
    submissions = defaultdict(set)
    limits = defaultdict(set)
    job_ids = set()
    provisional = []
    uninspected_future_rows = 0
    with path.open(encoding='utf-8', newline='') as file:
        rows = csv.DictReader(file)
        if rows.fieldnames is None or not FIELDS.issubset(rows.fieldnames):
            raise ValueError('Missing preregistered Slurm columns')
        for row in rows:
            submit = int(row['time_submit'])
            if submit >= stop:
                uninspected_future_rows += 1
                continue
            if submit < START:
                raise ValueError('Submission predates the preregistered warm-up')
            role = window_of(submit)
            resource_class = requested_class(row)
            offered[role] += 1
            by_requested_class[role][resource_class] += 1
            job_id = int(row['id_job'])
            if job_id in job_ids:
                raise ValueError('Duplicate source job ID')
            job_ids.add(job_id)

            array_id = None
            if int(row['id_array_task']) != STANDALONE:
                array_id = int(row['id_array_job'])
                submissions[array_id].add(submit)
                limit = int(row['array_max_tasks'])
                if limit > 0:
                    limits[array_id].add(limit)

            reason, fields = source_gate(row)
            if reason is not None:
                exclusions[role][reason] += 1
                exclusions_by_requested_class[role][resource_class] += 1
                continue
            demand, eligible, service_seconds = fields
            provisional.append((Request(job_id, submit, eligible, demand, array_id), service_seconds))

    bad_arrays = {
        name for name, times in submissions.items() if len(times) != 1 or len(limits[name]) > 1
    }
    caps = {name: next(iter(values)) for name, values in limits.items() if values and name not in bad_arrays}
    jobs, duration_by_job = [], {}
    for job, duration in provisional:
        if job.array_id in bad_arrays:
            role = window_of(job.submit)
            exclusions[role]['unverified_array_metadata'] += 1
            exclusions_by_requested_class[role]['v100' if job.demand[2] else 'cpu'] += 1
            continue
        jobs.append(job)
        duration_by_job[job.job_id] = duration
    jobs.sort(key=lambda job: (job.eligible, job.submit, job.job_id))

    roles = (*WINDOWS, 'holdout') if stop == HOLDOUT_END else WINDOWS
    audit = {role: {'submitted': offered[role], 'excluded': dict(exclusions[role])} for role in roles}
    for role, item in audit.items():
        retained = [job for job in jobs if window_of(job.submit) == role]
        item['accepted'] = len(retained)
        item['accepted_cpu'] = sum(job.demand[2] == 0 for job in retained)
        item['accepted_v100'] = item['accepted'] - item['accepted_cpu']
        item['by_requested_class'] = {
            resource_class: {'submitted': submitted,
                             'excluded': exclusions_by_requested_class[role][resource_class],
                             'accepted': submitted - exclusions_by_requested_class[role][resource_class]}
            for resource_class, submitted in by_requested_class[role].items()
        }
        if item['submitted'] != item['accepted'] + sum(item['excluded'].values()):
            raise RuntimeError('Source population failed reconciliation')
    return jobs, duration_by_job, caps, audit, uninspected_future_rows


class OldestFit:
    """Receives ready requests and releases, never their future service times."""

    def __init__(self, capacities, array_caps):
        self.capacity = capacities
        self.free = list(capacities)
        self.array_caps = array_caps
        self.active = Counter()

    def choose_node(self, demand):
        cpu, ram, gpu = demand
        return next((node for node, (free_cpu, free_ram, free_gpu) in enumerate(self.free)
                     if cpu <= free_cpu and ram <= free_ram and gpu <= free_gpu), None)

    def dispatch(self, waiting):
        unavailable = set()
        for job in waiting.values():
            cap = self.array_caps.get(job.array_id)
            if cap is not None and self.active[job.array_id] >= cap:
                continue
            demand = job.demand
            if demand in unavailable:
                continue
            node = self.choose_node(demand)
            if node is None:
                # Later placements in the same event can only reduce free resources.
                unavailable.add(demand)
                continue
            free_cpu, free_ram, free_gpu = self.free[node]
            cpu, ram, gpu = demand
            self.free[node] = (free_cpu - cpu, free_ram - ram, free_gpu - gpu)
            if cap is not None:
                self.active[job.array_id] += 1
            yield job, node

    def release(self, job, node):
        free = tuple(available + used for available, used in zip(self.free[node], job.demand, strict=True))
        if any(available > capacity for available, capacity in zip(free, self.capacity[node], strict=True)):
            raise RuntimeError('Node was released without a matching allocation')
        self.free[node] = free
        if job.array_id in self.array_caps:
            self.active[job.array_id] -= 1
            if self.active[job.array_id] < 0:
                raise RuntimeError('Array released without a matching allocation')


def replay(jobs, duration_by_job, array_caps, capacities=None, dispatcher_factory=OldestFit):
    if capacities is None:
        capacities = (NODE_CAPACITY,) * NODE_COUNT
    dispatcher = dispatcher_factory(capacities, array_caps)
    upcoming = deque(jobs)
    waiting, scheduled = {}, {}
    running = []
    while upcoming or running:
        arrival = upcoming[0].eligible if upcoming else float('inf')
        completion = running[0][0] if running else float('inf')
        now = min(arrival, completion)
        while running and running[0][0] == now:
            _, _, node, job = heapq.heappop(running)
            dispatcher.release(job, node)
        while upcoming and upcoming[0].eligible == now:
            ready = upcoming.popleft()
            if ready.job_id in waiting or ready.job_id in scheduled:
                raise RuntimeError('Request became ready more than once')
            waiting[ready.job_id] = ready
        started = []
        for job, node in dispatcher.dispatch(waiting):
            finish = now + duration_by_job[job.job_id]
            if finish <= now:
                raise ValueError('Nonpositive service duration')
            scheduled[job.job_id] = Scheduled(node, now, finish)
            heapq.heappush(running, (finish, job.job_id, node, job))
            started.append(job.job_id)
        for identifier in started:
            del waiting[identifier]

    if waiting or len(scheduled) != len(jobs) or dispatcher.free != list(capacities) or any(dispatcher.active.values()):
        raise RuntimeError('Replay did not drain every job and reservation')
    return scheduled


def quantiles(values):
    ordered = sorted(values)
    return {
        f'p{percent}': ordered[(len(ordered) * percent + 99) // 100 - 1] if ordered else None
        for percent in (50, 95, 99)
    }


def measure(jobs, scheduled, cutoff):
    started = [job for job in jobs if scheduled[job.job_id].start < cutoff]
    waiting = [job for job in jobs if job.eligible < cutoff <= scheduled[job.job_id].start]
    not_eligible = len(jobs) - len(started) - len(waiting)
    completed = sum(scheduled[job.job_id].finish < cutoff for job in started)
    ready_wait = [scheduled[job.job_id].start - job.eligible for job in started]
    submit_wait = [scheduled[job.job_id].start - job.submit for job in started]
    unbounded = [float('inf')] * len(waiting)
    upper = {
        key: None if value == float('inf') else value
        for key, value in quantiles(ready_wait + unbounded).items()
    }
    allocation = [0, 0, 0]
    for job in started:
        timing = scheduled[job.job_id]
        seconds = min(timing.finish, cutoff) - timing.start
        for index, quantity in enumerate(job.demand):
            allocation[index] += seconds * quantity

    return {
        'accepted': len(jobs),
        'at_cutoff': {
            'started': len(started), 'completed': completed, 'running': len(started) - completed,
            'eligible_waiting': len(waiting), 'not_yet_eligible': not_eligible,
            'ready_wait_seconds_started_only': quantiles(ready_wait),
            'submit_wait_seconds_started_only': quantiles(submit_wait),
            'ready_wait_seconds_censor_lower': quantiles(ready_wait + [cutoff - job.eligible for job in waiting]),
            'ready_wait_seconds_censor_upper': upper,
            'allocated_cpu_seconds': allocation[0],
            'allocated_ram_mib_seconds': allocation[1],
            'allocated_v100_seconds': allocation[2],
        },
        'after_drain_without_later_submissions': {
            'started_and_completed': len(jobs),
            'last_completion_epoch_utc': max((scheduled[job.job_id].finish for job in jobs), default=None),
            'ready_wait_seconds': quantiles([scheduled[job.job_id].start - job.eligible for job in jobs]),
            'submit_wait_seconds': quantiles([scheduled[job.job_id].start - job.submit for job in jobs]),
        },
    }


def score_cohort(prefix, scheduled, begin, cutoff):
    cohort = [job for job in prefix if begin <= job.submit < cutoff]
    return {
        'all': measure(cohort, scheduled, cutoff),
        'cpu': measure([job for job in cohort if job.demand[2] == 0], scheduled, cutoff),
        'v100': measure([job for job in cohort if job.demand[2] > 0], scheduled, cutoff),
    }


def write_trace(path, prefix, scheduled, array_caps):
    with path.open('w', newline='', encoding='utf-8') as output:
        writer = csv.writer(output, lineterminator='\n')
        writer.writerow((
            'private_job_id', 'private_array_id', 'array_cap', 'cohort', 'submit_utc_epoch',
            'eligible_utc_epoch', 'cpu', 'host_ram_mib', 'v100', 'node',
            'start_utc_epoch', 'end_utc_epoch',
        ))
        for job in prefix:
            timing = scheduled[job.job_id]
            writer.writerow((
                job.job_id, job.array_id, array_caps.get(job.array_id), window_of(job.submit),
                job.submit, job.eligible, *job.demand, timing.node, timing.start, timing.finish,
            ))


def write_json(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def checkout_identity():
    root = Path(__file__).resolve().parents[2]
    tracked = ['benchmarks/mit_supercloud', PROTOCOL_PATH]

    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root, text=True).strip()

    if git('status', '--porcelain', '--untracked-files=all', '--', *tracked):
        raise ValueError('Run and protocol must be committed before producing baseline evidence')
    subprocess.run(['git', 'merge-base', '--is-ancestor', PROTOCOL_COMMIT, 'HEAD'], cwd=root, check=True)
    if git('diff', PROTOCOL_COMMIT, 'HEAD', '--', PROTOCOL_PATH):
        raise ValueError('The protocol differs from its preregistered revision')
    return {'commit': git('rev-parse', 'HEAD'), 'replay_sha256': digest(Path(__file__))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='A new output directory')
    parser.add_argument('--private-trace', action='store_true', help='Keep per-job CSVs for local paired checks')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('--output must be a new directory')
    code = checkout_identity()
    jobs, durations, caps, audit, future_rows = read_prefix(args.source)

    dev_prefix = [job for job in jobs if job.submit < CAL_START]
    dev_run = replay(dev_prefix, durations, caps)
    cal_run = replay(jobs, durations, caps)
    for job in dev_prefix:
        dev = dev_run[job.job_id]
        cal = cal_run[job.job_id]
        if min(dev.start, cal.start) < CAL_START and dev != cal:
            raise RuntimeError('Replays disagree before the development cutoff')

    report = {
        'model': {
            'policy': 'nonpreemptive_oldest_fit', 'node_count': NODE_COUNT,
            'cpu_per_node': NODE_CAPACITY[0], 'host_ram_mib_per_node': NODE_CAPACITY[1],
            'v100_per_node': NODE_CAPACITY[2], 'cutoffs': 'exclusive_utc',
            'cutoff_censor_upper_null': 'unbounded_or_empty',
        },
        'source_population': audit,
        'source_array_caps_observed_in_prefix': len(caps),
        'source_rows_skipped_by_submit_date_only': future_rows,
        'summaries': {
            'dev': score_cohort(dev_prefix, dev_run, DEV_START, CAL_START),
            'cal': score_cohort(jobs, cal_run, CAL_START, HOLDOUT_START),
        },
        'carryover': {
            'into_dev_submitted': sum(job.submit < DEV_START <= dev_run[job.job_id].finish for job in dev_prefix),
            'into_cal_submitted': sum(dev_run[job.job_id].finish >= CAL_START for job in dev_prefix),
        },
        'holdout_status': 'NOT_RUN',
    }

    args.output.mkdir(parents=True, exist_ok=False)
    report_path = args.output / 'summary.json'
    write_json(report_path, report)
    artifacts = [report_path]
    if args.private_trace:
        for filename, prefix, scheduled in (
            ('dev-prefix-private.csv', dev_prefix, dev_run), ('cal-prefix-private.csv', jobs, cal_run),
        ):
            path = args.output / filename
            write_trace(path, prefix, scheduled, caps)
            artifacts.append(path)
    manifest = {
        'format_version': 1,
        'code': code,
        'protocol': {'commit': PROTOCOL_COMMIT, 'path': PROTOCOL_PATH},
        'source': {'url': SOURCE_URL, 'size_bytes': SOURCE_SIZE, 'sha256': SOURCE_SHA256},
        'python': platform.python_version(),
        'command': [
            'python3', 'benchmarks/mit_supercloud/replay.py', '--source', 'slurm-log.csv',
            '--output', 'NEW_OUTPUT_DIR', *(['--private-trace'] if args.private_trace else []),
        ],
        'artifacts': {path.name: {'sha256': digest(path), 'size_bytes': path.stat().st_size}
                      for path in artifacts},
        'private_traces': 'local review only' if args.private_trace else 'not written',
    }
    write_json(args.output / 'manifest.json', manifest)
    print(report_path)


if __name__ == '__main__':
    main()
