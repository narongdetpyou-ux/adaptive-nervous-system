import unittest

from stage_calibrated_split import calibrated_split
from stage_measure import profile_and_unit


class CalibratedSplitTests(unittest.TestCase):
    def test_measured_products_conserve_budget(self):
        profile, _ = profile_and_unit()
        split, means = calibrated_split(profile)
        self.assertEqual(len(profile), 72)
        self.assertEqual(split, (65, 53, 89))
        self.assertLess(means[1], means[0])
        self.assertLess(means[0], means[2])

    def test_incomplete_or_invalid_calibration_is_refused(self):
        for profile in ({}, {'tile': {'frames': [], 'background': 1, 'delivery': 1}}):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                calibrated_split(profile)
