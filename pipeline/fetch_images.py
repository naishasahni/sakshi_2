#!/usr/bin/env python3
"""Fetch before/after Sentinel-2 PNGs and Sentinel-1 flood mask PNG from EE.

Also writes padded parcel "bounds" ([west, south, east, north]) into
data/event.json and saves PNGs into data/images/.

Usage:
    EE_PROJECT=my-project python pipeline/fetch_images.py \\
        --pre-start 2025-08-20 --pre-end 2025-09-18 \\
        --post-start 2025-09-22 --post-end 2025-10-08 \\
        --orbit-pass DESCENDING
"""

import argparse
import datetime
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from fetch_flood import (  # noqa: E402
    DEFAULT_DIFF_THRESH,
    DEFAULT_POST_THRESH,
    FOCAL_RADIUS_METERS,
    PERM_WATER_OCCURRENCE,
    _inclusive_end_date,
)
from fetch_ndvi import DATA_DIR, EVENT_PATH, PARCELS_PATH, load_json  # noqa: E402

IMAGES_DIR = DATA_DIR / "images"
BOUNDS_PAD_DEG = 0.01
PRE_DAYS = 30
POST_DAYS = 40
THUMB_DIMENSIONS = 1000
FLOOD_COLOR_HEX = "0066ff"


def _iter_coords(geometry: Dict[str, Any]) -> List[Tuple[float, float]]:
    geom_type = geometry.get("type")
    coords = geometry.get("coordinates", [])
    pts: List[Tuple[float, float]] = []
    if geom_type == "Polygon":
        for ring in coords:
            for pt in ring:
                pts.append((float(pt[0]), float(pt[1])))
    elif geom_type == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                for pt in ring:
                    pts.append((float(pt[0]), float(pt[1])))
    return pts


def compute_padded_bounds(
    parcels_geojson: Dict[str, Any],
    pad_deg: float = BOUNDS_PAD_DEG,
) -> List[float]:
    """Return [west, south, east, north] padded by pad_deg around all parcels."""
    all_pts: List[Tuple[float, float]] = []
    for feat in parcels_geojson.get("features", []):
        all_pts.extend(_iter_coords(feat.get("geometry", {})))
    if not all_pts:
        raise ValueError("No coordinates found in parcels.geojson")

    lons = [p[0] for p in all_pts]
    lats = [p[1] for p in all_pts]
    return [
        round(min(lons) - pad_deg, 6),
        round(min(lats) - pad_deg, 6),
        round(max(lons) + pad_deg, 6),
        round(max(lats) + pad_deg, 6),
    ]


def write_event_bounds(event_path: Path, bounds: List[float]) -> Dict[str, Any]:
    """Update only the 'bounds' field in event.json."""
    event = load_json(event_path)
    event["bounds"] = bounds
    event_path.write_text(json.dumps(event, indent=4) + "\n", encoding="utf-8")
    return event


def _download_thumb(url: str, out_path: Path) -> None:
    import requests

    out_path.parent.mkdir(parents=True, exist_ok=True)
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()
    out_path.write_bytes(resp.content)


def _fetch_s2_scene_thumb(
    ee: Any,
    label: str,
    start: str,
    end: str,
    region: Any,
    out_path: Path,
) -> None:
    col = (
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterBounds(region)
        .filterDate(start, end)
        .sort("CLOUDY_PIXEL_PERCENTAGE")
    )
    count = col.size().getInfo()
    if count == 0:
        raise ValueError(f"No Sentinel-2 scenes found for {label} window {start}..{end}")

    scene = ee.Image(col.first())
    scene_date = scene.date().format("YYYY-MM-dd").getInfo()
    cloud_pct = scene.get("CLOUDY_PIXEL_PERCENTAGE").getInfo()
    print(f"{label}: date={scene_date}, cloud_pct={cloud_pct:.2f}%")

    url = scene.getThumbURL({
        "bands": ["B4", "B3", "B2"],
        "min": 0,
        "max": 3000,
        "region": region,
        "dimensions": THUMB_DIMENSIONS,
        "crs": "EPSG:4326",
        "format": "png",
    })
    _download_thumb(url, out_path)
    print(f"Saved {out_path}")


def _fetch_flood_thumb(
    ee: Any,
    region: Any,
    pre_start: str,
    pre_end: str,
    post_start: str,
    post_end: str,
    orbit_pass: str,
    post_thresh: float,
    diff_thresh: float,
    out_path: Path,
) -> None:
    base_col = (
        ee.ImageCollection("COPERNICUS/S1_GRD")
        .filterBounds(region)
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
        .filter(ee.Filter.eq("orbitProperties_pass", orbit_pass))
        .select("VV")
    )
    pre_col = base_col.filterDate(pre_start, _inclusive_end_date(pre_end))
    post_col = base_col.filterDate(post_start, _inclusive_end_date(post_end))

    pre_count = pre_col.size().getInfo()
    post_count = post_col.size().getInfo()
    print(f"flood ({orbit_pass}): pre={pre_count} scenes, post={post_count} scenes")
    if pre_count == 0 or post_count == 0:
        raise ValueError(
            f"Empty Sentinel-1 window (pre={pre_count}, post={post_count})."
        )

    pre = pre_col.median().focal_median(FOCAL_RADIUS_METERS, "circle", "meters")
    post = post_col.median().focal_median(FOCAL_RADIUS_METERS, "circle", "meters")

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
    # selfMask() keeps only flooded pixels (=1) so non-flooded pixels are transparent.
    flood_vis = flooded.selfMask().visualize(palette=[FLOOD_COLOR_HEX])
    url = flood_vis.getThumbURL({
        "region": region,
        "dimensions": THUMB_DIMENSIONS,
        "crs": "EPSG:4326",
        "format": "png",
    })
    _download_thumb(url, out_path)
    print(f"Saved {out_path}")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch before/after/flood PNGs from EE.")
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
    bounds = compute_padded_bounds(parcels_geojson)
    event = write_event_bounds(EVENT_PATH, bounds)
    print(f"Updated bounds in {EVENT_PATH}: {bounds}")

    flood_date = datetime.date.fromisoformat(event["flood_date"])
    region = ee.Geometry.Rectangle(bounds)

    # 30 days strictly before flood_date.
    before_start = (flood_date - datetime.timedelta(days=PRE_DAYS)).isoformat()
    before_end = flood_date.isoformat()
    _fetch_s2_scene_thumb(ee, "before", before_start, before_end, region, IMAGES_DIR / "before.png")

    # 40 days strictly after flood_date.
    after_start = (flood_date + datetime.timedelta(days=1)).isoformat()
    after_end = (flood_date + datetime.timedelta(days=POST_DAYS + 1)).isoformat()
    _fetch_s2_scene_thumb(ee, "after", after_start, after_end, region, IMAGES_DIR / "after.png")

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
            "Skipped flood.png; missing: "
            + ", ".join(missing)
            + ". Pass them via env vars or CLI flags."
        )
        return

    orbit_pass = args.orbit_pass.strip().upper()
    if orbit_pass not in ("ASCENDING", "DESCENDING"):
        raise ValueError(f"ORBIT_PASS must be ASCENDING or DESCENDING, got {orbit_pass!r}")

    _fetch_flood_thumb(
        ee=ee,
        region=region,
        pre_start=args.pre_start,
        pre_end=args.pre_end,
        post_start=args.post_start,
        post_end=args.post_end,
        orbit_pass=orbit_pass,
        post_thresh=args.post_thresh,
        diff_thresh=args.diff_thresh,
        out_path=IMAGES_DIR / "flood.png",
    )


if __name__ == "__main__":
    main()
