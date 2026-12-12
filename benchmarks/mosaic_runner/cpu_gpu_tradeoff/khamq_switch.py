"""One scheduling decision at a time, under the original #47 upper bound."""

from dataclasses import dataclass
from itertools import product

from khamq_mosaic_policies import FullPolicy
from scheduler import RESOURCE


@dataclass(frozen=True)
class Limits:
    preparations: int
    max_delay_s: float
    stop_age_s: float


CONFIGS = {f'p{count}-d{delay:.2f}-a{age:.2f}': Limits(count, delay, age)
           for count, delay, age in product((1, 2), (0.50, 1.00), (0.65, 3.00))}


class Switch(FullPolicy):
    """Keep dispatch, including the potentially stateful admission probe, intact."""

    def __init__(self, *args, config, **kwargs):
        super().__init__(*args, **kwargs)
        self.limits = CONFIGS[config]
        self.decisions = []
        self.permission = False

    def reason(self, feeder):
        # Apply the narrower cap here, after FullPolicy.step's reservation probe.
        if self.prep_active >= self.limits.preparations:
            return 'prep_limit'
        prep = feeder.estimated['prepare']
        if self.gpu_runway() >= self.runway_multiple * (prep + feeder.estimated['upload']):
            return 'gpu_has_work'
        waiting = self.ordered('cpu')
        if any(self.now - work.job.arrival >= self.limits.stop_age_s for work in waiting):
            return 'cpu_wait_age'

        deadline = self.thresholds['cpu_deadline_seconds'] - self.cpu_deadline_margin
        for work in self.work:
            if work.finished is not None or work.started is None or RESOURCE[work.phase] != 'cpu':
                continue
            # A slot still occupied beyond its estimate cannot be counted as free.
            remaining = self.estimated_remaining(work)
            if remaining <= 0:
                return 'expired_slot_estimate'
            if (work.phase == 'cpu' and not self.parts.eligible[self.parts.parents[work.job.id]]
                    and self.now + remaining > work.job.arrival + deadline):
                return 'active_cpu_margin'

        before = self.cpu_projection(waiting)
        after = self.cpu_projection(waiting, prep)
        for work, end, projected in zip(waiting, before, after, strict=True):
            if projected - end > self.limits.max_delay_s:
                return 'projected_cpu_delay'
            if projected > work.job.arrival + deadline:
                return 'waiting_cpu_margin'
        return 'gpu_needs_work_with_slack'

    def can_lend_cpu(self, feeder):
        # Audit #47 on the same observed state, before committing a reservation.
        self.full_permission = super().can_lend_cpu(feeder)
        self.decision_reason = self.reason(feeder)
        self.feeder = feeder.job.id
        if self.decision_reason == 'gpu_needs_work_with_slack' and not self.full_permission:
            raise RuntimeError('Priority decision exceeded the frozen upper bound')
        return self.decision_reason == 'gpu_needs_work_with_slack'

    def step(self):
        # Exactly one priority opportunity per event. Opening never grants a
        # later reservation, and closing never interrupts work already started.
        active, started = self.prep_active, self.priority_preparations
        contention = bool(self.ready['cpu'] and self.ready['prepare'])
        self.feeder = self.full_permission = None
        self.decision_reason = ('no_contention' if not contention else
                                'prep_limit' if active >= self.max_prep_while_cpu_waits else
                                'gpu_closed' if self.gpu_closed() else 'reservation_unavailable')
        super().step()
        allowed = self.priority_preparations > started
        if contention or self.permission or not self.decisions:
            self.decisions.append({
                'at_s': self.now, 'allowed': allowed, 'reason': self.decision_reason,
                'group': self.feeder, 'full_would_allow': self.full_permission,
                'active_preparations_before': active,
                'priority_starts_before': started,
            })
        self.permission = allowed
