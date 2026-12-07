"""Emit paired cluster replay traces for the committed MIT placement candidate."""

import argparse
import json
from pathlib import Path
import re

import replay
from placement_candidate import CandidatePlacement


HERE = Path(__file__).resolve().parent
FROZEN_SUMMARY = HERE / 'evidence' / 'baseline' / 'summary.json'
FROZEN_SHA256 = 'b69ee6037d8121fc05cad4b1f77b7f92a0cce8d276a16cc95a5a619ecd42d7b5'
EVALUATION_COMMIT = 'f1d71baa32c2340e1a08903463c4c16b10c4b49e'
COHORTS = {name: replay.WINDOWS[name] for name in ('dev', 'cal')}
COHORTS['holdout'] = replay.REVIEWER_WINDOW


def verify_holdout_checkpoint(cohort, actual, claimed):
    if cohort == 'holdout' and (
        claimed is None or not re.fullmatch('[0-9a-f]{40}', claimed) or claimed != actual
    ):
        raise ValueError('Holdout needs --frozen-candidate-sha matching the reviewed GitHub commit')
    if cohort != 'holdout' and claimed is not None:
        raise ValueError('--frozen-candidate-sha is reserved for the holdout reviewer')


def check_frozen_reference(cohort, jobs, reference, actual):
    if replay.digest(FROZEN_SUMMARY) != FROZEN_SHA256:
        raise ValueError('Published oldest-fit summary changed')
    expected = json.loads(FROZEN_SUMMARY.read_text(encoding='utf-8'))['summaries']
    if cohort in expected:
        if actual != expected[cohort]:
            raise RuntimeError('Replayed oldest-fit does not match the frozen baseline')
        return

    # Later submissions can affect the remaining drain, never a prior cutoff.
    for name in ('dev', 'cal'):
        historical = replay.score_cohort(jobs, reference, *COHORTS[name])
        for group, values in historical.items():
            if values['at_cutoff'] != expected[name][group]['at_cutoff']:
                raise RuntimeError(f'Oldest-fit disagrees with the frozen {name} cutoff')


def evaluate(source, output, cohort, private_trace, code):
    begin, cutoff = COHORTS[cohort]
    jobs, durations, caps, audit, future_rows = replay.read_prefix(source, stop=cutoff)
    reference = replay.replay(jobs, durations, caps)
    raw = replay.score_cohort(jobs, reference, begin, cutoff)
    check_frozen_reference(cohort, jobs, reference, raw)
    scheduled = replay.replay(jobs, durations, caps, dispatcher_factory=CandidatePlacement)
    candidate = replay.score_cohort(jobs, scheduled, begin, cutoff)

    output.mkdir(parents=True, exist_ok=False)
    result = output / 'result.json'
    replay.write_json(result, {
        'evidence': 'modeled_scheduler_replay_over_recorded_MIT_workload',
        'cohort': cohort, 'cohort_cutoff_epoch_exclusive': cutoff,
        'holdout_status': 'REPLAYED_BY_REVIEWER' if cohort == 'holdout' else 'NOT_RUN',
        'source_population': audit,
        'source_rows_skipped_by_submit_date_only': future_rows,
        'baseline': raw, 'candidate': candidate,
    })
    artifacts = [result]
    if private_trace:
        for name, events in (('reference-private.csv', reference), ('candidate-private.csv', scheduled)):
            path = output / name
            replay.write_trace(path, jobs, events, caps)
            artifacts.append(path)
    replay.write_json(output / 'manifest.json', {
        'code': code,
        'evaluator_sha256': replay.digest(Path(__file__)),
        'placement_sha256': replay.digest(HERE / 'placement_candidate.py'),
        'protocol_commit': EVALUATION_COMMIT,
        'frozen_baseline_sha256': FROZEN_SHA256,
        'format_version': 1,
        'cohort': cohort,
        'source_sha256': replay.SOURCE_SHA256,
        'artifacts': {path.name: {'sha256': replay.digest(path), 'size_bytes': path.stat().st_size}
                      for path in artifacts},
        'private_traces': 'local review only' if private_trace else 'not written',
    })
    print(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='A new result directory')
    parser.add_argument('--cohort', choices=tuple(COHORTS), required=True)
    parser.add_argument('--private-trace', action='store_true', help='Save paired per-job CSVs for local review')
    parser.add_argument('--frozen-candidate-sha', help='Reviewer only: committed evaluation tree published on GitHub')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('--output must be a new directory')
    code = replay.checkout_identity()
    try:
        verify_holdout_checkpoint(args.cohort, code['commit'], args.frozen_candidate_sha)
    except ValueError as error:
        parser.error(str(error))
    evaluate(args.source, args.output, args.cohort, args.private_trace, code)


if __name__ == '__main__':
    main()
