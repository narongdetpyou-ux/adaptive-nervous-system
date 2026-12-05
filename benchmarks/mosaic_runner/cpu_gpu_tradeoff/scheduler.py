"""Paired CPU-first and guarded accelerator-feed policies."""

from collections import Counter, defaultdict, deque
import heapq

from workload import Parts
from replay import CPU_PHASES, GPU_PHASES, RESOURCE, Replay, Scenario

DOWNSTREAM = ('publish', 'download', 'gpu', 'upload')


class Dispatch(Replay):
    def __init__(self, base_protocol, freeze, parts: Parts, profile, candidate, outage=None):
        resource = freeze['service']
        scenario = Scenario(resource['render_speedup'], resource['bandwidth_mib_per_second'],
                            'tradeoff-trial', resource['host_mib'], resource['vram_mib'])
        super().__init__(base_protocol, scenario, 'ans-bounded', profile)
        self.parts = parts
        self.candidate = candidate
        self.params = freeze['candidate']
        self.thresholds = freeze['thresholds']
        self.outage = outage
        self.boundaries = deque(outage or ())
        self.published_tokens = Counter()
        self.observed_phases = defaultdict(list)
        self.encoder_available_starts = Counter()
        self.priority_preparations = 0
        self.fault_deferred_starts = 0
        self.fault_cpu_starts = 0
        self.fault_gpu_resumed = 0

    def choose(self, job, estimates):
        parent = self.parts.parents[job.id]
        if self.parts.eligible[parent] and self.can_use_gpu(job):
            return GPU_PHASES
        return CPU_PHASES

    def phase_times(self, seconds, job):
        times = super().phase_times(seconds, job)
        if self.candidate:
            cost = self.params['controller_seconds_per_dispatched_group']
            times['cpu'] += cost
            times['prepare'] += cost
        return times

    def enqueue(self, work):
        phase = work.phase
        self.ready[phase].append(work)
        self.ready[phase] = deque(sorted(
            self.ready[phase],
            key=lambda row: (row.estimated[phase] + .5 * row.job.arrival, row.job.id),
        ))

    def gpu_closed(self):
        return self.outage is not None and self.outage[0] <= self.now < self.outage[1]

    def available(self, phase, work):
        if self.gpu_closed() and phase in ('prepare', 'upload', 'gpu'):
            self.fault_deferred_starts += 1
            return False
        return super().available(phase, work)

    def estimated_remaining(self, work):
        elapsed = 0 if work.started is None else self.now - work.started
        return max(0.0, work.estimated[work.phase] - elapsed)

    def cpu_projection(self, waiting, extra_preparation=0.0):
        remaining = [
            self.estimated_remaining(active) for active in self.work
            if active.finished is None and active.started is not None and RESOURCE[active.phase] == 'cpu'
        ]
        remaining += [0.0] * (self.capacity['cpu_slots'] - len(remaining))
        heapq.heapify(remaining)
        if extra_preparation:
            heapq.heapreplace(remaining, remaining[0] + extra_preparation)
        ends = []
        for waiting_work in waiting:
            finish = remaining[0] + waiting_work.estimated['cpu']
            heapq.heapreplace(remaining, finish)
            ends.append(self.now + finish)
        return ends

    def gpu_runway(self):
        runway = sum(self.estimated_remaining(row) for row in self.work
                     if row.finished is None and row.started is not None and row.phase == 'gpu')
        runway += sum(row.estimated['gpu'] for row in self.ready['gpu'])
        return runway

    def can_borrow_cpu(self, feeder):
        if self.prep_active >= self.params['max_gpu_preparations_while_cpu_waits']:
            return False
        waiting = list(self.ready['cpu'])
        cpu_only = [
            index for index, row in enumerate(waiting)
            if not self.parts.eligible[self.parts.parents[row.job.id]]
        ]
        if not cpu_only:
            return True
        if any(self.now - waiting[i].job.arrival >= self.params['cpu_pressure_age_seconds'] for i in cpu_only):
            return False
        prep = feeder.estimated['prepare']
        if self.gpu_runway() >= prep + feeder.estimated['upload']:
            return False
        before = self.cpu_projection(waiting)
        with_prep = self.cpu_projection(waiting, prep)
        slack = self.params['cpu_deadline_safety_margin_seconds']
        for i in cpu_only:
            cutoff = waiting[i].job.arrival + self.thresholds['cpu_deadline_seconds'] - slack
            if with_prep[i] > cutoff:
                return False
            if with_prep[i] - before[i] > self.thresholds['max_cpu_p95_increase_seconds']:
                return False
        return True

    def start(self, phase, work):
        if phase in ('prepare', 'upload', 'gpu'):
            if self.gpu_closed():
                raise RuntimeError('Accelerator accepted work during outage')
            self.encoder_available_starts[phase] += 1
            if phase == 'gpu' and self.outage is not None and self.now >= self.outage[1]:
                self.fault_gpu_resumed += 1
        if phase == 'cpu' and self.gpu_closed() and not self.parts.eligible[self.parts.parents[work.job.id]]:
            self.fault_cpu_starts += 1
        super().start(phase, work)

    def finish(self, work):
        self.observed_phases[work.job.id].append(work.phase)
        super().finish(work)
        if work.finished is not None:
            self.published_tokens.update(self.parts.product_tokens[work.job.id])

    def dispatch(self, phase):
        queue = self.ready[phase]
        while queue and self.available(phase, queue[0]):
            self.start(phase, queue.popleft())

    def step(self):
        for phase in DOWNSTREAM:
            self.dispatch(phase)
        queue = self.ready['prepare']
        if (self.candidate and self.ready['cpu'] and queue
                and self.available('prepare', queue[0]) and self.can_borrow_cpu(queue[0])):
            self.priority_preparations += 1
            self.start('prepare', queue.popleft())
        self.dispatch('cpu')
        self.dispatch('prepare')

    def run(self):
        outstanding = deque(self.parts.jobs)
        while outstanding or self.events or self.boundaries:
            self.now = min(
                outstanding[0].arrival if outstanding else float('inf'),
                self.events[0][0] if self.events else float('inf'),
                self.boundaries[0] if self.boundaries else float('inf'),
            )
            while self.boundaries and self.boundaries[0] <= self.now:
                self.boundaries.popleft()
            while self.events and self.events[0][0] <= self.now:
                _, _, work = heapq.heappop(self.events)
                self.finish(work)
            while outstanding and outstanding[0].arrival <= self.now:
                self.submit(outstanding.popleft())
            self.step()

        if (len(self.work) != len(self.parts.jobs) or any(row.finished is None for row in self.work)
                or any(self.ready.values()) or any(self.resource_use.values())
                or any((self.host, self.vram, self.staged, self.staged_jobs, self.prep_active))):
            raise RuntimeError('Replay stopped with blocked work or leaked reservations')
        expected_tokens = Counter(token for group in self.parts.product_tokens.values() for token in group)
        if self.published_tokens != expected_tokens or any(count != 1 for count in expected_tokens.values()):
            raise RuntimeError('Lost, foreign or duplicate simulated output')
        if any(self.observed_phases[row.job.id] != list(row.phases) for row in self.work):
            raise RuntimeError('Incomplete or reordered execution phases')

        finished = {}
        began_dispatch = {}
        used_gpu = set()
        for row in self.work:
            parent = self.parts.parents[row.job.id]
            finished[parent] = max(finished.get(parent, 0.0), row.finished)
            began_dispatch[parent] = row.job.arrival
            if row.phases == GPU_PHASES:
                used_gpu.add(parent)
        return {
            'requests': {
                parent: {'seconds': end-began_dispatch[parent], 'gpu_eligible': self.parts.eligible[parent],
                         'gpu_used': parent in used_gpu}
                for parent, end in finished.items()
            },
            'cpu_seconds': self.total_cpu,
            'correct_simulated_products': len(expected_tokens),
            'peaks': dict(self.high),
            'priority_preparations': self.priority_preparations,
            'fault_deferred_starts': self.fault_deferred_starts,
            'cpu_only_starts_during_fault': self.fault_cpu_starts,
            'gpu_compute_starts_after_recovery': self.fault_gpu_resumed,
            'released': True,
        }
