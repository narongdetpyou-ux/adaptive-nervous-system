from copy import deepcopy
import json
import unittest

from stage_cpu_evidence import audit, inspect_interval
from stage_measure import RESULTS


class RecordedCpuEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((RESULTS / 'live-size_shift-v6_full.json').read_text())

    def test_archived_run_identifies_pressure_at_delivery(self):
        result = audit(self.record)
        self.assertEqual(result['measured_intervals'], 70)
        self.assertEqual(result['intervals_with_a_possible_move'], 9)
        self.assertEqual(result['possible_moves_by_direction'], {
            'background->delivery': 7,
            'projection->delivery': 6,
        })

    def test_same_time_breaks_the_evidence_window(self):
        previous, current = deepcopy(self.record['ledger'][:2])
        current['at'] = previous['at']
        before, after = self.record['trace'][:2]
        self.assertIsNone(inspect_interval(previous, current, before, after))

    def test_refuses_misaligned_or_reset_measurements(self):
        record = deepcopy(self.record)
        record['trace'][1]['tick'] = 4
        with self.assertRaisesRegex(ValueError, 'consecutive'):
            audit(record)
        record = deepcopy(self.record)
        record['ledger'][2]['usage_ns'][0] = 0
        with self.assertRaisesRegex(ValueError, 'Invalid CPU ledger'):
            audit(record)
