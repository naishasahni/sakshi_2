import json
import os
from datetime import date, timedelta

import pandas as pd
from pyproj import Geod
from shapely.geometry import shape

import config
from backend.analysis.damage import analyse_parcel
from backend.db import get_statements
from backend.trust.signing import official_bytes, verify


def item(name, status, reason):
    return {"item": name, "status": status, "reason": reason}


def _statement_item(name, statements, role):
    """Count only intact statements whose role matches this checklist row."""
    count = len([s for s in statements if s["intact"] and s["role"] == role])
    if count:
        return item(name, "present", f"{count} signed and unchanged")
    return item(name, "missing", "None collected yet")


def checklist(pid, data):
    """What the officer can and cannot rely on for one parcel. No scores."""
    with open(f"{data}/event.json") as f:
        flood = date.fromisoformat(json.load(f)["flood_date"])
    stats = pd.read_csv(f"{data}/flood_stats.csv").set_index("pid").loc[pid]
    ndvi = pd.read_csv(f"{data}/ndvi_timeseries.csv", parse_dates=["date"])

    start, end = (pd.Timestamp(flood + timedelta(days=d)) for d in config.PRE_WINDOW_DAYS)
    before = ndvi[(ndvi.pid == pid) & ndvi.date.between(start, end)].ndvi

    items = []
    if before.empty:
        items.append(item("Crop before flood", "missing", "No clear satellite image"))
    elif before.median() >= config.PRESENT_NDVI:
        items.append(item("Crop before flood", "present", "Field was green"))
    else:
        items.append(item("Crop before flood", "missing", "Field was not clearly green"))

    if stats.flooded_fraction >= config.FLOOD_FRAC:
        items.append(item("Flood on field", "present", "Radar shows water"))
    else:
        items.append(item("Flood on field", "missing", "Radar did not confirm it"))

    if stats.pure_pixels >= config.MIN_PURE_PIXELS:
        items.append(item("Field size", "present", "Enough pixels to measure"))
    else:
        items.append(item("Field size", "uncertain", "Too few pixels to measure"))

    statements = get_statements(pid)
    items.append(_statement_item("Neighbour statement", statements, "Neighbour"))
    items.append(_statement_item("Official statement", statements, "Village official"))

    return items


# Cheapest first. The order is our own rough judgement of effort.
NEXT_STEPS = [
    ("Neighbour statement", "Ask a neighbour for a statement"),
    ("Official statement", "Ask a village official for a statement"),
    ("Flood on field", "Ask for a dated photo of the flooded field"),
    ("Crop before flood", "Ask for seed or fertiliser receipts"),
    ("Field size", "Send someone to measure and check the field"),
]


def next_evidence(pid, data):
    """Gaps in the checklist, with the easiest one to fill first."""
    gaps = {i["item"] for i in checklist(pid, data) if i["status"] != "present"}
    return [{"gap": name, "action": action} for name, action in NEXT_STEPS if name in gaps]


# --- Part 6: 10-item checklist and gap planner ---


def _overlaps_harvest(flood, post_start, post_end, harvest_mmdd):
    """Check whether the post-flood window overlaps the harvest window."""
    h_start = date.fromisoformat(f"{flood.year}-{harvest_mmdd[0]}")
    h_end = date.fromisoformat(f"{flood.year}-{harvest_mmdd[1]}")
    if h_end < h_start:
        # Handle harvest windows spanning New Year.
        return post_end >= h_start or post_start <= h_end
    return post_start <= h_end and post_end >= h_start


# Guide Step 9.2 chart series windows (cannot edit config.py on this branch).
EXPECTED_DOY_WINDOW = 15   # earlier years within +/- 15 days of same day of year
CONTROL_NEAREST_DAYS = 2   # nearest control observation within 2 days


def _doy_distance(doy_a, doy_b):
    diff = abs(int(doy_a) - int(doy_b))
    return min(diff, 365 - diff)


def build_series(pid, data, ndvi_df=None, flood=None):
    """Build aligned event-year NDVI series for Chart.js (Guide Step 9.2)."""
    if flood is None:
        with open(f"{data}/event.json") as f:
            flood = date.fromisoformat(json.load(f)["flood_date"])
    if ndvi_df is None:
        ndvi_df = pd.read_csv(f"{data}/ndvi_timeseries.csv", parse_dates=["date"])

    with open(f"{data}/parcels.geojson") as f:
        features = json.load(f)["features"]
    control_ids = [
        feat["properties"]["id"]
        for feat in features
        if feat["properties"]["role"] == "control" and feat["properties"]["id"] != pid
    ]

    parcel_df = ndvi_df[ndvi_df.pid == pid].sort_values("date")
    event_rows = parcel_df[parcel_df.date.dt.year == flood.year]
    prior_rows = parcel_df[
        (parcel_df.date.dt.year < flood.year)
        & (parcel_df.date.dt.year >= flood.year - config.YEARS_BACK)
    ]
    prior_doys = prior_rows.date.dt.day_of_year.to_numpy()
    prior_vals = prior_rows.ndvi.to_numpy()

    ctrl_dfs = [
        ndvi_df[ndvi_df.pid == cid].sort_values("date")
        for cid in control_ids
    ]

    dates, parcel_vals, expected_vals, controls_vals = [], [], [], []
    for _, row in event_rows.iterrows():
        dt = row["date"]
        doy = dt.day_of_year
        dates.append(dt.strftime("%Y-%m-%d"))
        val = row["ndvi"]
        parcel_vals.append(None if pd.isna(val) else round(float(val), 4))

        # Expected: median NDVI of same parcel in earlier years within +/- 15 DOY.
        matched = [
            float(v)
            for d, v in zip(prior_doys, prior_vals)
            if not pd.isna(v) and _doy_distance(d, doy) <= EXPECTED_DOY_WINDOW
        ]
        expected_vals.append(
            None if not matched else round(float(pd.Series(matched).median()), 4)
        )

        # Controls median: nearest observation within 2 days for each control parcel.
        c_matches = []
        for cdf in ctrl_dfs:
            if cdf.empty:
                continue
            deltas = (cdf["date"] - dt).abs()
            nearest_idx = deltas.idxmin()
            if deltas.loc[nearest_idx] <= pd.Timedelta(days=CONTROL_NEAREST_DAYS):
                cv = cdf.loc[nearest_idx, "ndvi"]
                if not pd.isna(cv):
                    c_matches.append(float(cv))
        controls_vals.append(
            None if not c_matches else round(float(pd.Series(c_matches).median()), 4)
        )

    return {
        "dates": dates,
        "parcel": parcel_vals,
        "expected": expected_vals,
        "controls_median": controls_vals,
        "flood_date": flood.isoformat(),
    }


GEOTAG_LIMIT_M = 500


def data_mode_label(data_dir) -> str:
    """Map the active data folder name to a plain-language data mode label."""
    name = os.path.basename(os.path.normpath(str(data_dir)))
    if name == "data_fixture":
        return "FIXTURE DATA"
    if name == "data":
        return "REAL SATELLITE DATA"
    if name.startswith("data_sim"):
        return "SIMULATED SCENARIO"
    return f"DATA ({name})"


def _geotag_result(analysis, claim):
    """Row 5: is the claimed location within 500 m of the parcel centre?"""
    geo = (claim or {}).get("geotag")
    if not geo:
        return "missing", "No claimed geotag recorded yet"
    lat, lon = analysis["centre"]
    distance = Geod(ellps="WGS84").inv(lon, lat, geo["lon"], geo["lat"])[2]
    note = " (SYNTHETIC demo location)" if geo["synthetic"] else ""
    if geo["accuracy_m"] > GEOTAG_LIMIT_M:
        return "uncertain", f"Location accuracy too poor ({geo['accuracy_m']:.0f} m){note}"
    if distance > GEOTAG_LIMIT_M:
        return "uncertain", f"Claimed location is {distance / 1000:.1f} km from the parcel centre{note}"
    return "present", f"Claimed location is {distance:.0f} m from the parcel centre{note}"


def build_analysis_context(pid, data):
    """Combine analyse_parcel output with data values needed by the 10-item checklist."""
    analysis = dict(analyse_parcel(pid, data))
    with open(f"{data}/event.json") as f:
        event = json.load(f)
    flood = date.fromisoformat(event["flood_date"])
    stats = pd.read_csv(f"{data}/flood_stats.csv").set_index("pid").loc[pid]
    ndvi = pd.read_csv(f"{data}/ndvi_timeseries.csv", parse_dates=["date"])

    pre_start, pre_end = (pd.Timestamp(flood + timedelta(days=d)) for d in config.PRE_WINDOW_DAYS)
    before = ndvi[(ndvi.pid == pid) & ndvi.date.between(pre_start, pre_end)].ndvi
    post_start, post_end = (flood + timedelta(days=d) for d in config.POST_WINDOW_DAYS)

    analysis["pre_ndvi"] = None if before.empty else float(before.median())
    analysis["flooded_fraction"] = float(stats.flooded_fraction)
    analysis["area_ha"] = float(stats.area_ha)
    with open(f"{data}/parcels.geojson") as f:
        parcels = json.load(f)["features"]
    centre = shape(next(p for p in parcels if p["properties"]["id"] == pid)["geometry"]).centroid
    analysis["centre"] = (centre.y, centre.x)
    analysis["in_harvest_window"] = _overlaps_harvest(
        flood, post_start, post_end, event["harvest_window_mmdd"]
    )
    analysis["flood_date"] = event["flood_date"]
    analysis["series"] = build_series(pid, data, ndvi, flood)
    return analysis


def _check_row(item_id, label, status, reason):
    return {"id": item_id, "label": label, "status": status, "reason": reason}


def _attestation_payload(record):
    """Support both DB records ({payload: ...}) and raw payload dicts."""
    return record["payload"] if "payload" in record else record


def evaluate_checklist(analysis, attestations=None, claim=None):
    """Build the 10-row rule-based checklist and plain-language summary line."""
    attestations = attestations or []
    payloads = [_attestation_payload(a) for a in attestations]
    items = []

    # 1. Crop present before flood
    pre_ndvi = analysis.get("pre_ndvi")
    if pre_ndvi is None:
        items.append(_check_row(1, "Crop present before flood", "missing", "No clear satellite image before the flood"))
    elif pre_ndvi >= config.PRESENT_NDVI:
        items.append(_check_row(1, "Crop present before flood", "present", f"Pre-flood median NDVI was {pre_ndvi:.2f}"))
    else:
        items.append(_check_row(1, "Crop present before flood", "missing", f"Pre-flood median NDVI was {pre_ndvi:.2f}, below threshold {config.PRESENT_NDVI:.2f}"))

    # 2. Parcel inundated
    flooded_fraction = analysis["flooded_fraction"]
    if flooded_fraction >= config.FLOOD_FRAC:
        items.append(_check_row(2, "Parcel inundated", "present", f"Radar shows flooded fraction {flooded_fraction:.2f}"))
    else:
        items.append(_check_row(2, "Parcel inundated", "missing", f"Radar shows flooded fraction {flooded_fraction:.2f}, below threshold {config.FLOOD_FRAC:.2f}"))

    # 3. Vegetation loss beyond controls
    signal = analysis["signal"]
    if signal == "supports_flood_loss":
        items.append(_check_row(3, "Vegetation loss beyond controls", "present", "Post-flood drop exceeded nearby controls"))
    elif signal == "seasonal_pattern":
        items.append(_check_row(3, "Vegetation loss beyond controls", "missing", "Drop matches controls or parcel was not inundated"))
    elif signal == "low_confidence":
        items.append(_check_row(3, "Vegetation loss beyond controls", "uncertain", "Low confidence in satellite damage signal"))
    else:
        items.append(_check_row(3, "Vegetation loss beyond controls", "uncertain", "Satellite damage signal is inconclusive"))

    # 4. Timing consistent
    pre_d = analysis.get("pre_D")
    if analysis.get("in_harvest_window"):
        items.append(_check_row(4, "Timing consistent", "uncertain", "Post-flood window overlaps the local harvest window"))
    elif pre_d is None:
        items.append(_check_row(4, "Timing consistent", "uncertain", "Pre-flood control difference is not available"))
    elif abs(pre_d) <= config.TIMING_TOL:
        items.append(_check_row(4, "Timing consistent", "present", f"Pre-flood difference ({pre_d:+.2f}) is within +/- {config.TIMING_TOL:.2f}"))
    else:
        items.append(_check_row(4, "Timing consistent", "uncertain", f"Pre-flood difference ({pre_d:+.2f}) is outside +/- {config.TIMING_TOL:.2f}"))

    # 5. Parcel identity matched (geotag collected in Part 7)
    items.append(_check_row(5, "Parcel identity matched", *_geotag_result(analysis, claim)))

    # 6. Cultivator attested (structured answer collected in Part 7)
    cultivator_yes = sum(
        1 for p in payloads if (p.get("answers") or {}).get("cultivated_by_claimant") is True
    )
    if cultivator_yes:
        items.append(_check_row(6, "Cultivator attested", "present", f"{cultivator_yes} attestation(s) confirm the claimant cultivated the plot"))
    else:
        items.append(_check_row(6, "Cultivator attested", "missing", "No attestation confirms who cultivated the plot yet"))

    # 7. At least 2 independent attestations (household + device ids collected in Part 7)
    with_ids = [
        p for p in payloads
        if (p.get("respondent") or {}).get("household_id") and p.get("device_id")
    ]
    households = {(p.get("respondent") or {}).get("household_id") for p in with_ids}
    devices = {p.get("device_id") for p in with_ids}
    if len(households) >= 2 and len(devices) >= 2:
        items.append(_check_row(7, "At least 2 independent attestations", "present", f"{min(len(households), len(devices))} attestations from different households and devices"))
    elif with_ids:
        items.append(_check_row(7, "At least 2 independent attestations", "uncertain", "Only 1 independent attestation recorded so far"))
    else:
        items.append(_check_row(7, "At least 2 independent attestations", "missing", "No independent attestations with household and device IDs yet"))

    # 8. Official countersignature (official key and signature collected in Part 7)
    signed = any(
        (p := _attestation_payload(a)).get("official")
        and verify("official", official_bytes(a.get("claim_id"), p), p["official"]["signature"])
        for a in attestations
    )
    if signed:
        items.append(_check_row(8, "Official countersignature", "present", "Signature verified (demo key, synthetic official)"))
    else:
        items.append(_check_row(8, "Official countersignature", "missing", "No verified official countersignature recorded yet"))

    # 9. Enough pure pixels
    pure_pixels = int(analysis["pure_pixels"])
    if pure_pixels >= config.MIN_PURE_PIXELS:
        items.append(_check_row(9, "Enough pure pixels", "present", f"{pure_pixels} uncontaminated pixels"))
    else:
        items.append(_check_row(9, "Enough pure pixels", "uncertain", f"only {pure_pixels} uncontaminated pixels"))

    # 10. No conflicting evidence
    radar_flooded = flooded_fraction >= config.FLOOD_FRAC
    conflict = next(
        (
            (p.get("answers") or {}).get("flooded")
            for p in payloads
            if isinstance((p.get("answers") or {}).get("flooded"), bool)
            and (p.get("answers") or {}).get("flooded") != radar_flooded
        ),
        None,
    )
    if conflict is None:
        items.append(_check_row(10, "No conflicting evidence", "present", "No attestation contradicts the radar flood result"))
    else:
        said = "flooded" if conflict else "not flooded"
        radar = "flooded" if radar_flooded else "not flooded"
        items.append(_check_row(10, "No conflicting evidence", "uncertain", f"neighbour says {said} but radar shows {radar}, send to human review"))

    present = sum(1 for row in items if row["status"] == "present")
    uncertain = sum(1 for row in items if row["status"] == "uncertain")
    missing = sum(1 for row in items if row["status"] == "missing")
    summary = f"{present} of {len(items)} present, {uncertain} uncertain, {missing} missing"
    return {"summary": summary, "items": items}


# Guide step 6.3 action table. Ranked by (open items helped / minutes).
GAP_ACTIONS = [
    {
        "item_id": 8,
        "action": "Get the village official's countersignature (one phone call)",
        "minutes": 5,
        "also_helps": [6],
    },
    {
        "item_id": 7,
        "action": "Record one more neighbour from a different household",
        "minutes": 15,
        "also_helps": [6],
    },
    {
        "item_id": 6,
        "action": "Record a neighbour who confirms who cultivated the plot",
        "minutes": 15,
        "also_helps": [7],
    },
    {
        "item_id": 5,
        "action": "Record the farmer's location at the plot",
        "minutes": 10,
        "also_helps": [],
    },
    {
        "item_id": 9,
        "action": "Collect field photos of the plot",
        "minutes": 60,
        "also_helps": [3],
    },
    {
        "item_id": 4,
        "action": "Get the local harvest calendar from the agriculture office",
        "minutes": 30,
        "also_helps": [],
    },
    {
        "item_id": 10,
        "action": "Officer reviews the conflicting statements",
        "minutes": 20,
        "also_helps": [],
    },
]


def plan_gaps(checklist_result):
    """Rank evidence actions for missing/uncertain rows by items helped per minute."""
    rows = checklist_result["items"] if isinstance(checklist_result, dict) else checklist_result
    labels = {row["id"]: row["label"] for row in rows}
    open_ids = {row["id"] for row in rows if row["status"] != "present"}

    candidates = []
    for entry in GAP_ACTIONS:
        if entry["item_id"] not in open_ids:
            continue
        helped = [entry["item_id"]] + [h for h in entry["also_helps"] if h in open_ids]
        names = ", ".join(f"#{i} {labels[i]}" for i in helped)
        why = f"Helps {len(helped)} open item(s) ({names}) in about {entry['minutes']} min"
        candidates.append(
            {
                "item_id": entry["item_id"],
                "action": entry["action"],
                "minutes": entry["minutes"],
                "why": why,
                "ratio": len(helped) / entry["minutes"],
            }
        )

    if not candidates:
        return {
            "next_action": "No further evidence needed.",
            "minutes": 0,
            "why": "All actionable checklist items are present.",
            "alternatives": [],
        }

    candidates.sort(key=lambda c: (-c["ratio"], c["minutes"], c["item_id"]))
    top = candidates[0]
    alternatives = [
        {"action": c["action"], "minutes": c["minutes"], "why": c["why"]}
        for c in candidates[1:]
    ]
    return {
        "next_action": top["action"],
        "minutes": top["minutes"],
        "why": top["why"],
        "alternatives": alternatives,
    }
