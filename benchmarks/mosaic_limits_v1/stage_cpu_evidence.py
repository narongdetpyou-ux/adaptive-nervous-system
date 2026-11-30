"""Identify CPU pressure and donor headroom in the recorded live Stage Limits runs."""

from collections import Counter
from itertools import pairwise
import json

import stage_engine as eng
import stage_measure as meas


STAGES = ('projection', 'background', 'delivery')
PRESSURE_UTILIZATION = 0.90
DONOR_UTILIZATION = 0.70
QUEUE_FLOOR = 10.0
REQUIRED_INTERVALS = 2
# The frozen live recorder used a fixed 100 ms CFS period (stage_live.py).
PERIOD_US = 100_000


def inspect_interval(previous, current, before, after):
    elapsed = current['at'] - previous['at']
    if elapsed < 0:
        raise ValueError(f'CPU ledger time went backwards at tick {current["tick"]}')
    if elapsed == 0:
        return None
    pressurized, donors, cpu_seconds = set(), set(), []
    for i, stage in enumerate(STAGES):
        quota = previous['read_back_us'][i]
        cpu = (current['usage_ns'][i] - previous['usage_ns'][i]) / 1e9
        throttles = current['throttled'][i][0] - previous['throttled'][i][0]
        if quota <= 0 or cpu < 0 or throttles < 0:
            raise ValueError(f'Invalid CPU ledger at tick {current["tick"]} for {stage}')
        used_share = cpu / (elapsed * quota / PERIOD_US)
        start_queue, end_queue = before['queue'][i], after['queue'][i]
        if min(start_queue, end_queue) > QUEUE_FLOOR and used_share >= PRESSURE_UTILIZATION and throttles > 0:
            pressurized.add(stage)
        if max(start_queue, end_queue) <= QUEUE_FLOOR and used_share <= DONOR_UTILIZATION:
            donors.add(stage)
        cpu_seconds.append(cpu)
    return pressurized, donors, cpu_seconds


def audit(data):
    ledger, trace = data['ledger'], data['trace']
    if not data['complete'] or len(ledger) != len(trace) or len(ledger) < 2:
        raise ValueError('Expected a complete live recording with aligned ledgers')
    if any(clock['tick'] != t or row['tick'] != t for t, (clock, row) in enumerate(zip(ledger, trace))):
        raise ValueError('Expected consecutive ticks')

    eligible_intervals = unmeasured = 0
    pressure_counts, donor_counts, possible_pairs, possible_branches = Counter(), Counter(), Counter(), Counter()
    first_tick = {}
    pressure_streak, donor_streak = Counter(), Counter()
    cpu_total, flow_total = Counter(), Counter()
    for (previous, before), (current, after) in pairwise(zip(ledger, trace)):
        interval = inspect_interval(previous, current, before, after)
        if interval is None:
            unmeasured += 1
            pressure_streak.clear()
            donor_streak.clear()
            continue
        pressure, donors, cpu_seconds = interval
        pressure_counts.update(pressure)
        donor_counts.update(donors)
        for i, stage in enumerate(STAGES):
            # A quota change restarts that stage's evidence window.
            stable_quota = previous['read_back_us'][i] == current['read_back_us'][i]
            pressure_streak[stage] = (pressure_streak[stage] + 1 if stable_quota and stage in pressure else 0)
            donor_streak[stage] = (donor_streak[stage] + 1 if stable_quota and stage in donors else 0)
            cpu_total[stage] += cpu_seconds[i]
            flow_total[stage] += after['flow'][i]
        pairs = [
            f'{donor}->{recipient}'
            for donor in STAGES if donor_streak[donor] >= REQUIRED_INTERVALS
            for recipient in STAGES if pressure_streak[recipient] >= REQUIRED_INTERVALS
        ]
        eligible_intervals += bool(pairs)
        if pairs:
            possible_branches[after['branch']] += 1
        possible_pairs.update(pairs)
        for pair in pairs:
            first_tick.setdefault(pair, current['tick'])

    return {
        'measured_intervals': len(ledger) - 1 - unmeasured,
        'unmeasured_intervals': unmeasured,
        'pressure_intervals_by_stage': dict(sorted(pressure_counts.items())),
        'headroom_intervals_by_stage': dict(sorted(donor_counts.items())),
        'intervals_with_a_possible_move': eligible_intervals,
        'possible_moves_by_direction': dict(sorted(possible_pairs.items())),
        'decision_branches_with_a_possible_move': dict(sorted(possible_branches.items())),
        'first_tick_by_direction': first_tick,
        'work_units_per_cpu_second': {
            stage: round(flow_total[stage] / cpu_total[stage], 3) if cpu_total[stage] else None
            for stage in STAGES
        },
    }


def main():
    live = eng.CHALLENGE['splits']['live']
    recordings = {
        f'{family}/{arm}': audit(json.loads((meas.RESULTS / f'live-{family}-{arm}.json').read_text()))
        for family in live['families'] for arm in live['arms']
    }
    print(json.dumps(recordings, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
