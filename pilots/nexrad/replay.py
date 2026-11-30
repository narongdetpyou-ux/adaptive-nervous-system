"""Calculate a single worker's FIFO queue at observed readiness times."""

from collections import deque
from datetime import datetime, timedelta


def replay_fifo(jobs):
    jobs = sorted(jobs, key=lambda row: (
        datetime.fromisoformat(row["ready_utc"]), row["station"], row["object_key"], row["id"]
    ))
    if not jobs:
        return dict(jobs=[], episodes=[], peak_waiting=0, waiting_jobs=0, longest_wait_ns=0)
    origin = datetime.fromisoformat(jobs[0]["ready_utc"])
    prior_finish = 0
    starts = deque()
    peak = 0
    records = []
    episodes = []
    current_episode = None
    for row in jobs:
        arrival = datetime.fromisoformat(row["ready_utc"])
        relative = arrival - origin
        ready_ns = (relative // timedelta(microseconds=1)) * 1000
        if row["elapsed_ns"] <= 0:
            raise ValueError("Service time must be positive")
        while starts and starts[0] <= ready_ns:
            starts.popleft()
        if ready_ns > prior_finish:
            current_episode = None
        start = max(ready_ns, prior_finish)
        if start > ready_ns:
            starts.append(start)
            if current_episode is None:
                current_episode = dict(first_wait_utc=row["ready_utc"], last_wait_utc=row["ready_utc"],
                                       waiting_jobs=0, longest_wait_ns=0)
                episodes.append(current_episode)
            current_episode["last_wait_utc"] = row["ready_utc"]
            current_episode["waiting_jobs"] += 1
            current_episode["longest_wait_ns"] = max(current_episode["longest_wait_ns"], start - ready_ns)
        peak = max(peak, len(starts))
        prior_finish = start + row["elapsed_ns"]
        records.append(dict(id=row["id"], station=row["station"], object_key=row["object_key"],
                            ready_ns=ready_ns, start_ns=start, done_ns=prior_finish,
                            wait_ns=start - ready_ns))
    return dict(origin_utc=jobs[0]["ready_utc"], jobs=records, episodes=episodes, peak_waiting=peak,
                waiting_jobs=sum(row["wait_ns"] > 0 for row in records),
                longest_wait_ns=max((row["wait_ns"] for row in records), default=0))
