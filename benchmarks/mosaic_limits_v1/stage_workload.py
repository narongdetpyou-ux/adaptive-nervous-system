"""Generate workloads.json.gz from challenge.json and profile.json (order step 3).

Every stream is fixed before any arm runs: request times, tiles, products and injected
CPU losses. Loads use the calibrated single-core costs of this host.
"""
import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
if str(ROOT.parent / 'mosaic_v1') not in sys.path:
    sys.path.insert(0, str(ROOT.parent / 'mosaic_v1'))
from make_manifest import PRODUCTS  # noqa: E402  (mosaic_v1: fields x bands x sizes)

C = json.loads((ROOT / 'challenge.json').read_text())
W = C['workload']
FAMILIES = list(W['families'])
SPLIT_CODE = {'smoke': 0, 'development': 1, 'scoring': 2, 'live': 3}
TICK = C['control_interface']['tick_seconds']
HORIZON = 64
PAIRS = len(PRODUCTS) // 3
MEAN_TILES = float(np.mean(W['tiles_per_request']))


def size_costs(profile):
    """Mean single-core CPU per tile (all stages) for sizes 256, 640, 1280."""
    out = []
    for size in ('256', '640', '1280'):
        rows = [v for k, v in profile.items() if k.endswith('-' + size)]
        out.append(float(np.mean([sum(v['frames']) + v['background'] + v['delivery'] for v in rows])))
    return np.array(out)


def plan(family):
    """Per-tick load rho, mix name, and the rule that turns rho into a tile rate."""
    ticks = np.arange(HORIZON)
    if family == 'steady':
        return np.full(HORIZON, .65), ['uniform'] * HORIZON, 'per_tick'
    if family in ('size_shift', 'fast_shift'):
        width = 16 if family == 'size_shift' else 4
        mixes = ['small_heavy' if (t // width) % 2 == 0 else 'large_heavy' for t in ticks]
        return np.full(HORIZON, .65), mixes, 'constant_tile_rate'
    if family == 'overload':
        return np.where((ticks >= 8) & (ticks < 40), 1.10, .40), ['uniform'] * HORIZON, 'per_tick'
    if family in ('stage_fault', 'pulsed_fault'):
        return np.full(HORIZON, .60), ['uniform'] * HORIZON, 'per_tick'
    if family == 'underload':
        return np.full(HORIZON, .30), ['uniform'] * HORIZON, 'per_tick'
    raise ValueError(family)


def tile_rates(family, costs):
    rho, mixes, rule = plan(family)
    mix_cost = np.array([float(np.dot(W['mixes'][m], costs)) for m in mixes])
    if rule == 'per_tick':
        return rho * 4 / mix_cost, mixes
    return np.full(HORIZON, float(np.mean(rho)) * 4 / float(np.mean(mix_cost))), mixes


def stream(family, seed, split, costs):
    rng = np.random.default_rng(np.random.SeedSequence([20261129, FAMILIES.index(family), seed, SPLIT_CODE[split]]))
    faults = []
    if family == 'stage_fault':
        faults.append([16, 48, int(rng.integers(3)), 0.5])
    elif family == 'pulsed_fault':
        for start in range(4, HORIZON, 8):
            faults.append([start, start + 3, int(rng.integers(3)), 0.3])
    rates, mixes = tile_rates(family, costs)
    weight = rates / rates.sum()
    count = int(round(float(rates.sum()) * TICK / MEAN_TILES))
    picks = rng.choice(HORIZON, size=count, p=weight)
    times = np.sort((picks + rng.random(count)) * TICK)
    jobs = []
    for at in times:
        mix = W['mixes'][mixes[int(at // TICK)]]
        tiles = []
        for _ in range(int(rng.choice(W['tiles_per_request']))):
            pair = int(rng.integers(PAIRS))
            size = int(rng.choice(3, p=mix))
            tiles.append(PRODUCTS[pair * 3 + size])
        jobs.append([round(float(at), 6), tiles])
    return {'jobs': jobs, 'faults': faults}


def main():
    profile = json.loads((ROOT / 'profile.json').read_text())
    costs = size_costs(profile)
    out = {}
    for split in ('smoke', 'development', 'scoring'):
        seeds = C['splits'][split]['seeds']
        for family in FAMILIES:
            for seed in seeds:
                out[f'{split}/{family}/{seed}'] = stream(family, seed, split, costs)
    live = C['splits']['live']
    for family in live['families']:
        out[f'live/{family}/{live["seed"]}'] = stream(family, live['seed'], 'live', costs)
    data = gzip.compress(json.dumps(out, separators=(',', ':')).encode(), mtime=0)
    (ROOT / 'workloads.json.gz').write_bytes(data)
    summary = {k: {'requests': len(v['jobs']), 'tiles': sum(len(t) for _, t in v['jobs']), 'faults': v['faults']}
               for k, v in out.items() if not k.startswith('scoring/')}
    print(json.dumps({'sha256': hashlib.sha256(data).hexdigest(), 'size_costs': costs.tolist(),
                      'streams': len(out), 'scoring_requests': sum(len(v['jobs']) for k, v in out.items() if k.startswith('scoring/')),
                      'examples': summary}, indent=1))


if __name__ == '__main__':
    main()
