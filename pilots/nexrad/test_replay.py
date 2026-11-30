from datetime import UTC, datetime, timedelta
import unittest

from replay import replay_fifo


def job(second, identifier, station="KTLX", elapsed=4):
    start = datetime(2026, 11, 30, tzinfo=UTC) + timedelta(seconds=second)
    return dict(ready_utc=start.isoformat(), elapsed_ns=elapsed * 10**9,
                id=identifier, station=station, object_key=str(identifier))


class ReplayTest(unittest.TestCase):
    def test_ties_and_separate_busy_periods(self):
        r = replay_fifo([job(0, 2), job(0, 1, "KINX"), job(2, 3), job(20, 4), job(22, 5)])
        self.assertEqual([j["id"] for j in r["jobs"]], [1, 2, 3, 4, 5])
        self.assertEqual([j["wait_ns"] / 1e9 for j in r["jobs"]], [0, 4, 6, 0, 2])
        self.assertEqual((r["peak_waiting"], r["waiting_jobs"], r["longest_wait_ns"]), (2, 3, 6 * 10**9))
        self.assertEqual([episode["waiting_jobs"] for episode in r["episodes"]], [2, 1])

    def test_a_free_worker_at_exact_arrival_does_not_create_wait(self):
        r = replay_fifo([job(0, 1), job(4, 2), job(8, 3)])
        self.assertEqual(r["peak_waiting"], 0)
        self.assertEqual(r["longest_wait_ns"], 0)
        self.assertEqual(r["episodes"], [])

    def test_zero_service_is_invalid(self):
        with self.assertRaises(ValueError):
            replay_fifo([job(0, 1, elapsed=0)])


if __name__ == "__main__":
    unittest.main()
