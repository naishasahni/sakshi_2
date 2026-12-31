import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np, pandas as pd
import config

def _vals(df, pid, a, b):
    m = (df.pid == pid) & (df.date >= a) & (df.date <= b)
    return df.loc[m, "ndvi"].dropna().to_numpy()

def _samples(df, pid, flood_date, win):
    """Observed NDVI values in the window, and the same window in earlier years."""
    a = flood_date + pd.Timedelta(days=win[0])
    b = flood_date + pd.Timedelta(days=win[1])
    obs = _vals(df, pid, a, b)
    exp = [ _vals(df, pid, a - pd.Timedelta(days=365*k), b - pd.Timedelta(days=365*k))
            for k in range(1, config.YEARS_BACK + 1) ]
    exp = np.concatenate(exp) if exp else np.array([])
    return obs, exp

def _delta(obs, exp):
    if len(obs) == 0 or len(exp) == 0:
        return np.nan
    return float(np.median(obs) - np.median(exp))

def damage_stat(df, pid, control_ids, flood_date, win, rng):
    """D = (parcel delta) - median(controls delta), with a bootstrap confidence interval."""
    p_obs, p_exp = _samples(df, pid, flood_date, win)
    ctrl = []
    for c in control_ids:
        o, e = _samples(df, c, flood_date, win)
        if len(o) and len(e):
            ctrl.append((o, e))
    if len(p_obs) == 0 or len(p_exp) == 0 or len(ctrl) < 3:
        return dict(D=np.nan, lo=np.nan, hi=np.nan, n_obs=len(p_obs),
                    n_exp=len(p_exp), n_controls=len(ctrl))
    D = _delta(p_obs, p_exp) - np.median([_delta(o, e) for o, e in ctrl])
    boots = []
    for _ in range(config.N_BOOT):
        dp = np.median(rng.choice(p_obs, len(p_obs))) - np.median(rng.choice(p_exp, len(p_exp)))
        idx = rng.integers(0, len(ctrl), len(ctrl))               # resample controls too
        dc = np.median([np.median(rng.choice(ctrl[i][0], len(ctrl[i][0])))
                        - np.median(rng.choice(ctrl[i][1], len(ctrl[i][1]))) for i in idx])
        boots.append(dp - dc)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return dict(D=float(D), lo=float(lo), hi=float(hi),
                n_obs=len(p_obs), n_exp=len(p_exp), n_controls=len(ctrl))


def _load_inputs(data_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any], Dict[str, Any]]:
    ndvi_df = pd.read_csv(data_dir / "ndvi_timeseries.csv")
    ndvi_df["date"] = pd.to_datetime(ndvi_df["date"])
    flood_df = pd.read_csv(data_dir / "flood_stats.csv")
    event = json.loads((data_dir / "event.json").read_text(encoding="utf-8"))
    parcels = json.loads((data_dir / "parcels.geojson").read_text(encoding="utf-8"))
    return ndvi_df, flood_df, event, parcels


def _clean_float(val: Any) -> Optional[float]:
    if val is None or not np.isfinite(val):
        return None
    return float(val)


def _in_harvest_window(flood_date: pd.Timestamp, harvest_window_mmdd: List[str]) -> bool:
    """Return True if the post-flood analysis window overlaps the harvest window."""
    if not harvest_window_mmdd or len(harvest_window_mmdd) != 2:
        return False
    post_start = flood_date + pd.Timedelta(days=config.POST_WINDOW_DAYS[0])
    post_end = flood_date + pd.Timedelta(days=config.POST_WINDOW_DAYS[1])
    year = flood_date.year
    hw_start = pd.Timestamp(f"{year}-{harvest_window_mmdd[0]}")
    hw_end = pd.Timestamp(f"{year}-{harvest_window_mmdd[1]}")
    if hw_end < hw_start:
        hw_end = hw_end + pd.DateOffset(years=1)
    return bool(post_start <= hw_end and post_end >= hw_start)


def _build_chart_series(
    df: pd.DataFrame,
    pid: str,
    control_ids: List[str],
    flood_date: pd.Timestamp,
) -> Dict[str, Any]:
    """Build JSON-serializable observed, expected, and control NDVI curves for flood year."""
    year = flood_date.year
    p_cur = df[(df["pid"] == pid) & (df["date"].dt.year == year)].sort_values("date")
    ctrl_cur = df[(df["pid"].isin(control_ids)) & (df["date"].dt.year == year)]
    ctrl_by_date = ctrl_cur.groupby("date")["ndvi"].median()

    dates: List[str] = []
    observed: List[Optional[float]] = []
    expected: List[Optional[float]] = []
    control_median: List[Optional[float]] = []

    prior_rows = df[(df["pid"] == pid) & (df["date"].dt.year < year) & (df["date"].dt.year >= year - config.YEARS_BACK)]
    prior_doy = prior_rows["date"].dt.dayofyear.to_numpy()
    prior_ndvi = prior_rows["ndvi"].to_numpy()

    half_window = 5
    for _, row in p_cur.iterrows():
        dt = row["date"]
        doy = dt.dayofyear
        dates.append(dt.strftime("%Y-%m-%d"))
        observed.append(_clean_float(row["ndvi"]))

        ctrl_val = ctrl_by_date.get(dt)
        control_median.append(_clean_float(ctrl_val) if ctrl_val is not None else None)

        if len(prior_ndvi) > 0:
            diff = np.abs(prior_doy - doy)
            near = prior_ndvi[diff <= half_window]
            expected.append(_clean_float(np.nanmedian(near)) if len(near) > 0 else None)
        else:
            expected.append(None)

    return {
        "flood_date": flood_date.strftime("%Y-%m-%d"),
        "dates": dates,
        "observed": observed,
        "expected": expected,
        "control_median": control_median,
    }


def _classify_signal(
    D: float,
    ci_low: float,
    ci_high: float,
    pre_D: float,
    flooded_fraction: float,
    pure_pixels: int,
    pre_ndvi: float,
    in_harvest_window: bool,
) -> Tuple[str, List[str]]:
    """Classify the evidence signal using config.py thresholds and explain why."""
    reasons: List[str] = []

    if pure_pixels < config.MIN_PURE_PIXELS:
        reasons.append(
            f"Only {pure_pixels} pure pixels (minimum {config.MIN_PURE_PIXELS})."
        )
        return "low_confidence", reasons

    if not all(np.isfinite(x) for x in (D, ci_low, ci_high, pre_D, pre_ndvi)):
        reasons.append("Insufficient satellite observations to compute a reliable difference.")
        return "low_confidence", reasons

    if pre_ndvi < config.PRESENT_NDVI:
        reasons.append(
            f"Pre-flood NDVI ({pre_ndvi:.2f}) is below the crop-present threshold ({config.PRESENT_NDVI:.2f})."
        )
        return "no_crop_present", reasons

    strong_drop = ci_high < config.D_STRONG
    inundated = flooded_fraction >= config.FLOOD_FRAC
    timing_ok = abs(pre_D) <= config.TIMING_TOL

    if in_harvest_window:
        reasons.append("Post-flood window overlaps the typical harvest window.")

    if strong_drop and inundated and timing_ok:
        reasons.append(
            f"Post-flood NDVI difference is strongly negative (D={D:.2f}, CI [{ci_low:.2f}, {ci_high:.2f}])."
        )
        reasons.append(
            f"Flooded fraction ({flooded_fraction:.2f}) is at or above {config.FLOOD_FRAC:.2f}."
        )
        reasons.append(
            f"Pre-flood difference (pre_D={pre_D:.2f}) is within +/-{config.TIMING_TOL:.2f}."
        )
        return "supports_flood_loss", reasons

    if strong_drop and not timing_ok:
        reasons.append(
            f"Pre-flood difference (pre_D={pre_D:.2f}) exceeds +/-{config.TIMING_TOL:.2f}, suggesting an earlier drop."
        )
        return "timing_mismatch", reasons

    if not strong_drop and not inundated:
        reasons.append(
            f"Post-flood NDVI upper CI ({ci_high:.2f}) is not below {config.D_STRONG:.2f}."
        )
        reasons.append(
            f"Flooded fraction ({flooded_fraction:.2f}) is below {config.FLOOD_FRAC:.2f}."
        )
        return "seasonal_pattern", reasons

    if strong_drop and not inundated:
        reasons.append(
            f"NDVI dropped strongly (ci_high={ci_high:.2f}) but flooded fraction ({flooded_fraction:.2f}) is below {config.FLOOD_FRAC:.2f}."
        )
    elif inundated and not strong_drop:
        reasons.append(
            f"Flooded fraction ({flooded_fraction:.2f}) is high, but NDVI upper CI ({ci_high:.2f}) is not below {config.D_STRONG:.2f}."
        )
    return "inconclusive", reasons


def analyse_claim(pid: str, data_dir: Any) -> Dict[str, Any]:
    """Run pre/post NDVI difference-in-differences and flood check for one parcel."""
    data_path = Path(data_dir)
    ndvi_df, flood_df, event, parcels = _load_inputs(data_path)
    flood_date = pd.Timestamp(event["flood_date"])

    # Exclude the parcel itself so controls never leak the claim parcel.
    control_ids = [
        feat["properties"]["id"]
        for feat in parcels.get("features", [])
        if feat.get("properties", {}).get("role") == "control"
        and feat.get("properties", {}).get("id") != pid
    ]

    rng = np.random.default_rng(0)
    post = damage_stat(ndvi_df, pid, control_ids, flood_date, config.POST_WINDOW_DAYS, rng)
    pre = damage_stat(ndvi_df, pid, control_ids, flood_date, config.PRE_WINDOW_DAYS, rng)

    pre_obs, _ = _samples(ndvi_df, pid, flood_date, config.PRE_WINDOW_DAYS)
    pre_ndvi = float(np.median(pre_obs)) if len(pre_obs) > 0 else np.nan

    f_rows = flood_df[flood_df["pid"] == pid]
    if f_rows.empty:
        raise ValueError(f"Parcel {pid!r} not found in {data_path / 'flood_stats.csv'}")
    f_row = f_rows.iloc[0]
    flooded_fraction = float(f_row["flooded_fraction"])
    pure_pixels = int(f_row["pure_pixels"])
    area_ha = float(f_row["area_ha"])

    in_harvest = _in_harvest_window(flood_date, event.get("harvest_window_mmdd", []))
    signal, reasons = _classify_signal(
        D=post["D"],
        ci_low=post["lo"],
        ci_high=post["hi"],
        pre_D=pre["D"],
        flooded_fraction=flooded_fraction,
        pure_pixels=pure_pixels,
        pre_ndvi=pre_ndvi,
        in_harvest_window=in_harvest,
    )

    series = _build_chart_series(ndvi_df, pid, control_ids, flood_date)

    return {
        "pid": pid,
        "D": _clean_float(post["D"]),
        "ci_low": _clean_float(post["lo"]),
        "ci_high": _clean_float(post["hi"]),
        "pre_D": _clean_float(pre["D"]),
        "flooded_fraction": flooded_fraction,
        "pure_pixels": pure_pixels,
        "area_ha": area_ha,
        "pre_ndvi": _clean_float(pre_ndvi),
        "in_harvest_window": in_harvest,
        "signal": signal,
        "reasons": reasons,
        "series": series,
    }


def analyse_parcel(pid: str, data_dir: str = "data") -> Dict[str, Any]:
    """Run analyse_claim and tag whether data_dir points to simulated data."""
    result = analyse_claim(pid, data_dir)
    result["simulated"] = os.path.basename(os.path.normpath(data_dir)).startswith("data_sim")
    result["flags"] = ["low_pure_pixels"] if result["pure_pixels"] < config.MIN_PURE_PIXELS else []
    return result