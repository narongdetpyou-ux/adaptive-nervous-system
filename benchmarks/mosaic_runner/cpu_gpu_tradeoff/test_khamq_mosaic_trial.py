import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import buffer_gate_trial as prior
import khamq_mosaic_trial as trial
from replay import MIB
from workload import UPSTREAM, fit, load_inputs, split


class KhamqMosaicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.freeze, cls.fixture = load_inputs()
        cls.protocol = json.loads((UPSTREAM / 'protocol.json').read_text(encoding='utf-8'))
        public = prior.plan(cls.freeze, cls.fixture, prior.PUBLIC_SEEDS)
        cls.burst = [episode for episode in public['episodes'] if episode['regime'] == 'burst']

    def test_disabling_priority_changes_permission_and_keeps_cpu_cost(self):
        rows = trial.run_episodes(self.burst, self.freeze, self.fixture, self.protocol, 64)
        self.assertTrue(all(row['runs']['no_priority']['priority_preparations'] == 0 for row in rows))
        self.assertTrue(any(row['runs']['full']['priority_preparations'] > 0 for row in rows))
        self.assertTrue(any(wait > 0 for row in rows for group in row['runs']['cpu_first']['groups'].values()
                            for wait in group['phase_wait_s'].values()))
        sources = {block['id']: block for block in self.fixture['blocks']}
        parts = split(self.burst[0]['requests'], sources)
        profile = fit(self.fixture)
        models = {name: arm(self.protocol, self.freeze, parts, profile, None, staging_mib=64)
                  for name, arm in trial.ARMS.items()}
        job = parts.jobs[0]
        full_times = models['full'].phase_times(job.cpu_service, job)
        self.assertEqual(models['no_priority'].phase_times(job.cpu_service, job), full_times)
        self.assertAlmostEqual(models['cpu_first'].phase_times(job.cpu_service, job)['prepare'] + 0.005,
                               full_times['prepare'])

    def test_stress_uses_same_requests_and_changes_only_announced_factors(self):
        transformed = trial.compress(self.burst, self.freeze)
        for original, altered in zip(self.burst, transformed, strict=True):
            self.assertEqual(altered['id'], original['id'])
            originals = {row[0]: row[1:] for row in original['requests']}
            for key, arrival, block, source, eligible in altered['requests']:
                old_arrival, *rest = originals[key]
                self.assertEqual([block, source, eligible], rest)
                self.assertAlmostEqual(arrival, old_arrival * ((0.27 if eligible else 0.43) / 0.92))
        rows = trial.run_episodes(self.burst, self.freeze, self.fixture, self.protocol, 64)
        cells, _ = trial.stress(self.burst, rows, self.freeze, self.fixture, self.protocol)
        self.assertEqual(set(cells), {'original-64mib', 'original-32mib', 'compressed-64mib', 'compressed-32mib'})
        for key, cell in cells.items():
            self.assertEqual(cell['budgets']['host_bytes'], 256 * MIB)
            self.assertEqual(cell['budgets']['vram_bytes'], 128 * MIB)
            self.assertEqual(cell['budgets']['staged_bytes'], (32 if '32mib' in key else 64) * MIB)
            for stats in cell['arms'].values():
                self.assertTrue(stats['complete'] and stats['within_caps'])
                self.assertEqual(stats['queues_with_route_comparison'], 24)
                self.assertEqual(stats['requests_rerouted_by_cap'], 0)

    def test_group_route_changes_count_mixed_requests_once(self):
        before = {'request/0': {'request': 'request', 'route': 'gpu'},
                  'request/2': {'request': 'request', 'route': 'gpu'}}
        after = {**before, 'request/2': {'request': 'request', 'route': 'cpu'}}
        nominal = [{'runs': {'cpu_first': {'complete': True, 'groups': before}}}]
        tight = [{'runs': {'cpu_first': {'complete': True, 'groups': after}}}]
        trial.routing_changes(tight, nominal)
        self.assertEqual(tight[0]['runs']['cpu_first']['requests_rerouted_by_cap'], ['request'])

    def test_whole_queue_bootstrap_and_choice_are_deterministic(self):
        rows = trial.run_episodes(self.burst, self.freeze, self.fixture, self.protocol, 64)
        gain = trial.ablation(rows)
        self.assertEqual(gain['bootstrap_draws'], 2000)
        self.assertAlmostEqual(gain['no_priority_minus_full_gpu_p99_s'], 1.32577431786)
        self.assertAlmostEqual(gain['interval_95_s'][0], 0.810340, places=6)
        self.assertAlmostEqual(gain['interval_95_s'][1], 1.865138, places=6)
        gates = {arm: {'decision': 'PASS'} for arm in ('no_priority', 'full')}
        self.assertEqual(trial.choice(gates, gain, 1.0), 'full')
        self.assertEqual(trial.choice(gates, {'no_priority_minus_full_gpu_p99_s': 0.9,
                                              'interval_95_s': [-0.1, 1.1]}, 1.0), 'insufficient_evidence')
        self.assertEqual(trial.choice(gates, {'no_priority_minus_full_gpu_p99_s': 0.4,
                                              'interval_95_s': [-0.1, 0.9]}, 1.0), 'no_priority')

    def test_invalid_baseline_does_not_receive_a_speed_verdict(self):
        budgets = trial.caps(self.protocol, self.freeze, 64)
        rows = [{'runs': {'cpu_first': {'complete': False}}}]
        self.assertEqual(trial.gate(rows, 'full', self.freeze, budgets)['decision'], 'NOT_EVALUATED')

    def test_pack_requires_frozen_checkout_and_matching_commitment(self):
        # Envelope-only fixture. It is never given to the workload generator.
        pack = {'pack': trial.PACK_LABEL, 'normal_seed': 1, 'burst_seed': 2, 'fault_seed': 3}
        commit = 'a' * 40
        expected = sha256(prior.canonical_json(pack)).hexdigest()
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'test-pack.json'
            path.write_bytes(prior.canonical_json(pack))
            with patch.object(trial, 'git', side_effect=[commit, '', '/frozen-repo']):
                self.assertEqual(trial.read_pack(path, expected, commit, self.freeze), pack)
            with patch.object(trial, 'git', side_effect=[commit, '', '/frozen-repo']):
                with self.assertRaisesRegex(ValueError, 'published commitment'):
                    trial.read_pack(path, '0' * 64, commit, self.freeze)
            with patch.object(trial, 'git', side_effect=[commit, ' M runner.py']):
                with self.assertRaisesRegex(ValueError, 'clean checkout'):
                    trial.read_pack(path, expected, commit, self.freeze)
            with patch.object(trial, 'git', return_value='b' * 40):
                with self.assertRaisesRegex(ValueError, 'frozen full commit'):
                    trial.read_pack(path, expected, commit, self.freeze)


if __name__ == '__main__':
    unittest.main()
