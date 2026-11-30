"""Check that pooled V7 uses only runnable stages and past CPU measurements."""

import unittest

from pool_policy import RemainingWorkPolicy


class RemainingWorkPolicyTests(unittest.TestCase):
    def test_no_ready_work_returns_none(self):
        policy = RemainingWorkPolicy(16)
        self.assertIsNone(policy.select([[], [], []], [2, 1, 0]))

    def test_fills_a_worker_with_any_available_stage(self):
        policy = RemainingWorkPolicy(16)
        self.assertEqual(policy.select([[2], [], []], [2, 0, 1]), 0)

    def test_allocates_the_next_worker_to_unserved_demand(self):
        policy = RemainingWorkPolicy(16)
        self.assertEqual(policy.select([[2], [1], [0]], [0, 2, 0]), 2)

    def test_observed_cpu_cost_changes_the_allocation(self):
        policy = RemainingWorkPolicy(16)
        ready, running = [[], [2], [1]], [0, 0, 0]
        self.assertEqual(policy.select(ready, running), 1)
        policy.observe(2, 20)
        self.assertEqual(policy.select(ready, running), 2)


if __name__ == '__main__':
    unittest.main()
