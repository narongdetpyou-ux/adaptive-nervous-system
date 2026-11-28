"""Live runs: real Montage work under per-stage kernel CPU limits (cgroup v1 CFS bandwidth).

  python stage_live.py FAMILY ARM     one declared live run -> results/live-FAMILY-ARM.json
  python stage_live.py all            every declared live run not yet complete, in the declared order
  python stage_live.py smoke FAMILY ARM SECONDS   wiring check on the smoke seed, first SECONDS of arrivals,
                                       written to results/smoke/ and never used for a decision

The same Pipeline as the replay decides; here the kernel enforces each stage's limit and
the tools run for real. Every tick records the quotas written, the quotas read back,
the CPU each stage used (cpuacct) and throttling counters.
"""
import concurrent.futures as cf
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import stage_engine as eng
import stage_measure as meas
import stage_science as sci

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / 'results'
LIVE = eng.CHALLENGE['splits']['live']
CPU_ROOT = Path('/sys/fs/cgroup/cpu/ans_stage_limits')
ACCT_ROOT = Path('/sys/fs/cgroup/cpuacct/ans_stage_limits')
PERIOD_US = 100000
SAFETY_CAP_SECONDS = 40 * 60


class Groups:
    def __init__(self):
        self.cpu = [CPU_ROOT / f's{s}' for s in range(eng.STAGES)]
        self.acct = [ACCT_ROOT / f's{s}' for s in range(eng.STAGES)]
        for path in (*self.cpu, *self.acct):
            path.mkdir(parents=True, exist_ok=True)
            if any(x.strip() for x in (path / 'cgroup.procs').read_text().splitlines()):
                raise RuntimeError(f'{path} already has processes')
        for path in self.cpu:
            (path / 'cpu.cfs_period_us').write_text(str(PERIOD_US))

    def paths(self, stage):
        return [self.cpu[stage], self.acct[stage]]

    def write(self, limits):
        written = [int(round(PERIOD_US * x)) for x in limits]
        for path, quota in zip(self.cpu, written):
            (path / 'cpu.cfs_quota_us').write_text(str(quota))
        back = [int((path / 'cpu.cfs_quota_us').read_text()) for path in self.cpu]
        return written, back

    def usage_ns(self):
        return [int((path / 'cpuacct.usage').read_text()) for path in self.acct]

    def throttled(self):
        out = []
        for path in self.cpu:
            stat = dict(line.split() for line in (path / 'cpu.stat').read_text().splitlines() if line.strip())
            out.append([int(stat.get('nr_throttled', 0)), int(stat.get('throttled_time', 0))])
        return out

    def close(self):
        for path in self.cpu:
            (path / 'cpu.cfs_quota_us').write_text('-1')
        for path in (*self.cpu, *self.acct):
            for _ in range(50):
                try:
                    path.rmdir()
                    break
                except OSError:
                    time.sleep(0.1)
        for root in (CPU_ROOT, ACCT_ROOT):
            try:
                root.rmdir()
            except OSError:
                pass


def run(family, arm, smoke_seconds=None):
    if smoke_seconds is None and (family not in LIVE['families'] or arm not in LIVE['arms']):
        raise SystemExit(f'{family}/{arm} is not a declared live run')
    os.sched_setaffinity(0, {0, 1, 2, 3})
    for k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
        os.environ[k] = '1'
    if smoke_seconds is None:
        stream, out_dir = meas.workloads()[f'live/{family}/{LIVE["seed"]}'], RESULTS
    else:
        smoke = meas.workloads()[f'smoke/{family}/{eng.CHALLENGE["splits"]["smoke"]["seeds"][0]}']
        stream = {'jobs': [x for x in smoke['jobs'] if x[0] < smoke_seconds], 'faults': smoke['faults']}
        out_dir = RESULTS / 'smoke'
    profile, unit = meas.profile_and_unit()
    jobs, faults = stream['jobs'], stream['faults']
    pipe = eng.Pipeline(jobs, {k: len(v['frames']) for k, v in profile.items()}, arm, unit,
                        static_best=meas.static_best() if arm == 'static_best' else None)
    if not pipe.limited:
        raise SystemExit('Live runs use stage limits')
    groups = Groups()
    sci.science.RUNS.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(dir=sci.science.RUNS, prefix=f'live-{family}-{arm}-'))
    checks, ledger, futures = [], [], {}
    complete = False

    def execute(task):
        stage, j, k, i = task
        name = jobs[j][1][k]
        work = scratch / f'{j}-{k}'
        sci.set_groups(groups.paths(stage))
        if stage == 0:
            sci.project(name, work, i)
        elif stage == 1:
            sci.background(name, work)
        else:
            hashes = sci.deliver(name, work)
            expected = profile[name]['reference'] + profile[name]['delivery_reference']
            if hashes != expected:
                raise RuntimeError(f'Output mismatch {task} {name}: {hashes}')
            shutil.rmtree(work)
            return [j, k, name, *hashes]
        return None

    pool = cf.ThreadPoolExecutor(8)
    started = time.monotonic()
    try:
        while True:
            now = time.monotonic() - started
            for fut in [f for f in futures if f.done()]:
                task = futures.pop(fut)
                result = fut.result()
                if result:
                    checks.append(result)
                pipe.complete(task, now)
            pipe.admit(now)
            while now >= eng.TICK * pipe.tick:
                factors = eng.fault_factors(faults, pipe.tick)
                limits = pipe.sample(factors)
                written, back = groups.write(limits)
                ledger.append({'tick': pipe.tick - 1, 'at': round(now, 4), 'limits': limits, 'written_us': written,
                               'read_back_us': back, 'usage_ns': groups.usage_ns(), 'throttled': groups.throttled()})
            for task in pipe.dispatch():
                if task[0] == 0 and task[3] == 0:
                    sci.make_work(scratch / f'{task[1]}-{task[2]}')
                futures[pool.submit(execute, task)] = task
            if pipe.done():
                complete = True
                break
            if now > SAFETY_CAP_SECONDS:
                break
            wake = eng.TICK * pipe.tick
            if pipe.next_job < len(jobs):
                wake = min(wake, jobs[pipe.next_job][0])
            delay = max(0.0, wake - (time.monotonic() - started))
            if futures:
                cf.wait(futures, timeout=delay, return_when=cf.FIRST_COMPLETED)
            else:
                time.sleep(delay)
        end_usage = groups.usage_ns()
        wall = time.monotonic() - started
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        groups.close()
        shutil.rmtree(scratch, ignore_errors=True)
    result = {
        'family': family, 'arm': arm, 'seed': LIVE['seed'], 'complete': complete, 'wall_seconds': round(wall, 3),
        'latency': pipe.latencies() if complete else None, 'checks': sorted(checks), 'moves': pipe.moves,
        'branches': dict(pipe.branches), 'max_running': pipe.max_running, 'ledger': ledger,
        'end_usage_ns': end_usage, 'trace': pipe.trace, 'cpus': sorted(os.sched_getaffinity(0)),
        'static_best': list(meas.static_best()) if arm == 'static_best' else None,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f'live-{family}-{arm}.json').write_text(json.dumps(result, separators=(',', ':')) + '\n')
    print(family, arm, 'complete' if complete else 'INCOMPLETE', f'{wall:.0f}s', len(checks), 'tiles', flush=True)
    return result


def pending():
    for family in LIVE['families']:
        for arm in LIVE['arms']:
            path = RESULTS / f'live-{family}-{arm}.json'
            if not path.exists() or not json.loads(path.read_text())['complete']:
                yield family, arm


if __name__ == '__main__':
    if sys.argv[1:] == ['all']:
        for fam, a in list(pending()):
            run(fam, a)
    elif sys.argv[1] == 'smoke':
        run(sys.argv[2], sys.argv[3], smoke_seconds=float(sys.argv[4]))
    else:
        run(sys.argv[1], sys.argv[2])
