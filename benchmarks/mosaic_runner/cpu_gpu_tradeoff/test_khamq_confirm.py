from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import khamq_confirm as check


class ConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.freeze, _ = check.load_inputs()

    def setUp(self):
        # Envelope-only fixture. Never passed to the queue generator.
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'fixture.json'
        self.pack = dict(pack=check.PACK, normal_seed=1, burst_seed=2, fault_seed=3)

    def validate(self, raw=None, commitment=None, git=None):
        raw = check.prior.canonical_json(self.pack) if raw is None else raw
        self.path.write_bytes(raw)
        with patch.object(check.mosaic, 'git', side_effect=git or [check.BASE, '', '/fixture-root']):
            return check.read_pack(self.path, commitment or sha256(raw).hexdigest(), check.BASE, self.freeze)

    def test_frozen_commit_clean_checkout_and_external_pack_required(self):
        self.assertEqual(self.validate(), self.pack)
        for output in [['a' * 40], [check.BASE, ' M script.py'], [check.BASE, '', self.tmp.name]]:
            with self.assertRaises(ValueError):
                self.validate(git=output)

    def test_canonical_bytes_commitment_and_label_required(self):
        with self.assertRaisesRegex(ValueError, 'commitment'):
            self.validate(commitment='0' * 64)
        with self.assertRaisesRegex(ValueError, 'canonical'):
            self.validate(raw=check.prior.canonical_json(self.pack).rstrip())
        self.pack['pack'] = 'issue-52-confirmation'
        with self.assertRaisesRegex(ValueError, 'canonical'):
            self.validate()

    def test_reject_reuse_duplicates_and_invalid_uint64(self):
        used = check.public_seeds(self.freeze)
        self.assertEqual(len(used), 12)
        self.assertIn(11010431829238184331, used)
        for value in (*used, -1, 2**64, 2, True, 1.0):
            self.pack['normal_seed'] = value
            with self.assertRaisesRegex(ValueError, 'unused uint64'):
                self.validate()

    def test_paired_queue_bootstrap_direction_and_common_draws(self):
        def arm(cpu, gpu):
            return {'complete': True, 'requests': {
                'a': {'seconds': cpu, 'gpu_eligible': False}, 'b': {'seconds': gpu, 'gpu_eligible': True}}}
        rows = [{'runs': {'cpu_first': arm(v, v+5), 'no_repeat': arm(v+1, v+2)}} for v in (1, 4, 10)]
        result = check.sensitivity(rows)
        self.assertEqual((result['draws'], result['bootstrap_seed']), (2000, 261207))
        for value in result['gpu_p99_gain_s']:
            self.assertAlmostEqual(value, 3)
        for value in result['cpu_p95_change_s']:
            self.assertAlmostEqual(value, 1)
        rows[0]['runs']['cpu_first']['complete'] = False
        self.assertIsNone(check.sensitivity(rows))

    def test_source_pin_and_no_anchor_arm(self):
        self.assertEqual(check.metadata()['frozen_input_digest'], check.SOURCES)
        self.assertEqual(len(check.repeat.ARMS), 5)
        self.assertNotIn('anchored', check.repeat.ARMS)


if __name__ == '__main__':
    unittest.main()
