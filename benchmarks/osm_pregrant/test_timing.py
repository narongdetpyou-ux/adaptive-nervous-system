import json
import tempfile
import unittest
from pathlib import Path

from experiment import MAX_BYTES, choose, stock_size
from verify_timing import audit_run


class PolicyTest(unittest.TestCase):
    def test_stock_buffer_cutoff_keeps_crossing_file(self):
        self.assertEqual(stock_size([MAX_BYTES - 1, 2, 3]), 2)
        self.assertEqual(stock_size([MAX_BYTES, 2]), 1)
        self.assertEqual(stock_size([1, 2, 3]), 3)

    def test_history_uses_completed_batches_only(self):
        cfg = {"startup_s": 0.0, "seconds_per_byte": 1.0, "target_gap_s": 8.0}
        queue = [1] * 8
        history = [{"seconds": 9.0, "bytes": 1}]
        self.assertEqual(choose("C", queue, queue, [], cfg), 8)
        self.assertEqual(choose("C", queue, queue, history, cfg), 1)
        self.assertEqual(choose("C0", queue, queue, history, cfg), 8)


class TimingTest(unittest.TestCase):
    def test_reader_clock_state_and_ledger(self):
        start, stop = 4908, 4909
        states = {seq: {"sequence": seq, "timestamp": f"time-{seq}", "state_sha256": f"sha-{seq}"}
                  for seq in (start, stop)}
        expected = {seq: {"samples": {"test": seq}} for seq in states}
        reads = {seq: {"state": [seq, state["timestamp"], state["state_sha256"]],
                       **expected[seq]} for seq, state in states.items()}
        inventory = {str(stop): {"archive_bytes": 4, "upstream_buffer_bytes": 10}}
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch)

            def write(name, value):
                (folder / name).write_text(json.dumps(value) + "\n")

            write("run.json", {"arm": "A", "policy": "A", "config": {}, "first": start,
                               "last": stop, "initial": reads[start]})
            write("clock.json", {"begin_ns": 1000, "clock": "perf_counter_ns"})
            write("ledger.json", [[start, start], [stop, stop]])
            row = {"first": stop, "last": stop, "bytes": 4, "decision_ns": 1500,
                   "ready_ns": 1_000_001_000, "reader": reads[stop], "seconds": 1.0}
            write("events.jsonl", row)
            result = audit_run(folder, states, inventory, expected)
            self.assertEqual((result["max_gap_s"], result["total_s"]), (1.0, 1.0))
            write("events.jsonl", {**row, "seconds": 0.1})
            with self.assertRaisesRegex(ValueError, "Incorrect interval"):
                audit_run(folder, states, inventory, expected)
            write("events.jsonl", {**row, "reader": reads[start]})
            with self.assertRaisesRegex(ValueError, "Unexpected read"):
                audit_run(folder, states, inventory, expected)


if __name__ == "__main__":
    unittest.main()
