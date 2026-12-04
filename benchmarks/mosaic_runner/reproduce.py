"""Run the full Mosaic validation in a fresh directory and package its evidence."""
import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

from manifest import require
from validate import CATALOG_PATH, PROTOCOL_PATH


def run(root):
    require(root.is_dir() and not any(root.iterdir()), f'Expected an empty output directory: {root}')
    protocol = json.loads(PROTOCOL_PATH.read_text())
    catalog = json.loads(CATALOG_PATH.read_text())
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) >= protocol['workers'], f"Expected {protocol['workers']} available logical CPUs")
    metadata = {
        'repository_commit': os.environ['ANS_REPRODUCTION_COMMIT'],
        'baseline_commit': os.environ['ANS_BASELINE_COMMIT'],
        'container_image': os.environ['ANS_REPRODUCTION_IMAGE'],
        'started_utc': datetime.now(UTC).isoformat(),
        'os': platform.freedesktop_os_release()['PRETTY_NAME'],
        'kernel': platform.release(),
        'machine': platform.machine(),
        'python': platform.python_version(),
        'numpy': np.__version__,
        'cpu_affinity': cpus[:protocol['workers']],
        'input_frames': len(catalog['frames']),
        'packages': subprocess.check_output(
            ['dpkg-query', '-W', '-f=${Package}=${Version}\n', 'montage', 'libwcstools1t64', 'libcfitsio10t64'],
            text=True,
        ).splitlines(),
    }
    validation = root / 'validation'
    subprocess.run(
        [sys.executable, str(PROTOCOL_PATH.with_name('validate.py')),
         '--inputs', str(root / 'inputs'), '--output', str(validation)],
        check=True,
    )
    metadata['finished_utc'] = datetime.now(UTC).isoformat()
    decision_path = validation / 'decision.json'
    decision = json.loads(decision_path.read_text())
    blocks = sorted((validation / 'blocks').glob('*.json'))

    evidence = root / 'evidence'
    evidence.mkdir()
    with ZipFile(evidence / 'mosaic-reproduction.zip', 'x', ZIP_DEFLATED) as archive:
        archive.writestr('environment.json', json.dumps(metadata, indent=2) + '\n')
        for path in (PROTOCOL_PATH, CATALOG_PATH, decision_path):
            archive.write(path, path.name)
        for block in blocks:
            archive.write(block, f'blocks/{block.name}')
            for policy in protocol['policies']:
                for name in ('run.json', 'summary.json'):
                    relative = Path(block.stem) / policy / name
                    archive.write(validation / relative, relative.as_posix())

    report = [
        '## Mosaic · รันชุดยืนยันจากภาพต้นทาง',
        '',
        f"ซอร์ส `{metadata['repository_commit']}` · V5 `{metadata['baseline_commit']}`",
        '',
        f"คำตัดสิน **{decision['decision']}** จาก {decision['blocks']} คิว "
        f"และ {decision['requests_per_arm']} คำขอต่อวิธี · ภาพต้นทาง {metadata['input_frames']} เฟรม",
        '',
        '| ตัวชี้วัด | Mosaic v1 | V5 | งานเก่าสุดที่พร้อม | ผลตามเกณฑ์ |',
        '|---|---:|---:|---:|---|',
    ]
    for key, label in (
        ('p95', 'P95 รวม (วินาที)'),
        ('large_p99', 'P99 งานใหญ่ (วินาที)'),
        ('cpu_per_mosaic', 'CPU ต่อภาพ (วินาที)'),
    ):
        values = ' | '.join(f"{decision['metrics'][policy][key]:.3f}" for policy in protocol['policies'])
        report.append(f"| {label} | {values} | {decision['decisions'][key]} |")
    (evidence / 'report.md').write_text('\n'.join(report) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    try:
        run(args.output.resolve())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Mosaic reproduction failed: {error}\n')
