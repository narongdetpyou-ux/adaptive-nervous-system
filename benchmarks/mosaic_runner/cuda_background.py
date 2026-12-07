"""Montage background-plane correction on a CUDA device."""

from importlib import import_module
import math
from pathlib import Path
import re
import time

import numpy as np

from physical_validation_preflight import probe_cuda_driver


class DeviceError(RuntimeError):
    """The CUDA stage could not complete safely."""


# Match the order and precision of Montage 6.1 mBackground. Keep the Montage
# blank bit pattern so that subsequent mAdd output can be checked byte for byte.
SOURCE = r"""
extern "C" __global__
void subtract_plane(double* image, double* area, long long size, long long width,
                    double xref, double yref, double a, double b, double c) {
    long long i = (long long) blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= size) return;
    if (!isfinite(image[i]) || area[i] <= 0.0) {
        image[i] = __longlong_as_double(-1LL);
        area[i] = 0.0;
    } else {
        double x = (double)(i % width) - xref;
        double y = (double)(i / width) - yref;
        image[i] -= (a * x + b * y) + c;
    }
}
"""


class CudaBackground:
    def __init__(self, ordinal, expected_uuid, *, cuda=None, identify=probe_cuda_driver, clock=time.monotonic):
        self.cuda = import_module('cupy') if cuda is None else cuda
        self.clock = clock
        self.device = self.cuda.cuda.Device(ordinal)
        uuids = identify().get('device_uuids', [])
        if not 0 <= ordinal < len(uuids) or uuids[ordinal].lower() != expected_uuid.lower():
            raise DeviceError(f'CUDA ordinal {ordinal} did not resolve to {expected_uuid}')
        self.uuid = uuids[ordinal]
        self.kernel = self.cuda.RawKernel(SOURCE, 'subtract_plane', options=('--fmad=false',))

    def free_bytes(self):
        try:
            with self.device:
                return self.device.mem_info[0]
        except self.cuda.cuda.runtime.CUDARuntimeError as exc:
            raise DeviceError(str(exc)) from exc

    def correct(self, image, area, reference, coefficients, *, event):
        cp = self.cuda
        count = image.size
        if image.dtype != np.float64 or area.dtype != np.float64 or image.shape != area.shape:
            raise ValueError('CUDA needs matching native float64 image and area arrays')
        if image.ndim != 2 or not count or not image.flags.c_contiguous or not area.flags.c_contiguous:
            raise ValueError('CUDA needs contiguous nonempty 2D planes')
        try:
            # Direct allocations avoid leaving request-sized buffers in CuPy's pool.
            with self.device, cp.cuda.using_allocator():
                stream = cp.cuda.Stream(non_blocking=True)
                with stream:
                    device_image = device_area = None
                    try:
                        started = self.clock()
                        device_image, device_area = cp.empty_like(image), cp.empty_like(area)
                        device_image.set(image)
                        device_area.set(area)
                        stream.synchronize()
                        event('upload', started, bytes=image.nbytes + area.nbytes)
                        started = self.clock()
                        begin, end = cp.cuda.Event(), cp.cuda.Event()
                        begin.record(stream)
                        self.kernel(((count + 255) // 256,), (256,), (
                            device_image, device_area, np.int64(count), np.int64(image.shape[1]),
                            *map(np.float64, (*reference, *coefficients)),
                        ), stream=stream)
                        end.record(stream)
                        end.synchronize()
                        event('kernel', started, device_ms=cp.cuda.get_elapsed_time(begin, end))
                        started = self.clock()
                        device_image.get(out=image, blocking=True)
                        device_area.get(out=area, blocking=True)
                        event('download', started, bytes=image.nbytes + area.nbytes)
                    finally:
                        # A failed enqueue can leave work in this stream. Drain before
                        # releasing its buffers or permitting a subsequent attempt.
                        try:
                            stream.synchronize()
                        finally:
                            device_image = device_area = None
        except (cp.cuda.runtime.CUDARuntimeError, cp.cuda.memory.OutOfMemoryError,
                cp.cuda.compiler.CompileException) as exc:
            raise DeviceError(str(exc)) from exc


def ipac_rows(path, *required):
    """Read the fixed-width IPAC tables produced by this Montage pipeline."""
    with path.open() as stream:
        header = next((line for line in stream if line.startswith('|')), '')
        edges = [match.start() for match in re.finditer(r'\|', header)]
        fields = {header[a + 1:b].strip(): slice(a + 1, b) for a, b in zip(edges, edges[1:])}
        if any(name not in fields for name in required):
            raise ValueError(f'{path.name} is missing columns {required}')
        for line in stream:
            if line.strip() and not line.lstrip().startswith(('|', '\\')):
                row = tuple(line[fields[name]].strip() for name in required)
                if not all(row):
                    raise ValueError(f'Truncated row in {path.name}')
                yield row


def prepare_background(science, template, work):
    # The frozen CPU runner calls mBgExec immediately after these same stages.
    science.call(work, 'mImgtbl', 'proj', 'images.tbl')
    science.canonical(work / 'images.tbl')
    science.call(work, 'mOverlaps', 'images.tbl', 'overlaps.tbl')
    science.call(work, 'mDiffExec', '-p', 'proj', 'overlaps.tbl', str(template), 'diff')
    science.call(work, 'mFitExec', 'overlaps.tbl', 'fits.tbl', 'diff')
    science.call(work, 'mBgModel', 'images.tbl', 'fits.tbl', 'corr.tbl')


def read_plane(fits, path, max_pixels):
    with fits.open(path, memmap=True, do_not_scale_image_data=True) as file:
        header = file[0].header.copy()
        width, height = header.get('NAXIS1', 0), header.get('NAXIS2', 0)
        if (len(file) != 1 or header['NAXIS'] != 2 or header['BITPIX'] != -64
                or header.get('BSCALE', 1) != 1 or header.get('BZERO', 0) != 0
                or width <= 0 or height <= 0 or width * height > max_pixels):
            raise ValueError(f'Invalid or oversized projected FITS: {path.name}')
        if 'CHECKSUM' in header or 'DATASUM' in header:
            raise ValueError(f'Unexpected FITS checksum in Montage intermediate: {path.name}')
        return header, np.array(file[0].data, dtype=np.float64, order='C', copy=True)


def correct_background(work, backend, *, max_pixels, event):
    fits = import_module('astropy.io.fits')
    rows = list(ipac_rows(work / 'images.tbl', 'cntr', 'fname'))
    corrections = {}
    for key, *values in ipac_rows(work / 'corr.tbl', 'id', 'a', 'b', 'c'):
        coefficients = tuple(map(float, values))
        if key in corrections or not all(map(math.isfinite, coefficients)):
            raise ValueError(f'Invalid background model for image {key}')
        corrections[key] = coefficients
    if not rows or len(rows) != len(corrections) or set(corrections) != {key for key, _ in rows}:
        raise ValueError('Montage image and correction tables disagree')
    for key, name in rows:
        filename = Path(name)
        if filename.name != name or filename.suffix != '.fits':
            raise ValueError(f'Invalid name in Montage table: {name}')
        area_name = f'{filename.stem}_area.fits'
        header, image = read_plane(fits, work / 'proj' / name, max_pixels)
        area_header, area = read_plane(fits, work / 'proj' / area_name, max_pixels)
        wcs_keys = ('CTYPE1', 'CTYPE2', 'CRVAL1', 'CRVAL2', 'CRPIX1', 'CRPIX2',
                    'CDELT1', 'CDELT2', 'CD1_1', 'CD1_2', 'CD2_1', 'CD2_2', 'CROTA2')
        if image.shape != area.shape or any(header.get(k) != area_header.get(k) for k in wcs_keys):
            raise ValueError(f'Projected image and area grids disagree: {name}')
        reference = (float(header['CRPIX1']), float(header['CRPIX2']))
        if not all(map(math.isfinite, reference)):
            raise ValueError(f'Invalid reference pixel: {name}')
        def frame_event(stage, started, **details):
            event(stage, started, frame=name, device_uuid=backend.uuid, **details)

        backend.correct(image, area, reference, corrections[key], event=frame_event)
        for output_name, plane in ((name, image), (area_name, area)):
            # mBackground uses the image header for both output planes.
            fits.PrimaryHDU(plane, header=header).writeto(work / 'corr' / output_name)
