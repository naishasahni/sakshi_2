#!/usr/bin/env python3
"""Inject synthetic post-flood NDVI damage for parcel P1 into a separate CSV.

Reads data/ndvi_timeseries.csv and data/event.json, writes
data/ndvi_timeseries_sim.csv (never overwriting the real CSV), and appends
" (SIMULATED DAMAGE)" to P1's label in data/parcels.geojson if absent.

Usage:
    python pipeline/inject_damage.py
"""

import json
from pathlib import Path
from typing import Any, Union

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
NDVI_IN_PATH = DATA_DIR / "ndvi_timeseries.csv"
NDVI_OUT_PATH = DATA_DIR / "ndvi_timeseries_sim.csv"
EVENT_PATH = DATA_DIR / "event.json"
PARCELS_PATH = DATA_DIR / "parcels.geojson"

TARGET_PID = "P1"
DEFAULT_DROP = 0.35
DECAY_DAYS = 90.0
NDVI_MIN = -0.2
NDVI_MAX = 1.0
LABEL_SUFFIX = " (SIMULATED DAMAGE)"


def inject_damage(
    df: pd.DataFrame,
    pid: str,
    flood_date: Union[str, Any],
    drop: float = DEFAULT_DROP,
) -> pd.DataFrame:
    """Subtract an exponentially decaying drop from one parcel's post-flood NDVI."""
    out = df.copy()
    dates = pd.to_datetime(out["date"])
    flood_ts = pd.Timestamp(flood_date)

    mask = (out["pid"] == pid) & (dates >= flood_ts)
    if mask.any():
        days_since = (dates.loc[mask] - flood_ts).dt.days.astype(float)
        delta = drop * np.exp(-days_since / DECAY_DAYS)
        damaged = out.loc[mask, "ndvi"].astype(float) - delta
        out.loc[mask, "ndvi"] = damaged.clip(NDVI_MIN, NDVI_MAX).round(4)

    return out


def label_parcel_simulated(parcels_path: Path, pid: str = TARGET_PID) -> bool:
    """Append ' (SIMULATED DAMAGE)' to pid's label if not already present."""
    parcels = json.loads(parcels_path.read_text(encoding="utf-8"))
    changed = False
    for feat in parcels.get("features", []):
        props = feat.get("properties", {})
        if props.get("id") == pid:
            label = props.get("label", "")
            if LABEL_SUFFIX not in label:
                props["label"] = f"{label}{LABEL_SUFFIX}"
                changed = True
            break

    if changed:
        parcels_path.write_text(json.dumps(parcels, indent=4) + "\n", encoding="utf-8")
    return changed


def main() -> None:
    event = json.loads(EVENT_PATH.read_text(encoding="utf-8"))
    flood_date = event["flood_date"]

    df = pd.read_csv(NDVI_IN_PATH)
    sim_df = inject_damage(df, TARGET_PID, flood_date, drop=DEFAULT_DROP)
    sim_df.to_csv(NDVI_OUT_PATH, index=False)

    updated = label_parcel_simulated(PARCELS_PATH, TARGET_PID)
    print(f"Wrote {len(sim_df)} rows to {NDVI_OUT_PATH} (real CSV untouched).")
    if updated:
        print(f"Appended {LABEL_SUFFIX!r} to {TARGET_PID} label in {PARCELS_PATH}.")
    else:
        print(f"{TARGET_PID} label already marked {LABEL_SUFFIX!r} in {PARCELS_PATH}.")


if __name__ == "__main__":
    main()
