"""Independently verify live development receipts and recompute timing metrics."""

import argparse
import csv
import json
import math
from pathlib import Path


PART = Path(__file__).resolve().parent
PERIOD = 100_000
CORE_COUNT = 4
BUDGET = 207


def percentile(values, probability):
    values = sorted(values)
    index = probability * (len(values) - 1)
    low = math.floor(index)
    high = math.ceil(index)
    weight = index - low
    return values[low] + weight * (values[high] - values[low])


def audit_events(data, count):
    slots = {}
    for event in data['stage_events']:
        key = event['page_index'], event['stage']
        start, end = event['start'], event['finish']
        if key in slots or not all(math.isfinite(x) for x in (start, end)) or not 0 <= start <= end:
            raise ValueError(f'Invalid stage event: {event}')
        slots[key] = start, end
    if set(slots) != {(p, s) for p in range(count) for s in range(3)}:
        raise ValueError('Live bundle has incomplete stages')
    for p, page in enumerate(data['pages']):
        if any(slots[p, s][1] > slots[p, s + 1][0] for s in (0, 1)) or slots[p, 2][1] > page['seconds']:
            raise ValueError('A page started before a dependency or finished before OCR')


def audit_quotas(data):
    expected = None
    previous = None
    moves = 0
    for t, row in enumerate(data['decisions']):
        ledger = row['ledger_before']
        before = ledger['read_back_us']
        after = row['read_back_after_us']
        staff = row['staff_after']
        delta = row['delta']
        if (t != row['tick'] or t != ledger['tick'] or sum(before) != CORE_COUNT * PERIOD
                or sum(after) != CORE_COUNT * PERIOD or min(after) <= 0
                or sum(staff) != BUDGET or min(staff) < 10 or sum(delta) != 0):
            raise ValueError('Tick or resource invariant failed')
        if expected is not None and before != expected:
            raise ValueError('Quota did not persist from the last readback')
        if data['arm'] == 'shared_fifo':
            if after != [CORE_COUNT * PERIOD]:
                raise ValueError('Shared arm must have one four-CPU group')
        elif len(after) != 3 or any(
            abs(quota - weight / BUDGET * CORE_COUNT * PERIOD) > 1
            for quota, weight in zip(after, staff, strict=True)
        ):
            raise ValueError('Read-back quota differs from committed staff')
        if previous is not None and (
            ledger['at'] <= previous['at']
            or any(a > b for a, b in zip(previous['usage_ns'], ledger['usage_ns'], strict=True))
        ):
            raise ValueError('Nonmonotone CPU snapshot')
        if any(delta):
            if before == after:
                raise ValueError('A move is missing a quota change')
            moves += 1
        previous, expected = ledger, after
    if previous is None or moves != data['applied_moves']:
        raise ValueError('Missing CPU decisions or moves')
    return moves


def audit_run(data, references):
    if (data['status'] != 'DEVELOPMENT_COMPLETE' or data['validation_members_read'] != 0
            or len(set(data['cpu_affinity'])) != CORE_COUNT):
        raise ValueError('Expected completed development on four logical CPUs')
    keys = [(page['ppn'], page['page']) for page in data['pages']]
    if not keys or len(keys) != len(set(keys)):
        raise ValueError('Page IDs are missing or duplicated')
    for key, page in zip(keys, data['pages'], strict=True):
        if references[key] != page['ocr_canonical_sha256'] or not math.isfinite(page['seconds']):
            raise ValueError(f'Output differs from the independent OCR reference: {key}')
    audit_events(data, len(keys))
    moves = audit_quotas(data)
    clock = [page['seconds'] for page in data['pages']]
    computed = {'p95_seconds': percentile(clock, .95), 'p99_seconds': percentile(clock, .99),
                'makespan_seconds': max(clock), 'applied_moves': moves}
    if any(not math.isclose(value, data[key], rel_tol=1e-10, abs_tol=1e-9) for key, value in computed.items()):
        raise ValueError('Timing summary differs from independent calculation')
    return {'pages': len(keys), **computed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_root', type=Path)
    args = parser.parse_args()
    with (PART / 'development_page_hashes.csv').open(newline='') as f:
        refs = {(r['ppn'], int(r['page'])): r['ocr_canonical_sha256'] for r in csv.DictReader(f)}
    receipts = sorted(args.run_root.glob('*/timing.json'))
    if not receipts:
        raise ValueError('No run receipts to check')
    print(json.dumps({
        path.parent.name: audit_run(json.loads(path.read_text()), refs) for path in receipts
    }, indent=2))


if __name__ == '__main__':
    main()
