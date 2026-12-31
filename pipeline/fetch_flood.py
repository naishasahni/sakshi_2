#!/usr/bin/env python3
"""Inspect Sentinel-1 GRD acquisitions and build data/flood_stats.csv.

Reads data/parcels.geojson and data/event.json, prints available Sentinel-1 GRD
acquisitions around flood_date (flood_date-45d .. flood_date+20d), and—when
PRE_START, PRE_END, POST_START, POST_END, and ORBIT_PASS are provided via env
vars or CLI flags—computes per-parcel flood statistics using Earth Engine and
equal-area polygon area via pyproj (EPSG:6933).

Usage:
    EE_PROJECT=my-project python pipeline/fetch_flood.py
    EE_PROJECT=my-project python pipeline/fetch_flood.py \\
        --pre-start 2025-08-20 --pre-end 2025-09-18 \\
        --post-start 2025-09-22 --post-end 2025-10-08 \\
        --orbit-pass DESCENDING
"""

import argparse
import csv
import datetime
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from fetch_ndvi import (  # noqa: E402
    DATA_DIR,
    EVENT_PATH,
    PARCELS_PATH,
    REDUCE_CRS,
    SCALE_METERS,
    build_parcel_collection,
    load_json,
)

OUT_CSV_PATH = DATA_DIR / "flood_stats.csv"

ACQ_DAYS_BEFORE = 45
ACQ_DAYS_AFTER = 20
FOCAL_RADIUS_METERS = 30
PERM_WATER_OCCURRENCE = 80
DEFAULT_POST_THRESH = -16.0
DEFAULT_DIFF_THRESH = -2.0


def _inclusive_end_date(date_str: str) -> str:
    """Earth Engine filterDate end is exclusive; add 1 day to make it inclusive."""
    return (datetime.date.fromisoformat(date_str) + datetime.timedelta(days=1)).isoformat()


def _ring_area(coords: Sequence[Tuple[float, float]]) -> float:
    """Compute unsigned polygon ring area using the shoelace formula."""
    if len(coords) < 3:
        return 0.0
    total = 0.0
    for i in range(len(coords) - 1):
        x1, y1 = coords[i]
        x2, y2 = coords[i + 1]
        total += x1 * y2 - x2 * y1
    return abs(0.5 * total)


def compute_area_ha(geometry: Dict[str, Any]) -> float:
    """Compute parcel area in hectares from GeoJSON geometry using EPSG:6933."""
    from pyproj import Transformer

    transformer = Transformer.from_crs("EPSG:4326", "EPSG:6933", always_xy=True)

    def _poly_area_m2(rings: Sequence[Sequence[Sequence[float]]]) -> float:
        if not rings:
            return 0.0
        outer = [transformer.transform(pt[0], pt[1]) for pt in rings[0]]
        area = _ring_area(outer)
        for hole in rings[1:]:
            hole_pts = [transformer.transform(pt[0], pt[1]) for pt in hole]
            area -= _ring_area(hole_pts)
        return max(0.0, area)

    geom_type = geometry.get("type")
    coords = geometry.get("coordinates", [])
    if geom_type == "Polygon":
        area_m2 = _poly_area_m2(coords)
    elif geom_type == "MultiPolygon":
        area_m2 = sum(_poly_area_m2(poly) for poly in coords)
    else:
        raise ValueError(f"Unsupported geometry type for area: {geom_type!r}")
    return area_m2 / 10_000.0


def format_acquisition_table(rows: Sequence[Dict[str, Any]]) -> str:
    """Format Sentinel-1 acquisitions as a readable plain-text table."""
    sorted_rows = sorted(
        rows,
        key=lambda r: (
            str(r.get("date", "")),
            str(r.get("orbit_pass", "")),
            str(r.get("relative_orbit", "")),
        ),
    )
    header = f"{'DATE':<12} {'ORBIT_PASS':<12} {'REL_ORBIT':>9}"
    sep = "-" * len(header)
    lines = [header, sep]
    for row in sorted_rows:
        lines.append(
            f"{str(row.get('date', '')):<12} "
            f"{str(row.get('orbit_pass', '')):<12} "
            f"{str(row.get('relative_orbit', '')):>9}"
        )
    if not sorted_rows:
        lines.append("(no acquisitions found)")
    return "\n".join(lines)


def write_flood_stats_csv(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    """Write flood_stats.csv sorted by pid."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "pid",
        "flooded_fraction",
        "vv_pre",
        "vv_post",
        "area_ha",
        "pure_pixels",
    ]
    sorted_rows = sorted(rows, key=lambda r: str(r["pid"]))
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in sorted_rows:
            writer.writerow({
                "pid": r["pid"],
                "flooded_fraction": f"{float(r['flooded_fraction']):.4f}" if r["flooded_fraction"] is not None else "",
                "vv_pre": f"{float(r['vv_pre']):.3f}" if r["vv_pre"] is not None else "",
                "vv_post": f"{float(r['vv_post']):.3f}" if r["vv_post"] is not None else "",
                "area_ha": f"{float(r['area_ha']):.4f}",
                "pure_pixels": int(r["pure_pixels"]),
            })


def list_acquisitions(ee: Any, bounds: Any, flood_date_str: str) -> List[Dict[str, Any]]:
    """List Sentinel-1 GRD IW VV acquisitions around flood_date."""
    flood_date = datetime.date.fromisoformat(flood_date_str)
    start = (flood_date - datetime.timedelta(days=ACQ_DAYS_BEFORE)).isoformat()
    end = (flood_date + datetime.timedelta(days=ACQ_DAYS_AFTER + 1)).isoformat()

    col = (
        ee.ImageCollection("COPERNICUS/S1_GRD")
        .filterBounds(bounds)
        .filterDate(start, end)
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
    )
    meta_fc = col.map(
        lambda img: ee.Feature(
            None,
            {
                "date": img.date().format("YYYY-MM-dd"),
                "orbit_pass": img.get("orbitProperties_pass"),
                "relative_orbit": img.get("relativeOrbitNumber_start"),
            },
        )
    )
    info = meta_fc.getInfo() or {}
    return [feat.get("properties", {}) for feat in info.get("features", [])]


def compute_flood_stats(
    ee: Any,
    parcels_geojson: Dict[str, Any],
    parcels_fc: Any,
    bounds: Any,
    pre_start: str,
    pre_end: str,
    post_start: str,
    post_end: str,
    orbit_pass: str,
    post_thresh: float,
    diff_thresh: float,
) -> List[Dict[str, Any]]:
    """Compute per-parcel flood stats from Sentinel-1 GRD VV pre/post medians."""
    base_col = (
        ee.ImageCollection("COPERNICUS/S1_GRD")
        .filterBounds(bounds)
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
        .filter(ee.Filter.eq("orbitProperties_pass", orbit_pass))
        .select("VV")
    )

    pre_col = base_col.filterDate(pre_start, _inclusive_end_date(pre_end))
    post_col = base_col.filterDate(post_start, _inclusive_end_date(post_end))

    pre_count = pre_col.size().getInfo()
    post_count = post_col.size().getInfo()
    print(f"Images used ({orbit_pass}): pre={pre_count}, post={post_count}")
    if pre_count == 0 or post_count == 0:
        raise ValueError(
            f"Empty Sentinel-1 window (pre={pre_count}, post={post_count}). "
            "Check PRE_START/PRE_END/POST_START/POST_END and ORBIT_PASS."
        )

    pre = pre_col.median().focal_median(FOCAL_RADIUS_METERS, "circle", "meters")
    post = post_col.median().focal_median(FOCAL_RADIUS_METERS, "circle", "meters")

    # Remove permanent water where JRC occurrence > 80%.
    perm_water = (
        ee.Image("JRC/GSW1_4/GlobalSurfaceWater")
        .select("occurrence")
        .unmask(0)
        .gt(PERM_WATER_OCCURRENCE)
    )
    flooded = (
        post.lt(post_thresh)
        .And(post.subtract(pre).lt(diff_thresh))
        .And(perm_water.Not())
    )

    combined = ee.Image.cat([
        flooded.rename("flooded"),
        pre.rename("vv_pre"),
        post.rename("vv_post"),
    ])
    reducer = ee.Reducer.mean().combine(
        reducer2=ee.Reducer.count(),
        sharedInputs=True,
    ).unweighted()
    reduced = combined.reduceRegions(
        collection=parcels_fc,
        reducer=reducer,
        scale=SCALE_METERS,
        crs=REDUCE_CRS,
    )
    info = reduced.getInfo() or {}

    area_by_pid = {
        feat["properties"]["id"]: compute_area_ha(feat["geometry"])
        for feat in parcels_geojson["features"]
    }

    rows: List[Dict[str, Any]] = []
    for feat in info.get("features", []):
        props = feat.get("properties", {})
        pid = props.get("pid")
        pure_pixels = props.get("flooded_count")
        if pure_pixels is None:
            pure_pixels = props.get("vv_pre_count") or props.get("vv_post_count") or 0
        rows.append({
            "pid": pid,
            "flooded_fraction": props.get("flooded_mean"),
            "vv_pre": props.get("vv_pre_mean"),
            "vv_post": props.get("vv_post_mean"),
            "area_ha": area_by_pid.get(pid, 0.0),
            "pure_pixels": int(pure_pixels),
        })
    return rows


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch Sentinel-1 flood stats per parcel.")
    parser.add_argument("--pre-start", default=os.environ.get("PRE_START"))
    parser.add_argument("--pre-end", default=os.environ.get("PRE_END"))
    parser.add_argument("--post-start", default=os.environ.get("POST_START"))
    parser.add_argument("--post-end", default=os.environ.get("POST_END"))
    parser.add_argument("--orbit-pass", default=os.environ.get("ORBIT_PASS"))
    parser.add_argument(
        "--post-thresh",
        type=float,
        default=float(os.environ.get("POST_THRESH", DEFAULT_POST_THRESH)),
    )
    parser.add_argument(
        "--diff-thresh",
        type=float,
        default=float(os.environ.get("DIFF_THRESH", DEFAULT_DIFF_THRESH)),
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = parse_args(argv)

    import ee

    ee.Initialize(project=os.environ["EE_PROJECT"])

    parcels_geojson = load_json(PARCELS_PATH)
    event = load_json(EVENT_PATH)
    flood_date_str = event["flood_date"]

    parcels_fc, bounds = build_parcel_collection(ee, parcels_geojson)

    print(f"Sentinel-1 GRD IW VV acquisitions around {flood_date_str}:")
    acquisitions = list_acquisitions(ee, bounds, flood_date_str)
    print(format_acquisition_table(acquisitions))

    missing = [
        name
        for name, val in [
            ("PRE_START", args.pre_start),
            ("PRE_END", args.pre_end),
            ("POST_START", args.post_start),
            ("POST_END", args.post_end),
            ("ORBIT_PASS", args.orbit_pass),
        ]
        if not val
    ]
    if missing:
        print(
            "\nMissing window parameters: "
            + ", ".join(missing)
            + ". Pass them as environment variables or CLI flags to write data/flood_stats.csv."
        )
        return

    orbit_pass = args.orbit_pass.strip().upper()
    if orbit_pass not in ("ASCENDING", "DESCENDING"):
        raise ValueError(f"ORBIT_PASS must be ASCENDING or DESCENDING, got {orbit_pass!r}")

    rows = compute_flood_stats(
        ee=ee,
        parcels_geojson=parcels_geojson,
        parcels_fc=parcels_fc,
        bounds=bounds,
        pre_start=args.pre_start,
        pre_end=args.pre_end,
        post_start=args.post_start,
        post_end=args.post_end,
        orbit_pass=orbit_pass,
        post_thresh=args.post_thresh,
        diff_thresh=args.diff_thresh,
    )
    write_flood_stats_csv(OUT_CSV_PATH, rows)
    print(f"Wrote {len(rows)} rows to {OUT_CSV_PATH}")


if __name__ == "__main__":
    main()
