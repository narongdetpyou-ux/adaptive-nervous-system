"""Issue #59. Apply a veto only after full's admission probe and eligibility check."""

from khamq_mosaic_policies import FullPolicy


class RecordedFull(FullPolicy):
    """Record eligibility separately from preparations that actually start."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.permissions = []
        self.protected = set()
        self.pending = None
        self.start_count = 0

    def can_lend_cpu(self, feeder):
        original = super().can_lend_cpu(feeder)
        head = self.ordered('cpu')[0].job.id
        veto = original and head in self.protected
        decision = {'at_s': self.now, 'index': self.start_count, 'head': head, 'feeder': feeder.job.id,
                    'full_would_allow': original, 'started': False,
                    'reason': 'full_denied' if not original else 'repeat_denied' if veto else 'full_allowed'}
        self.permissions.append(decision)
        if original and not veto:
            self.pending = decision
        return original and not veto

    def protect_after_start(self, decision):
        return False

    def start(self, phase, work):
        super().start(phase, work)
        if self.pending is not None:
            if phase != 'prepare' or work.job.id != self.pending['feeder']:
                raise RuntimeError('Priority grant did not start the selected preparation')
            self.pending['started'] = True
            if self.protect_after_start(self.pending):
                self.protected.add(self.pending['head'])
            self.pending = None
        if phase == 'cpu':
            self.protected.discard(work.job.id)
        self.start_count += 1


class NoRepeat(RecordedFull):
    """Use only the identity of the CPU group still waiting after a priority start."""

    def protect_after_start(self, decision):
        return True


class Anchored(RecordedFull):
    """Diagnostic only. Allow the original overtake even when it was itself a repeat."""

    def __init__(self, *args, anchor, **kwargs):
        super().__init__(*args, **kwargs)
        self.anchor = anchor
        self.matched = False

    def protect_after_start(self, decision):
        if decision['index'] != self.anchor['index']:
            return False
        if any(decision[key] != self.anchor[key] for key in ('at_s', 'head', 'feeder')):
            raise RuntimeError('Original full decision does not match #58')
        self.matched = True
        return True
