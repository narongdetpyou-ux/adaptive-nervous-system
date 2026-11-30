"""Report the prespecified live development screen without issuing a validation verdict."""

import argparse
import json
from pathlib import Path


BATCHES = {'short': 16, 'long': 49}
ARMS = ('v7_candidate', 'v7_moves_off', 'static_calibrated', 'shared_fifo')


def summarize(root):
    rows = {}
    for name, page_count in BATCHES.items():
        records = {
            arm: json.loads((root / f'{name}-{arm}' / 'timing.json').read_text()) for arm in ARMS
        }
        reference = records[ARMS[0]]
        expected = {(r['ppn'], r['page'], r['ocr_canonical_sha256']) for r in reference['pages']}
        if len(expected) != page_count:
            raise ValueError(f'Unexpected page count for {name}')
        for arm, record in records.items():
            observed = {(r['ppn'], r['page'], r['ocr_canonical_sha256']) for r in record['pages']}
            if (record['status'] != 'DEVELOPMENT_COMPLETE' or record['arm'] != arm
                    or record['validation_members_read'] != 0 or len(record['pages']) != page_count
                    or observed != expected or any(record[key] != reference[key] for key in (
                        'archive_sha256', 'cpu_affinity', 'kernel', 'works', 'units_per_page', 'tick_seconds',
                        'ocr_canonicalization', 'reference_summary_sha256',
                    ))):
                raise ValueError(f'Unmatched or invalid live arm: {name}/{arm}')
        candidate = records['v7_candidate']
        rows[name] = {
            'pages': page_count,
            'arms': {
                arm: {key: r[key] for key in (
                    'p95_seconds', 'p99_seconds', 'makespan_seconds', 'applied_moves',
                )} for arm, r in records.items()
            },
            'v7_p95_ratios': {
                arm: candidate['p95_seconds'] / records[arm]['p95_seconds'] for arm in ARMS[1:]
            },
        }
    ratios = rows['long']['v7_p95_ratios']
    long_moves = rows['long']['arms']['v7_candidate']['applied_moves']
    advance = long_moves > 0 and all(ratio <= .85 for ratio in ratios.values())
    return {'development_gate': 'ADVANCE' if advance else 'STOP_CURRENT_CANDIDATE',
            'proof_status': 'NOT_EVALUATED', 'validation_members_read': 0, 'batches': rows}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_root', type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.run_root), indent=2))
