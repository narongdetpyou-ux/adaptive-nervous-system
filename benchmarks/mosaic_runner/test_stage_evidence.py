import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import run as runner
import stage_evidence


class StageEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'frame.fits').write_bytes(b'input')
        self.manifest = root / 'jobs.json'
        self.output = root / 'run'
        self.evidence = self.output / 'stage-evidence.json'
        self.manifest.write_text(json.dumps({
            'version': 1,
            'products': {
                'field': {'ra_deg': 1, 'dec_deg': 2, 'width_deg': 0.2, 'pixels': 128,
                          'frames': ['frame.fits']},
            },
            'requests': [{'id': 'work', 'at_seconds': 0, 'products': ['field', 'field']},
                         {'id': 'second', 'at_seconds': 0.015, 'products': ['field']}],
        }))
        self.hashes = [hashlib.sha256(data).hexdigest() for data in (b'image', b'area')]
        for patched in (patch.object(runner.shutil, 'which', return_value=sys.executable),
                        patch.object(runner, 'prepare', return_value=(root, {'field': self.hashes}))):
            patched.start()
            self.addCleanup(patched.stop)

    def montage(self, task, key, folder, prepared, origin):
        start = time.monotonic() - origin
        if task[2] < 2:
            return start, None
        for name, content in zip(runner.OUTPUTS, (b'image', b'area'), strict=True):
            (folder / 'final' / name).write_bytes(content)
        return start, self.hashes

    def record(self):
        stage_evidence.record(self.manifest, self.output, 'oldest-ready', 2)

    def test_fresh_trace_has_complete_coverage_and_preserves_default_runner(self):
        queue_class, clock = runner.queue_engine.Queue, runner.time
        with patch.object(runner, 'execute', side_effect=self.montage) as execute:
            self.record()
            self.assertIs(runner.execute, execute)
            self.assertIs(runner.queue_engine.Queue, queue_class)
            self.assertIs(runner.time, clock)
            self.assertEqual(stage_evidence.verify(self.manifest, self.output), {
                'status': 'PASS', 'backend': 'CPU', 'gpu_status': 'NOT_EVALUATED',
                'requests': 2, 'products': 3, 'stages': {'projection': 3, 'background': 3, 'coadd': 3},
            })
            evidence = self.evidence.read_bytes()
            with self.assertRaises(FileExistsError):
                self.record()
            self.assertEqual(self.evidence.read_bytes(), evidence)
            self.assertEqual(runner.run(self.manifest, self.output, 'oldest-ready', 2)['reused'],
                             ['work', 'second'])
            with self.assertRaisesRegex(ValueError, 'expected one fresh'):
                stage_evidence.verify(self.manifest, self.output)

    def test_rejects_duplicate_missing_and_out_of_order_stages(self):
        with patch.object(runner, 'execute', side_effect=self.montage):
            self.record()
        original = self.evidence.read_text()
        trace = json.loads(original)
        trace['stages'].append(trace['stages'][0])
        self.evidence.write_text(json.dumps(trace))
        with self.assertRaisesRegex(ValueError, 'duplicate stage'):
            stage_evidence.verify(self.manifest, self.output)

        trace = json.loads(original)
        trace['stages'].pop()
        self.evidence.write_text(json.dumps(trace))
        with self.assertRaisesRegex(ValueError, 'missing stage'):
            stage_evidence.verify(self.manifest, self.output)

        trace = json.loads(original)
        event = next(event for event in trace['stages'] if event['stage'] == 'background')
        event['started_seconds'] = 0
        self.evidence.write_text(json.dumps(trace))
        with self.assertRaisesRegex(ValueError, 'out-of-order stages'):
            stage_evidence.verify(self.manifest, self.output)

    def test_failed_stage_has_incomplete_evidence_and_restores_the_runner(self):
        def broken(task, *args):
            if task[2] == 1:
                raise RuntimeError('background failed')
            return self.montage(task, *args)

        queue_class, clock = runner.queue_engine.Queue, runner.time
        with patch.object(runner, 'execute', side_effect=broken) as execute:
            with self.assertRaisesRegex(RuntimeError, 'background failed'):
                self.record()
            self.assertIs(runner.execute, execute)
            self.assertIs(runner.queue_engine.Queue, queue_class)
            self.assertIs(runner.time, clock)
        evidence = json.loads(self.evidence.read_text())
        self.assertEqual(evidence['status'], 'incomplete')
        self.assertIn('failed', [event['status'] for event in evidence['stages']])
        with self.assertRaisesRegex(ValueError, 'expected one fresh'):
            stage_evidence.verify(self.manifest, self.output)

    def test_rejects_changed_configuration_inputs_and_saved_product(self):
        with patch.object(runner, 'execute', side_effect=self.montage):
            self.record()
        configuration_path = self.output / 'run.json'
        original = configuration_path.read_bytes()
        configuration = json.loads(original)
        configuration['workers'] += 1
        configuration_path.write_text(json.dumps(configuration))
        with self.assertRaisesRegex(ValueError, 'configuration mismatch'):
            stage_evidence.verify(self.manifest, self.output)
        configuration_path.write_bytes(original)

        frame = self.manifest.parent / 'frame.fits'
        frame.write_bytes(b'changed input')
        with self.assertRaisesRegex(ValueError, 'input identity mismatch'):
            stage_evidence.verify(self.manifest, self.output)
        frame.write_bytes(b'input')

        (self.output / 'requests' / 'work' / '0' / 'm_area.fits').write_bytes(b'changed area')
        with self.assertRaisesRegex(ValueError, 'Invalid saved files'):
            stage_evidence.verify(self.manifest, self.output)


if __name__ == '__main__':
    unittest.main()
