#!/usr/bin/env python3
"""Fetch Sentinel-2 NDVI time series per parcel from Google Earth Engine.

Reads data/parcels.geojson and data/event.json, buffers each parcel inward by
10 m (falling back to the original polygon if empty), computes per-image median
NDVI and pixel count using SCL classes 4, 5, and 6, and writes
data/ndvi_timeseries.csv.

Usage:
    EE_PROJECT=my-project python pipeline/fetch_ndvi.py
"""

import csv
import datetime
import json
import os
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PARCELS_PATH = DATA_DIR / "parcels.geojson"
EVENT_PATH = DATA_DIR / "event.json"
OUT_CSV_PATH = DATA_DIR / "ndvi_timeseries.csv"

BUFFER_METERS = -10
BUFFER_MAX_ERROR_METERS = 1
CLOUD_MAX_PCT = 90
SCALE_METERS = 10
REDUCE_CRS = "EPSG:32643"
YEARS_BACK = 3


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def years_to_fetch(flood_date_str: str, years_back: int = YEARS_BACK) -> List[int]:
    flood_year = datetime.date.fromisoformat(flood_date_str).year
    return list(range(flood_year - years_back, flood_year + 1))


def deduplicate_rows(
    raw_rows: Iterable[Dict[str, Any]],
) -> List[Tuple[str, str, float, int]]:
    """Drop rows with missing median NDVI and merge duplicate (pid, date) pairs.

    Tile overlaps can produce multiple observations for the same parcel and date.
    We take the median of the NDVI values and the max pixel count.
    """
    grouped: Dict[Tuple[str, str], Tuple[List[float], List[int]]] = defaultdict(
        lambda: ([], [])
    )
    for row in raw_rows:
        median_ndvi = row.get("median")
        if median_ndvi is None:
            continue
        pid = row.get("pid")
        date_str = row.get("date")
        if not pid or not date_str:
            continue
        count = int(row.get("count") or 0)
        ndvi_vals, count_vals = grouped[(str(pid), str(date_str))]
        ndvi_vals.append(float(median_ndvi))
        count_vals.append(count)

    merged: List[Tuple[str, str, float, int]] = []
    for (pid, date_str), (ndvi_vals, count_vals) in grouped.items():
        merged.append((pid, date_str, float(statistics.median(ndvi_vals)), max(count_vals)))

    merged.sort(key=lambda r: (r[0], r[1]))
    return merged


def write_ndvi_csv(path: Path, rows: List[Tuple[str, str, float, int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pid", "date", "ndvi", "n_pixels"])
        for pid, date_str, ndvi, n_pixels in rows:
            writer.writerow([pid, date_str, f"{ndvi:.4f}", n_pixels])


def count_rows_by_year(rows: Iterable[Tuple[str, str, float, int]]) -> Dict[int, int]:
    counts: Dict[int, int] = defaultdict(int)
    for _, date_str, _, _ in rows:
        counts[int(date_str[:4])] += 1
    return dict(counts)


def build_parcel_collection(ee: Any, parcels_geojson: Dict[str, Any]) -> Tuple[Any, Any]:
    """Build an EE FeatureCollection with polygons shrunk inward by 10 m."""
    features = []
    shrunk_items: List[Tuple[str, Any]] = []
    for feat in parcels_geojson["features"]:
        pid = feat["properties"]["id"]
        geom = ee.Geometry(feat["geometry"])
        shrunk = geom.buffer(BUFFER_METERS, BUFFER_MAX_ERROR_METERS)
        shrunk_items.append((pid, shrunk))
        features.append(ee.Feature(shrunk, {"pid": pid}))

    areas = ee.List([s.area(maxError=1) for _, s in shrunk_items]).getInfo()
    for (pid, _), area in zip(shrunk_items, areas):
        if area is None or area <= 0:
            raise ValueError(f"Shrunk polygon is empty for parcel {pid}")

    parcels_fc = ee.FeatureCollection(features)
    return parcels_fc, parcels_fc.geometry().bounds()


def fetch_year(
    ee: Any,
    year: int,
    parcels_fc: Any,
    bounds: Any,
    reducer: Any,
) -> List[Dict[str, Any]]:
    """Query one calendar year of Sentinel-2 SR NDVI stats for all parcels."""
    start = f"{year}-01-01"
    end = f"{year + 1}-01-01"
    collection = (
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterBounds(bounds)
        .filterDate(start, end)
        .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", CLOUD_MAX_PCT))
    )

    def _per_image(img: Any) -> Any:
        scl = img.select("SCL")
        # Keep vegetation (4), not vegetated / bare soil (5), and water (6).
        mask = scl.eq(4).Or(scl.eq(5)).Or(scl.eq(6))
        ndvi = img.normalizedDifference(["B8", "B4"]).updateMask(mask)
        date_str = img.date().format("YYYY-MM-dd")
        return (
            ndvi.reduceRegions(
                collection=parcels_fc,
                reducer=reducer,
                scale=SCALE_METERS,
                crs=REDUCE_CRS,
            )
            .map(lambda f: f.set("date", date_str).setGeometry(None))
        )

    year_fc = collection.map(_per_image).flatten()
    info = year_fc.getInfo() or {}
    return [feat.get("properties", {}) for feat in info.get("features", [])]


def main() -> None:
    import ee

    ee.Initialize(project=os.environ["EE_PROJECT"])

    parcels_geojson = load_json(PARCELS_PATH)
    event = load_json(EVENT_PATH)
    years = years_to_fetch(event["flood_date"])

    parcels_fc, bounds = build_parcel_collection(ee, parcels_geojson)
    reducer = ee.Reducer.median().combine(
        reducer2=ee.Reducer.count(),
        sharedInputs=True,
    ).unweighted()

    raw_rows: List[Dict[str, Any]] = []
    for year in years:
        print(f"Fetching {year}...")
        year_rows = fetch_year(ee, year, parcels_fc, bounds, reducer)
        raw_rows.extend(year_rows)

    merged_rows = deduplicate_rows(raw_rows)
    write_ndvi_csv(OUT_CSV_PATH, merged_rows)

    year_counts = count_rows_by_year(merged_rows)
    print("Row counts per year:")
    for year in years:
        print(f"  {year}: {year_counts.get(year, 0)}")
    print(f"Wrote {len(merged_rows)} rows to {OUT_CSV_PATH}")


if __name__ == "__main__":
    main()
