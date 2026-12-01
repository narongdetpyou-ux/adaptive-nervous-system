"""Measure and check real per-scan CPU work for the development replay."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
from time import perf_counter_ns, process_time_ns

import netCDF4
import numpy as np
import pyart
from pyart.io.nexrad_common import NEXRAD_LOCATIONS


PRODUCTS = {
    'quicklook': ((1, 131, 131), ((1000., 1000.), (-65000., 65000.), (-65000., 65000.))),
    'vertical': ((5, 201, 201), ((1000., 9000.), (-100000., 100000.), (-100000., 100000.))),
}
SETTINGS = {
    'grid_projection': {'proj': 'pyart_aeqd', '_include_lon_0_lat_0': True},
    'fields': ['reflectivity'], 'gridding_algo': 'map_gates_to_grid',
    'weighting_function': 'Barnes2', 'roi_func': 'dist_beam', 'min_radius': 500.,
}


def digest(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def radar_time(data, units):
    return netCDF4.num2date(float(data), units, only_use_cftime_datetimes=False,
                           only_use_python_datetimes=True).replace(tzinfo=UTC)


def read_header(source, station):
    with closing(pyart.io.nexrad_level2.NEXRADLevel2File(
        pyart.io.common.prepare_for_read(str(source))
    )) as volume:
        if volume.volume_header['icao'].decode() != station:
            raise ValueError(f'Wrong station in Level-II header: {source}')
        base, times = volume.get_times()
        timestamps = [base.replace(tzinfo=UTC) + timedelta(seconds=float(t))
                      for t in (times.min(), times.max())]
        latitude, longitude, height = volume.location()
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180 and (latitude or longitude)
            and -500 <= height <= 8000):
        raise ValueError(f'Invalid site origin in Level-II header: {source}')
    return timestamps, [latitude, longitude, height]


def read_volume(source, station):
    if not station.startswith('T'):
        return pyart.io.read_nexrad_archive(str(source), include_fields=SETTINGS['fields']), None

    # The TDWR reader always consults a site catalogue and mutates its feet
    # entry during conversion. Supply the volume's own checked origin only
    # for this call, including stations absent from the packaged catalogue.
    header = read_header(source, station)
    latitude, longitude, height = header[1]
    previous = NEXRAD_LOCATIONS.get(station)
    NEXRAD_LOCATIONS[station] = {'lat': latitude, 'lon': longitude, 'elev': height / .3048}
    try:
        radar = pyart.io.read_nexrad_archive(str(source), include_fields=SETTINGS['fields'])
    finally:
        if previous is None:
            del NEXRAD_LOCATIONS[station]
        else:
            NEXRAD_LOCATIONS[station] = previous
    return radar, header


def run(inputs):
    raw, output, row, product = inputs
    source = raw / row['file']
    if source.stat().st_size != row['size_bytes'] or digest(source) != row['sha256']:
        raise ValueError(f'Archived input changed: {source}')
    shape, limits = PRODUCTS[product]
    start = perf_counter_ns()
    cpu_start = process_time_ns()
    radar, header = read_volume(source, row['station'])
    scan_min = radar_time(radar.time['data'].min(), radar.time['units'])
    scan_max = radar_time(radar.time['data'].max(), radar.time['units'])
    if radar.metadata.get('instrument_name') != row['station']:
        raise ValueError(f'Wrong radar station for {source}')
    decode_cpu = process_time_ns() - cpu_start
    decode_elapsed = perf_counter_ns() - start
    start = perf_counter_ns()
    cpu_start = process_time_ns()
    gates = pyart.filters.GateFilter(radar)
    gates.exclude_invalid('reflectivity')
    gates.exclude_masked('reflectivity')
    grid = pyart.map.grid_from_radars((radar,), grid_shape=shape, grid_limits=limits,
                                    gatefilters=(gates,), **SETTINGS)
    field = grid.fields['reflectivity']
    values = np.ma.masked_invalid(field['data'])
    filename = output / (source.name + '.npz')
    with filename.open('xb') as stream:
        np.savez(stream, reflectivity=values.filled(np.nan), mask=np.ma.getmaskarray(values),
                 x=grid.x['data'], y=grid.y['data'], z=grid.z['data'])
        stream.flush()
        os.fsync(stream.fileno())
    grid_cpu = process_time_ns() - cpu_start
    grid_elapsed = perf_counter_ns() - start

    low_level, header_origin = header if header is not None else read_header(source, row['station'])
    observed_origin = [float(axis['data'][0]) for axis in (
        grid.origin_latitude, grid.origin_longitude, grid.origin_altitude)]
    if ([scan_min, scan_max] != low_level or not np.allclose(header_origin, observed_origin, rtol=0, atol=1e-9)
            or scan_max > datetime.fromisoformat(row['archive_last_modified_utc']) or field['units'] != 'dBZ'):
        raise ValueError(f'Unexpected grid metadata for {source}')
    with np.load(filename, allow_pickle=False) as saved:
        for axis, bounds, count in zip('zyx', limits, shape, strict=True):
            if not np.array_equal(saved[axis], np.linspace(*bounds, count)):
                raise ValueError(f'Unexpected {axis} coordinates for {source}')
        stored = saved['reflectivity']
        mask = saved['mask']
        if (stored.shape != shape or mask.shape != shape or mask.dtype != np.bool_
                or not np.array_equal(mask, np.isnan(stored)) or not np.isfinite(stored[~mask]).all()):
            raise ValueError(f'Unexpected reflectivity or mask for {source}')

    return row | {'scan_start_utc': scan_min.isoformat(), 'scan_finish_utc': scan_max.isoformat(),
                  'origin': observed_origin, 'header_origin': header_origin, 'origin_source': 'level2_header',
                  'grid_sha256': digest(filename), 'valid_cells': int(np.count_nonzero(~mask)),
                  'decode_cpu_ns': decode_cpu, 'grid_cpu_ns': grid_cpu,
                  'decode_elapsed_ns': decode_elapsed, 'grid_elapsed_ns': grid_elapsed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('raw', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--product', choices=PRODUCTS, required=True)
    parser.add_argument('--workers', type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    rows = json.loads((args.raw / 'receipt.json').read_text())
    args.output.mkdir()
    inputs = [(args.raw, args.output, row, args.product) for row in rows]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        with (args.output / 'jobs.jsonl').open('x') as stream:
            for index, job in enumerate(pool.map(run, inputs), 1):
                print(json.dumps(job, sort_keys=True), file=stream, flush=True)
                if index % 10 == 0 or index == len(rows):
                    print(f'{args.product}: {index}/{len(rows)} checked', flush=True)
    (args.output / 'run.json').write_text(json.dumps({
        'scans_checked': len(rows), 'product': args.product, 'cpu_affinity': sorted(os.sched_getaffinity(0)),
        'workers': args.workers, 'pyart': pyart.__version__, 'grid': PRODUCTS[args.product],
    }, indent=2) + '\n')


if __name__ == '__main__':
    main()
