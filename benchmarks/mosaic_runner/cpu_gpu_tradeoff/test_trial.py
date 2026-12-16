import json
import unittest

from evaluate import compare, render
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


def sample(cpu_times, gpu_latency, peaks=None):
    return {
        'requests': {
            **{f'c{i}': {'gpu_eligible': False, 'seconds': v} for i, v in enumerate(cpu_times)},
            'g': {'gpu_eligible': True, 'seconds': gpu_latency},
        },
        'peaks': {} if peaks is None else peaks,
        'cpu_seconds': 20, 'correct_simulated_products': len(cpu_times) + 1,
        'released': True, 'priority_preparations': 1,
        'cpu_only_starts_during_fault': 1, 'gpu_compute_starts_after_recovery': 1,
        'fault_deferred_starts': 1,
    }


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

    def test_report_identifies_only_the_memory_budget_that_is_exceeded(self):
        limits = FREEZE['service']
        boundary = {
            'host_bytes': limits['host_mib'] * MIB,
            'vram_bytes': limits['vram_mib'] * MIB,
            'staged_bytes': limits['staging_mib'] * MIB,
        }
        baseline = sample([1], 10, {'host_bytes': 128 * MIB, 'vram_bytes': 64 * MIB, 'staged_bytes': 32 * MIB})
        within_limits = sample([1], 9, boundary)
        vram_overflow = sample([1], 9, {**boundary, 'vram_bytes': boundary['vram_bytes'] + 1})
        observations = [
            {'regime': 'normal', 'reference': baseline, 'guarded': within_limits},
            {'regime': 'burst', 'reference': baseline, 'guarded': within_limits},
            {'regime': 'fault', 'guarded': within_limits, 'guarded_without_outage': within_limits},
        ]
        self.assertEqual(compare(observations, FREEZE)['decision'], 'PASS')

        observations[1]['guarded'] = vram_overflow
        report = compare(observations, FREEZE)
        self.assertTrue(report['nominal']['normal']['checks']['memory_budgets'])
        self.assertFalse(report['nominal']['burst']['checks']['memory_budgets'])
        self.assertEqual(report['decision'], 'FAIL')
        report.update(protocol_commit=FREEZE['protocol_commit'], checkout_sha='test')
        rows = render(report, limits).splitlines()
        self.assertIn('| ปกติ | VRAM สูงสุด (MiB, เพดาน 128) | 64.00 | 128.00 | ผ่าน |', rows)
        self.assertIn('| งานกระชาก | RAM รวมสูงสุด (MiB, เพดาน 256) | 128.00 | 256.00 | ผ่าน |', rows)
        self.assertIn('| งานกระชาก | VRAM สูงสุด (MiB, เพดาน 128) | 64.00 | 128.00 | ไม่ผ่าน (+1 ไบต์) |', rows)
        self.assertIn('| งานกระชาก | RAM พักข้อมูล GPU สูงสุด (MiB, เพดาน 64) | 32.00 | 64.00 | ผ่าน |', rows)


if __name__ == '__main__':
    unittest.main()
