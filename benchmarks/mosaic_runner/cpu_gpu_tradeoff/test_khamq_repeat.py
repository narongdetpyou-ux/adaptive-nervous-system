import json
import unittest

import khamq_repeat_trial as trial
from workload import HERE, UPSTREAM, fit, load_inputs, split


class RepeatPriorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.freeze, cls.fixture = load_inputs()
        cls.protocol = json.loads((UPSTREAM / 'protocol.json').read_text())
        cls.sources = {block['id']: block for block in cls.fixture['blocks']}
        cls.profile = fit(cls.fixture)
        cls.episodes = {e['id']: e for e in json.loads((HERE / 'holdout.json').read_text())['episodes']}

    def run_queue(self, arm, queue, requests=None, **kwargs):
        ep = self.episodes[queue]
        parts = split(ep['requests'] if requests is None else requests, self.sources)
        args = self.protocol, self.freeze, parts, self.profile
        return trial.simulate(arm, args, ep['outage'], 64, **kwargs)

    def test_veto_is_after_original_guard_and_new_head_can_still_overtake(self):
        vetoes = grants = 0
        for key in self.episodes:
            original = self.run_queue('full', key)
            capped = self.run_queue('no_repeat', key)
            first = trial.check_prefix(original, capped)
            heads = set()
            for event in capped['permissions']:
                if event['reason'] == 'repeat_denied':
                    self.assertTrue(event['full_would_allow'])
                    self.assertIn(event['head'], heads)
                    self.assertFalse(event['started'])
                    vetoes += 1
                if event['started']:
                    self.assertNotIn(event['head'], heads)
                    heads.add(event['head'])
                    prep = capped['phases'][event['index']]
                    self.assertEqual((prep['phase'], prep['group']), ('prepare', event['feeder']))
                    if first and event['index'] > first['index']:
                        grants += 1
            self.assertEqual(len(heads), capped['priority_preparations'])
        self.assertGreater(vetoes, 0)
        self.assertGreater(grants, 0)

    def test_anchor_can_be_a_repeat_and_protects_only_after_that_start(self):
        # Historical burst-08 already has overtakes above this head before index 28.
        original = self.run_queue('full', 'burst-08')
        anchor = next(p for p in original['permissions'] if p['index'] == 28 and p['started'])
        self.assertTrue(any(p['head'] == anchor['head'] and p['index'] < 28 and p['started']
                            for p in original['permissions']))
        changed = self.run_queue('anchored', 'burst-08', anchor=anchor)
        self.assertEqual(changed['phases'][:29], original['phases'][:29])
        self.assertGreater(trial.check_prefix(original, changed)['index'], 28)
        self.assertTrue(all(p['head'] == anchor['head'] for p in changed['permissions']
                            if p['reason'] == 'repeat_denied'))
        self.assertGreater(trial.head_pair(original, changed, anchor, 4)['wait_gain_s'], 0)
        with self.assertRaisesRegex(RuntimeError, 'match'):
            self.run_queue('anchored', 'burst-08', anchor=dict(anchor, head='wrong'))

    def test_no_repeat_after_anchor_retains_exact_full_path(self):
        original = self.run_queue('full', 'burst-06')
        anchor = next(p for p in original['permissions'] if p['index'] == 51 and p['started'])
        changed = self.run_queue('anchored', 'burst-06', anchor=anchor)
        self.assertEqual(original, changed)
        self.assertIsNone(trial.check_prefix(original, changed))

    def test_publication_still_starts_first_and_later_repeat_is_denied(self):
        original = self.run_queue('full', 'normal-09')
        anchor = next(p for p in original['permissions'] if p['index'] == 55 and p['started'])
        changed = self.run_queue('anchored', 'normal-09', anchor=anchor)
        head = trial.head_pair(original, changed, anchor, 4)
        self.assertEqual(head['class'], 'publish_then_repeat')
        self.assertGreater(head['treatment_wait_s'], 0)
        self.assertGreater(head['wait_gain_s'], 0)

    def test_whole_policy_has_no_future_arrival_dependency(self):
        queue = 'burst-08'
        before = self.episodes[queue]['requests']
        cut = before[-1][1]
        earlier = self.run_queue('no_repeat', queue, [r for r in before if r[1] < cut])
        later = self.run_queue('no_repeat', queue)
        def prefix(run):
            return [p for p in run['permissions'] if p['at_s'] < cut]
        self.assertTrue(prefix(earlier))
        self.assertEqual(prefix(earlier), prefix(later))

    def test_missing_pairs_are_not_zero_seconds(self):
        self.assertIsNone(trial.head_summary([])['wait_gain_s']['sum_s'])


if __name__ == '__main__':
    unittest.main()
