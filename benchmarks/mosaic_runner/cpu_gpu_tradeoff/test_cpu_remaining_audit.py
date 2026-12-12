import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cpu_remaining_audit as audit
from khamq_mosaic_policies import FullPolicy
from khamq_switch import Switch
from workload import HERE, UPSTREAM, fit, load_inputs, split


class CpuRemainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.freeze, cls.fixture = load_inputs()
        cls.protocol = json.loads((UPSTREAM / 'protocol.json').read_text())
        cls.sources = {block['id']: block for block in cls.fixture['blocks']}
        cls.profile = fit(cls.fixture)

    def replay(self, queue):
        episode = next(row for row in json.loads((HERE / 'holdout.json').read_text())['episodes']
                       if row['id'] == queue)
        parts = split(episode['requests'], self.sources)
        args = (self.protocol, self.freeze, parts, self.profile, episode['outage'])
        paths = []
        for policy, observed, options in [(FullPolicy, audit.ObserveFull, {}),
                                          (Switch, audit.ObserveSwitch, {'config': audit.ARM})]:
            baseline = policy(*args, staging_mib=64, **options)
            reference = baseline.run()
            reference.update(groups=baseline.group_results(), complete=True)
            if policy is Switch:
                reference['permissions'] = baseline.decisions
            paths.append(observed(*args, staging_mib=64, **options).evidence(reference))
        return *paths, parts.parents

    def test_replay_observes_both_outcomes_and_joins_actual_end(self):
        full, switch, parents = self.replay('burst-02')
        choices = {call['allowed'] for path in (full, switch) for call in path['calls']}
        self.assertEqual(choices, {True, False})
        for path in (full, switch):
            ends = {(p['phase'], p['group']): p['end_s'] for p in path['phases']}
            for call in path['calls']:
                self.assertEqual(call['free_slots'] + len(call['slots']), 4)
                for slot in call['slots']:
                    actual = ends[slot['phase'], slot['group']] - call['at_s']
                    remaining = max(0, slot['estimate_s'] - (call['at_s'] - slot['started_s']))
                    self.assertAlmostEqual(slot['error_s'], actual - remaining)
        first = audit.first_difference(full, switch, parents)
        self.assertEqual(first['first_release'], ['new_prepare'])
        self.assertAlmostEqual(first['until_free_s'] + first['after_free_s'], first['start_delta_s'])

    def test_no_divergence_is_retained(self):
        self.assertIsNone(audit.first_difference(*self.replay('fault-01')))

    def test_first_release_can_be_old_new_tied_or_already_free(self):
        call = {'free_slots': 1, 'at_s': 1, 'slots': [{'kind': 'publish', 'end_s': 3}]}
        self.assertEqual(audit.first_release(call, {'end_s': 4}), (3, ['publish']))
        self.assertEqual(audit.first_release(call, {'end_s': 2}), (2, ['new_prepare']))
        self.assertEqual(audit.first_release(call, {'end_s': 3}), (3, ['publish', 'new_prepare']))
        call['free_slots'] = 2
        self.assertEqual(audit.first_release(call, {'end_s': 3}), (1, ['already_free']))

    def test_repeated_group_and_missing_phases(self):
        a = {'kind': 'cpu_only', 'remaining_s': 0, 'error_s': 1, 'group': 'g'}
        b = dict(a, remaining_s=2, error_s=-1)
        rows = [{'id': 'q', 'full': {'calls': [{'slots': [slot]} for slot in (a, a, b)]}}]
        expired, current, missing, *_ = audit.phase_stats(rows, 'full')
        self.assertEqual((expired['pairs'], expired['groups']), (2, 1))
        self.assertEqual((current['median_error_s'], current['mae_s']), (-1, 1))
        self.assertIsNone(missing['median_error_s'])
        self.assertIsNone(missing['mae_s'])

    def test_malformed_archive_cannot_produce_a_diagnosis(self):
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            manifest = directory / 'queue-manifests.json'
            manifest.write_text('{}')
            (directory / 'requests.json.gz').write_bytes(gzip.compress(b'null'))
            with patch.object(audit, 'QUEUES', audit.digest(manifest)):
                with self.assertRaisesRegex(ValueError, 'Malformed'):
                    audit.read_reference(directory)

    def test_bad_reference_is_rejected_before_diagnosis(self):
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / 'queue-manifests.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'differs from #55'):
                audit.read_reference(directory)


if __name__ == '__main__':
    unittest.main()
