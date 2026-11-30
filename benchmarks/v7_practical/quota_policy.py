"""Development proposal for a bounded CPU transfer after corroborated cgroup readings."""

from itertools import pairwise
from pathlib import Path
import sys

import numpy as np

MOSAIC = Path(__file__).resolve().parents[1] / 'mosaic_limits_v1'
if str(MOSAIC) not in sys.path:
    sys.path.insert(0, str(MOSAIC))

from stage_cpu_evidence import DONOR_UTILIZATION, PERIOD_US, REQUIRED_INTERVALS, STAGES, inspect_interval
from v4_environment import project_action


TRANSFER_UNITS = 7


def propose(environment, samples, committed_staff, last_move_tick, *, closed_batch=False):
    """Return a legal proposed transfer and its reasoning, using three trailing samples.

    Samples contain (ledger, queue record) with cumulative CPU nanoseconds,
    throttled periods, and quota values in microseconds per 100 ms.
    The caller only advances last_move_tick after an applied quota readback.
    For a closed batch, the queue includes waiting and running work and all
    pages have been released before the first sample.
    """
    if len(samples) < REQUIRED_INTERVALS + 1:
        return np.zeros(3), {'reason': 'insufficient_samples'}

    window = samples[-(REQUIRED_INTERVALS + 1):]
    tick = window[-1][0]['tick']
    expected_ticks = list(range(tick - REQUIRED_INTERVALS, tick + 1))
    if ([ledger['tick'] for ledger, _ in window] != expected_ticks
            or [row['tick'] for _, row in window] != expected_ticks):
        return np.zeros(3), {'reason': 'nonconsecutive_samples'}
    if tick < environment.warmup_minutes:
        return np.zeros(3), {'reason': 'warmup_or_dwell'}
    in_dwell = tick - last_move_tick < environment.dwell_minutes
    if in_dwell and not closed_batch:
        return np.zeros(3), {'reason': 'warmup_or_dwell'}

    pressure = set(STAGES)
    donors = set(STAGES)
    peak_share = np.zeros(3)
    for (a, before), (b, after) in pairwise(window):
        interval = inspect_interval(a, b, before, after)
        if interval is None:
            return np.zeros(3), {'reason': 'unmeasured_interval'}
        busy, idle, cpu_seconds = interval
        stable = {stage for i, stage in enumerate(STAGES) if a['read_back_us'][i] == b['read_back_us'][i]}
        pressure.intersection_update(busy, stable)
        donors.intersection_update(idle, stable)
        available = (b['at'] - a['at']) * np.array(a['read_back_us']) / PERIOD_US
        peak_share = np.maximum(peak_share, np.array(cpu_seconds) / available)

    staff = np.asarray(committed_staff, dtype=float)
    safe_to_release = staff * (1 - peak_share / DONOR_UTILIZATION)
    queues = window[-1][1]['queue']
    if closed_batch and pressure:
        # A stage is finished only once both it and all stages feeding it are empty.
        # Retain the minimum reservation required by the live cgroup budget.
        drained = [
            i for i, name in enumerate(STAGES)
            if name in donors and all(not any(row['queue'][:i + 1]) for _, row in window)
            and min(safe_to_release[i], staff[i] - environment.minimum_staff) >= TRANSFER_UNITS
        ]
        if drained:
            donor = max(drained, key=lambda i: (staff[i], -i))
            recipient = max((i for i, name in enumerate(STAGES) if name in pressure),
                            key=lambda i: (queues[i], -i))
            units = min(safe_to_release[donor], staff[donor] - environment.minimum_staff)
            delta = np.zeros(3)
            delta[donor], delta[recipient] = -units, units
            return delta, {'reason': 'closed_batch_stage_drained', 'tick': tick,
                           'from_stage': donor, 'to_stage': recipient, 'released_units': float(units)}
    if in_dwell:
        return np.zeros(3), {'reason': 'warmup_or_dwell'}

    choices = [
        (donor, recipient)
        for donor, name in enumerate(STAGES) if name in donors
        and safe_to_release[donor] >= TRANSFER_UNITS and staff[donor] - TRANSFER_UNITS >= environment.minimum_staff
        for recipient, name in enumerate(STAGES) if name in pressure
    ]
    if not choices:
        return np.zeros(3), {'reason': 'no_safe_pair'}

    donor, recipient = min(choices, key=lambda pair: (-queues[pair[1]], -safe_to_release[pair[0]], pair))
    delta = np.zeros(3)
    delta[donor] = -TRANSFER_UNITS
    delta[recipient] = TRANSFER_UNITS
    project_action(staff, delta, environment)
    return delta, {'reason': 'corroborated_cpu_pressure', 'tick': tick, 'from_stage': donor,
                   'to_stage': recipient, 'donor_headroom_units': round(float(safe_to_release[donor]), 6)}
