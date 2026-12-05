import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from buffer_gate_policy import BufferGatePolicy
from buffer_gate_trial import seed_pack
from replay import MIB, Job, Payload
from workload import Parts, UPSTREAM, load_inputs


class BufferGateTests(unittest.TestCase):
    def test_fit_probe_does_not_pause_an_admissible_preparation(self):
        freeze, _ = load_inputs()
        protocol = json.loads((UPSTREAM / 'protocol.json').read_text(encoding='utf-8'))
        parts = Parts([], {}, {}, {})
        profile = (1.0, 1.0 / (32 * MIB), {})
        candidate = BufferGatePolicy(protocol, freeze, parts, profile)
        large = Job('large', 0, 1.0, Payload(2, 24 * MIB, MIB, 27 * MIB, MIB, 26 * MIB, 1.0))
        small = Job('small', 0, 1.0, Payload(1, 8 * MIB, MIB, 15 * MIB, MIB, 10 * MIB, 1.0))
        for job in (large, small):
            parts.parents[job.id] = job.id
            parts.eligible[job.id] = True
            candidate.submit(job)

        candidate.work[0].estimated['prepare'] = 0.1
        candidate.work[1].estimated['prepare'] = 0.2
        candidate.staged = 48 * MIB
        candidate.staged_jobs = 3
        candidate.host = 80 * MIB

        self.assertEqual(candidate.ordered('prepare')[0].job.id, 'large')
        self.assertEqual(candidate.select('prepare').job.id, 'small')
        self.assertFalse(candidate.paused)
        candidate.ready['prepare'].remove(candidate.work[1])
        self.assertIsNone(candidate.select('prepare'))
        self.assertTrue(candidate.paused)

    def test_altered_seed_pack_is_rejected(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'pack.json'
            path.write_text('{"pack":"A","normal_seed":1,"burst_seed":2,"fault_seed":3}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'does not match the commitment'):
                seed_pack(path)


if __name__ == '__main__':
    unittest.main()
