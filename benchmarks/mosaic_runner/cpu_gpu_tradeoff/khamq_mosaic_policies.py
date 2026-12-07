"""Observe the pinned schedulers and disable only the priority permission."""

from buffer_gate_policy import BufferGatePolicy
from scheduler import Dispatch
from replay import GPU_PHASES, MIB


class PhaseTiming:
    def __init__(self, protocol, freeze, parts, profile, *args, staging_mib, **kwargs):
        super().__init__(protocol, freeze, parts, profile, *args, **kwargs)
        self.buffer_cap = staging_mib * MIB
        self.resume_bytes = self.buffer_cap * protocol['staging']['resume_percent'] // 100
        self.ready_since = {}
        self.waits = {job.id: {} for job in parts.jobs}

    def enqueue(self, work):
        self.ready_since[work.job.id, work.phase] = self.now
        super().enqueue(work)

    def start(self, phase, work):
        job_id = work.job.id
        self.waits[job_id][phase] = self.now - self.ready_since.pop((job_id, phase))
        super().start(phase, work)

    def group_results(self):
        return {
            work.job.id: {
                'request': self.parts.parents[work.job.id],
                'route': 'gpu' if work.phases == GPU_PHASES else 'cpu',
                'phase_wait_s': self.waits[work.job.id],
            }
            for work in self.work
        }


class CpuFirst(PhaseTiming, Dispatch):
    def __init__(self, protocol, freeze, parts, profile, outage, *, staging_mib):
        super().__init__(protocol, freeze, parts, profile, False, outage, staging_mib=staging_mib)


class FullPolicy(PhaseTiming, BufferGatePolicy):
    pass


class NoPriority(FullPolicy):
    def can_lend_cpu(self, feeder):
        # Keep the frozen priority precheck and its admission effects.
        return False
