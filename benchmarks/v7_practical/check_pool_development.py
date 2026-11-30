"""Check paired OCR results and recalculate timing from per-page completion receipts."""

import argparse
import json
import math
from pathlib import Path


ARMS = ('cli_fifo', 'pool_fifo', 'v7_pool')
BATCH_SIZES = {'short': 16, 'long': 49}


def percentile(times, quantile):
    ordered = sorted(times)
    position = (len(ordered) - 1) * quantile
    floor = math.floor(position)
    return ordered[floor] + (position - floor) * (ordered[math.ceil(position)] - ordered[floor])


def check(root, batch, arms=ARMS):
    page_count = BATCH_SIZES[batch]
    timing = {}
    paired = None
    for arm in arms:
        record = json.loads((root / f'{batch}-{arm}' / 'timing.json').read_text())
        pages = record['pages']
        page_hashes = {(row['ppn'], row['page']): row['ocr_canonical_sha256'] for row in pages}
        host = tuple(record['cpu_affinity'])
        identity = (record['archive_sha256'], record['reference_summary_sha256'], host, page_hashes)
        if (record['arm'] != arm or record['batch'] != batch or record['validation_members_read'] != 0
                or len(pages) != page_count or len(page_hashes) != page_count or len(host) != 4
                or (paired is not None and paired != identity)):
            raise ValueError(f'Unpaired or incomplete result for {batch}/{arm}')
        paired = identity
        durations = [row['seconds'] for row in pages]
        events = record['stage_events']
        completed_events = {(row['page_index'], row['stage']): row for row in events}
        expected_events = {(index, stage) for index in range(page_count) for stage in range(3)}
        if len(events) != page_count * 3 or set(completed_events) != expected_events:
            raise ValueError(f'Incomplete per-stage work for {batch}/{arm}')
        for index, duration in enumerate(durations):
            previous = 0.0
            for stage in range(3):
                event = completed_events[index, stage]
                if not previous <= event['start'] <= event['finish'] <= duration:
                    raise ValueError(f'Invalid per-page execution order for {batch}/{arm}/{index}')
                previous = event['finish']
        timeline = sorted(mark for event in events for mark in [(event['start'], 1), (event['finish'], -1)])
        active = 0
        for _, delta in timeline:
            active += delta
            if not 0 <= active <= 4:
                raise ValueError(f'Too many simultaneous stage jobs for {batch}/{arm}')
        metrics = {
            'cpu_seconds': sum(event['cpu_seconds'] for event in events),
            'p95_seconds': percentile(durations, .95),
            'p99_seconds': percentile(durations, .99),
            'makespan_seconds': max(durations),
        }
        if any(not math.isclose(value, record[key], rel_tol=1e-12) for key, value in metrics.items()):
            raise ValueError(f'Timing receipt disagrees with raw events for {batch}/{arm}')
        timing[arm] = metrics
    ratios = {
        'v7_over_pool_fifo': timing['v7_pool']['p95_seconds'] / timing['pool_fifo']['p95_seconds'],
    }
    if 'cli_fifo' in timing:
        cli_p95 = timing['cli_fifo']['p95_seconds']
        ratios.update(pool_fifo_over_cli_fifo=timing['pool_fifo']['p95_seconds'] / cli_p95,
                      v7_over_cli_fifo=timing['v7_pool']['p95_seconds'] / cli_p95)
    return {'pages_checked': page_count, 'timings': timing, 'p95_ratios': ratios}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--batch', choices=BATCH_SIZES, required=True)
    parser.add_argument('--matched-pool-only', action='store_true')
    args = parser.parse_args()
    arms = ARMS[1:] if args.matched_pool_only else ARMS
    print(json.dumps(check(args.root, args.batch, arms), indent=2, allow_nan=False))
