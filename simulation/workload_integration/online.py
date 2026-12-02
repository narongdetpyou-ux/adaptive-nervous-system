"""Prequential forecasts with seasonal and short-memory experts."""

from collections import defaultdict, deque
from datetime import datetime
import math

import numpy as np


PRESETS = (
    ("short_12h", 12, False, 0.),
    ("balanced_48h", 48, False, 0.),
    ("slow_120h", 120, False, 0.),
    ("balanced_volume_48h", 48, True, 0.),
    ("short_with_calendar_guard", 12, False, .50),
    ("short_with_strong_calendar_guard", 12, False, 1.),
)


def avg(rows, width):
    return np.mean(rows[-width:], axis=0) if len(rows) else np.zeros(2)


class Adaptive:
    def __init__(self, half_life, volume_calibration=False, calendar_guard=0.):
        self.decay = 2 ** (-1 / half_life)
        self.calibrate = volume_calibration
        self.calendar_guard = calendar_guard
        self.mix_loss = np.full(4, 1.)
        self.actual = deque(maxlen=168)
        self.weekly_outputs = deque(maxlen=168)
        self.predicted = deque(maxlen=168)
        self.week = defaultdict(lambda: deque(maxlen=8))
        self.hour_group = defaultdict(lambda: deque(maxlen=10))
        self.pending = None

    def forecast(self, clock: datetime):
        if self.pending is not None:
            raise RuntimeError("Observe the previous hour before issuing another forecast")
        recent = np.asarray(self.actual, dtype=float).reshape(-1, 2)
        weekday, hour = clock.weekday(), clock.hour
        slot = self.week[weekday, hour]
        by_hour = self.hour_group[weekday >= 5, hour]
        weekly = np.mean(slot, axis=0) if slot else np.zeros(2)
        last = recent[-1] if len(recent) else np.zeros(2)
        short = .65 * last + .25 * avg(recent, 3) + .10 * avg(recent, 8)
        day = (np.average(by_hour, axis=0, weights=.72 ** np.arange(len(by_hour)-1, -1, -1))
               if by_hour else short)
        observed_volume = float(recent[-24:].sum())
        expected_volume = float(np.sum(list(self.weekly_outputs)[-24:]))
        low_support = len(recent) < 168 or int(np.count_nonzero(recent.sum(axis=1))) < 8
        level_change = (len(recent) >= 24 and
                        abs(observed_volume - expected_volume) > max(12., .75 * expected_volume))
        factor = np.clip(((observed_volume + 5) / (expected_volume + 5)) ** .75, .3, 4.)
        scaled = np.maximum(weekly * factor, .20 * day) if observed_volume else weekly * factor
        experts = np.stack((weekly, day, short, scaled))
        scale = max(.45, .23 * float(avg(recent, 24).sum()))
        logits = -(self.mix_loss - np.min(self.mix_loss)) / scale
        weights = np.exp(np.maximum(logits, -30))
        if low_support or level_change:
            weights[0] *= .12
        if low_support and not by_hour:
            weights[1] *= .30
        weights /= weights.sum()
        output = weights @ experts
        if self.calendar_guard:
            if level_change and observed_volume > expected_volume:
                output += self.calendar_guard * .6 * (last - output)
            elif float(weekly.sum()) >= max(2., 1.7 * float(avg(recent, 24).sum())):
                output += self.calendar_guard * np.maximum(weekly - output, 0.)
        if self.calibrate:
            recent_plan = float(np.sum(list(self.predicted)[-24:]))
            correction = np.clip(((observed_volume + 8) / (recent_plan + 8)) ** .5, .67, 1.5)
            output *= correction
        self.pending = (slot, by_hour, weekly, experts, output)
        return output.copy(), weekly.copy(), last.copy(), low_support, level_change

    def observe(self, counts):
        if self.pending is None:
            raise RuntimeError("Issue the forecast before observing that hour")
        y = np.asarray(counts, dtype=float)
        if y.shape != (2,) or not np.isfinite(y).all() or np.any(y < 0):
            raise ValueError("Expected two finite nonnegative counts")
        slot, by_hour, weekly, experts, output = self.pending
        total = y.sum()
        forecast_totals = experts.sum(axis=1)
        loss = np.abs(forecast_totals - total) + .20 * np.abs(experts - y).sum(axis=1)
        loss += .25 * np.maximum(total - forecast_totals, 0)
        loss *= 1.6 if total > 0 else 1.
        self.mix_loss = self.decay * self.mix_loss + (1 - self.decay) * loss
        slot.append(y)
        by_hour.append(y)
        self.actual.append(y)
        self.weekly_outputs.append(weekly)
        self.predicted.append(output)
        self.pending = None
