"""Freeze record (challenge.json, order step 5).

  python stage_freeze.py create    -> freeze_record.json
  python stage_freeze.py --verify  -> exit 1 if any frozen byte changed or a simulation freeze fails
"""
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent
FILES = ['challenge.json', 'stage_engine.py', 'stage_science.py', 'stage_live.py', 'stage_measure.py',
         'stage_workload.py', 'stage_profile.py', 'profile.json', 'calibration.json', 'workloads.json.gz',
         'results/selection.json', '../mosaic_v1/science.py', '../mosaic_v1/make_manifest.py',
         '../mosaic_v1/challenge.json', '../mosaic_v1/catalog.json', '../mosaic_v1/profile.json']
TOOLS = ['mProjExec', 'mImgtbl', 'mOverlaps', 'mDiffExec', 'mFitExec', 'mBgModel', 'mBgExec', 'mAdd', 'mViewer', 'gzip']
SIMULATION_FREEZES = [['freeze_v4.py', '--verify'], ['v5_freeze.py', '--verify'], ['v6_freeze.py', '--verify']]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def snapshot():
    files = {name: sha(ROOT / name) for name in FILES}
    tools = {name: sha(Path(shutil.which(name)).resolve()) for name in TOOLS}
    return {'files': files, 'tools': tools}


def simulation_freezes():
    out = {}
    for args in SIMULATION_FREEZES:
        p = subprocess.run([sys.executable, *args], cwd=REPO / 'simulation', capture_output=True, text=True)
        out[args[0]] = {'returncode': p.returncode, 'tail': (p.stdout + p.stderr).strip().splitlines()[-1:]}
    return out


def main():
    if sys.argv[1:] == ['create']:
        record = {**snapshot(), 'simulation_freezes': simulation_freezes(),
                  'git_head': subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=REPO, capture_output=True, text=True).stdout.strip()}
        if any(v['returncode'] for v in record['simulation_freezes'].values()):
            raise SystemExit(f"Simulation freeze failed: {record['simulation_freezes']}")
        (ROOT / 'freeze_record.json').write_text(json.dumps(record, indent=1) + '\n')
        print('frozen', len(record['files']), 'files', len(record['tools']), 'tools')
        return
    if sys.argv[1:] != ['--verify']:
        raise SystemExit(__doc__)
    record = json.loads((ROOT / 'freeze_record.json').read_text())
    now = snapshot()
    changed = [k for k, v in record['files'].items() if now['files'].get(k) != v]
    changed += [k for k, v in record['tools'].items() if now['tools'].get(k) != v]
    freezes = simulation_freezes()
    failed = [k for k, v in freezes.items() if v['returncode']]
    print(json.dumps({'changed': changed, 'simulation_freeze_failures': failed}))
    raise SystemExit(1 if changed or failed else 0)


if __name__ == '__main__':
    main()
