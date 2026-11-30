import unittest

import numpy as np

from v4_environment import REGIME_CONFIGS
from v5_regime import RegimeDetector
from v5_ood import build_case
from v6_policy import V6Policy
from v7_policy import BusyRateDetector, BusyRestraintMonitor, V7Policy
from v7_simulation import simulate


class BusyRateTests(unittest.TestCase):
    def setUp(self):
        self.detector = BusyRateDetector()
        self.staff = np.array([69.0, 69.0, 69.0])

    def observe(self, source, rate, queue, staff=None):
        staff = self.staff if staff is None else np.asarray(staff, dtype=float)
        self.detector.observe(source, staff, staff * rate, np.array([queue, 0., 0.]))

    def test_rising_flow_on_newly_busy_stage_is_not_a_rate_change(self):
        baseline = RegimeDetector()
        for source, (rate, queue) in enumerate(((100, 1000), (0, 0), (200, 1000), (200, 1000))):
            self.observe(source, rate, queue)
            baseline.observe(source, self.staff, self.staff * rate, np.array([queue, 0., 0.]))
        self.assertEqual(baseline.events, [(2, 0)])
        self.assertEqual(self.detector.events, [])

    def test_detects_changes_across_adjacent_busy_intervals(self):
        self.observe(0, 0, 1000)
        self.observe(1, 100, 1000)
        self.observe(2, 155, 1000)
        self.assertEqual(self.detector.events, [(2, 0)])

    def test_missing_observation_and_changed_resources_reset_rate_reference(self):
        self.observe(0, 100, 1000)
        self.observe(1, 100, 1000)
        self.observe(3, 155, 1000)
        self.observe(4, 155, 1000)
        self.observe(5, 100, 1000, [77, 61, 69])
        self.observe(6, 100, 1000, [77, 61, 69])
        self.assertEqual(self.detector.events, [])

    def test_unfulfilled_transfer_still_activates_restraint(self):
        env = REGIME_CONFIGS['finite_pipeline']
        monitor = BusyRestraintMonitor(env, env.dwell_minutes, 16)
        monitor.record_move(1, self.staff, [-1., 1., 0.])
        monitor.note_staff(4, self.staff)
        self.assertEqual(monitor.reasons(4, switching=False), [])
        monitor.note_staff(5, self.staff)
        self.assertEqual(monitor.reasons(5, switching=False), ['bounce'])


class PolicyTests(unittest.TestCase):
    def test_runs_with_delayed_measurements_and_preserves_accounting(self):
        case = build_case('sensor_degradation', 9000)
        row, trace = simulate(
            case.scenario, detailed=True, environment=case.config, env_factory=case.make_env,
        )
        self.assertEqual(row['policy'], 'v7_busy_restraint')
        self.assertLessEqual(row['max_mass_error'], 1e-6)
        self.assertLessEqual(row['max_budget_error'], 1e-6)
        lag = case.config.sensor_lag
        for t, minute in enumerate(trace):
            self.assertEqual(minute['feedback_input']['source_t'], t - lag if t >= lag else None)
            self.assertEqual(minute['decision_evidence']['variant'], 'v7_busy_restraint')

    def test_only_the_restraint_signal_is_filtered(self):
        env = REGIME_CONFIGS['legacy_instant']
        staff = np.full(3, 69.)
        baseline, candidate = V6Policy(env), V7Policy(env)
        history = []
        # Three V5 rate events straddle idle intervals on stage 0. The V6
        # monitor calls them reversals. V7 keeps them for the stress forecast.
        for t, (rate, queue) in enumerate(((100, 1000), (0, 0), (200, 1000), (0, 0), (100, 1000), (100, 1000))):
            q = np.array([queue, 0., 0.])
            _, before = baseline.decide(t, q, history, staff, 0.)
            _, after = candidate.decide(t, q, history, staff, 0.)
            for policy in (baseline, candidate):
                policy.observe(t, staff, np.array([rate * staff[0], 0., 0.]), q)
            history.append(q)
        self.assertIn('reversal', before['restraint'])
        self.assertEqual(after['restraint'], [])
        self.assertEqual(before['estimated_rates'], after['estimated_rates'])
        self.assertEqual(baseline.detector.events, candidate.detector.events)
        self.assertEqual(candidate.config, baseline.config)


if __name__ == '__main__':
    unittest.main()
