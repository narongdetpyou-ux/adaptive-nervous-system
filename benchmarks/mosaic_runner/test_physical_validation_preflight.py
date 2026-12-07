import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

import physical_validation_preflight as preflight


GPU_UUID = 'GPU-12345678-90ab-cdef-1234-567890abcdef'


class PhysicalValidationPreflightTests(unittest.TestCase):
    def test_reports_missing_montage_programs(self):
        with patch.object(preflight.shutil, 'which', side_effect=lambda name: {
            'mImgtbl': '/usr/bin/mImgtbl',
        }.get(name)):
            checked = preflight.probe_montage()
        self.assertEqual(checked['status'], 'BLOCKED')
        self.assertIn('mProjExec', checked['missing'])
        self.assertNotIn('mImgtbl', checked['missing'])

    def test_requires_four_cpus_in_process_affinity(self):
        with patch.object(preflight.os, 'sched_getaffinity', return_value={2, 5, 6}):
            checked = preflight.probe_affinity()
        self.assertEqual(checked['status'], 'BLOCKED')
        self.assertEqual(checked['visible_cpu_ids'], [2, 5, 6])

    def test_reads_process_cgroup_under_a_non_root_mount(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp) / 'proc'
            proc.mkdir()
            mount = Path(tmp) / 'cgroup v2'
            cgroup = mount / 'mosaic'
            cgroup.mkdir(parents=True)
            mapped = str(mount).replace(' ', r'\040')
            (proc / 'cgroup').write_text('0::/user.slice/mosaic\n')
            (proc / 'mountinfo').write_text(
                f'23 18 0:21 /user.slice {mapped} rw - cgroup2 cgroup rw\n')
            (cgroup / 'memory.current').write_text('15000\n')
            (cgroup / 'memory.peak').write_text('16000\n')
            (cgroup / 'memory.max').write_text('24000\n')
            (cgroup / 'memory.events').write_text('oom 0\noom_kill 0\n')
            checked = preflight.probe_cgroup_memory(proc)
            self.assertEqual(checked['status'], 'READY')
            self.assertEqual(checked['path'], str(cgroup))
            self.assertEqual(checked['peak_bytes'], 16000)
            self.assertEqual(checked['max_bytes'], 24000)
            (cgroup / 'memory.peak').unlink()
            self.assertEqual(preflight.probe_cgroup_memory(proc)['status'], 'BLOCKED')

    def test_cgroup_membership_alone_is_insufficient(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            (proc / 'cgroup').write_text('0::/\n')
            (proc / 'mountinfo').write_text('20 17 0:5 / /proc rw - proc proc rw\n')
            checked = preflight.probe_cgroup_memory(proc)
        self.assertEqual(checked['status'], 'BLOCKED')
        self.assertEqual(checked['membership'], '/')

    def test_detects_nvidia_telemetry_but_checks_cuda_separately(self):
        stdout = f'0, {GPU_UUID}, NVIDIA A100, 570.42, 40960\n'
        command = subprocess.CompletedProcess([], 0, stdout=stdout)
        with patch.object(preflight.shutil, 'which', return_value='/usr/bin/nvidia-smi'), \
             patch.object(preflight.subprocess, 'run', return_value=command) as run, \
             patch.object(preflight.ctypes, 'CDLL', side_effect=OSError('no driver')):
            telemetry = preflight.probe_nvidia_telemetry()
            cuda = preflight.probe_cuda_driver()
        self.assertEqual(telemetry['devices'][0]['uuid'], GPU_UUID)
        self.assertEqual(telemetry['devices'][0]['vram_mib'], 40960)
        self.assertEqual(cuda['status'], 'BLOCKED')
        self.assertEqual(run.call_args.args[0][0], '/usr/bin/nvidia-smi')
        self.assertNotIn('shell', run.call_args.kwargs)

    def test_invalid_nvidia_output_cannot_pass(self):
        command = subprocess.CompletedProcess([], 0, stdout='success\n')
        with patch.object(preflight.shutil, 'which', return_value='/usr/bin/nvidia-smi'), \
             patch.object(preflight.subprocess, 'run', return_value=command):
            checked = preflight.probe_nvidia_telemetry()
        self.assertEqual(checked['status'], 'BLOCKED')

    def test_cuda_initialization_and_uuid_enumeration(self):
        def device_count(count):
            count._obj.value = 1
            return 0

        def device_identity(identity, device):
            identity._obj.value[:] = UUID(GPU_UUID[4:]).bytes
            return 0

        driver = Mock(
            cuInit=Mock(__name__='cuInit', return_value=0),
            cuDeviceGetCount=Mock(__name__='cuDeviceGetCount', side_effect=device_count),
            cuDeviceGet=Mock(__name__='cuDeviceGet', return_value=0),
            cuDeviceGetUuid_v2=Mock(__name__='cuDeviceGetUuid_v2', side_effect=device_identity),
        )
        with patch.object(preflight.ctypes, 'CDLL', return_value=driver):
            checked = preflight.probe_cuda_driver()
        self.assertEqual(checked['device_uuids'], [GPU_UUID])
        self.assertEqual(checked['evidence'], 'driver initialization and enumeration')
        driver.cuInit.assert_called_once_with(0)

    def test_gpu_requires_matching_identity_and_repository_backend(self):
        telemetry = preflight.result(True, devices=[{'uuid': GPU_UUID}])
        other_uuid = 'GPU-00005678-90ab-cdef-1234-567890abcdef'
        with patch.multiple(
            preflight,
            probe_nvidia_telemetry=Mock(return_value=telemetry),
            probe_cuda_driver=Mock(side_effect=[
                preflight.result(True, device_uuids=[other_uuid]),
                preflight.result(True, device_uuids=[GPU_UUID]),
            ]),
            probe_numpy=Mock(return_value=preflight.result(True)),
            probe_affinity=Mock(return_value=preflight.result(True)),
            probe_montage=Mock(return_value=preflight.result(True)),
            probe_cgroup_memory=Mock(return_value=preflight.result(True)),
        ):
            mismatch = preflight.preflight('physical')
            matched = preflight.preflight('physical')
        self.assertEqual(mismatch['gpu_identity']['status'], 'BLOCKED')
        self.assertEqual(matched['gpu_identity']['matched_device_uuids'], [GPU_UUID])
        self.assertEqual(matched['mosaic_gpu_backend']['status'], 'BLOCKED')

    def test_cpu_mode_does_not_query_hardware_or_initialize_cuda(self):
        with patch.multiple(
            preflight,
            probe_numpy=Mock(return_value=preflight.result(True)),
            probe_affinity=Mock(return_value=preflight.result(True)),
            probe_montage=Mock(return_value=preflight.result(True)),
            probe_cgroup_memory=Mock(side_effect=AssertionError('unexpected memory probe')),
            probe_nvidia_telemetry=Mock(side_effect=AssertionError('unexpected NVIDIA probe')),
            probe_cuda_driver=Mock(side_effect=AssertionError('unexpected CUDA initialization')),
        ):
            self.assertEqual(tuple(preflight.preflight('cpu')), preflight.CPU_CHECKS)

    def test_exit_code_tracks_selected_mode_without_claiming_a_benchmark(self):
        names = preflight.CPU_CHECKS + preflight.GPU_CHECKS
        checks = {name: preflight.result(True) for name in names}
        checks['mosaic_gpu_backend'] = preflight.result(False)
        for mode, expected_code in (('cpu', 0), ('physical', 2)):
            with self.subTest(mode=mode), \
                 patch.object(preflight, 'preflight', return_value=checks), \
                 contextlib.redirect_stdout(io.StringIO()) as captured:
                self.assertEqual(preflight.main(['--mode', mode]), expected_code)
                report = json.loads(captured.getvalue())
                self.assertEqual(report['cpu_reproduction']['status'], 'READY')
                expected_physical = (
                    {'status': 'NOT_CHECKED'} if mode == 'cpu'
                    else {'status': 'BLOCKED', 'blockers': ['mosaic_gpu_backend']}
                )
                self.assertEqual(report['physical_validation'], expected_physical)
                self.assertEqual(report['benchmark_status'], 'NOT_RUN')


if __name__ == '__main__':
    unittest.main()
