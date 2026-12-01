import unittest

from replay import replay


def jobs(releases, decode, grid):
    return [{'key': str(i), 'release_seconds': at,
             'decode_cpu_ns': decode * 1e9, 'grid_cpu_ns': grid * 1e9}
            for i, at in enumerate(releases)]


class ReplayTests(unittest.TestCase):
    def test_sparse_publications_have_no_available_loan(self):
        series = jobs([0, 20, 40], 1, 2)
        fixed = replay(series, (1, 3))
        self.assertEqual(fixed['qualifying_intervals'], 0)
        self.assertEqual(fixed['scans_waited_for_worker'], 0)
        self.assertEqual(fixed['p95_publication_to_ready_seconds'], 3.)
        self.assertEqual(replay(series), replay(series, (1, 3), lend=True))

    def test_only_lends_after_ten_seconds_of_pressure_and_idle_donor(self):
        series = jobs([0] * 8, 1, 40)
        fixed = replay(series, (1, 3))
        adaptive = replay(series, (1, 3), lend=True)
        self.assertEqual(fixed['qualifying_intervals'], 1)
        self.assertEqual(adaptive['loans'][0]['time'], 18.)
        self.assertEqual(adaptive['loans'][0]['pressure_seconds'], 10.)
        self.assertLess(adaptive['p95_publication_to_ready_seconds'],
                        fixed['p95_publication_to_ready_seconds'])
        instant = replay(series, (1, 3), lend=True, hold_seconds=0.)
        self.assertEqual(instant['loans'][0]['time'], 0.)
        self.assertEqual(instant['loans'][0]['recipient'], 0)

    def test_rejects_duplicate_or_nonpositive_service(self):
        row = jobs([0], 1, 2)[0]
        with self.assertRaises(ValueError):
            replay([row, row])
        with self.assertRaises(ValueError):
            replay(jobs([0], 0, 2))


if __name__ == '__main__':
    unittest.main()
