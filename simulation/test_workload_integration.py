"""Regression coverage for event observation and the unified causal replay."""

from datetime import datetime, timedelta
import unittest

from workload_integration.benchmark import replay
from workload_integration.ledger import Event, HOUR, Observer, make_hours
from workload_integration.sources import Series, record, ticket_targets


class WorkloadIntegrationTests(unittest.TestCase):
    def test_queue_wait_needs_explicit_ready(self):
        event = Event(HOUR, 1, 2, "start")
        bank = Observer()
        bank.apply(Event(0, 1, 1, "schedule"))
        self.assertIsNone(bank.snapshot(1)["ready_waiting"])
        bank.apply(event)
        self.assertEqual(bank.wait_count, 0)
        observable = Observer(explicit_ready=True)
        observable.apply(Event(0, 1, 1, "ready"))
        observable.apply(event)
        self.assertEqual((observable.wait_count, observable.wait_sum_us), (1, HOUR))

    def test_hour_does_not_see_event_at_its_start(self):
        events = [Event(HOUR - 1, 1, 1, "schedule"), Event(HOUR, 1, 2, "start")]
        rows = make_hours(events, 0, 2 * HOUR)
        self.assertEqual(rows[1]["state"]["active"], 0)
        self.assertEqual(rows[1]["outcomes"]["first_start"], 1)

    def test_causal_prediction_prefix_and_operational_replay(self):
        start = datetime(2020, 1, 1)
        stop = start + timedelta(hours=26)
        known = [(0, 0)] * 24
        normal = replay(Series(start, start, stop, known + [(0, 0)] * 2, None, {}))
        burst = replay(Series(start, start, stop, known + [(100, 50), (0, 0)], None, {}))
        self.assertEqual([r[3:] for r in normal[:25]], [r[3:] for r in burst[:25]])
        self.assertGreater(sum(burst[-1][3:5]), 0)

    def test_ticket_mapping_respects_pauses_and_ignores_repeated_active_states(self):
        at = datetime(2020, 1, 1)
        volvo = [("queued", "awaiting assignment"), ("accepted", "in progress"),
                 ("accepted", "in progress"), ("accepted", "wait - user"), ("accepted", "in progress")]
        uci = [("new", ""), ("active", ""), ("active", ""), ("awaiting user info", ""), ("active", "")]
        for settings in (volvo, uci):
            self.assertEqual(list(ticket_targets(record(at, *entry) for entry in settings)), [(at, 0), (at, 1)])

    def test_decline_sensitivity_applies_only_when_enabled_and_falling(self):
        start = datetime(2020, 1, 1)
        days = [(8, 2) if 9 <= h < 17 else (0, 0) for h in range(24)]
        counts = days * 21 + [(0, 0)] * 48
        series = Series(start, start + timedelta(days=21), start + timedelta(hours=len(counts)), counts, None, {})
        normal = replay(series)
        adjusted = replay(series, decline_guard=True)
        self.assertFalse(any(row[-1] for row in normal))
        self.assertTrue(any(row[-1] for row in adjusted))
        self.assertTrue(any(sum(a[3:5]) < sum(b[3:5]) for a, b in zip(adjusted, normal) if a[-1]))
