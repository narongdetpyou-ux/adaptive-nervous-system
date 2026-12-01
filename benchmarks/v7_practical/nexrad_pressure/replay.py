"""Replay archived publication intervals with measured per-stage CPU costs."""

import argparse
from collections import deque
import heapq
import json
import math
from pathlib import Path


WORKERS = 4
PRESSURE_SECONDS = 10.0
REQUIRED_INTERVALS = 2
SPLITS = ((1, 3), (2, 2), (3, 1))


def percentile(values, quantile):
    data = sorted(values)
    index = (len(data) - 1) * quantile
    left = math.floor(index)
    return data[left] + (index - left) * (data[math.ceil(index)] - data[left])


def replay(jobs, limits=None, *, lend=False, hold_seconds=PRESSURE_SECONDS, workers=WORKERS):
    """Serve one stage per worker, with an optional idle reservation to lend."""
    if not jobs or (lend and limits is None) or workers < 2:
        raise ValueError('Expected measured jobs and a legal reservation for lending')
    if limits is not None and (len(limits) != 2 or min(limits) < 1 or sum(limits) != workers):
        raise ValueError('Reservation does not match the worker budget')
    if not math.isfinite(hold_seconds) or hold_seconds < 0:
        raise ValueError('Expected a finite, nonnegative wait before lending')
    if len({job['key'] for job in jobs}) != len(jobs):
        raise ValueError('Replay input has duplicated scan keys')
    jobs = sorted(jobs, key=lambda item: (item['release_seconds'], item['key']))
    releases = [job['release_seconds'] for job in jobs]
    costs = [[job[key] / 1e9 for key in ('decode_cpu_ns', 'grid_cpu_ns')] for job in jobs]
    if any(not math.isfinite(t) or t < 0 for t in releases) or any(
        not math.isfinite(t) or t <= 0 for pair in costs for t in pair
    ):
        raise ValueError('Replay input has invalid publication or service times')

    # event stage -1 releases a scan, stage 0 completes decode, stage 1 completes grid.
    events = [(at, -1, index) for index, at in enumerate(releases)]
    heapq.heapify(events)
    queues = [deque(), deque()]
    running = [0, 0]
    waits = [[0.0, 0.0] for _ in jobs]
    completed = {}
    pressure_since = [None, None]
    pressure_intervals = []
    loans = []

    def start(stage, now):
        ready, job = queues[stage].popleft()
        waits[job][stage] = now - ready
        running[stage] += 1
        heapq.heappush(events, (now + costs[job][stage], stage, job))
        return job

    now = events[0][0]
    while events:
        while events and events[0][0] <= now:
            at, stage, job = heapq.heappop(events)
            if stage >= 0:
                running[stage] -= 1
            if stage == 1:
                completed[job] = at
            else:
                queues[stage + 1].append((at, job))

        while sum(running) < workers:
            normal = [i for i in range(2) if queues[i] and (limits is None or running[i] < limits[i])]
            if not normal:
                break
            start(min(normal, key=lambda i: (queues[i][0], i)), now)

        deadline = math.inf
        if limits is not None:
            for target in range(2):
                donor = 1 - target
                can_lend = (bool(queues[target]) and running[target] >= limits[target]
                            and not queues[donor] and running[donor] < limits[donor]
                            and sum(running) < workers)
                previous = pressure_since[target]
                if not can_lend:
                    if previous is not None and now > previous:
                        pressure_intervals.append({'stage': target, 'start': previous, 'end': now})
                    pressure_since[target] = None
                    continue
                since = now if previous is None else previous
                pressure_since[target] = since
                if lend and now >= since + hold_seconds:
                    while queues[target] and sum(running) < workers:
                        job = start(target, now)
                        loans.append({'time': now, 'recipient': target, 'key': jobs[job]['key'],
                                      'pressure_seconds': now - since})
                    pressure_intervals.append({'stage': target, 'start': since, 'end': now})
                    pressure_since[target] = None
                elif lend:
                    deadline = min(deadline, since + hold_seconds)
        if events:
            now = min(deadline, events[0][0])

    if len(completed) != len(jobs):
        raise ValueError('Replay did not complete the full job inventory')
    elapsed = [completed[i] - release for i, release in enumerate(releases)]
    durations = [record['end'] - record['start'] for record in pressure_intervals]
    return {
        'scans': len(elapsed), 'p95_publication_to_ready_seconds': percentile(elapsed, .95),
        'p99_publication_to_ready_seconds': percentile(elapsed, .99), 'max_seconds': max(elapsed),
        'scans_waited_for_worker': sum(any(t > 1e-9 for t in wait) for wait in waits),
        'max_stage_wait_seconds': max(max(pair) for pair in waits),
        'longest_available_loan_seconds': max(durations, default=0.),
        'qualifying_intervals': sum(seconds >= PRESSURE_SECONDS for seconds in durations),
        'pressure_intervals': pressure_intervals, 'loans': loans,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('jobs', type=Path)
    parser.add_argument('--workers', type=int, choices=(2, 4), default=WORKERS)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.jobs.read_text().splitlines()]
    splits = SPLITS if args.workers == WORKERS else ((1, 1),)
    fixed = {f'{d}/{g}': replay(rows, (d, g), workers=args.workers) for d, g in splits}
    best = min(fixed, key=lambda k: (fixed[k]['p95_publication_to_ready_seconds'], k))
    reservation = tuple(map(int, best.split('/')))
    print(json.dumps({
        'scope': 'development_replay', 'service_time': 'measured_process_cpu_seconds',
        'arrival_time': 'archive_last_modified_at_original_spacing', 'workers': args.workers,
        'pressure_seconds_required': PRESSURE_SECONDS,
        'pressure_intervals_required': REQUIRED_INTERVALS,
        'advance_to_live': fixed[best]['qualifying_intervals'] >= REQUIRED_INTERVALS,
        'shared_fifo': replay(rows, workers=args.workers), 'fixed_reservations': fixed, 'best_fixed_dev': best,
        'v7_lend': replay(rows, reservation, lend=True, workers=args.workers),
        'instant_lend_diagnostic': replay(rows, reservation, lend=True, hold_seconds=0., workers=args.workers),
    }, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
