"""Expose the unchanged ANS baselines through the common three-stage interface."""

from pathlib import Path
import sys

import numpy as np


SIMULATION = Path(__file__).resolve().parents[2] / 'simulation'
if str(SIMULATION) not in sys.path:
    sys.path.insert(0, str(SIMULATION))

from abc_service.frozen import catalog, module
from v5_simulation import make_controller as make_v5
from v6_simulation import make_controller as make_v6


class LegacyABC:
    def __init__(self, staff, uniforms, guard):
        self.policy = module().ABC_Causal207(catalog(), np.asarray(staff, dtype=float).copy(), uniforms)
        self.guard = guard

    def observe(self, t, effective_staff, flow, end_queue):
        # The frozen v0.1 decision consumes end queues through its history argument.
        pass

    def decide(self, t, queues, history, staff, current_arrival):
        if self.guard and (len(history) < 2 or not np.any((history[-1] > 10) & (history[-2] > 10))):
            return np.zeros(3), {'branch': 'gate_hold'}
        return self.policy.decide(t, queues, history, staff)


def make_controller(arm, environment, *, uniforms=None):
    if arm in ('v01_abc', 'v01_persistent'):
        if uniforms is None:
            raise ValueError('v0.1 requires a frozen draw sequence')
        return LegacyABC(np.full(3, environment.budget / 3), uniforms, guard=arm == 'v01_persistent')
    if arm == 'v6_full':
        return make_v6(arm, environment)
    return make_v5(arm, environment)
