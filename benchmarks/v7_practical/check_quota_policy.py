"""Check possible V7 proposals on unchanged archived CPU and queue recordings."""

from collections import Counter
import json

import numpy as np

from quota_policy import propose
import stage_engine as engine
import stage_measure as measure


def check(record):
    counts = Counter()
    proposals = []
    last_applied = -10**9
    staff = np.array(engine.EVEN)
    samples = list(zip(record['ledger'], record['trace'], strict=True))
    for i, (_, row) in enumerate(samples):
        delta, reason = propose(engine.ENVIRONMENT, samples[max(0, i - 2):i + 1], staff, last_applied)
        counts[reason['reason']] += 1
        if np.any(delta):
            if delta.sum() or (staff + delta).min() < engine.ENVIRONMENT.minimum_staff:
                raise ValueError('Proposal violates the physical budget')
            proposals.append({**reason, 'delta': delta.tolist()})
        # Use the historical applied allocation. Do not feed a hypothetical action back into this trace.
        after = np.asarray(row['staff'])
        if not np.array_equal(after, staff):
            last_applied = row['tick']
        staff = after
    return {'ticks': len(samples), 'reasons': dict(counts), 'proposals': proposals}


def main():
    runs = {}
    for family in engine.CHALLENGE['splits']['live']['families']:
        archived = measure.RESULTS / f'live-{family}-v6_full.json'
        runs[family] = check(json.loads(archived.read_text()))
    print(json.dumps({'mode': 'archived_observations_only', 'moves_applied': 0, 'runs': runs},
                     indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
