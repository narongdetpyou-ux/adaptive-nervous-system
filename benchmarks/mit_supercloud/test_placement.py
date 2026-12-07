import unittest

from evaluate_placement import verify_holdout_checkpoint
from placement_candidate import CandidatePlacement
import replay


class PlacementTests(unittest.TestCase):
    def test_gpu_packs_on_tight_fitting_node_and_preserves_two_v100_fit(self):
        policy = CandidatePlacement(((40, 384_000, 2),) * 3, {})
        policy.free = [(30, 300_000, 2), (25, 100_000, 1), (20, 300_000, 1)]
        self.assertEqual(policy.choose_node((15, 50_000, 1)), 2)
        self.assertEqual(policy.choose_node((15, 50_000, 2)), 0)
        self.assertIsNone(policy.choose_node((40, 50_000, 1)))

    def test_cpu_prefers_already_used_v100_nodes_without_excluding_fit(self):
        policy = CandidatePlacement(((40, 384_000, 2),) * 3, {})
        policy.free = [(30, 300_000, 2), (25, 100_000, 1), (20, 300_000, 1)]
        self.assertEqual(policy.choose_node((15, 50_000, 0)), 1)
        self.assertEqual(policy.choose_node((30, 50_000, 0)), 0)

    def test_candidate_keeps_pending_order_and_array_limit(self):
        jobs = [
            replay.Request(1, 0, 0, (1, 1, 1), 9),
            replay.Request(2, 0, 0, (1, 1, 1), 9),
            replay.Request(3, 0, 0, (1, 1, 0), None),
        ]
        actual = replay.replay(jobs, {1: 2, 2: 1, 3: 1}, {9: 1}, ((2, 8, 2),) * 2,
                               dispatcher_factory=CandidatePlacement)
        self.assertEqual(actual[1], replay.Scheduled(0, 0, 2))
        self.assertEqual(actual[3], replay.Scheduled(0, 0, 1))
        self.assertEqual(actual[2], replay.Scheduled(0, 2, 3))

    def test_reviewer_must_supply_matching_frozen_commit_for_holdout(self):
        commit = 'a' * 40
        with self.assertRaisesRegex(ValueError, '--frozen-candidate-sha'):
            verify_holdout_checkpoint('holdout', commit, None)
        with self.assertRaises(ValueError):
            verify_holdout_checkpoint('holdout', commit, 'b' * 40)
        with self.assertRaises(ValueError):
            verify_holdout_checkpoint('dev', commit, commit)
        verify_holdout_checkpoint('holdout', commit, commit)


if __name__ == '__main__':
    unittest.main()
