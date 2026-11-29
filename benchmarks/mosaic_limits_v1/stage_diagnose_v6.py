"""Descriptive diagnosis of V6 Full on this benchmark (after scoring; changes no result).

Writes results/v6_diagnosis.json:
- decision branches and move counts of v5_full and v6_full over all 84 scoring streams
  (from the stored scoring results);
- the reasons V6 records for restraint, tick by tick, on the first scoring seed of every
  family (a fresh replay that also checks it reproduces the stored latencies).
"""
import collections
import gzip
import json
from pathlib import Path

import stage_engine as eng
import stage_measure as meas

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / 'results'


def stored(arm):
    return json.loads(gzip.decompress((RESULTS / f'scoring-{arm}.json.gz').read_bytes()))


def main():
    out = {'scoring_branches': {}, 'restraint_reasons_first_seed': {}}
    for arm in ('v5_full', 'v6_full'):
        records = stored(arm)
        branches = collections.Counter()
        for r in records.values():
            branches.update(r['branches'])
        total = sum(branches.values())
        out['scoring_branches'][arm] = {'ticks': total, 'moves': sum(len(r['moves']) for r in records.values()),
                                        'share': {k: v / total for k, v in branches.most_common()}}
    profile, unit = meas.profile_and_unit()
    workloads = meas.workloads()
    seed = eng.CHALLENGE['splits']['scoring']['seeds'][0]
    v6 = stored('v6_full')
    from v6_simulation import make_controller
    pooled = collections.Counter()
    for family in eng.CHALLENGE['workload']['families']:
        key = f'scoring/{family}/{seed}'
        ctrl = make_controller('v6_full', eng.ENVIRONMENT)
        notes = []
        decide = ctrl.decide

        def logged(*args, _decide=decide, **kwargs):
            raw, note = _decide(*args, **kwargs)
            notes.append(note)
            return raw, note

        ctrl.decide = logged
        again = eng.replay(workloads[key], 'v6_full', profile, unit, controller=ctrl)
        if again['latency'] != v6[key]['latency']:
            raise SystemExit(f'{key}: fresh replay differs from the stored result')
        reasons = collections.Counter('+'.join(sorted(n.get('restraint') or [])) or 'none' for n in notes)
        first = next((i for i, n in enumerate(notes) if n.get('restraint')), None)
        out['restraint_reasons_first_seed'][key] = {'ticks': len(notes), 'first_restrained_tick': first,
                                                    'reasons': dict(reasons.most_common())}
        pooled.update(reasons)
    total = sum(pooled.values())
    out['restraint_reasons_first_seed_pooled'] = {'ticks': total, 'restrained_ticks': total - pooled['none'],
                                                  'reasons': dict(pooled.most_common())}
    (RESULTS / 'v6_diagnosis.json').write_text(json.dumps(out, indent=1) + '\n')
    print(json.dumps({'branches': {a: {'moves': v['moves'], 'top': list(v['share'].items())[:3]}
                                   for a, v in out['scoring_branches'].items()},
                      'pooled_reasons': out['restraint_reasons_first_seed_pooled']}, indent=1))


if __name__ == '__main__':
    main()
