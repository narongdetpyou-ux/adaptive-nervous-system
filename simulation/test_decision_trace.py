"""Check parity, observation-only replay, and resource/work accounting."""

import unittest

import numpy as np

from decision_trace import _trace_step, record_development_trace
from v4_environment import REGIME_CONFIGS
from v4_scenarios import generate_scenarios
from v5_simulation import make_controller
from v6_simulation import make_controller as make_v6_controller
from v6_simulation import simulate


class DecisionTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        families = ("shifting_bottleneck", "generated_switching_fault")
        cls.cases = [case for case in generate_scenarios("development")
                     if case.seed == 2000 and case.group in families]

    def test_export_matches_frozen_runner_and_replays_from_observations_only(self):
        self.assertEqual(len(self.cases), 2)
        for case in self.cases:
            for regime in ("legacy_instant", "delayed_noisy"):
                for policy in ("capacity_balance", "v6_full"):
                    with self.subTest(family=case.group, regime=regime, policy=policy):
                        self.check_run(case, regime, policy)

    def check_run(self, case, regime, policy):
        environment = REGIME_CONFIGS[regime]
        native_summary, native_trace = simulate(policy, case, regime=regime, detailed=True)
        result = record_development_trace(policy, family=case.group, seed=case.seed, regime=regime)
        self.assertEqual(result["summary"], native_summary)
        self.assertEqual(result["split"], "development")
        maker = make_v6_controller if policy == "v6_full" else make_controller
        controller = maker(policy, environment)
        for step, native in zip(result["steps"], native_trace, strict=True):
            observed, proposal = step["observation"], step["proposal"]
            applied, feedback = step["application"], step["feedback"]
            self.assertEqual(step["tick"], native["t"])
            self.assertEqual(step["phase"], native["phase"])
            self.assertEqual(observed, native["decision_input"])
            expected_feedback = {key: value for key, value in native["feedback_input"].items()
                                 if key != "resource_normalization"}
            self.assertEqual(feedback, expected_feedback)
            self.assertEqual(proposal, {"delta": native["raw_proposal_delta"], "reason": native["branch"]})
            self.assertEqual(applied, {key: native[key] for key in (
                "applied_delta", "committed_staff", "active_staff", "pending_staff",
                "effective_staff", "ready_at",
            )})
            source_t = step["tick"] - environment.sensor_lag
            for sample in (observed, feedback):
                self.assertEqual(sample["source_t"], source_t if source_t >= 0 else None)
                self.assertEqual(sample["observation_age"], environment.sensor_lag if source_t >= 0 else None)

            raw, note = controller.decide(observed["delivery_t"], np.array(observed["queues"]),
                                          [np.array(queue) for queue in observed["history"]],
                                          np.array(observed["committed_staff"]), observed["arrival"])
            self.assertEqual(raw.tolist(), proposal["delta"])
            self.assertEqual(note["branch"], proposal["reason"])
            controller.observe(feedback["delivery_t"], np.array(feedback["effective_staff"]),
                               np.array(feedback["flow"]), np.array(feedback["end_queue"]))

            self.assertAlmostEqual(sum(applied["committed_staff"]), environment.budget)
            self.assertGreaterEqual(min(applied["committed_staff"]), environment.minimum_staff)
            for previous, delta, committed, active, pending, effective in zip(
                observed["committed_staff"], applied["applied_delta"], applied["committed_staff"],
                applied["active_staff"], applied["pending_staff"], applied["effective_staff"], strict=True,
            ):
                self.assertAlmostEqual(previous + delta, committed)
                self.assertAlmostEqual(active + pending, committed)
                self.assertLessEqual(effective, active + 1e-6)
            work = step["work"]
            self.assertEqual(work, {
                "offered": native["offered_cumulative"],
                "completed": native["completed_cumulative"],
                "dropped": native["cumulative_drops"],
                "retained": native["retained_work"],
            })
            self.assertAlmostEqual(work["offered"], work["completed"] + work["dropped"] + work["retained"],
                                   delta=1e-6)

    def test_export_keeps_requested_and_applied_deltas_separate(self):
        _, trace = simulate("capacity_balance", self.cases[0], detailed=True)
        record = {**trace[0], "raw_proposal_delta": [7., -7., 0.], "applied_delta": [0., 0., 0.]}
        step = _trace_step(record)
        self.assertEqual(step["proposal"]["delta"], [7., -7., 0.])
        self.assertEqual(step["application"]["applied_delta"], [0., 0., 0.])
        self.assertNotIn("true_productivity", step)

    def test_validation_seed_cannot_be_exported(self):
        with self.assertRaisesRegex(ValueError, "outside the V4 development split"):
            record_development_trace("v6_full", family="shifting_bottleneck", seed=7000, regime="delayed_noisy")


if __name__ == "__main__":
    unittest.main()
