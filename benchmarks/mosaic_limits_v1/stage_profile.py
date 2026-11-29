"""Calibrate single-core stage costs on this host (challenge.json, order step 3).

Three passes over the 72 products on CPU 0, one tool at a time. Each cost is the median
of the three passes. Every pass must reproduce the same four hashes, and the science
hashes must equal the Mosaic Queue v1 references. Writes profile.json (per product)
and calibration.json (work unit U and host record). No scheduler or controller runs.
"""
import json
import os
import platform
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

import stage_science as sci
from make_manifest import PRODUCTS  # mosaic_v1

ROOT = Path(__file__).resolve().parent
PASSES = 3


def measure(name, tmp):
    work = Path(tmp) / name
    sci.make_work(work)
    n = len(list((sci.science.PREP / name).glob('frame*.tbl')))
    rec = {'frames': []}
    for i in range(n):
        t = time.monotonic(); sci.project(name, work, i); rec['frames'].append(time.monotonic() - t)
    t = time.monotonic(); sci.background(name, work); rec['background'] = time.monotonic() - t
    t = time.monotonic(); science_hashes = sci.coadd(name, work); rec['coadd'] = time.monotonic() - t
    t = time.monotonic(); sci.preview(work); rec['preview'] = time.monotonic() - t
    t = time.monotonic(); sci.compress(work); rec['compress'] = time.monotonic() - t
    rec['hashes'] = [*science_hashes, sci.sha(work / 'final' / 'preview.png'), sci.sha(work / 'final' / 'm.fits.gz')]
    return rec


def unit_from(profile):
    """U = round(200 * c * 207 / (4 * 10)); c = mean single-core stage cost per tile."""
    per_tile = [sum(p['frames']) + p['background'] + p['delivery'] for p in profile.values()]
    c = float(np.mean(per_tile)) / 3
    return round(200 * c * 207 / (4 * 10)), c


def main():
    os.sched_setaffinity(0, {0})
    for k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
        os.environ[k] = '1'
    v1 = json.loads((sci.V1 / 'profile.json').read_text())
    passes = []
    sci.science.RUNS.mkdir(parents=True, exist_ok=True)
    for p in range(PASSES):
        with tempfile.TemporaryDirectory(dir=sci.science.RUNS) as tmp:
            passes.append({name: measure(name, tmp) for name in PRODUCTS})
        print('pass', p + 1, 'done', flush=True)
    profile = {}
    for name in PRODUCTS:
        runs = [x[name] for x in passes]
        hashes = runs[0]['hashes']
        if any(r['hashes'] != hashes for r in runs):
            raise ValueError(f'Outputs differ between passes: {name}')
        if hashes[:2] != v1[name]['reference']:
            raise ValueError(f'Science output differs from Mosaic Queue v1: {name}')
        med = lambda key: statistics.median(r[key] for r in runs)  # noqa: E731
        profile[name] = {
            'frames': [statistics.median(r['frames'][i] for r in runs) for i in range(len(runs[0]['frames']))],
            'background': med('background'), 'coadd': med('coadd'), 'preview': med('preview'),
            'compress': med('compress'),
            'delivery': statistics.median(r['coadd'] + r['preview'] + r['compress'] for r in runs),
            'reference': hashes[:2], 'delivery_reference': hashes[2:],
        }
    (ROOT / 'profile.json').write_text(json.dumps(profile, sort_keys=True, indent=1) + '\n')
    unit, c = unit_from(profile)
    by_size = {}
    for size in ('256', '640', '1280'):
        rows = [v for k, v in profile.items() if k.endswith('-' + size)]
        by_size[size] = {'projection': float(np.mean([sum(v['frames']) for v in rows])),
                         'background': float(np.mean([v['background'] for v in rows])),
                         'delivery': float(np.mean([v['delivery'] for v in rows]))}
    cpu = next((line.split(':', 1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines()
                if line.startswith('model name')), platform.processor())
    calibration = {
        'unit_per_tile': unit, 'mean_stage_cost_seconds': c, 'passes': PASSES, 'cpu_affinity': [0],
        'mean_cost_by_size_seconds': by_size,
        'host': {'cpu': cpu, 'kernel': platform.release(), 'python': platform.python_version(),
                 'numpy': np.__version__,
                 'gzip': subprocess.run(['gzip', '--version'], capture_output=True, text=True).stdout.splitlines()[0]},
    }
    (ROOT / 'calibration.json').write_text(json.dumps(calibration, indent=1) + '\n')
    print(json.dumps(calibration, indent=1))


if __name__ == '__main__':
    main()
