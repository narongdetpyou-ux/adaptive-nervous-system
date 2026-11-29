"""September selection and ANS sizing rules from the original OSM evidence bundle."""

import json


def choose_size(queue, history, config):
    """Largest allowed batch that fits the gap budget, using completed observations only."""
    sizes = (1, 2, 4, 8)
    target = config["target_gap_s"]
    overhead = config["startup_s"]
    rate = config["seconds_per_byte"]
    for record in history[-3:]:
        observed = max(0.0, record["seconds"] - overhead) / record["bytes"]
        rate = 0.5 * rate + 0.5 * observed
    # Startup is paid once per batch. Fill the time left in the gap budget.
    valid = {min(n, len(queue)) for n in sizes}
    feasible = [n for n in valid if overhead + rate * sum(queue[:n]) <= target]
    return max(feasible, default=1)


def load(path):
    return json.loads(path.read_text())


def select_fixed(development):
    standard = load(development / "standard" / "timing.json")
    runs = [load(development / str(n) / "timing.json") for n in (1, 2, 4, 8)]
    eligible = [r for r in runs if r["total_s"] <= 1.05 * standard["total_s"]]
    if eligible:
        chosen = min(eligible, key=lambda r: (r["max_gap_s"], r["total_s"], int(r["policy"])))
    else:
        chosen = min(runs, key=lambda r: (r["total_s"], int(r["policy"])))
    return chosen, bool(eligible)


def train_config(development, chosen):
    pairs = [(b["bytes"], b["seconds"]) for size in (1, 2, 4, 8)
             for b in load(development / str(size) / "timing.json")["batches"]]
    # Ordinary least squares on completed September batches, with nonnegative extrapolation.
    xs, ys = zip(*pairs)
    xbar, ybar = sum(xs) / len(xs), sum(ys) / len(ys)
    denom = sum((x - xbar) ** 2 for x in xs)
    rate = max(0.0, sum((x - xbar) * (y - ybar) for x, y in pairs) / denom) if denom else 0.0
    return {"startup_s": max(0.0, ybar - rate * xbar), "seconds_per_byte": rate,
            "target_gap_s": chosen["max_gap_s"]}
