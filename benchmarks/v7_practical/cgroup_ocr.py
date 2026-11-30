"""Run OCR page stages with actual, read-back Linux cgroup v2 CPU allocations."""

from itertools import accumulate
import os
from pathlib import Path
import subprocess
import sys

import numpy as np

from probe_cpu_quota import PERIOD_US, read_stats


CPU_COUNT = 4
LAUNCH = """
import os
from pathlib import Path
import sys
Path(sys.argv[1], 'cgroup.procs').write_text(str(os.getpid()))
os.execvp(sys.argv[2], sys.argv[2:])
"""


def quotas_for_staff(staff, environment):
    staff = np.asarray(staff, dtype=float)
    if (staff.shape != (3,) or not np.isfinite(staff).all()
            or not np.isclose(staff.sum(), environment.budget, rtol=0, atol=1e-6)
            or (staff < environment.minimum_staff).any()):
        raise ValueError('Invalid committed staff')
    boundaries = [round(x * CPU_COUNT * PERIOD_US / environment.budget) for x in accumulate(staff)]
    return [b - a for a, b in zip([0, *boundaries[:-1]], boundaries, strict=True)]


class StageGroups:
    def __init__(self, parent, shared):
        self.shared = shared
        self.groups = [parent / f'stage-{i}' for i in range(1 if shared else 3)]
        for group in self.groups:
            group.mkdir()
        self.quotas = None

    def apply(self, quotas):
        if self.shared:
            raise ValueError('Shared FIFO has one four-CPU group')
        self._apply(quotas)

    def initialize(self, quotas):
        self._apply([CPU_COUNT * PERIOD_US] if self.shared else quotas)

    def _apply(self, quotas):
        if len(quotas) != len(self.groups) or sum(quotas) != CPU_COUNT * PERIOD_US or min(quotas) < 1000:
            raise ValueError(f'Invalid CPU quotas: {quotas}')
        indices = list(range(len(quotas)))
        if self.quotas is not None:
            # Free allocations before growing any group, so partial transitions stay within budget.
            indices.sort(key=lambda i: quotas[i] - self.quotas[i])
        for i in indices:
            if self.quotas is None or quotas[i] != self.quotas[i]:
                path = self.groups[i] / 'cpu.max'
                path.write_text(f'{quotas[i]} {PERIOD_US}')
        for group, quota in zip(self.groups, quotas, strict=True):
            if (group / 'cpu.max').read_text().split() != [str(quota), str(PERIOD_US)]:
                raise RuntimeError(f'Quota readback failed for {group}')
        self.quotas = list(quotas)

    def snapshot(self, tick, at):
        stats = [read_stats(group) for group in self.groups]
        return {
            'tick': tick, 'at': at, 'read_back_us': self.quotas.copy(),
            'usage_ns': [row['usage_usec'] * 1000 for row in stats],
            'throttled': [[row['nr_throttled'], row['throttled_usec'] * 1000] for row in stats],
        }

    def launch(self, stage, command, workspace, log):
        group = self.groups[0 if self.shared else stage]
        return subprocess.Popen(
            [sys.executable, '-c', LAUNCH, str(group), *command],
            cwd=workspace, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )

    def capacity(self, stage):
        return (self.quotas[stage] + PERIOD_US - 1) // PERIOD_US

    def close(self):
        for group in self.groups:
            group.rmdir()
