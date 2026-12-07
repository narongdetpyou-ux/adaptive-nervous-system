"""Bounded dispatch for the Mosaic CUDA development runner."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
import math
import time

from cuda_background import DeviceError
from manifest import Request


@dataclass(frozen=True)
class Limits:
    cpu_slots: int
    cpu_reserved: int
    host_bytes: int
    cpu_reserved_bytes: int
    vram_bytes: int
    staging_bytes: int
    staging_groups: int
    waiting_requests: int
    wait_seconds: float
    retries: int
    recovery_seconds: float

    def __post_init__(self):
        integers = (self.cpu_slots, self.cpu_reserved, self.host_bytes, self.cpu_reserved_bytes,
                    self.vram_bytes, self.staging_bytes, self.staging_groups, self.waiting_requests,
                    self.retries)
        if any(type(n) is not int for n in integers):
            raise ValueError('Resource counts and byte limits must be integers')
        if not (0 < self.cpu_reserved < self.cpu_slots and
                0 < self.cpu_reserved_bytes < self.host_bytes and self.vram_bytes > 0 and
                0 < self.staging_bytes <= min(64 * 2**20, self.host_bytes // 4) and
                0 < self.staging_groups <= 8 and self.waiting_requests >= 0 and self.retries >= 0 and
                math.isfinite(self.wait_seconds) and self.wait_seconds > 0 and
                math.isfinite(self.recovery_seconds) and self.recovery_seconds > 0):
            raise ValueError('Invalid Mosaic launch limits')


@dataclass(frozen=True)
class Cost:
    host: int
    staging: int
    vram: int


class WorkCancelled(RuntimeError):
    """The caller cancelled work before it was published."""


class Reservations:
    """One dispatcher owns all mutations. A reservation covers the whole group."""

    def __init__(self, limits):
        self.limits = limits
        self.groups = {}
        self.used = Cost(0, 0, 0)
        self.paused = False

    def over(self, cost, *, observed_host=0, free_vram=None):
        limits = self.limits
        return tuple(reason for reason, over in (
            ('host', max(self.used.host + cost.host, observed_host + cost.host)
             > limits.host_bytes - limits.cpu_reserved_bytes),
            ('staging', self.used.staging + cost.staging > limits.staging_bytes),
            ('groups', len(self.groups) >= limits.staging_groups),
            ('vram', self.used.vram + cost.vram > limits.vram_bytes
             or (free_vram is not None and self.used.vram + cost.vram > free_vram)),
        ) if over)

    def oversized(self, cost):
        limits = self.limits
        return (cost.host > limits.host_bytes - limits.cpu_reserved_bytes
                or cost.staging > limits.staging_bytes or cost.vram > limits.vram_bytes)

    def hold(self, key, cost):
        assert key not in self.groups and not self.over(cost)
        self.groups[key] = cost
        self.used = Cost(self.used.host + cost.host, self.used.staging + cost.staging,
                         self.used.vram + cost.vram)

    def release(self, key):
        cost = self.groups.pop(key)
        self.used = Cost(self.used.host - cost.host, self.used.staging - cost.staging,
                         self.used.vram - cost.vram)
        return cost

    def below_resume(self):
        return (self.used.staging <= self.limits.staging_bytes * 7 // 10 and
                len(self.groups) <= self.limits.staging_groups * 7 // 10)

    def snapshot(self):
        return dict(host=self.used.host, staging=self.used.staging, vram=self.used.vram,
                    groups=len(self.groups))


@dataclass
class Ticket:
    request: Request
    eligible: bool
    costs: tuple[Cost, ...]
    index: int = 0
    retries: int = 0
    phase: str = 'waiting'
    ready_since: float = 0
    admitted: bool = False
    reserved: bool = False
    waiting_reason: tuple[str, ...] | None = None
    route: str | None = None
    products: list = field(default_factory=list)

    @property
    def id(self):
        return self.request.id

    @property
    def group(self):
        return self.request.products[self.index * 2:(self.index + 1) * 2]


class Dispatch:
    def __init__(self, limits, policy, work, *, clock=time.monotonic, sleep=time.sleep):
        if policy not in ('cpu-first', 'khamq'):
            raise ValueError(f'Unknown Mosaic policy: {policy}')
        self.limits = limits
        self.policy = policy
        self.work = work
        self.clock = clock
        self.sleep = sleep
        self.reservations = Reservations(limits)
        self.events = []
        self.results = {}
        self.active = []
        self.closed_until = 0
        self.gpu_closed = False
        self.free_bytes = None
        self.futures = {}
        self.origin = clock()

    def now(self):
        return self.clock() - self.origin

    def log(self, row, event, **details):
        if 'started_seconds' in details:
            details['started_seconds'] -= self.origin
        self.events.append(dict(id=row.id, group=row.index, at=self.now(), event=event, **details))

    def end(self, row, status, reason=None):
        self.release(row)
        self.active.remove(row)
        cleanup_error = self.work.discard(row)
        self.results[row.id] = dict(id=row.id, offered_seconds=row.request.at,
                                    gpu_eligible=row.eligible, route=row.route, cleanup_error=cleanup_error,
                                    finished_seconds=self.now(), status=status, reason=reason,
                                    products=row.products if status == 'published' else [])
        self.log(row, status, reason=reason)

    def release(self, row):
        if row.reserved:
            cost = self.reservations.release(row.id)
            row.reserved = False
            self.log(row, 'release', charge=asdict(cost), **self.reservations.snapshot())

    def close(self, row, error):
        self.gpu_closed = True
        self.free_bytes = None
        self.work.close_gpu()
        self.closed_until = self.now() + self.limits.recovery_seconds
        self.reservations.paused = True
        self.log(row, 'cuda_closed', reason=str(error))

    def check_device(self, row):
        if self.now() < self.closed_until:
            return None
        try:
            free = self.work.free_vram()
        except DeviceError as exc:
            self.close(row, exc)
            return None
        if self.gpu_closed:
            self.gpu_closed = False
            self.log(row, 'cuda_recovered')
        return free

    def outcome(self, future, row, phase):
        try:
            value = future.result()
        except WorkCancelled:
            self.end(row, 'cancelled')
            return
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            if phase == 'cuda' and isinstance(exc, DeviceError):
                self.close(row, exc)
                self.release(row)
                if row.retries < self.limits.retries:
                    row.retries += 1
                    row.phase = 'waiting'
                    self.log(row, 'retry', attempt=row.retries + 1)
                    return
            self.end(row, 'failed', str(exc))
            return
        if phase == 'prepare':
            row.phase = 'prepared'
            return
        if phase == 'publish':
            self.end(row, 'published')
            return
        self.release(row)
        row.products.extend(value)
        row.index += 1
        row.retries = 0
        row.phase = 'publish-ready' if row.index == len(row.costs) else 'waiting'
        row.ready_since = self.now()

    def start(self, pool, row, phase, operation):
        if not row.admitted:
            row.admitted = True
            self.log(row, 'admitted')
        row.phase = phase
        if phase in ('cpu', 'cuda'):
            row.route = phase
        self.log(row, 'start_' + phase, attempt=row.retries + 1)
        self.futures[pool.submit(operation, row, self.log)] = (row, phase)

    def place(self, cpu, gpu):
        phases = [phase for _, phase in self.futures.values()]
        cpu_used = sum(phase != 'cuda' for phase in phases)
        cpu_waiting = [r for r in self.active
                       if r.phase == 'publish-ready' or (not r.eligible and r.phase == 'waiting')]
        # CPU-only groups and publication always get first choice of CPU workers.
        for row in cpu_waiting[:self.limits.cpu_slots - cpu_used]:
            if row.phase == 'publish-ready':
                self.start(cpu, row, 'publish', self.work.publish)
            else:
                self.start(cpu, row, 'cpu', self.work.cpu)
            cpu_used += 1

        ready = [r for r in self.active if r.eligible and r.phase in ('waiting', 'prepared')]
        if not ready:
            return
        if 'cuda' not in phases:
            self.free_bytes = self.check_device(ready[0])
        free = self.free_bytes
        if free is None:
            return
        if 'cuda' not in phases:
            row = next((r for r in ready if r.phase == 'prepared'), None)
            if row is not None:
                need = row.costs[row.index]
                host_used = self.work.host_bytes()
                if free >= need.vram and host_used < self.limits.host_bytes:
                    self.log(row, 'before_cuda', host_used_bytes=host_used, free_vram_bytes=free)
                    self.start(gpu, row, 'cuda', self.work.cuda)
                elif row.waiting_reason != ('launch_headroom',):
                    row.waiting_reason = ('launch_headroom',)
                    self.log(row, 'deferred', reasons=['launch_headroom'])

        if cpu_used >= self.limits.cpu_slots - self.limits.cpu_reserved:
            return
        if self.policy == 'cpu-first' and cpu_waiting:
            return
        # Only borrow when the GPU is idle or about to consume its only prepared
        # group, and protect older accepted work before considering a smaller fit.
        if self.policy == 'khamq' and cpu_waiting and (
                any(phase == 'cuda' for _, phase in self.futures.values()) or self.reservations.groups):
            return
        reserved = self.reservations
        if reserved.paused and not reserved.below_resume():
            return

        for row in ready:
            if row.phase != 'waiting':
                continue
            need = row.costs[row.index]
            host_used = self.work.host_bytes()
            reasons = reserved.over(need, observed_host=host_used, free_vram=free)
            if reasons:
                if reasons != row.waiting_reason:
                    row.waiting_reason = reasons
                    self.log(row, 'deferred', reasons=reasons)
                if self.policy == 'cpu-first' or self.now() - row.ready_since >= self.limits.wait_seconds / 2:
                    reserved.paused = True
                    return
                continue
            if reserved.paused:
                reserved.paused = False
                self.log(row, 'intake_resumed')
            reserved.hold(row.id, need)
            row.reserved = True
            self.log(row, 'reserve', charge=asdict(need), host_used_bytes=host_used,
                     free_vram_bytes=free, **reserved.snapshot())
            if (reserved.used.staging == self.limits.staging_bytes
                    or len(reserved.groups) == self.limits.staging_groups
                    or reserved.used.vram == self.limits.vram_bytes
                    or reserved.used.host == self.limits.host_bytes - self.limits.cpu_reserved_bytes):
                reserved.paused = True
                self.log(row, 'intake_paused')
            self.start(cpu, row, 'prepare', self.work.prepare)
            return
        if any(row.phase == 'waiting' for row in ready):
            reserved.paused = True

    def expire(self):
        running = {row.id for row, _ in self.futures.values()}
        for row in tuple(self.active):
            if row.id in running:
                continue
            if self.work.cancelled(row):
                self.end(row, 'cancelled')
            elif row.phase != 'publish-ready' and self.now() - row.ready_since >= self.limits.wait_seconds:
                self.end(row, 'timed_out', 'waiting for a worker or resource')

    def run(self, tickets):
        remaining = iter(tickets)
        row = next(remaining, None)
        limits = self.limits
        with ThreadPoolExecutor(limits.cpu_slots) as cpu, ThreadPoolExecutor(1) as gpu:
            while row is not None or self.active:
                for future, (active_row, phase) in tuple(self.futures.items()):
                    if future.done():
                        del self.futures[future]
                        self.outcome(future, active_row, phase)
                self.expire()
                while row is not None and row.request.at <= self.now():
                    self.log(row, 'offered', eligible=row.eligible)
                    self.active.append(row)
                    row.ready_since = row.request.at
                    if row.eligible and any(map(self.reservations.oversized, row.costs)):
                        self.end(row, 'rejected', 'group exceeds budget')
                    elif self.work.cancelled(row):
                        self.end(row, 'cancelled')
                    else:
                        self.place(cpu, gpu)
                        waiting = sum(r.phase == 'waiting' and not r.admitted for r in self.active)
                        if not row.admitted and waiting > limits.waiting_requests:
                            self.end(row, 'rejected', 'intake full')
                    row = next(remaining, None)
                self.place(cpu, gpu)
                if row is not None or self.active:
                    delay = 0.005 if self.active else max(0., row.request.at - self.now())
                    self.sleep(delay)
        assert not self.reservations.groups and self.reservations.used == Cost(0, 0, 0)
        return self.results, self.events
