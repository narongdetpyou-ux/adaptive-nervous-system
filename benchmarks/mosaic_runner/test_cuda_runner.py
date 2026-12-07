"""Compare the physical runner's Mock CUDA route to independent CPU Montage."""

import importlib.util
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from cuda_background import correct_background, prepare_background
from cuda_queue import Limits
import cuda_runner
from manifest import file_sha256
from test_cuda_background import MockCuda, MockError, make_backend


LIMITS = Limits(cpu_slots=2, cpu_reserved=1, host_bytes=128 * 2**20,
                cpu_reserved_bytes=32 * 2**20, vram_bytes=32 * 2**20, staging_bytes=16 * 2**20,
                staging_groups=2, waiting_requests=16, wait_seconds=10, retries=1,
                recovery_seconds=0.02)


@unittest.skipUnless(importlib.util.find_spec('astropy') and shutil.which('mProject'),
                     'Requires Astropy and Montage')
class CudaRunnerTests(unittest.TestCase):
    def setUp(self):
        from astropy.io import fits

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for index in range(3):
            header = fits.Header({
                'CTYPE1': 'RA---TAN', 'CTYPE2': 'DEC--TAN', 'CRVAL1': 100., 'CRVAL2': -3.,
                'CDELT1': -0.001, 'CDELT2': 0.001, 'CRPIX1': 13.5 + 9 * index,
                'CRPIX2': 16.5 + 4 * index, 'CROTA2': 0., 'EQUINOX': 2000.,
            })
            y, x = np.indices((32, 32), dtype=np.float64)
            pixels = 1.5 * index + 0.1 * x + 0.3 * y + np.exp(-0.04 * ((x - 15)**2 + (y - 15)**2))
            pixels[4:7, :3] = np.nan
            fits.PrimaryHDU(pixels, header=header).writeto(self.root / f'{index}.fits')
        product = dict(ra_deg=100, dec_deg=-3, width_deg=0.064, pixels=64,
                       frames=['0.fits', '1.fits', '2.fits'])
        self.raw = dict(version=1, products={'field': product, 'small': dict(product, pixels=32)},
                        requests=[
                            dict(id='gpu', at_seconds=0, products=['field', 'small', 'field'], gpu_eligible=True),
                            dict(id='cpu', at_seconds=0, products=['field']),
                        ])
        self.manifest = self.root / 'jobs.json'
        self.output = self.root / 'out'
        self.mock = MockCuda()

    def run_case(self, *, output=None, policy='khamq', **kwargs):
        self.manifest.write_text(json.dumps(self.raw))
        return cuda_runner.run(self.manifest, output or self.output, LIMITS, policy,
                               backend=lambda: make_backend(self.mock), host_bytes=lambda: 0,
                               evidence_kind='mock-cuda', **kwargs)

    def test_c01_paired_hashes_match_montage_and_evidence_reconciles(self):
        from astropy.io import fits

        for policy in ('cpu-first', 'khamq'):
            with self.subTest(policy=policy):
                output = self.root / policy
                report = self.run_case(output=output, policy=policy)
                records = {row['id']: row for row in report['requests']}
                self.assertEqual([(r['status'], r['route']) for r in records.values()],
                                 [('published', 'cuda'), ('published', 'cpu')])
                event_types = ['upload', 'kernel', 'download']
                stages = [event for event in report['events'] if event['event'] in event_types]
                self.assertEqual([e['event'] for e in stages], event_types * 9)
                self.assertEqual(len({e['device_uuid'] for e in stages}), 1)
                self.assertTrue(all(e['at'] >= e['started_seconds'] >= 0 for e in stages))
                self.assertEqual([e['device_ms'] for e in stages if e['event'] == 'kernel'], [0.125] * 9)
                self.assertEqual(report['final_reservations'], dict(host=0, staging=0, vram=0, groups=0))
                gpu = records['gpu']['products']
                self.assertEqual(gpu[0]['sha256'], gpu[2]['sha256'])
                self.assertEqual(gpu[0]['sha256'], records['cpu']['products'][0]['sha256'])
                for product in gpu:
                    base = output / 'requests/gpu' / str(product['index'])
                    self.assertEqual([file_sha256(base / f) for f in ('m.fits', 'm_area.fits')],
                                     product['sha256'])
                    with fits.open(base / 'm.fits') as image, fits.open(base / 'm_area.fits') as area:
                        self.assertEqual(image[0].header['CTYPE1'], 'RA---TAN')
                        self.assertEqual(image[0].data.shape, area[0].data.shape)
                        self.assertGreater(np.count_nonzero(np.isfinite(image[0].data)), 0)
                        self.assertGreater(np.count_nonzero(area[0].data > 0), 0)

    def test_c01_intermediate_masks_and_wcs_match_mbackground(self):
        from astropy.io import fits

        self.manifest.write_text(json.dumps(self.raw))
        products, _, _, _ = cuda_runner.load_case(self.manifest)
        product = products['field']
        science = cuda_runner.science
        prepared = self.root / 'prepared'
        work = self.root / 'work'
        base = prepared / product.key
        science.prepare_product(base, product.frames, product.ra, product.dec,
                                product.pixels, product.width, normalize_names=True)
        science.make_work(work)
        for i in range(len(product.frames)):
            science.project(product.key, work, i, prepared=prepared)
        prepare_background(science, base / 'template.hdr', work)
        (work / 'oracle').mkdir()
        science.call(work, 'mBgExec', '-p', 'proj', 'images.tbl', 'corr.tbl', 'oracle')
        correct_background(work, make_backend(self.mock), max_pixels=64**2,
                           event=lambda *_args, **_details: None)
        names = {p.name for p in (work / 'corr').glob('*.fits')}
        self.assertEqual(names, {p.name for p in (work / 'oracle').glob('*.fits')})
        self.assertEqual(len(names), 6)
        for name in names:
            with fits.open(work / 'corr' / name) as actual, fits.open(work / 'oracle' / name) as ref:
                np.testing.assert_array_equal(actual[0].data, ref[0].data)
                for key in ('NAXIS1', 'NAXIS2', 'CRPIX1', 'CRPIX2', 'CTYPE1', 'CTYPE2'):
                    self.assertEqual(actual[0].header[key], ref[0].header[key])

    def test_c02_invalid_inputs_and_corrupt_computation_are_visible(self):
        fields = self.raw['products']
        fields['bad-hash'] = dict(fields['field'], frame_sha256=['0' * 64])
        fields['missing'] = dict(fields['field'], frames=['missing.fits'])
        fields['invalid'] = dict(fields['field'], dec_deg=91)
        (self.root / 'corrupt.fits').write_bytes(b'not FITS')
        fields['corrupt'] = dict(fields['field'], frames=['corrupt.fits'])
        for name in ('bad-hash', 'missing', 'invalid', 'corrupt'):
            self.raw['requests'].append(dict(id=name, at_seconds=0, products=[name], gpu_eligible=True))
        original_kernel = self.mock.RawKernel

        def corrupt_kernel(*args, **kwargs):
            kernel = original_kernel(*args, **kwargs)

            def launch(grid, block, arguments, **kwargs):
                kernel(grid, block, arguments, **kwargs)
                data = arguments[0].data
                data[np.isfinite(data)] += 12
            return launch

        self.mock.RawKernel = corrupt_kernel
        report = self.run_case()
        results = {row['id']: row for row in report['requests']}
        self.assertEqual(results['cpu']['status'], 'published')
        self.assertIn('differs from independent CPU reference', results['gpu']['reason'])
        for name in ('bad-hash', 'missing', 'invalid', 'corrupt'):
            self.assertEqual(results[name]['status'], 'failed')
            self.assertIn(name, report['reference_errors'])
            self.assertFalse((self.output / 'requests' / name).exists())

    def test_f03_retry_after_publication_error_reuses_only_verified_pairs(self):
        publish = cuda_runner.MosaicWork.publish

        def fail_before_publish(work, row, log):
            if row.id == 'gpu':
                raise OSError('mock disk write failure')
            return publish(work, row, log)

        with patch.object(cuda_runner.MosaicWork, 'publish', fail_before_publish):
            first = self.run_case()
        self.assertFalse((self.output / 'requests/gpu').exists())
        self.assertEqual([row['status'] for row in first['requests']], ['failed', 'published'])
        second = self.run_case()
        self.assertEqual({row['id']: row['status'] for row in second['requests']},
                         {'cpu': 'reused', 'gpu': 'published'})
        (self.output / 'requests/gpu/0/m_area.fits').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'Invalid saved files'):
            self.run_case()

    def test_f01_interrupted_transfer_retries_the_group_from_scratch(self):
        # Fail the first transfer and let the next health probe reopen dispatch.
        call = self.mock.call

        def fail_once(name):
            if name == 'upload' and 'upload' not in self.mock.calls:
                self.mock.calls.append(name)
                raise MockError('interrupted transfer')
            call(name)

        self.mock.call = fail_once
        report = self.run_case()
        self.assertTrue(all(row['status'] == 'published' for row in report['requests']))
        starts = [e for e in report['events'] if e['id'] == 'gpu' and e['event'] == 'start_cuda']
        self.assertEqual([(e['group'], e['attempt']) for e in starts], [(0, 1), (0, 2), (1, 1)])
        terminal = [e['id'] for e in report['events'] if e['event'] == 'published']
        self.assertCountEqual(terminal, ['gpu', 'cpu'])


if __name__ == '__main__':
    unittest.main()
