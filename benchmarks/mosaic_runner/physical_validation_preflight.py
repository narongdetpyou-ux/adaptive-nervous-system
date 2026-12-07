"""Check local prerequisites for the KhamQ Mosaic physical validation plan."""

import argparse
import csv
import ctypes
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import sys
from uuid import UUID


# The executable prerequisites of the archived CPU path in run.py.
MONTAGE_PROGRAMS = (
    'mImgtbl', 'mProjExec', 'mOverlaps', 'mDiffExec', 'mFitExec', 'mBgModel', 'mBgExec', 'mAdd',
)
CPU_CHECKS = ('platform', 'python', 'numpy', 'cpu_affinity', 'montage')
GPU_CHECKS = ('cgroup_memory', 'nvidia_telemetry', 'cuda_driver', 'gpu_identity', 'mosaic_gpu_backend')


def result(ready, **details):
    return {'status': 'READY' if ready else 'BLOCKED', **details}


def probe_numpy():
    try:
        import numpy
    except (ImportError, OSError) as error:
        return result(False, reason=str(error), expected_version='2.3.5')
    return result(numpy.__version__ == '2.3.5', version=numpy.__version__, expected_version='2.3.5')


def probe_affinity():
    try:
        cpu_ids = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError) as error:
        return result(False, reason=str(error), minimum_logical_cpus=4)
    return result(len(cpu_ids) >= 4, visible_cpu_ids=cpu_ids, minimum_logical_cpus=4)


def probe_montage():
    executables = {name: shutil.which(name) for name in MONTAGE_PROGRAMS}
    missing = [name for name, path in executables.items() if path is None]
    return result(not missing, executables=executables, missing=missing)


def mount_path(field):
    return re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), field)


def memory_cgroup_paths(membership, mountinfo):
    for line in mountinfo.splitlines():
        fields, separator, filesystem = line.partition(' - ')
        if not separator or not filesystem.startswith('cgroup2 '):
            continue
        _, _, _, root, mountpoint, *_ = fields.split()
        root = PurePosixPath(mount_path(root))
        mountpoint = Path(mount_path(mountpoint))
        if membership.is_relative_to(root):
            yield mountpoint / membership.relative_to(root)
        elif membership == PurePosixPath('/'):
            # A bind mount can expose the root of a private cgroup namespace.
            try:
                pids = (mountpoint / 'cgroup.procs').read_text().split()
            except OSError:
                continue
            if str(os.getpid()) in pids:
                yield mountpoint


def read_memory_cgroup(path):
    current = int((path / 'memory.current').read_text())
    peak = int((path / 'memory.peak').read_text())
    maximum = (path / 'memory.max').read_text().strip()
    events = {name: int(value) for name, value in
              (line.split() for line in (path / 'memory.events').read_text().splitlines())}
    if current < 0 or peak < 0 or (maximum != 'max' and int(maximum) <= 0):
        raise ValueError('invalid cgroup byte counter')
    if not {'oom', 'oom_kill'} <= events.keys() or any(count < 0 for count in events.values()):
        raise ValueError('missing or invalid cgroup OOM counters')
    return result(True, path=str(path), current_bytes=current, peak_bytes=peak,
                  max_bytes=None if maximum == 'max' else int(maximum), memory_events=events)


def probe_cgroup_memory(proc_self=Path('/proc/self')):
    try:
        membership = next(
            (PurePosixPath(line[3:]) for line in (proc_self / 'cgroup').read_text().splitlines()
             if line.startswith('0::')),
            None,
        )
        if membership is None or not membership.is_absolute():
            return result(False, reason='No unified cgroup v2 membership in /proc/self/cgroup.')
        mountinfo = (proc_self / 'mountinfo').read_text()
        problems = []
        for path in memory_cgroup_paths(membership, mountinfo):
            try:
                return read_memory_cgroup(path)
            except (OSError, ValueError) as error:
                problems.append(f'{path}: {error}')
        return result(False, reason='No readable v2 memory controller for this process.',
                      membership=str(membership), details=problems)
    except OSError as error:
        return result(False, reason=str(error))


def parse_nvidia_devices(output):
    devices = []
    for index, gpu_uuid, name, driver, total_mib in csv.reader(output.splitlines(), skipinitialspace=True):
        if not gpu_uuid.startswith('GPU-') or not name or not driver or int(total_mib) <= 0:
            raise ValueError('Invalid NVIDIA device identity or memory total.')
        devices.append({
            'index': int(index), 'uuid': 'GPU-' + str(UUID(gpu_uuid[4:])),
            'name': name, 'driver_version': driver, 'vram_mib': int(total_mib),
        })
    return devices


def probe_nvidia_telemetry():
    executable = shutil.which('nvidia-smi')
    if executable is None:
        return result(False, reason='nvidia-smi is missing from PATH.')
    try:
        command = subprocess.run(
            [executable, '--query-gpu=index,uuid,name,driver_version,memory.total',
             '--format=csv,noheader,nounits'],
            capture_output=True, text=True, check=True, timeout=10,
        )
        devices = parse_nvidia_devices(command.stdout)
        if not devices:
            return result(False, reason='nvidia-smi did not report a GPU.')
        return result(True, executable=executable, devices=devices)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        return result(False, reason=str(error))


class CudaUUID(ctypes.Structure):
    _fields_ = [('value', ctypes.c_ubyte * 16)]


def cuda_call(function, types, *args):
    function.argtypes = types
    function.restype = ctypes.c_int
    code = function(*args)
    if code != 0:
        raise ValueError(f'{function.__name__} returned CUDA error {code}.')


def probe_cuda_driver():
    try:
        driver = ctypes.CDLL('libcuda.so.1')
        cuda_call(driver.cuInit, [ctypes.c_uint], 0)
        count = ctypes.c_int()
        cuda_call(driver.cuDeviceGetCount, [ctypes.POINTER(ctypes.c_int)], ctypes.byref(count))
        if count.value <= 0:
            return result(False, reason='CUDA reports no accessible device.')
        uuids = []
        get_uuid = getattr(driver, 'cuDeviceGetUuid_v2', None) or driver.cuDeviceGetUuid
        for index in range(count.value):
            device = ctypes.c_int()
            gpu_uuid = CudaUUID()
            cuda_call(driver.cuDeviceGet, [ctypes.POINTER(ctypes.c_int), ctypes.c_int],
                      ctypes.byref(device), index)
            cuda_call(get_uuid, [ctypes.POINTER(CudaUUID), ctypes.c_int],
                      ctypes.byref(gpu_uuid), device)
            uuids.append('GPU-' + str(UUID(bytes=bytes(gpu_uuid.value))))
        return result(True, device_uuids=uuids, evidence='driver initialization and enumeration')
    except (AttributeError, OSError, ValueError) as error:
        return result(False, reason=str(error))


def preflight(mode):
    system = platform.system()
    machine = platform.machine()
    checks = {
        'platform': result(system == 'Linux' and machine == 'x86_64', system=system, machine=machine),
        'python': result(sys.version_info[:2] == (3, 12), version=platform.python_version()),
        'numpy': probe_numpy(),
        'cpu_affinity': probe_affinity(),
        'montage': probe_montage(),
    }
    if mode == 'cpu':
        return checks

    telemetry = probe_nvidia_telemetry()
    cuda = probe_cuda_driver()
    matches = sorted(
        {device['uuid'] for device in telemetry.get('devices', [])}
        & set(cuda.get('device_uuids', []))
    )
    checks.update({
        'cgroup_memory': probe_cgroup_memory(),
        'nvidia_telemetry': telemetry,
        'cuda_driver': cuda,
        'gpu_identity': result(bool(matches), matched_device_uuids=matches,
                               reason=None if matches else 'No same-device UUID from NVIDIA telemetry and CUDA.'),
        'mosaic_gpu_backend': result(
            False, backend='cuda_runner.py / cuda_background.py',
            reason='CUDA background correction is implemented. Per-request execution evidence '
                   'on the target GPU and reviewed physical run settings are still required.',
        ),
    })
    return checks


def summarize(checks, names):
    blockers = [name for name in names if checks[name]['status'] != 'READY']
    return result(not blockers, blockers=blockers)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('cpu', 'physical'), default='physical')
    mode = parser.parse_args(argv).mode
    checks = preflight(mode)
    cpu = summarize(checks, CPU_CHECKS)
    physical = {'status': 'NOT_CHECKED'}
    if mode == 'physical':
        physical = summarize(checks, CPU_CHECKS + GPU_CHECKS)
    print(json.dumps({
        'schema_version': 1, 'mode': mode, 'cpu_reproduction': cpu,
        'physical_validation': physical, 'checks': checks,
        'benchmark_status': 'NOT_RUN',
    }, indent=2))
    selected = cpu if mode == 'cpu' else physical
    return 0 if selected['status'] == 'READY' else 2


if __name__ == '__main__':
    sys.exit(main())
