"""Exercise the CuPy boundary without loading a CUDA driver."""

from contextlib import nullcontext
import unittest
from types import SimpleNamespace

import numpy as np

from cuda_background import CudaBackground, DeviceError


UUID = 'GPU-12345678-90ab-cdef-1234-567890abcdef'


class MockError(RuntimeError):
    pass


class MockCuda:
    def __init__(self, failure=None):
        self.failure = failure
        self.calls = []
        self.cuda = SimpleNamespace(Device=self.device, Stream=self.stream, Event=self.event,
                                    get_elapsed_time=lambda start, end: 0.125,
                                    using_allocator=lambda: nullcontext(),
                                    runtime=SimpleNamespace(CUDARuntimeError=MockError),
                                    memory=SimpleNamespace(OutOfMemoryError=MockError),
                                    compiler=SimpleNamespace(CompileException=MockError))

    def call(self, name):
        self.calls.append(name)
        if self.failure == name:
            raise MockError(name)

    def device(self, ordinal):
        self.calls.append(('device', ordinal))
        device = nullcontext()
        device.mem_info = (2**30, 2**30)
        return device

    def event(self):
        return SimpleNamespace(record=lambda stream: self.call('record'),
                               synchronize=lambda: self.call('sync_event'))

    def stream(self, *, non_blocking):
        if not non_blocking:
            raise AssertionError('Expected an explicit CUDA stream')
        stream = nullcontext()
        stream.synchronize = lambda: self.call('sync_stream')
        return stream

    def empty_like(self, value):
        self.call('allocate')
        return MockArray(self, np.empty_like(value))

    def RawKernel(self, source, name, *, options):
        self.calls.append((name, options))
        if 'i % width' not in source or 'i / width' not in source:
            raise AssertionError('Expected CUDA pixel coordinates')

        def launch(grid, block, arguments, *, stream):
            self.call('launch')
            image, area, size, width, xref, yref, a, b, c = arguments
            if size != image.data.size or width != image.data.shape[1] or grid[0] * block[0] < size:
                raise AssertionError('Incomplete CUDA launch')
            # Array reference evaluates the documented Montage model independently
            # of CUDA indexing. It never shares the host transfer buffers.
            y, x = np.indices(image.data.shape, dtype=np.float64)
            valid = np.isfinite(image.data) & ~(area.data <= 0)
            plane = a * (x - xref) + b * (y - yref) + c
            image.data[valid] -= plane[valid]
            image.data.view(np.uint64)[~valid] = np.iinfo(np.uint64).max
            area.data[~valid] = 0.

        return launch


class MockArray:
    def __init__(self, api, data):
        self.api = api
        self.data = data

    def set(self, source):
        self.api.call('upload')
        np.copyto(self.data, source)

    def get(self, *, out, blocking):
        self.api.call('download')
        if not blocking:
            raise AssertionError('Result must be visible to the FITS writer')
        np.copyto(out, self.data)


def make_backend(mock):
    return CudaBackground(0, UUID, cuda=mock, identify=lambda: {'device_uuids': [UUID]})


class CudaBackgroundTests(unittest.TestCase):
    def test_corrects_plane_and_preserves_blank_mask_and_area(self):
        mock = MockCuda()
        backend = make_backend(mock)
        image = np.array([[2., np.nan, 10.], [np.inf, 8., 6.]])
        area = np.array([[0.5, 2., 0.], [1., 1.25, -1.]])
        events = []
        backend.correct(image, area, (0.5, 1.5), (2., -1., 0.25),
                        event=lambda phase, _, **data: events.append((phase, data)))
        np.testing.assert_array_equal(image, [[1.25, np.nan, np.nan], [np.nan, 6.25, np.nan]])
        np.testing.assert_array_equal(area, [[0.5, 0., 0.], [0., 1.25, 0.]])
        self.assertEqual(image.view(np.uint64)[0, 1], np.iinfo(np.uint64).max)
        self.assertEqual(events, [('upload', {'bytes': 96}), ('kernel', {'device_ms': 0.125}),
                                  ('download', {'bytes': 96})])
        self.assertEqual(mock.calls[2:], [
            'allocate', 'allocate', 'upload', 'upload', 'sync_stream',
            'record', 'launch', 'record', 'sync_event', 'download', 'download', 'sync_stream',
        ])
        self.assertEqual(mock.calls[1], ('subtract_plane', ('--fmad=false',)))

    def test_device_mismatch_never_creates_kernel(self):
        mock = MockCuda()
        with self.assertRaisesRegex(DeviceError, 'ordinal'):
            CudaBackground(0, UUID, cuda=mock, identify=lambda: {'device_uuids': ['GPU-other']})
        self.assertEqual(mock.calls, [('device', 0)])

    def test_each_cuda_failure_drains_stream_and_stops_evidence(self):
        for failure, completed in [('allocate', []), ('upload', []), ('launch', ['upload']),
                                   ('sync_event', ['upload']), ('download', ['upload', 'kernel'])]:
            with self.subTest(failure=failure):
                mock = MockCuda(failure)
                backend = make_backend(mock)
                events = []
                with self.assertRaisesRegex(DeviceError, failure):
                    backend.correct(np.ones((2, 3)), np.ones((2, 3)), (0, 0), (0, 0, 0),
                                    event=lambda phase, *_, **__: events.append(phase))
                self.assertEqual(events, completed)
                self.assertEqual(mock.calls[-1], 'sync_stream')

    def test_invalid_input_leaves_device_idle(self):
        mock = MockCuda()
        backend = make_backend(mock)
        with self.assertRaisesRegex(ValueError, 'native float64'):
            backend.correct(np.ones((2, 3), dtype=np.float32), np.ones((2, 3)), (0, 0), (0, 0, 0),
                            event=lambda *_: self.fail('Unexpected device evidence'))
        self.assertEqual(len(mock.calls), 2)


if __name__ == '__main__':
    unittest.main()
