"""Replay paired MIT placement policies after an exact arrival-clock compression."""
import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PLAN_PATH = HERE / 'evidence' / 'stress' / 'plan.json'
PAIRED = json.loads((HERE / 'evidence' / 'placement' / 'paired_results.json').read_text())
PLAN = json.loads(PLAN_PATH.read_text())
TICKS = PLAN['ticks_per_second']


def warp(timestamp, factor):
    if timestamp < ANCHOR:
        return timestamp * TICKS
    return ANCHOR_TICKS + (timestamp - ANCHOR) * (TICKS // factor)


def pressure_at_targets(jobs, targets):
    # The original 300-second window and development P75 threshold apply
    # to the arrival stream sampled in each scenario.
    arrivals = defaultdict(Counter)
    for job in jobs:
        arrivals[job.eligible].update(cpu=job.demand[0], gpu=job.demand[2])
    wanted = {job.eligible for job in targets}
    recent = deque()
    cpu = gpu = 0
    pressure = {}
    for timestamp, demand in arrivals.items():
        while recent and recent[0][0] <= timestamp - 300 * TICKS:
            _, previous = recent.popleft()
            cpu -= previous['cpu']
            gpu -= previous['gpu']
        recent.append((timestamp, demand))
        cpu += demand['cpu']
        gpu += demand['gpu']
        if timestamp in wanted:
            pressure[timestamp] = max(cpu, gpu * 20)
    return pressure


def verify_trace(jobs, durations, caps, events):
    require(len(events) == len(jobs), 'Incomplete trace')
    local_events = []
    warmup = sha256()
    warmup_starts = 0
    for job in jobs:
        event = events[job.job_id]
        require(job.submit <= job.eligible <= event.start < event.finish, 'Invalid causal order')
        require(event.finish - event.start == durations[job.job_id], 'Service duration changed')
        require(0 <= event.node < replay.NODE_COUNT, 'Invalid node')
        if event.start < ANCHOR_TICKS:
            warmup_starts += 1
            warmup.update(f'{job.job_id} {event.start} {event.finish} {event.node}\n'.encode())
        if event.finish >= ANCHOR_TICKS:
            local_events.extend(((event.start, 1, event.node, job.demand, job.array_id, caps.get(job.array_id)),
                                 (event.finish, -1, event.node, job.demand, job.array_id, caps.get(job.array_id))))
    occupancy = [[0] * len(CAPACITY) for _ in range(replay.NODE_COUNT)]
    array_occupancy = Counter()
    for _, delta, node, demand, array, cap in sorted(local_events, key=lambda event: event[:3]):
        for dimension, amount in enumerate(demand):
            occupancy[node][dimension] += delta * amount
            require(0 <= occupancy[node][dimension] <= CAPACITY[dimension], 'Node capacity crossed')
        if cap is not None:
            array_occupancy[array] += delta
            require(0 <= array_occupancy[array] <= cap, 'Array capacity crossed')
    require(not any(any(row) for row in occupancy), 'Node resources did not drain')
    require(not any(array_occupancy.values()), 'Array resources did not drain')
    return {'sha256': warmup.hexdigest(), 'jobs_started': warmup_starts}


def require(ok, explanation):
    if not ok:
        raise RuntimeError(explanation)


def seconds(ticks):
    return None if ticks is None else ticks / TICKS


def calculate(jobs, events, cutoff, p):
    waits = [events[job.job_id].start - job.eligible for job in jobs]
    return {
        'jobs': len(jobs), 'percentile': p, 'wait_seconds': seconds(q(waits, p)),
        'maximum_wait_seconds': seconds(max(waits, default=None)),
        'positive_waits': sum(wait > 0 for wait in waits),
        'completed_before_cutoff': sum(events[job.job_id].finish < cutoff for job in jobs),
    }


def verify_control(events, arm):
    on_disk = PAIRED['heldout_manifest']
    label = 'reference' if arm == 'oldest_fit' else 'candidate'
    filename = label + '-private.csv'
    with TemporaryDirectory(dir=OUTPUT) as temporary:
        output = Path(temporary) / filename
        original_clock = {
            key: replay.Scheduled(event.node, event.start // TICKS, event.finish // TICKS)
            for key, event in events.items()
        }
        require(all(event.start % TICKS == event.finish % TICKS == 0 for event in events.values()),
                'Control changed time precision')
        replay.write_trace(output, INPUTS, original_clock, CAPS)
        digest = replay.digest(output)
        require(digest == on_disk['artifacts'][filename]['sha256'], '1x trace differs from published evidence')
        return digest


def run(factor):
    jobs = [replace(job, submit=warp(job.submit, factor), eligible=warp(job.eligible, factor))
            for job in INPUTS]
    require(all((before.submit <= following.submit if before.eligible == following.eligible else True)
                and before.eligible <= following.eligible for before, following in zip(jobs, jobs[1:])),
            'Arrival ordering changed')
    require(all(job.submit <= job.eligible for job in jobs), 'Arrival transform violates eligibility')
    target_jobs = [job for job in jobs if job.job_id in TARGET_IDS]
    cutoff = warp(CUTOFF, factor)
    pressure = pressure_at_targets(jobs, target_jobs)
    cpu = [job for job in target_jobs if not job.demand[2]]
    gpu = [job for job in target_jobs if job.demand[2]]
    groups = {
        'all': (target_jobs, 99), 'v100': (gpu, 99),
        'exactly_one_v100': ([job for job in gpu if job.demand[2] == 1], 99),
        'exactly_two_v100': ([job for job in gpu if job.demand[2] == 2], 99),
        'cpu': (cpu, 95),
        'cpu_high': ([job for job in cpu if pressure[job.eligible] >= THRESHOLD], 95),
        'cpu_normal': ([job for job in cpu if pressure[job.eligible] < THRESHOLD], 95),
    }
    result = {'factor': factor, 'cutoff_offset_seconds': (cutoff - ANCHOR_TICKS) / TICKS, 'policies': {}}
    wait_by_arm = {}
    for name, policy in POLICIES.items():
        times = replay.replay(jobs, DURATIONS, CAPS, dispatcher_factory=policy)
        verification = verify_trace(jobs, DURATIONS, CAPS, times)
        result['policies'][name] = {
            'warmup_prefix': verification,
            'groups': {label: calculate(group, times, cutoff, percentile)
                       for label, (group, percentile) in groups.items()},
        }
        if factor == 1:
            result['policies'][name]['control_full_trace_sha256'] = verify_control(times, name)
        wait_by_arm[name] = {job.job_id: times[job.job_id].start - job.eligible for job in target_jobs}

    paired = {}
    for group_name in ('v100', 'cpu'):
        group = groups[group_name][0]
        changes = [wait_by_arm['pr51'][job.job_id] - wait_by_arm['oldest_fit'][job.job_id] for job in group]
        paired[group_name] = {
            'starts_earlier': sum(delta < 0 for delta in changes),
            'starts_later': sum(delta > 0 for delta in changes),
            'largest_gain_seconds': seconds(max(0, -min(changes, default=0))),
            'largest_loss_seconds': seconds(max(0, max(changes, default=0))),
        }
    result['paired'] = paired
    replay.write_json(OUTPUT / f'factor-{factor}.json', result)
    stats = result['policies']
    waits = [(stats[arm]['groups']['v100']['wait_seconds'],
              stats[arm]['groups']['cpu']['wait_seconds']) for arm in POLICIES]
    print(f'{factor:>3}x V100 P99 / CPU P95 (oldest-fit; PR #51): {waits}', flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True, help='Pinned public MIT slurm-log.csv')
    parser.add_argument('--checkout', type=Path, required=True, help='Clean checkout at the frozen candidate SHA')
    parser.add_argument('--output', type=Path, required=True, help='New output directory')
    args = parser.parse_args()
    OUTPUT = args.output.resolve()

    # Import only the frozen policies and their scorer after verifying the
    # checkout. No source from the current documentation commit is used.
    import subprocess
    actual = subprocess.check_output(['git', '-C', str(args.checkout), 'rev-parse', 'HEAD'], text=True).strip()
    require(actual == PLAN['frozen_candidate'], 'Unexpected checkout')
    sys.path.insert(0, str(args.checkout.resolve() / 'benchmarks/mit_supercloud'))
    import replay
    from placement_candidate import CandidatePlacement
    from score_pair import q

    ANCHOR, CUTOFF = replay.REVIEWER_WINDOW
    ANCHOR_TICKS = ANCHOR * TICKS
    CAPACITY = replay.NODE_CAPACITY
    POLICIES = {'oldest_fit': replay.OldestFit, 'pr51': CandidatePlacement}

    for factor in PLAN['factors']:
        require(factor > 0 and TICKS % factor == 0, 'Expected exact integer time scale')
        require(warp(ANCHOR - 1, factor) == ANCHOR_TICKS - TICKS, 'Warm-up was warped')
        require(warp(ANCHOR + factor, factor) == ANCHOR_TICKS + TICKS, 'Warp is not exact')
    code = replay.checkout_identity()
    require(code['commit'] == PLAN['frozen_candidate'], 'Unexpected checkout')
    INPUTS, durations, CAPS, selected, _ = replay.read_prefix(args.source.resolve(), stop=CUTOFF)
    DURATIONS = {key: value * TICKS for key, value in durations.items()}
    TARGET_IDS = {job.job_id for job in INPUTS if ANCHOR <= job.submit < CUTOFF}
    THRESHOLD = PAIRED['paired']['development']['dev_pressure_p75_cpu_channel_equivalents']
    require(len(TARGET_IDS) == selected['holdout']['accepted'], 'Target cohort changed')
    OUTPUT.mkdir(parents=True, exist_ok=False)
    results = {1: run(1)}
    with ProcessPoolExecutor(max_workers=3, mp_context=get_context('fork')) as pool:
        for future in as_completed(pool.submit(run, f) for f in PLAN['factors'] if f != 1):
            result = future.result()
            results[result['factor']] = result
    for result in results.values():
        for policy in POLICIES:
            require(result['policies'][policy]['warmup_prefix'] == results[1]['policies'][policy]['warmup_prefix'],
                    'Policy did not enter the stress interval with its original warm-up history')
    replay.write_json(OUTPUT / 'summary.json', {
        'plan': PLAN, 'plan_sha256': replay.digest(PLAN_PATH),
        'harness_sha256': replay.digest(Path(__file__)), 'code': code, 'source_sha256': replay.SOURCE_SHA256,
        'runtime': platform.python_version(), 'target_population': selected['holdout'],
        'input_jobs_including_warmup': len(INPUTS), 'dev_pressure_threshold': THRESHOLD,
        'runs': [results[f] for f in PLAN['factors']],
    })
