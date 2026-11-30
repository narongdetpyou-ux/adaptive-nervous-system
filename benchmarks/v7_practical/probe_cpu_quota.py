"""Verify quota readback and actual throttling in a dedicated cgroup v2 service."""

import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from time import monotonic


CGROUP_ROOT = Path('/sys/fs/cgroup')
PERIOD_US = 100_000
LOW = 20_000
HIGH = 80_000
BURN_SECONDS = 2
BURN = """
import os
from pathlib import Path
import sys
from time import monotonic
Path(sys.argv[1], 'cgroup.procs').write_text(str(os.getpid()))
deadline = monotonic() + float(sys.argv[2])
while monotonic() < deadline:
    pass
"""


def read_stats(group):
    return {key: int(value) for key, value in (line.split() for line in (group / 'cpu.stat').read_text().splitlines())}


def scope(unit):
    locations = [line[3:] for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::')]
    if len(locations) != 1 or Path(locations[0]).name != unit or not unit.startswith('ans-v7-probe-'):
        raise ValueError('Run in the dedicated systemd service specified by --unit')
    parent = CGROUP_ROOT / locations[0].lstrip('/')
    procs = set((parent / 'cgroup.procs').read_text().split())
    if procs != {str(os.getpid())} or 'cpu' not in (parent / 'cgroup.controllers').read_text().split():
        raise ValueError('The dedicated scope needs a delegated CPU controller and one manager process')
    manager = parent / 'manager'
    manager.mkdir()
    (manager / 'cgroup.procs').write_text(str(os.getpid()))
    (parent / 'cgroup.subtree_control').write_text('+cpu')
    return parent


def trial(groups, quotas):
    before = []
    readbacks = []
    for group, quota in zip(groups, quotas, strict=True):
        text = f'{quota} {PERIOD_US}'
        (group / 'cpu.max').write_text(text)
        readback = (group / 'cpu.max').read_text().strip()
        if readback != text:
            raise ValueError(f'Unexpected cpu.max readback: {readback}')
        readbacks.append(readback)
        before.append(read_stats(group))

    started = monotonic()
    processes = [
        subprocess.Popen([sys.executable, '-c', BURN, str(group), str(BURN_SECONDS)])
        for group in groups
    ]
    try:
        for proc in processes:
            if proc.wait(timeout=10) != 0:
                raise RuntimeError('CPU pressure probe process failed')
    finally:
        for proc in processes:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    elapsed = monotonic() - started
    result = []
    for group, old, quota, readback in zip(groups, before, quotas, readbacks, strict=True):
        now = read_stats(group)
        cpu_seconds = (now['usage_usec'] - old['usage_usec']) / 1_000_000
        throttles = now['nr_throttled'] - old['nr_throttled']
        observed = cpu_seconds / elapsed
        if throttles <= 0 or not 0.6 * quota / PERIOD_US <= observed <= 1.3 * quota / PERIOD_US:
            raise ValueError(f'CPU accounting disagrees with quota for {group.name}: {observed}, {throttles}')
        result.append({'stage': group.name, 'cpu_max': readback, 'cpu_seconds': round(cpu_seconds, 6),
                       'wall_seconds': round(elapsed, 6), 'throttled_periods': throttles})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unit', required=True)
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != 4:
        raise ValueError(f'The OCR-D protocol needs four logical CPUs, found {len(cpus)}')
    parent = scope(args.unit)
    groups = [parent / name for name in ('stage-a', 'stage-b')]
    for group in groups:
        group.mkdir()
    try:
        initial = trial(groups, (LOW, HIGH))
        swapped = trial(groups, (HIGH, LOW))
    finally:
        for group in groups:
            group.rmdir()
    print(json.dumps({'status': 'PASS', 'kernel': platform.release(), 'cpus': cpus,
                      'initial': initial, 'swapped': swapped}, indent=2))


if __name__ == '__main__':
    main()
