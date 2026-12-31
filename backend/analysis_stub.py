import pandas as pd

import config

# Stub damage-test results until backend/analysis/damage.py is implemented.
# pure_pixels and the low_pure_pixels flag are computed from flood_stats.csv.
STUB = {
    "P1": {
        "signal": "supports_flood_loss",
        "D": -0.25,
        "ci_low": -0.32,
        "ci_high": -0.18,
        "flags": [],
    },
    "P2": {
        "signal": "seasonal_pattern",
        "D": -0.02,
        "ci_low": -0.08,
        "ci_high": 0.04,
        "flags": [],
    },
    "P3": {
        "signal": "low_confidence",
        "D": -0.20,
        "ci_low": -0.45,
        "ci_high": 0.05,
        "flags": [],
    },
}


def analyse_parcel(pid, data):
    """Return stub damage-analysis output for one parcel."""
    stats = pd.read_csv(f"{data}/flood_stats.csv").set_index("pid")
    pure_pixels = int(stats.loc[pid, "pure_pixels"])
    result = dict(STUB[pid])
    flags = list(result["flags"])
    if pure_pixels < config.MIN_PURE_PIXELS:
        flags.append("low_pure_pixels")
    result["pure_pixels"] = pure_pixels
    result["flags"] = flags
    return result
