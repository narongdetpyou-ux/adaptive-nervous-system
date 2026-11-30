"""Choose a starting CPU split from recorded single-core times for existing tiles."""

import math
import statistics

import stage_engine as eng
import stage_measure as meas


def calibrated_split(profile):
    """Weight each of the measured products equally and retain the 207-unit budget."""
    samples = [(sum(row['frames']), row['background'], row['delivery']) for row in profile.values()]
    if not samples or any(not math.isfinite(value) or value <= 0 for sample in samples for value in sample):
        raise ValueError('Calibration requires positive, finite times for each stage')
    means = [statistics.mean(stage) for stage in zip(*samples)]
    exact = [eng.BUDGET * stage / sum(means) for stage in means]
    split = [math.floor(stage) for stage in exact]
    remaining = round(eng.BUDGET) - sum(split)
    ranked = sorted(range(len(split)), key=lambda i: (split[i] - exact[i], i))
    for i in ranked[:remaining]:
        split[i] += 1
    arm = 'fixed:' + ','.join(map(str, split))
    eng.parse_split(arm)
    return tuple(split), means


if __name__ == '__main__':
    profile, _ = meas.profile_and_unit()
    split, _ = calibrated_split(profile)
    print('fixed:' + ','.join(map(str, split)))
