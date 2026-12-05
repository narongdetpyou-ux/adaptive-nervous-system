"""Feed the bounded GPU queue when projected CPU service has room."""

from scheduler import DOWNSTREAM, RESOURCE, Dispatch


class BufferGatePolicy(Dispatch):
    """Use fit-aware dispatch and lend CPU capacity before the GPU goes idle."""

    max_prep_while_cpu_waits = 2
    max_projected_cpu_delay = 1.0
    cpu_deadline_margin = 1.0
    max_cpu_wait_age = 3.0
    runway_multiple = 0.75

    def __init__(self, base_protocol, freeze, parts, profile, outage=None):
        super().__init__(base_protocol, freeze, parts, profile, True, outage)

    def enqueue(self, work):
        self.ready[work.phase].append(work)

    def ordered(self, phase):
        def priority(work):
            arrival = work.job.arrival
            estimate = work.estimated[phase]
            if phase in ('cpu', 'upload', 'gpu'):
                return arrival, -estimate, work.job.id
            return estimate + 0.5 * arrival, 0, work.job.id

        return sorted(self.ready[phase], key=priority)

    def fits_buffer(self, phase, work):
        """Inspect a reservation without changing the existing pause latch."""
        if self.gpu_closed():
            return False
        resource = RESOURCE[phase]
        if self.resource_use[resource] >= self.capacity[f'{resource}_slots']:
            return False

        payload = work.job.payload
        if phase == 'upload':
            return self.vram + payload.vram <= self.vram_cap
        return (
            not self.paused
            and self.prep_active < self.capacity['cpu_slots'] - self.capacity['cpu_reserved_slots']
            and self.host + payload.vram + payload.prep_scratch <= self.host_cap - self.cpu_reserved
            and self.staged + payload.input_bytes <= self.buffer_cap
            and self.staged_jobs + 1 <= self.buffer_jobs
        )

    def select(self, phase):
        waiting = self.ordered(phase)
        if not waiting:
            return None
        if phase in ('prepare', 'upload'):
            # Pick a feasible reservation first. If none fit, offer the first
            # request so the original admission check handles pause and accounting.
            chosen = next((work for work in waiting if self.fits_buffer(phase, work)), waiting[0])
        else:
            chosen = waiting[0]
        return chosen if self.available(phase, chosen) else None

    def start_selected(self, phase, work):
        self.ready[phase].remove(work)
        self.start(phase, work)

    def dispatch(self, phase):
        while (work := self.select(phase)) is not None:
            self.start_selected(phase, work)

    def can_lend_cpu(self, feeder):
        prep = feeder.estimated['prepare']
        if self.gpu_runway() >= self.runway_multiple * (prep + feeder.estimated['upload']):
            return False
        waiting = self.ordered('cpu')
        if any(self.now - work.job.arrival >= self.max_cpu_wait_age for work in waiting):
            return False

        before = self.cpu_projection(waiting)
        after = self.cpu_projection(waiting, prep)
        deadline = self.thresholds['cpu_deadline_seconds'] - self.cpu_deadline_margin
        return all(
            with_prep - without_prep <= self.max_projected_cpu_delay + 1e-9
            and with_prep <= work.job.arrival + deadline
            for work, without_prep, with_prep in zip(waiting, before, after, strict=True)
        )

    def step(self):
        for phase in DOWNSTREAM:
            self.dispatch(phase)
        if self.ready['cpu'] and self.prep_active < self.max_prep_while_cpu_waits:
            feeder = self.select('prepare')
            if feeder is not None and self.can_lend_cpu(feeder):
                self.priority_preparations += 1
                self.start_selected('prepare', feeder)
        self.dispatch('cpu')
        self.dispatch('prepare')
