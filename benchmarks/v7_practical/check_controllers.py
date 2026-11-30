"""Check the historical controller adapters against prior traces and replays."""

import gzip
import json
from pathlib import Path
import sys

import numpy as np

from controllers import SIMULATION, make_controller
import simulation as original


MOSAIC = Path(__file__).resolve().parents[1] / 'mosaic_limits_v1'
if str(MOSAIC) not in sys.path:
    sys.path.insert(0, str(MOSAIC))

import stage_engine as engine
import stage_measure as measure


def check_legacy(arm):
    trace_data = original.load_trace(SIMULATION / 'data/load_test_summary_per_minute.csv')
    group, seed, arrivals, productivity = next(
        case for case in original.scenarios(trace_data) if case[:2] == original.REP
    )
    checks = []
    for policy_seed in original.ABC_SEEDS:
        _, trace = original.simulate(
            'abc', group, seed, policy_seed, arrivals, productivity, detailed=True,
            persistent_guard=(arm == 'v01_persistent'),
        )
        rng = np.random.default_rng(np.random.SeedSequence([policy_seed, seed, original.GROUPS.index(group)]))
        controller = make_controller(arm, engine.ENVIRONMENT, uniforms=rng.random(original.H))
        history = []
        staff = original.BASE.copy()
        for row in trace:
            delta, note = controller.decide(row['t'], np.asarray(row['observed']), history, staff, row['arrival'])
            if not np.array_equal(delta, row['delta']) or note['branch'] != row['branch']:
                raise ValueError(f'v0.1 trace differs at tick {row["t"]}, seed {policy_seed}')
            staff = staff + delta
            observed = np.asarray(row['queue'])
            controller.observe(row['t'], staff, row['flow'], observed)
            history = (history + [observed])[-5:]
        checks.append({'policy_seed': policy_seed, 'matched_ticks': len(trace)})
    return {'suite': 'v0.1 original simulator', 'scenario': group, 'scenario_seed': seed, 'checks': checks}


def check_mosaic(arms):
    key = 'scoring/size_shift/101'
    stream = measure.workloads()[key]
    profile, unit = measure.profile_and_unit()
    checked = {}
    for arm in arms:
        saved = json.loads(gzip.decompress((measure.RESULTS / f'scoring-{arm}.json.gz').read_bytes()))[key]
        observed = engine.replay(stream, arm, profile, unit, controller=make_controller(arm, engine.ENVIRONMENT))
        if observed != saved:
            raise ValueError(f'{arm} differs from the archived Mosaic replay')
        checked[arm] = {'suite': 'archived Mosaic Stage Limits replay', 'stream': key,
                        'requests': len(saved['latency']), 'matched_ticks': saved['ticks']}
    return checked


def main():
    protocol = json.loads((Path(__file__).with_name('protocol.json')).read_text())
    arms = [x['id'] for x in protocol['historical_controllers']]
    checked = {arm: check_legacy(arm) for arm in arms[:2]}
    checked.update(check_mosaic([*arms[2:], 'capacity_balance']))
    print(json.dumps(checked, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
