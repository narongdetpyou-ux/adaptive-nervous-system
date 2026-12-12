import json
import unittest

import khamq_switch_trial as trial
from khamq_switch import CONFIGS, Switch
from replay import Job, MIB, Payload
from workload import Parts, UPSTREAM, load_inputs


class SwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.freeze, _ = load_inputs()
        cls.protocol = json.loads((UPSTREAM / 'protocol.json').read_text())

    def model(self, arrivals, name='p2-d1.00-a3.00', staging=64):
        # Controlled small jobs: estimated CPU service 1 s, simulated 1.5 s.
        payload = Payload(1, MIB, MIB, 3*MIB, MIB, MIB, 1)
        jobs = [Job(key, time, 1.5, payload) for key, time in arrivals]
        parts = Parts(jobs, {j.id: j.id for j in jobs}, {j.id: j.id.startswith('g') for j in jobs},
                      {j.id: (j.id,) for j in jobs})
        return Switch(self.protocol, self.freeze, parts, (1, 1/MIB, {}), None,
                      staging_mib=staging, config=name)

    def test_close_before_next_priority_while_first_preparation_keeps_running(self):
        model = self.model([('cpu', 0), ('g1', 0), ('g2', 0), ('c2', .01)], 'p1-d0.50-a3.00')
        self.assertFalse(model.permission)
        for job in model.parts.jobs[:2]:
            model.submit(job)
        model.step()
        self.assertTrue(model.permission)
        self.assertEqual(model.decisions[-1]['group'], 'g1')
        model.now = .01
        for job in model.parts.jobs[2:]:
            model.submit(job)
        model.step()
        self.assertFalse(model.permission)
        self.assertEqual(model.decisions[-1]['reason'], 'prep_limit')
        self.assertEqual(model.work[1].started, 0)
        self.assertEqual(model.priority_preparations, 1)
        # Ordinary scheduling still allows g2 after c2, with no interruption.
        self.assertEqual(model.work[2].started, .01)
        self.assertEqual(model.work[3].started, .01)

    def test_cpu_protection_before_next_reservation(self):
        model = self.model([('c1', 0), ('c2', 0), ('g', 0)])
        model.submit(model.parts.jobs[0])
        model.step()
        for job in model.parts.jobs[1:]:
            model.submit(job)
        feeder = model.ready['prepare'][0]
        self.assertTrue(model.can_lend_cpu(feeder))
        active = model.work[0]
        model.now = active.estimated['cpu']
        self.assertFalse(model.can_lend_cpu(feeder))
        self.assertEqual(model.decision_reason, 'expired_slot_estimate')
        self.assertTrue(model.full_permission)
        active.estimated['cpu'] = 7.01
        self.assertEqual(model.reason(feeder), 'active_cpu_margin')
        active.estimated['cpu'] = 2
        model.ready['cpu'][0].estimated['cpu'] = 6.1
        self.assertEqual(model.reason(feeder), 'waiting_cpu_margin')

    def test_slot_overrun_on_preparation_and_publication(self):
        model = self.model([('g1', 0), ('c', 0), ('g2', 0)])
        model.submit(model.parts.jobs[0])
        model.step()
        for job in model.parts.jobs[1:]:
            model.submit(job)
        active = model.work[0]
        for phase in ('prepare', 'publish'):
            active.index = active.phases.index(phase)
            model.now = active.estimated[phase]
            self.assertEqual(model.reason(model.ready['prepare'][0]), 'expired_slot_estimate')

    def test_pause_recovery_and_release(self):
        arrivals = [('c', 0), ('g1', 0), ('c2', .01), ('g2', .01)]
        model = self.model(arrivals, staging=1)
        result = model.run()
        self.assertTrue(result['released'])
        self.assertEqual(result['peaks']['staged_bytes'], MIB)
        self.assertTrue(any(event['reason'] == 'reservation_unavailable' for event in model.decisions))
        self.assertFalse(model.paused)
        self.assertEqual(model.published_tokens, {key: 1 for key, _ in arrivals})

    def test_future_arrivals_do_not_change_decisions_in_common_prefix(self):
        def prefix(future):
            model = self.model([('g1', 0), ('c1', 0), ('g2', .01), ('c2', .01), *future])
            model.run()
            return [event for event in model.decisions if event['at_s'] < .2]
        first = prefix([('g3', .2)])
        self.assertTrue(first[0]['allowed'])
        self.assertEqual(first, prefix([('c3', .5), ('g3', 1)]))

    def test_grid_and_selection_order(self):
        self.assertEqual(len(CONFIGS), 8)
        scores = {label: {'gates': {name: {'decision': 'FAIL'} for name in CONFIGS}}
                  for label in trial.DEVELOPMENT}
        names = sorted(CONFIGS)
        self.assertIsNone(trial.select(scores)['selected'])
        for index, label in enumerate(trial.DEVELOPMENT):
            for name, gain, starts in zip(names[:4], [1.1, 1.2, 1.2, 1.2], [1, 4, 2, 2], strict=True):
                scores[label]['gates'][name] = {
                    'decision': 'PASS', 'priority_starts': starts,
                    'nominal': {'burst': {'differences': {'gpu_p99_gain': gain if index else 2.0}}},
                }
        self.assertEqual(trial.select(scores)['selected'], names[2])
        scores[label]['gates'][names[2]]['decision'] = 'FAIL'
        self.assertEqual(trial.select(scores)['selected'], names[3])
        scores[label]['gates'][names[0]]['decision'] = 'NOT_EVALUATED'
        self.assertEqual(trial.select(scores)['decision'], 'NOT_EVALUATED')


if __name__ == '__main__':
    unittest.main()
