"""Allocate the next shared OCR worker using unfinished CPU demand."""


# Rounded per-page CPU costs from the independent 16-page development reference.
INITIAL_CPU_SECONDS = (2.0, 5.0, 4.0)
PRIOR_PAGES = 4


class RemainingWorkPolicy:
    def __init__(self, pages):
        self.pages = pages
        self.completed = [0] * len(INITIAL_CPU_SECONDS)
        self.cpu_seconds = [0.0] * len(INITIAL_CPU_SECONDS)

    def observe(self, stage, seconds):
        self.completed[stage] += 1
        self.cpu_seconds[stage] += seconds

    def select(self, ready, running):
        def priority(stage):
            cost = (self.cpu_seconds[stage] + PRIOR_PAGES * INITIAL_CPU_SECONDS[stage]) / (
                self.completed[stage] + PRIOR_PAGES)
            remaining = self.pages - self.completed[stage]
            return remaining * cost / (running[stage] + 1), stage

        return max((stage for stage, queue in enumerate(ready) if queue), key=priority, default=None)
