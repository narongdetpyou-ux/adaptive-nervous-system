"""Stage-limited mosaic pipeline (challenge.json): one dispatcher for replay and live runs.

Each stage owns a CPU limit derived from the controller's staff (207 units = 4 CPUs).
The Pipeline class holds the queues, the control loop and the accounting; replay()
drives it in virtual time with processor sharing, stage_live.py drives it with real
processes under kernel CPU limits.
"""
import heapq
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
SIMULATION = ROOT.parent.parent / 'simulation'
CHALLENGE = json.loads((ROOT / 'challenge.json').read_text())
TICK = float(CHALLENGE['control_interface']['tick_seconds'])
BUDGET = 207.0
CPUS = 4
STAGES = 3
SHARED_SLOTS = 4
EVEN = (69.0, 69.0, 69.0)
FROZEN_BASELINES = ('capacity_v2', 'capacity_balance', 'v3_full', 'v4_hybrid', 'v5_full')
ARMS = ('static', 'static_best', *FROZEN_BASELINES, 'v6_full', 'shared')
EPS = 1e-9

if str(SIMULATION) not in sys.path:
    sys.path.insert(0, str(SIMULATION))
from v4_environment import REGIME_CONFIGS, project_action  # noqa: E402

ENVIRONMENT = REGIME_CONFIGS['legacy_instant']


def limits(staff):
    """CPU limit of each stage for a staff vector."""
    return np.asarray(staff, dtype=float) * CPUS / BUDGET


def caps(staff):
    """Running-task cap per stage: ceil of its CPU limit."""
    return [max(1, math.ceil(x - EPS)) for x in limits(staff)]


def parse_split(arm):
    """'fixed:63,63,81' -> (63.0, 63.0, 81.0)."""
    values = tuple(float(x) for x in arm.split(':', 1)[1].split(','))
    if len(values) != STAGES or abs(sum(values) - BUDGET) > EPS or min(values) < ENVIRONMENT.minimum_staff:
        raise ValueError(f'Invalid fixed split {arm!r}')
    return values


def make_arm(arm, static_best=None):
    """Return (controller or None, initial staff or None for the unlimited reference)."""
    if arm == 'shared':
        return None, None
    if arm == 'static':
        return None, np.array(EVEN)
    if arm == 'static_best':
        if static_best is None:
            raise ValueError('static_best needs the selected split')
        return None, np.array(parse_split('fixed:' + ','.join(str(x) for x in static_best)))
    if arm.startswith('fixed:'):
        return None, np.array(parse_split(arm))
    if arm in FROZEN_BASELINES:
        from v5_simulation import make_controller
        return make_controller(arm, ENVIRONMENT), np.array(EVEN)
    if arm == 'v6_full':
        from v6_simulation import make_controller
        return make_controller('v6_full', ENVIRONMENT), np.array(EVEN)
    raise ValueError(f'Unknown arm {arm!r}')


class Pipeline:
    """Queues, control loop and accounting shared by replay and live runs.

    jobs: [[arrival_seconds, [product, ...]], ...] sorted by arrival.
    frames: product -> number of projected frames.
    Tasks are tuples (stage, request, tile, frame).
    """

    def __init__(self, jobs, frames, arm, unit, static_best=None, controller=None):
        self.jobs = jobs
        self.frames = frames
        self.arm = arm
        self.unit = float(unit)
        if controller is None:
            self.ctrl, self.staff = make_arm(arm, static_best)
        else:  # tests supply a fake controller
            self.ctrl, self.staff = controller, np.array(EVEN)
        self.limited = self.staff is not None
        self.queue = [[], [], []]
        self.running = [0, 0, 0]
        self.max_running = [0, 0, 0]
        self.remaining = [0.0, 0.0, 0.0]
        self.frames_left = {}
        self.tiles_left = {}
        self.ends = {}
        self.next_job = 0
        self.tick = 0
        self.flow = [0.0, 0.0, 0.0]
        self.arrived = 0
        self.history = []
        self.during = None if self.staff is None else self.staff.copy()
        self.moves = []
        self.branches = Counter()
        self.trace = []

    # Work entering and leaving stages -------------------------------------------------
    def _push(self, stage, j, k, i):
        heapq.heappush(self.queue[stage], ((self.jobs[j][0], j, k, i), (stage, j, k, i)))

    def admit(self, now):
        while self.next_job < len(self.jobs) and self.jobs[self.next_job][0] <= now + EPS:
            j = self.next_job
            self.next_job += 1
            tiles = self.jobs[j][1]
            self.tiles_left[j] = len(tiles)
            for k, name in enumerate(tiles):
                n = self.frames[name]
                self.frames_left[(j, k)] = n
                self.remaining[0] += 1.0
                self.arrived += 1
                for i in range(n):
                    self._push(0, j, k, i)

    def complete(self, task, now):
        stage, j, k, _ = task
        self.running[stage] -= 1
        if stage == 0:
            share = 1.0 / self.frames[self.jobs[j][1][k]]
            self.flow[0] += share
            self.remaining[0] -= share
            self.frames_left[(j, k)] -= 1
            if self.frames_left[(j, k)] == 0:
                self.remaining[1] += 1.0
                self._push(1, j, k, 0)
        elif stage == 1:
            self.flow[1] += 1.0
            self.remaining[1] -= 1.0
            self.remaining[2] += 1.0
            self._push(2, j, k, 0)
        else:
            self.flow[2] += 1.0
            self.remaining[2] -= 1.0
            self.tiles_left[j] -= 1
            if self.tiles_left[j] == 0:
                self.ends[j] = now

    # Control at tick boundaries ------------------------------------------------------------
    def sample(self, factors):
        """Observe the finished tick, decide, and return this tick's written CPU limits."""
        k = self.tick
        queue = np.maximum(np.array(self.remaining), 0.0) * self.unit
        branch = 'unlimited' if not self.limited else 'fixed'
        if self.ctrl is not None:
            if k > 0:
                self.ctrl.observe(k - 1, self.during.copy(), np.array(self.flow) * self.unit, queue.copy())
                self.history = (self.history + [queue.copy()])[-5:]
            raw, note = self.ctrl.decide(k, queue.copy(), [h.copy() for h in self.history],
                                         self.staff.copy(), float(self.arrived) * self.unit)
            delta = project_action(self.staff, raw, ENVIRONMENT)
            self.staff = self.staff + delta
            branch = note['branch']
            if np.any(delta):
                self.moves.append([k, self.staff.tolist()])
        self.branches[branch] += 1
        written = None
        if self.limited:
            self.during = self.staff.copy()
            written = (limits(self.staff) * np.asarray(factors, dtype=float)).tolist()
        self.trace.append({'tick': k, 'staff': None if self.staff is None else self.staff.tolist(),
                           'limits': written, 'factors': list(factors), 'queue': queue.tolist(),
                           'flow': [x * self.unit for x in self.flow], 'arrivals': self.arrived * self.unit,
                           'branch': branch})
        self.flow = [0.0, 0.0, 0.0]
        self.arrived = 0
        self.tick += 1
        return written

    # Dispatch -------------------------------------------------------------------------------
    def dispatch(self):
        """Start every task the caps allow; returns the started tasks in start order."""
        started = []
        if self.limited:
            cap = caps(self.staff)
            for s in range(STAGES):
                while self.queue[s] and self.running[s] < cap[s]:
                    started.append(self._start(s))
        else:
            while sum(self.running) < SHARED_SLOTS:
                heads = [((key[0], key[1], key[2], -s, key[3]), s) for s in range(STAGES)
                         for key, _ in self.queue[s][:1]]
                if not heads:
                    break
                started.append(self._start(min(heads)[1]))
        return started

    def _start(self, stage):
        _, task = heapq.heappop(self.queue[stage])
        self.running[stage] += 1
        self.max_running[stage] = max(self.max_running[stage], self.running[stage])
        return task

    def done(self):
        return len(self.ends) == len(self.jobs)

    def latencies(self):
        if not self.done():
            raise RuntimeError('Incomplete stream')
        return [round(self.ends[j] - job[0], 6) for j, job in enumerate(self.jobs)]


def fault_factors(faults, tick):
    """Injected CPU factor per stage during a tick; faults are [start, end, stage, factor]."""
    f = [1.0, 1.0, 1.0]
    for start, end, stage, factor in faults:
        if start <= tick < end:
            f[stage] *= factor
    return f


def demand(profile, jobs, task):
    stage, j, k, i = task
    p = profile[jobs[j][1][k]]
    return p['frames'][i] if stage == 0 else p['background'] if stage == 1 else p['delivery']


def replay(stream, arm, profile, unit, static_best=None, controller=None, keep_trace=False):
    """Virtual-time run: processor sharing within each stage under its CPU limit."""
    jobs, faults = stream['jobs'], stream['faults']
    pipe = Pipeline(jobs, {k: len(v['frames']) for k, v in profile.items()}, arm, unit,
                    static_best=static_best, controller=controller)
    work = [[], [], []]  # per stage: [remaining CPU-seconds, task]
    capacity = [math.inf] * STAGES
    factors = [1.0, 1.0, 1.0]
    now = 0.0
    while True:
        # Simultaneous events: completions were handled when time advanced; then releases,
        # a due tick sample, then dispatch (the Mosaic Queue v1 order).
        pipe.admit(now)
        if now >= TICK * pipe.tick - EPS:
            factors = fault_factors(faults, pipe.tick)
            written = pipe.sample(factors)
            capacity = written if written is not None else [math.inf] * STAGES
        for task in pipe.dispatch():
            work[task[0]].append([demand(profile, jobs, task), task])
        if pipe.done():
            break
        rate = []
        for s in range(STAGES):
            n = len(work[s])
            if pipe.limited:
                rate.append(min(1.0, capacity[s] / n) if n else 0.0)
            else:
                rate.append(factors[s] if n else 0.0)
        horizon = [TICK * pipe.tick]
        if pipe.next_job < len(jobs):
            horizon.append(jobs[pipe.next_job][0])
        for s in range(STAGES):
            if rate[s] > 0:
                horizon.append(now + min(w for w, _ in work[s]) / rate[s])
        later = min(horizon)
        dt = later - now
        for s in range(STAGES):
            if rate[s] > 0:
                for item in work[s]:
                    item[0] -= rate[s] * dt
        now = later
        for s in range(STAGES):
            finished = [item for item in work[s] if item[0] <= 1e-9]
            if finished:
                work[s] = [item for item in work[s] if item[0] > 1e-9]
                for _, task in sorted(finished, key=lambda item: item[1]):
                    pipe.complete(task, now)
    out = {'latency': pipe.latencies(), 'moves': pipe.moves, 'branches': dict(pipe.branches),
           'max_running': pipe.max_running, 'ticks': pipe.tick}
    if keep_trace:
        out['trace'] = pipe.trace
    return out
