"""Score two MIT Supercloud replay traces under the frozen paired protocol."""

import argparse
from collections import Counter, defaultdict, deque
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import random


@dataclass(frozen=True)
class Request:
    key: int
    group: str
    submit: int
    eligible: int
    cpu: int
    ram: int
    gpu: int
    array: str
    cap: str


def read(path):
    requests, timing = [], {}
    with path.open(newline='', encoding='utf-8') as file:
        for row in csv.DictReader(file):
            request = Request(
                int(row['private_job_id']), row['cohort'], int(row['submit_utc_epoch']),
                int(row['eligible_utc_epoch']), int(row['cpu']), int(row['host_ram_mib']),
                int(row['v100']), row['private_array_id'], row['array_cap'],
            )
            if request.key in timing:
                raise ValueError('Repeated request')
            start, end = int(row['start_utc_epoch']), int(row['end_utc_epoch'])
            if not request.submit <= request.eligible <= start < end:
                raise ValueError('Invalid timing')
            timing[request.key] = (start, end)
            requests.append(request)
    return requests, timing


def q(values, perc):
    values = sorted(values)
    return values[(len(values) * perc + 99) // 100 - 1] if values else None


def pressure(requests):
    by_time = defaultdict(Counter)
    for request in requests:
        by_time[request.eligible].update(cpu=request.cpu, gpu=request.gpu)
    recent = deque()
    cpu, gpu = 0, 0
    levels = {}
    for instant, demand in sorted(by_time.items()):
        while recent and recent[0][0] <= instant - 300:
            _, previous = recent.popleft()
            cpu -= previous['cpu']
            gpu -= previous['gpu']
        recent.append((instant, demand))
        cpu += demand['cpu']
        gpu += demand['gpu']
        # 8960 / 448 is exactly 20. The score is expressed in CPU-channel equivalents.
        levels[instant] = max(cpu, gpu * 20)
    return levels


def earliest(month):
    return int(datetime(2021, month, 1, tzinfo=timezone.utc).timestamp())


def bootstrap(gpu, baseline, trial):
    seconds_per_week = 7 * 24 * 60 * 60
    block_count = (earliest(10) - earliest(8) + seconds_per_week - 1) // seconds_per_week
    blocks = [([], []) for _ in range(block_count)]
    for job in gpu:
        week = (job.submit - earliest(8)) // seconds_per_week
        before, after = blocks[week]
        before.append(baseline[job.key][0] - job.eligible)
        after.append(trial[job.key][0] - job.eligible)
    if sum(bool(before) for before, _ in blocks) < 2:
        return None
    rng = random.Random(20211001)
    changes = []
    while len(changes) < 2000:
        selected = [blocks[rng.randrange(len(blocks))] for _ in blocks]
        before = [x for rows, _ in selected for x in rows]
        after = [x for _, rows in selected for x in rows]
        if before:
            changes.append(q(before, 99) - q(after, 99))
    ordered = sorted(changes)
    return {'low': ordered[49], 'high': ordered[1949], 'blocks': len(blocks), 'resamples': len(changes)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-dev', required=True, type=Path)
    parser.add_argument('--base', required=True, type=Path)
    parser.add_argument('--candidate', required=True, type=Path)
    parser.add_argument('--cohort', choices=('dev', 'cal', 'holdout'), required=True)
    args = parser.parse_args()
    training, _ = read(args.base_dev)
    train_levels = pressure(training)
    threshold = q([train_levels[t] for t in {job.eligible for job in training if job.group == 'dev'}], 75)
    before_requests, before = read(args.base)
    after_requests, after = read(args.candidate)
    if sorted(before_requests, key=lambda job: job.key) != sorted(after_requests, key=lambda job: job.key):
        raise ValueError('The scheduled populations differ')
    if any(before[row.key][1] - before[row.key][0] != after[row.key][1] - after[row.key][0]
           for row in before_requests):
        raise ValueError('A request changed its resource occupancy duration')
    levels = pressure(before_requests)
    cohort = [job for job in before_requests if job.group == args.cohort]
    gpu = [job for job in cohort if job.gpu]
    cpu = [job for job in cohort if not job.gpu]
    hi = [job for job in cpu if levels[job.eligible] >= threshold]
    normal = [job for job in cpu if levels[job.eligible] < threshold]
    cutoff = earliest({'dev': 6, 'cal': 8, 'holdout': 10}[args.cohort])
    def waiting(jobs, percentile, timeline):
        return q([timeline[job.key][0] - job.eligible for job in jobs], percentile)
    metrics = {}
    for key, jobs, percentile in (
        ('v100_p99', gpu, 99), ('cpu_p95_all', cpu, 95),
        ('cpu_p95_normal', normal, 95), ('cpu_p95_high', hi, 95),
    ):
        metrics[key] = {'n': len(jobs), 'baseline': waiting(jobs, percentile, before),
                        'candidate': waiting(jobs, percentile, after)}
    completed = {}
    for key, jobs in (('all', cohort), ('cpu', cpu)):
        completed[key] = {'baseline': sum(before[job.key][1] < cutoff for job in jobs),
                          'candidate': sum(after[job.key][1] < cutoff for job in jobs)}
    result = {'cohort': args.cohort, 'metrics': metrics, 'completed_before_cutoff': completed,
              'dev_pressure_p75_cpu_channel_equivalents': threshold}
    if any(row['n'] == 0 for row in metrics.values()):
        result['decision'] = 'INCONCLUSIVE'
        print(json.dumps(result, indent=2, sort_keys=True))
        return

    gpu_metric = metrics['v100_p99']
    gain = gpu_metric['baseline'] - gpu_metric['candidate']
    result['v100_p99_gain_seconds'] = gain
    cpu_ok = all(row['candidate'] <= row['baseline'] for key, row in metrics.items() if key.startswith('cpu_'))
    counts_ok = all(row['candidate'] >= row['baseline'] for row in completed.values())
    improved = gain >= 0 if args.cohort == 'cal' else gain > 0
    result['decision'] = 'PASS' if improved and cpu_ok and counts_ok else 'FAIL'
    if args.cohort == 'holdout':
        bounds = bootstrap(gpu, before, after)
        result['paired_bootstrap_p99_gain_seconds'] = bounds
        if result['decision'] == 'PASS' and (bounds is None or bounds['low'] <= 0):
            result['decision'] = 'INCONCLUSIVE'
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
