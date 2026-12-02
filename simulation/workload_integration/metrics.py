"""Frozen aggregate accuracy metrics and comparisons."""

import numpy as np


def metrics(y, p):
    actual, forecast = y.sum(axis=1), p.sum(axis=1)
    err = abs(actual - forecast)
    active = actual > 0
    threshold = np.quantile(actual[active], .9)
    peak = active & (actual >= threshold)
    return {
        "hours": len(y), "eventful_hours": int(active.sum()), "peak_hours": int(peak.sum()),
        "eventful_p90_threshold": float(threshold), "total_actual": float(actual.sum()),
        "total_forecast": float(forecast.sum()), "volume_ratio": float(forecast.sum() / actual.sum()),
        "mae": float(err.mean()), "eventful_mae": float(err[active].mean()), "peak_mae": float(err[peak].mean()),
        "resume_mae": float(np.abs(y[:, 1] - p[:, 1]).mean()),
        "eventful_resume_mae": float(np.abs(y[:, 1] - p[:, 1])[active].mean()),
    }


def gates(a, b):
    return {
        "all_hour_mae_within_10_percent": a["mae"] <= 1.10 * b["mae"],
        "eventful_mae_no_higher": a["eventful_mae"] <= b["eventful_mae"],
        "peak_mae_no_higher": a["peak_mae"] <= b["peak_mae"],
        "resume_mae_within_five_percent": a["resume_mae"] <= 1.05 * b["resume_mae"],
        "volume_ratio_within_0_80_to_1_25": .8 <= a["volume_ratio"] <= 1.25,
    }
