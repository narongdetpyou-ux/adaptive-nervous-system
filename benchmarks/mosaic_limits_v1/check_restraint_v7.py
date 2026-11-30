"""Compare V7 and V6 on archived observations and on Stage Limits development streams."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import json

import numpy as np

import stage_engine as eng
import stage_measure as meas
from stage_calibrated_split import calibrated_split
from v4_environment import project_action
from v6_policy import V6Policy
from v7_policy import BusyRestraintMonitor, V7Policy


def shadow(path):
    """Replay V6's decisions and apply V7's signal to the same observations."""
    data = json.loads(path.read_text())
    if not data['complete'] or not data['trace']:
        raise ValueError(f'Incomplete live trace: {path.name}')
    baseline = V6Policy(eng.ENVIRONMENT)
    candidate = BusyRestraintMonitor(
        eng.ENVIRONMENT, baseline.config.dwell, baseline.config.restraint_memory,
    )
    staff = np.array(eng.EVEN)
    history = []
    before = after = bounce_before = bounce_after = 0
    for t, row in enumerate(data['trace']):
        if row['tick'] != t:
            raise ValueError(f'Missing tick {t}: {path.name}')
        flow = np.asarray(row['flow'], dtype=float)
        queue = np.asarray(row['queue'], dtype=float)
        if t > 0:
            baseline.observe(t - 1, staff, flow, queue)
            candidate.busy_rates.observe(t - 1, staff, flow, queue)
            history = (history + [queue])[-5:]
        candidate.note_staff(t, staff)
        candidate.note_detector(baseline.detector.events)
        reasons = candidate.reasons(t, switching=baseline.detector.switching)
        raw, note = baseline.decide(t, queue, history, staff, row['arrivals'])
        delta = project_action(staff, raw, eng.ENVIRONMENT)
        # Corroborate the recorded path before drawing conclusions about its telemetry.
        if note['branch'] != row['branch'] or not np.allclose(staff + delta, row['staff'], rtol=0, atol=1e-8):
            raise ValueError(f'V6 does not reproduce tick {t}: {path.name}')
        if np.any(delta):
            candidate.record_move(t, staff, delta)
        before += bool(note['restraint'])
        after += bool(reasons)
        bounce_before += 'bounce' in note['restraint']
        bounce_after += 'bounce' in reasons
        staff = np.asarray(row['staff'], dtype=float)
    if bounce_before != bounce_after:
        raise ValueError(f'Bounce signal changed: {path.name}')
    return {
        'ticks': len(data['trace']),
        'v6_restrained_ticks': before,
        'v7_restrained_ticks': after,
        'bounce_ticks_both': bounce_after,
    }


def replay(item):
    key, stream, profile, unit, calibrated_arm = item
    before = eng.replay(stream, 'v6_full', profile, unit)
    after = eng.replay(
        stream, 'v7_busy_restraint', profile, unit, controller=V7Policy(eng.ENVIRONMENT),
    )
    calibrated = eng.replay(stream, calibrated_arm, profile, unit)
    return key, before, after, calibrated


def development(workers):
    streams = {key: stream for key, stream in meas.workloads().items()
               if key.startswith('development/')}
    if not streams:
        raise ValueError('Missing the declared development streams')
    profile, unit = meas.profile_and_unit()
    split, means = calibrated_split(profile)
    calibrated_arm = 'fixed:' + ','.join(map(str, split))
    work = [(key, stream, profile, unit, calibrated_arm) for key, stream in sorted(streams.items())]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        trials = list(pool.map(replay, work))
    fixed = json.loads(gzip.decompress(meas.file_name('development', 'static_best').read_bytes()))
    even = json.loads(gzip.decompress(meas.file_name('development', 'static').read_bytes()))
    if set(fixed) != set(streams) or set(even) != set(streams):
        raise ValueError('Fixed comparators do not cover the development streams')
    for key, before, after, calibrated in trials:
        if any(len(result['latency']) != len(streams[key]['jobs'])
               for result in (before, after, calibrated, fixed[key], even[key])):
            raise ValueError(f'Incomplete development replay: {key}')
    summaries = {
        'v6_full': meas.summary({key: before for key, before, _, _ in trials}),
        'v7_busy_restraint': meas.summary({key: after for key, _, after, _ in trials}),
        'static_calibrated': meas.summary({key: calibrated for key, _, _, calibrated in trials}),
        'static_best': meas.summary(fixed),
        'static_even': meas.summary(even),
    }
    v6, v7, static = (summaries[key]['pooled'] for key in ('v6_full', 'v7_busy_restraint', 'static_best'))
    checks = {
        'mean_better_than_v6': v7['mean'] < v6['mean'],
        'p95_no_worse_than_v6': v7['p95'] <= v6['p95'],
        'p99_no_worse_than_v6': v7['p99'] <= v6['p99'],
        'mean_no_worse_than_best_fixed': v7['mean'] <= static['mean'],
    }
    return {
        'streams': len(trials), 'arms': summaries, 'checks': checks, 'advance': all(checks.values()),
        'calibration': {'products': len(profile), 'split': split, 'mean_single_core_seconds_per_tile': means},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    shadow_results = {
        family: shadow(meas.RESULTS / f'live-{family}-v6_full.json')
        for family in eng.CHALLENGE['splits']['live']['families']
    }
    print(json.dumps({
        'live_observations': shadow_results,
        'development_replay': development(args.workers),
    }, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
