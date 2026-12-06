import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import replay


def request(identifier, at, demand, array=None):
    return replay.Request(identifier, at, at, demand, array)


def source_row(identifier, submit=None):
    if submit is None:
        submit = replay.DEV_START
    return {
        'id_job': identifier, 'id_array_job': identifier, 'id_array_task': replay.STANDALONE,
        'array_max_tasks': 0, 'partition': 'normal', 'constraints': 'xeon-g6&6248',
        'cpus_req': 1, 'tres_req': '1=1,2=2048,4=1,1002=1',
        'tres_alloc': '1=1,2=2048,4=1,1002=1', 'time_submit': submit,
        'time_eligible': submit, 'time_start': submit + 1, 'time_end': submit + 3,
        'time_suspended': '0', 'state': '3', 'exit_code': '0', 'derived_ec': '0',
    }


class ReplayTests(unittest.TestCase):
    def test_oldest_fit_can_pass_blocked_head_and_keeps_lowest_node(self):
        jobs = [
            request(1, 0, (2, 6, 1)), request(2, 0, (1, 4, 0)),
            request(3, 1, (2, 4, 0)), request(4, 1, (1, 4, 1)),
        ]
        scheduled = replay.replay(jobs, {1: 4, 2: 6, 3: 3, 4: 7}, {}, ((2, 8, 1),) * 2)
        self.assertEqual(scheduled[1], replay.Scheduled(0, 0, 4))
        self.assertEqual(scheduled[2], replay.Scheduled(1, 0, 6))
        self.assertEqual(scheduled[4], replay.Scheduled(1, 1, 8))
        self.assertEqual(scheduled[3], replay.Scheduled(0, 4, 7))

    def test_array_releases_precede_same_second_arrivals(self):
        jobs = [
            request(1, 0, (1, 2, 0), 9), request(2, 0, (1, 2, 0), 9),
            request(3, 0, (1, 2, 0)),
            request(4, 4, (1, 2, 0), 9),
        ]
        scheduled = replay.replay(jobs, {1: 4, 2: 2, 3: 7, 4: 1}, {9: 1}, ((1, 8, 0),) * 2)
        self.assertEqual(scheduled[1], replay.Scheduled(0, 0, 4))
        self.assertEqual(scheduled[3], replay.Scheduled(1, 0, 7))
        self.assertEqual(scheduled[2], replay.Scheduled(0, 4, 6))
        self.assertEqual(scheduled[4], replay.Scheduled(0, 6, 7))

    def test_cutoff_excludes_waiting_from_measured_quantile_and_bounds_tail(self):
        jobs = [request(1, 0, (1, 2, 0)), request(2, 1, (1, 2, 0))]
        scheduled = replay.replay(jobs, {1: 5, 2: 2}, {}, ((1, 8, 0),))
        cutoff = replay.measure(jobs, scheduled, 5)
        self.assertEqual(cutoff['at_cutoff']['eligible_waiting'], 1)
        self.assertEqual(cutoff['at_cutoff']['completed'], 0)
        self.assertEqual(cutoff['at_cutoff']['ready_wait_seconds_started_only']['p99'], 0)
        self.assertEqual(cutoff['at_cutoff']['ready_wait_seconds_censor_lower']['p99'], 4)
        self.assertIsNone(cutoff['at_cutoff']['ready_wait_seconds_censor_upper']['p99'])
        self.assertEqual(cutoff['after_drain_without_later_submissions']['ready_wait_seconds']['p99'], 4)

    def test_source_gate_counts_one_reason_and_requires_requested_allocation(self):
        row = source_row(1)
        self.assertEqual(replay.source_gate(row), (None, ((1, 2048, 1), replay.DEV_START, 2)))
        row['tres_alloc'] = '1=1,2=2048,4=1,1002=2'
        row['state'] = '6'
        self.assertEqual(replay.source_gate(row), ('request_allocation_mismatch', None))

    def test_trace_skips_future_outcomes_uses_numeric_tie_break_and_array_caps(self):
        tied = [source_row(identifier) for identifier in (10, 2, 1)]
        tied[0].update(id_array_job=8, id_array_task=0, array_max_tasks=1)
        tied[1].update(id_array_job=8, id_array_task=1)
        unknown_future = source_row('not-read', replay.HOLDOUT_START)
        unknown_future.update(time_end='not-read')
        conflict = [source_row(identifier) for identifier in (25, 35)]
        conflict[0].update(id_array_job=999, id_array_task=0, array_max_tasks=3)
        conflict[1].update(id_array_job=999, id_array_task=1, array_max_tasks=6)
        with TemporaryDirectory() as tempdir:
            path = Path(tempdir) / 'source.csv'
            with path.open('w', newline='', encoding='utf-8') as file:
                writer = csv.DictWriter(file, fieldnames=sorted(replay.FIELDS))
                writer.writeheader()
                writer.writerows(tied + [unknown_future] + conflict)
            with patch.multiple(replay, SOURCE_SIZE=path.stat().st_size, SOURCE_SHA256=replay.digest(path)):
                jobs, durations, caps, audit, future_count = replay.read_prefix(path)
        self.assertEqual([job.job_id for job in jobs], [1, 2, 10])
        self.assertEqual(durations, {1: 2, 2: 2, 10: 2})
        self.assertEqual(caps, {8: 1})
        self.assertEqual(audit['dev']['excluded'], {'unverified_array_metadata': 2})
        self.assertEqual(future_count, 1)


if __name__ == '__main__':
    unittest.main()
