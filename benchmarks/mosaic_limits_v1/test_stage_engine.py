"""Engine checks on a synthetic profile (no Montage, no cgroups)."""
import json
import unittest

import numpy as np

import stage_engine as eng

PROFILE = {
    'A': {'frames': [1.0], 'background': 0.5, 'delivery': 0.25},
    'B': {'frames': [0.4, 0.4], 'background': 0.3, 'delivery': 0.6},
}
UNIT = 500


def stream(jobs, faults=()):
    return {'jobs': jobs, 'faults': [list(f) for f in faults]}


class Recorder:
    """Fake controller that checks the declared call order and inputs, and moves once."""

    def __init__(self, move_at=None):
        self.calls, self.last, self.move_at = [], -1, move_at
        self.environment = eng.ENVIRONMENT

    def observe(self, t, staff, flow, queue):
        assert t == self.last, (t, self.last)
        self.calls.append(('observe', t, staff.tolist(), flow.tolist(), queue.tolist()))

    def decide(self, t, queues, history, staff, arrival):
        assert t == self.last + 1 and len(history) == min(t, 5)
        assert abs(staff.sum() - eng.BUDGET) < 1e-9
        self.last = t
        self.calls.append(('decide', t, queues.tolist(), arrival))
        raw = np.zeros(3)
        if t == self.move_at:
            raw = np.array([-7.0, 0.0, 7.0])
        return raw, {'branch': 'test'}


class EngineTest(unittest.TestCase):
    def test_single_tile_latency_is_the_sum_of_stage_costs(self):
        out = eng.replay(stream([[0.0, ['A']]]), 'static', PROFILE, UNIT)
        self.assertAlmostEqual(out['latency'][0], 1.75, places=6)

    def test_processor_sharing_within_a_stage_limit(self):
        # Two 1.0 s frames share 69 staff = 4/3 CPU with cap 2: each runs at 2/3 CPU.
        out = eng.replay(stream([[0.0, ['A', 'A']]]), 'static', PROFILE, UNIT)
        # Projection ends at 1.5 s; both backgrounds share 4/3 CPU (0.75 s), then both deliveries (0.375 s).
        self.assertAlmostEqual(out['latency'][0], 1.5 + 0.75 + 0.375, places=6)

    def test_injected_loss_scales_the_kernel_limit_only(self):
        out = eng.replay(stream([[0.0, ['A']]], faults=[(0, 10, 0, 0.3)]), 'static', PROFILE, UNIT)
        # One task under 4/3 * 0.3 = 0.4 CPU needs 2.5 s, then 0.5 s and 0.25 s at full speed.
        self.assertAlmostEqual(out['latency'][0], 2.5 + 0.5 + 0.25, places=6)

    def test_fixed_split_limits_and_caps(self):
        staff = eng.parse_split('fixed:18,99,90')
        self.assertEqual(eng.caps(staff), [1, 2, 2])
        np.testing.assert_allclose(eng.limits(staff), np.array(staff) * 4 / 207)
        with self.assertRaises(ValueError):
            eng.parse_split('fixed:5,101,101')

    def test_shared_reference_runs_at_most_four_tasks(self):
        jobs = [[0.0, ['B'] * 4]]
        self.assertEqual(len(eng.replay(stream(jobs), 'shared', PROFILE, UNIT)['latency']), 1)
        pipe = eng.Pipeline(jobs, {'A': 1, 'B': 2}, 'shared', UNIT)
        pipe.admit(0.0)
        self.assertEqual(len(pipe.dispatch()), 4)

    def test_work_is_conserved_through_the_stages(self):
        pipe = eng.Pipeline([[0.0, ['B', 'A']], [0.0, ['B']]], {'A': 1, 'B': 2}, 'static', UNIT)
        pipe.admit(0.0)
        self.assertEqual(pipe.remaining, [3.0, 0.0, 0.0])
        while any(pipe.queue) or any(pipe.running):
            for task in pipe.dispatch():
                pipe.complete(task, 1.0)
        np.testing.assert_allclose(pipe.flow, [3.0, 3.0, 3.0])
        np.testing.assert_allclose(pipe.remaining, [0.0, 0.0, 0.0], atol=1e-12)
        self.assertEqual(pipe.latencies(), [1.0, 1.0])

    def test_controller_sees_declared_inputs_in_order(self):
        ctrl = Recorder(move_at=1)
        jobs = [[0.0, ['B']], [5.0, ['A']], [21.0, ['B']]]
        out = eng.replay(stream(jobs), 'static', PROFILE, UNIT, controller=ctrl, keep_trace=True)
        kinds = [c[0] for c in ctrl.calls]
        self.assertEqual(kinds[0], 'decide')
        self.assertTrue(all(a != b for a, b in zip(kinds, kinds[1:])))
        first = ctrl.calls[0]
        self.assertEqual(first[3], 1 * UNIT)  # one tile admitted before tick 0
        self.assertEqual(out['moves'], [[1, [62.0, 69.0, 76.0]]])
        self.assertEqual(out['trace'][1]['staff'], [62.0, 69.0, 76.0])
        np.testing.assert_allclose(out['trace'][1]['limits'], np.array([62.0, 69.0, 76.0]) * 4 / 207)

    def test_every_frozen_controller_runs(self):
        jobs = [[float(t), ['A', 'B']] for t in range(0, 300, 7)]
        for arm in ('capacity_v2', 'capacity_balance', 'v3_full', 'v4_hybrid', 'v5_full', 'v6_full'):
            out = eng.replay(stream(jobs), arm, PROFILE, UNIT)
            self.assertEqual(len(out['latency']), len(jobs), arm)

    def test_static_arms_never_move(self):
        jobs = [[float(t), ['B'] * 3] for t in range(0, 200, 3)]
        for arm in ('static', 'fixed:63,63,81'):
            self.assertEqual(eng.replay(stream(jobs), arm, PROFILE, UNIT)['moves'], [])

    def test_replay_is_deterministic(self):
        jobs = [[float(t) / 3, ['A', 'B', 'B']] for t in range(0, 400, 5)]
        a = eng.replay(stream(jobs, faults=[(2, 6, 1, 0.5)]), 'v6_full', PROFILE, UNIT, keep_trace=True)
        b = eng.replay(stream(jobs, faults=[(2, 6, 1, 0.5)]), 'v6_full', PROFILE, UNIT, keep_trace=True)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_unit_rule(self):
        import stage_profile
        unit, c = stage_profile.unit_from({'X': {'frames': [0.3, 0.2], 'background': 0.4, 'delivery': 0.6}})
        self.assertAlmostEqual(c, 0.5)
        self.assertEqual(unit, round(200 * 0.5 * 207 / 40))


if __name__ == '__main__':
    unittest.main()
