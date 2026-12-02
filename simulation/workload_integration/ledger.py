"""A causal log observer with explicit handling of data-source capabilities."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


HOUR = 3_600_000_000
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
OUTCOMES = {"complete", "ate_abort", "withdraw"}
COUNTERS = ("first_start", "resume", "suspend", "close", "schedule", "incompatible")


def timestamp(value):
    t = datetime.fromisoformat(value)
    if t.utcoffset() is None:
        raise ValueError("Event timestamp needs a timezone")
    return (t - EPOCH) // timedelta(microseconds=1)


def iso(t):
    return (EPOCH + timedelta(microseconds=t)).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, order=True)
class Event:
    at: int
    key: int
    ordinal: int
    action: str


class Observer:
    def __init__(self, *, explicit_ready=False):
        self.explicit_ready = explicit_ready
        self.open_work = {}
        self.counts = Counter()
        self.incompatible = Counter()
        self.wait_sum_us = 0
        self.wait_count = 0
        self.ready_missing_before_start = 0
        self.last_event = None

    def apply(self, event):
        position = (event.at, event.key, event.ordinal)
        if self.last_event is not None and position <= self.last_event:
            raise ValueError("Events must have unique ordered source positions")
        self.last_event = position
        action, at, key = event.action, event.at, event.key
        state, since = self.open_work.get(key, ("closed", at))
        updated = None
        if action == "schedule" and state == "closed":
            updated = "registered"
            self.counts["schedule"] += 1
        elif action == "ready" and self.explicit_ready and state in ("closed", "registered"):
            updated = "ready"
        elif action == "start" and state in ("registered", "ready"):
            updated = "active"
            self.counts["first_start"] += 1
            if state == "ready":
                self.wait_sum_us += at - since
                self.wait_count += 1
            elif self.explicit_ready:
                self.ready_missing_before_start += 1
        elif action == "suspend" and state == "active":
            updated = "paused"
            self.counts["suspend"] += 1
        elif action == "resume" and state == "paused":
            updated = "active"
            self.counts["resume"] += 1
        elif action in OUTCOMES and state != "closed":
            del self.open_work[key]
            self.counts["close"] += 1
            return
        if updated is None:
            self.counts["incompatible"] += 1
            self.incompatible[f"{state}:{action}"] += 1
        else:
            self.open_work[key] = (updated, at)

    def snapshot(self, forecast_at):
        states = Counter()
        paused_age = [0, 0, 0]
        for state, since in self.open_work.values():
            states[state] += 1
            if state == "paused":
                age = forecast_at - since
                index = 0 if age < 2 * HOUR else 1 if age < 24 * HOUR else 2
                paused_age[index] += 1
        return {
            "active": states["active"],
            "paused_under_two_hours": paused_age[0],
            "paused_two_to_twenty_four_hours": paused_age[1],
            "paused_at_least_twenty_four_hours": paused_age[2],
            "registered_events_without_start": states["registered"],
            "ready_waiting": states["ready"] if self.explicit_ready else None,
        }


def make_hours(events, start, stop):
    """Emit timestamped snapshots and outcomes with an exclusive event cutoff."""
    observer = Observer()
    history = []
    i = 0
    prior = Counter()
    for time in range(start, stop + HOUR, HOUR):
        while i < len(events) and events[i].at < time:
            observer.apply(events[i])
            i += 1
        if history:
            history[-1]["outcomes"] = {k: observer.counts[k] - prior[k] for k in COUNTERS}
        prior = observer.counts.copy()
        if time < stop:
            history.append({"at": time, "state": observer.snapshot(time)})
    return history
