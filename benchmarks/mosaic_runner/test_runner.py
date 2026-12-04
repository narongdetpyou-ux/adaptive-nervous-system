import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import run


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'one frame.fits').write_bytes(b'input')
        self.manifest = self.root / 'jobs.json'
        self.output = self.root / 'output'
        self.document = {
            'version': 1,
            'products': {
                'field': {'ra_deg': 1, 'dec_deg': 2, 'width_deg': 0.2, 'pixels': 128, 'frames': ['one frame.fits']}
            },
            'requests': [{'id': 'work', 'at_seconds': 0, 'products': ['field', 'field']},
                         {'id': 'second', 'at_seconds': 0.03, 'products': ['field']}],
        }
        self.save_manifest()
        self.expected = [hashlib.sha256(data).hexdigest() for data in (b'image', b'area')]
        for patcher in (patch.object(run.shutil, 'which', return_value=sys.executable),
                        patch.object(run, 'prepare', return_value=(self.root, {'field': self.expected}))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def save_manifest(self):
        self.manifest.write_text(json.dumps(self.document))

    def montage(self, task, key, folder, prepared, origin):
        started = task[0] * 0.03
        if task[2] < 2:
            return started, None
        for name, data in zip(run.OUTPUTS, (b'image', b'area'), strict=True):
            (folder / 'final' / name).write_bytes(data)
        return started, self.expected

    def run_batch(self):
        return run.run(self.manifest, self.output, 'ans', 1)

    def test_repeated_products_and_completed_output_are_kept(self):
        with patch.object(run, 'execute', side_effect=self.montage) as execute:
            report = self.run_batch()
            self.assertEqual([item['id'] for item in report['completed']], ['work', 'second'])
            self.assertTrue((self.output / 'requests/work/0/m.fits').exists())
            self.assertTrue((self.output / 'requests/work/1/m_area.fits').exists())
            count = execute.call_count
            self.assertEqual(self.run_batch()['reused'], ['work', 'second'])
            self.assertEqual(execute.call_count, count)
        (self.output / 'requests/work/1/m_area.fits').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'Invalid saved files'):
            self.run_batch()

    def test_failed_request_is_retried_without_publishing_half_a_request(self):
        def broken(task, *args):
            if task[0] == 1:
                raise RuntimeError('test worker failure')
            return self.montage(task, *args)

        with patch.object(run, 'execute', side_effect=broken):
            with self.assertRaisesRegex(RuntimeError, 'second/0 stage 0'):
                self.run_batch()
        self.assertTrue((self.output / 'requests/work/request.json').exists())
        self.assertFalse((self.output / 'requests/second').exists())
        report = json.loads((self.output / 'summary.json').read_text())
        self.assertEqual(report['pending'], ['second'])
        with patch.object(run, 'execute', side_effect=self.montage):
            self.assertEqual(self.run_batch()['reused'], ['work'])
        self.assertTrue((self.output / 'requests/second/0/m.fits').exists())

    def test_changed_inputs_require_a_new_output_directory(self):
        with patch.object(run, 'execute', side_effect=self.montage):
            self.run_batch()
        (self.root / 'one frame.fits').write_bytes(b'replaced')
        with self.assertRaisesRegex(ValueError, 'Output belongs to different inputs'):
            self.run_batch()

    def test_reject_duplicate_request_ids_before_creating_output(self):
        self.document['requests'][1]['id'] = 'work'
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, 'Duplicate request ID'):
            self.run_batch()
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
