"""Check the closed-batch exception against queued and in-flight upstream work."""

import unittest

from cgroup_ocr import quotas_for_staff
from quota_policy import propose
from v4_environment import REGIME_CONFIGS


ENVIRONMENT = REGIME_CONFIGS['legacy_instant']
EVEN = (69, 69, 69)


def samples(queues, *, throttled=True, recipient=1):
    return [
        (
            {
                'tick': tick,
                'at': tick * 5.0,
                'read_back_us': quotas_for_staff(EVEN, ENVIRONMENT),
                'usage_ns': [offset * 6_600_000_000 if stage == recipient else 0 for stage in range(3)],
                'throttled': [[offset if stage == recipient and throttled else 0] for stage in range(3)],
            },
            {'tick': tick, 'queue': queue},
        )
        for offset, (tick, queue) in enumerate(zip(range(8, 11), queues, strict=True))
    ]


class ClosedBatchTests(unittest.TestCase):
    def test_releases_completed_stage_and_keeps_minimum_during_dwell(self):
        delta, note = propose(ENVIRONMENT, samples([[0, 100, 0]] * 3), EVEN, 9, closed_batch=True)
        self.assertEqual(delta.tolist(), [-59, 59, 0])
        self.assertEqual(note['reason'], 'closed_batch_stage_drained')
        self.assertEqual(sum(quotas_for_staff(EVEN + delta, ENVIRONMENT)), 400_000)

    def test_requires_two_empty_intervals(self):
        delta, note = propose(ENVIRONMENT, samples([[100, 100, 0], [0, 100, 0], [0, 100, 0]]),
                              EVEN, 9, closed_batch=True)
        self.assertEqual(delta.tolist(), [0, 0, 0])
        self.assertEqual(note['reason'], 'warmup_or_dwell')

    def test_preserves_normal_transfer_with_possible_future_arrivals(self):
        window = samples([[0, 100, 0]] * 3)
        delta, note = propose(ENVIRONMENT, window, EVEN, 0)
        self.assertEqual(delta.tolist(), [-7, 7, 0])
        self.assertEqual(note['reason'], 'corroborated_cpu_pressure')

    def test_empty_stage_cannot_release_all_quota_while_upstream_work_remains(self):
        window = samples([[100, 0, 100]] * 3, recipient=2)
        delta, note = propose(ENVIRONMENT, window, EVEN, 9, closed_batch=True)
        self.assertEqual(delta.tolist(), [0, 0, 0])
        self.assertEqual(note['reason'], 'warmup_or_dwell')

    def test_requires_a_cpu_throttled_recipient(self):
        window = samples([[0, 100, 0]] * 3, throttled=False)
        delta, note = propose(ENVIRONMENT, window, EVEN, 0, closed_batch=True)
        self.assertEqual(delta.tolist(), [0, 0, 0])
        self.assertEqual(note['reason'], 'no_safe_pair')


if __name__ == '__main__':
    unittest.main()
