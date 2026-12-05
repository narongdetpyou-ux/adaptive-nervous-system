"""Heterogeneous, event-driven replay using observed CPU and assumed GPU service."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import heapq
from itertools import count, product
from statistics import median

MIB = 1024 ** 2
CPU_PHASES = ('cpu',)
GPU_PHASES = ('prepare', 'upload', 'gpu', 'download', 'publish')
RESOURCE = {
    'cpu': 'cpu', 'prepare': 'cpu', 'publish': 'cpu',
    'upload': 'transfer', 'download': 'transfer', 'gpu': 'gpu',
}
DISPATCH_ORDER = ('publish', 'download', 'gpu', 'upload', 'cpu', 'prepare')


@dataclass(frozen=True)
class Payload:
    products: int
    input_bytes: int
    output_bytes: int
    cpu_ram: int
    prep_scratch: int
    normalization_bytes: int
    mosaic_cost: float

    @property
    def vram(self):
        return self.input_bytes + self.output_bytes


@dataclass(frozen=True)
class Job:
    id: str
    arrival: float
    cpu_service: float
    payload: Payload


@dataclass
class Work:
    job: Job
    phases: tuple[str, ...]
    estimated: dict[str, float]
    durations: dict[str, float]
    index: int = 0
    started: float | None = None
    finished: float | None = None
    host: int = 0
    staged: int = 0
    vram: int = 0

    @property
    def phase(self):
        return self.phases[self.index]


@dataclass(frozen=True)
class Scenario:
    render_speedup: int
    bandwidth_mib_per_second: int
    memory: str
    host_mib: int
    vram_mib: int

    @property
    def key(self):
        return f'{self.memory}-{self.render_speedup}x-{self.bandwidth_mib_per_second}MiBs'


def assumptions(protocol):
    matrix = protocol['matrix']
    return [
        Scenario(speed, bandwidth, memory['name'], memory['host_mib'], memory['vram_mib'])
        for speed, bandwidth, memory in product(
            matrix['render_speedup'], matrix['bandwidth_mib_per_second'], matrix['memory'],
        )
    ]


def decode(block):
    products = {}
    for key, (side, frames, file_bytes) in block['products'].items():
        pixels = side ** 2
        priority_cost = (0.45 + (side / 640) ** 1.4) * frames / 6
        products[key] = (pixels * frames * 4, pixels * 16, file_bytes, priority_cost)
    jobs = []
    for job_id, arrival, first, finished, names in block['jobs']:
        parts = [products[name] for name in names]
        staged = sum(part[0] for part in parts)
        outputs = sum(part[1] for part in parts)
        scratch = max(part[2] for part in parts)
        peak_cpu = max(sum(part[:3]) for part in parts) + outputs
        payload = Payload(
            len(parts), staged, outputs, peak_cpu, scratch,
            sum(sum(part[:3]) for part in parts), sum(part[3] for part in parts),
        )
        jobs.append(Job(job_id, arrival, finished - first, payload))
    return jobs


def train(blocks, held_out):
    sample = [job for block_id, jobs in blocks.items() if block_id != held_out for job in jobs]
    bands = defaultdict(list)
    rates = []
    for job in sample:
        size = job.payload.normalization_bytes
        rate = job.cpu_service / size
        bands[size.bit_length()].append(rate)
        rates.append(rate)
    return median(job.cpu_service for job in sample), median(rates), {
        band: median(values) for band, values in bands.items() if len(values) >= 5
    }


class Replay:
    def __init__(self, protocol, scenario, policy, profile):
        self.policy = policy
        self.profile = profile
        self.scenario = scenario
        self.capacity = protocol['resources']
        self.timing = protocol['phases']
        self.priority = protocol['mosaic_priority']
        self.host_cap = scenario.host_mib * MIB
        self.vram_cap = scenario.vram_mib * MIB
        self.cpu_reserved = self.capacity['cpu_reserved_mib'] * MIB
        self.bounded = policy == 'ans-bounded'
        self.buffer_jobs = protocol['staging']['max_jobs']
        self.buffer_cap = self.host_cap * protocol['staging']['host_percent'] // 100
        resume = protocol['staging']['resume_percent']
        self.resume_jobs = self.buffer_jobs * resume // 100
        self.resume_bytes = self.buffer_cap * resume // 100
        self.now = 0.0
        self.ready = {phase: deque() for phase in RESOURCE}
        self.events = []
        self.sequence = count()
        self.work = []
        self.resource_use = Counter()
        self.prep_active = 0
        self.host = self.vram = self.staged = self.staged_jobs = 0
        self.paused = False
        self.high = Counter()
        self.gate_waits = 0
        self.initial_cpu_while_paused = 0
        self.total_cpu = 0.0

    def phase_times(self, cpu_seconds, job):
        payload = job.payload
        bandwidth = self.scenario.bandwidth_mib_per_second * MIB
        startup = payload.products * self.timing['transfer_overhead_per_product_seconds']
        return {
            'cpu': cpu_seconds,
            'prepare': cpu_seconds * self.timing['cpu_prepare_fraction'],
            'gpu': cpu_seconds * self.timing['gpu_fraction'] / self.scenario.render_speedup,
            'publish': cpu_seconds * self.timing['cpu_publish_fraction'],
            'upload': startup + payload.input_bytes / bandwidth,
            'download': startup + payload.output_bytes / bandwidth,
        }

    def predict(self, job):
        fixed, typical_rate, bands = self.profile
        if self.policy in ('eft-normalized', 'mosaic-priority', 'ans-bounded'):
            size = job.payload.normalization_bytes
            return self.phase_times(bands.get(size.bit_length(), typical_rate) * size, job)
        return self.phase_times(fixed, job)

    def can_use_gpu(self, job):
        p = job.payload
        return (
            p.vram <= self.vram_cap
            and p.vram + p.prep_scratch <= self.host_cap - self.cpu_reserved
            and (not self.bounded or p.input_bytes <= self.buffer_cap)
        )

    def choose(self, job, new):
        if not self.can_use_gpu(job):
            return CPU_PHASES
        if self.policy == 'static':
            return GPU_PHASES if job.payload.products >= 4 else CPU_PHASES

        backlog = Counter()
        for work in self.work:
            if work.finished is not None:
                continue
            for index in range(work.index, len(work.phases)):
                phase = work.phases[index]
                predicted = work.estimated[phase]
                if index == work.index and work.started is not None:
                    predicted = max(0.0, predicted - (self.now - work.started))
                backlog[RESOURCE[phase]] += predicted
        cpu_backlog = backlog['cpu'] / self.capacity['cpu_slots']
        cpu_finish = cpu_backlog + new['cpu']
        gpu_finish = max(cpu_backlog, backlog['gpu'] / self.capacity['gpu_slots'],
                         backlog['transfer'] / self.capacity['transfer_slots'])
        gpu_finish += sum(new[phase] for phase in GPU_PHASES)
        return GPU_PHASES if gpu_finish < cpu_finish else CPU_PHASES

    def submit(self, job):
        if job.payload.cpu_ram > self.host_cap:
            raise ValueError(f'CPU request {job.id} cannot fit in this host')
        estimate = self.predict(job)
        phases = self.choose(job, estimate)
        work = Work(job, phases, estimate, self.phase_times(job.cpu_service, job))
        self.work.append(work)
        self.enqueue(work)

    def enqueue(self, work):
        queue = self.ready[work.phase]
        queue.append(work)
        if self.policy == 'mosaic-priority':
            window = self.priority['arrival_window_seconds']
            age = self.priority['age_factor']
            self.ready[work.phase] = deque(sorted(queue, key=lambda item: (
                int(item.job.arrival // window),
                round(item.job.payload.mosaic_cost + age * item.job.arrival, 6),
                item.job.id,
            )))

    def resume_if_drained(self):
        if self.staged <= self.resume_bytes and self.staged_jobs <= self.resume_jobs:
            self.paused = False

    def stage_available(self, size):
        if not self.bounded:
            return True
        if self.paused:
            return False
        next_jobs = self.staged_jobs + 1
        next_bytes = self.staged + size
        if next_jobs > self.buffer_jobs or next_bytes > self.buffer_cap:
            self.paused = self.staged > self.resume_bytes or self.staged_jobs > self.resume_jobs
            return False
        return True

    def available(self, phase, work):
        resource = RESOURCE[phase]
        if self.resource_use[resource] == self.capacity[f'{resource}_slots']:
            return False
        p = work.job.payload
        if phase == 'cpu':
            return self.host + p.cpu_ram <= self.host_cap
        if phase == 'prepare':
            if self.prep_active >= self.capacity['cpu_slots'] - self.capacity['cpu_reserved_slots']:
                return False
            if not self.stage_available(p.input_bytes):
                self.gate_waits += 1
                return False
            return self.host + p.vram + p.prep_scratch <= self.host_cap - self.cpu_reserved
        if phase == 'upload':
            return self.vram + p.vram <= self.vram_cap
        return True

    def move(self, work, *, host=0, vram=0, staged=0):
        was_staged = work.staged > 0
        work.host += host
        work.vram += vram
        work.staged += staged
        self.host += host
        self.vram += vram
        self.staged += staged
        self.staged_jobs += int(work.staged > 0) - int(was_staged)
        if min(work.host, work.vram, work.staged, self.staged_jobs) < 0:
            raise RuntimeError('Reservation underflow')
        if not (0 <= self.host <= self.host_cap and 0 <= self.vram <= self.vram_cap):
            raise RuntimeError('Host or VRAM budget exceeded')
        if self.bounded and (self.staged > self.buffer_cap or self.staged_jobs > self.buffer_jobs):
            raise RuntimeError('Staging cap exceeded')
        self.high['host_bytes'] = max(self.high['host_bytes'], self.host)
        self.high['vram_bytes'] = max(self.high['vram_bytes'], self.vram)
        self.high['staged_bytes'] = max(self.high['staged_bytes'], self.staged)
        self.high['staged_jobs'] = max(self.high['staged_jobs'], self.staged_jobs)

    def start(self, phase, work):
        p = work.job.payload
        if phase == 'cpu':
            self.initial_cpu_while_paused += int(self.paused)
            self.move(work, host=p.cpu_ram)
        elif phase == 'prepare':
            self.prep_active += 1
            self.move(work, host=p.vram + p.prep_scratch, staged=p.input_bytes)
            if self.bounded and (self.staged == self.buffer_cap or self.staged_jobs == self.buffer_jobs):
                self.paused = True
        elif phase == 'upload':
            self.move(work, vram=p.vram)
        resource = RESOURCE[phase]
        self.resource_use[resource] += 1
        duration = work.durations[phase]
        if resource == 'cpu':
            self.total_cpu += duration
        work.started = self.now
        heapq.heappush(self.events, (self.now + duration, next(self.sequence), work))

    def finish(self, work):
        phase = work.phase
        self.resource_use[RESOURCE[phase]] -= 1
        work.started = None
        if phase == 'prepare':
            self.prep_active -= 1
            self.move(work, host=-work.job.payload.prep_scratch)
        elif phase == 'upload':
            self.move(work, host=-work.staged, staged=-work.staged)
            self.resume_if_drained()
        elif phase == 'download':
            self.move(work, vram=-work.vram)
        elif phase in ('cpu', 'publish'):
            self.move(work, host=-work.host)
        work.index += 1
        if work.index == len(work.phases):
            work.finished = self.now
            if any((work.host, work.vram, work.staged)):
                raise RuntimeError('A completed request still owns memory')
        else:
            self.enqueue(work)

    def run(self, jobs):
        outstanding = deque(jobs)
        while outstanding or self.events:
            self.now = min(outstanding[0].arrival if outstanding else float('inf'),
                           self.events[0][0] if self.events else float('inf'))
            while self.events and self.events[0][0] <= self.now:
                _, _, work = heapq.heappop(self.events)
                self.finish(work)
            while outstanding and outstanding[0].arrival <= self.now:
                self.submit(outstanding.popleft())
            for phase in DISPATCH_ORDER:
                queue = self.ready[phase]
                while queue and self.available(phase, queue[0]):
                    self.start(phase, queue.popleft())
        if (len(self.work) != len(jobs) or any(row.finished is None for row in self.work)
                or any(self.ready.values()) or any(self.resource_use.values())
                or any((self.host, self.vram, self.staged, self.staged_jobs, self.prep_active))):
            raise RuntimeError('Replay stopped with blocked work or leaked reservations')
        return {
            'seconds': [row.finished - row.job.arrival for row in self.work],
            'cpu_seconds': self.total_cpu,
            'products': sum(row.job.payload.products for row in self.work),
            'gpu_requests': sum(row.phases == GPU_PHASES for row in self.work),
            'peaks': dict(self.high),
            'gpu_prep_wait_checks': self.gate_waits,
            'cpu_dispatched_while_paused': self.initial_cpu_while_paused,
        }
