import json
import unittest

from evaluate import compare
from scheduler import Dispatch
from workload import Parts, UPSTREAM, load_inputs
from replay import Job, MIB, Payload

FREEZE, _ = load_inputs()
PROTOCOL = json.loads((UPSTREAM / 'protocol.json').read_text())
PAYLOAD = Payload(1, 16*MIB, 2*MIB, 14*MIB, 8*MIB, 24*MIB, 1.0)
PROFILE = (2.0, 2.0/PAYLOAD.normalization_bytes, {})


def parts():
    jobs = [Job('c/0', 0, 1.0, PAYLOAD), Job('g/0', 0, 2.0, PAYLOAD)]
    return Parts(jobs, {'c/0': 'c', 'g/0': 'g'}, {'c': False, 'g': True},
                 {'c/0': ('cpu-result',), 'g/0': ('gpu-result',)})


class TrialTests(unittest.TestCase):
    def test_fault_keeps_cpu_running_and_accelerator_recovers(self):
        for arm in (False, True):
            with self.subTest(guarded=arm):
                result = Dispatch(PROTOCOL, FREEZE, parts(), PROFILE, arm, (0, 3)).run()
                self.assertLess(result['requests']['c']['seconds'], 3)
                self.assertGreater(result['requests']['g']['seconds'], 3)
                self.assertEqual(result['cpu_only_starts_during_fault'], 1)
                self.assertEqual(result['gpu_compute_starts_after_recovery'], 1)
                self.assertGreater(result['fault_deferred_starts'], 0)
                self.assertEqual(result['correct_simulated_products'], 2)
                self.assertTrue(result['released'])

    def test_cpu_only_classification_never_uses_gpu(self):
        for arm in (False, True):
            result = Dispatch(PROTOCOL, FREEZE, parts(), PROFILE, arm).run()
            self.assertFalse(result['requests']['c']['gpu_eligible'])
            self.assertFalse(result['requests']['c']['gpu_used'])
            self.assertTrue(result['requests']['g']['gpu_used'])

    def test_a_single_cpu_deadline_miss_fails_even_if_p95_is_good(self):
        def sample(cpu_times, gpu_latency):
            return {
                'requests': {
                    **{f'c{i}': {'gpu_eligible': False, 'seconds': v} for i,v in enumerate(cpu_times)},
                    'g': {'gpu_eligible': True, 'seconds': gpu_latency},
                },
                'peaks': {}, 'cpu_seconds': 20, 'correct_simulated_products': len(cpu_times)+1,
                'released': True, 'priority_preparations': 1,
                'cpu_only_starts_during_fault': 1, 'gpu_compute_starts_after_recovery': 1,
                'fault_deferred_starts': 1,
            }
        base = sample([1]*30, 10)
        guarded = sample([1]*30, 9)
        observations = [
            {'regime': 'normal', 'reference': base, 'guarded': guarded},
            {'regime': 'burst', 'reference': base, 'guarded': guarded},
            {'regime': 'fault', 'reference': base, 'guarded': guarded, 'guarded_without_outage': guarded},
        ]
        self.assertEqual(compare(observations, FREEZE)['decision'], 'PASS')
        observations[1]['guarded'] = sample([1]*29 + [8.01], 9)
        report = compare(observations, FREEZE)
        self.assertTrue(report['nominal']['burst']['checks']['cpu_p95'])
        self.assertFalse(report['nominal']['burst']['checks']['cpu_deadline'])
        self.assertEqual(report['decision'], 'FAIL')


if __name__ == '__main__':
    unittest.main()
