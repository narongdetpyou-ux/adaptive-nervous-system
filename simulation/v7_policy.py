"""V6 Full with sustained backlog required for rate-based restraint."""

import numpy as np

from v5_regime import RegimeDetector
from v6_policy import V6Policy
from v6_restraint import RestraintMonitor


class BusyRateDetector(RegimeDetector):
    """Compare rates from adjacent intervals with backlog at both ends."""

    def __init__(self):
        super().__init__()
        self.previous_source = None
        self.previous_staff = np.zeros(3)
        self.previous_queue = np.zeros(3)

    def observe(self, source, staff, flow, queue):
        if source < 0:
            return
        comparable = (
            (self.previous_source == source - 1)
            & (self.previous_queue > 10)
            & (staff == self.previous_staff)
            & (queue > 10)
        )
        # A drained queue or a different allocation breaks the comparison.
        # Do not carry a rate across the interruption.
        self.last[~comparable] = np.nan
        super().observe(source, staff, flow, np.where(comparable, queue, 0))
        self.previous_source = source
        self.previous_staff = staff.copy()
        self.previous_queue = queue.copy()


class BusyRestraintMonitor(RestraintMonitor):
    def __init__(self, environment, dwell, memory):
        super().__init__(environment, dwell, memory)
        self.busy_rates = BusyRateDetector()

    def note_detector(self, _forecast_events):
        super().note_detector(self.busy_rates.events)


class V7Policy(V6Policy):
    """Use the V6 forecast and actuation, with a separate restraint signal."""

    def __init__(self, environment):
        super().__init__(environment, 'v6_full')
        self.variant = 'v7_busy_restraint'
        self.monitor = BusyRestraintMonitor(environment, self.config.dwell, self.config.restraint_memory)

    def observe(self, t, effective_staff, flow, end_queue):
        super().observe(t, effective_staff, flow, end_queue)
        self.monitor.busy_rates.observe(
            t - self.environment.sensor_lag,
            np.asarray(effective_staff, dtype=float),
            np.asarray(flow, dtype=float),
            np.asarray(end_queue, dtype=float),
        )
