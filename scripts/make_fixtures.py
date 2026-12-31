#!/usr/bin/env python3
"""Generate deterministic synthetic fixture data in data_fixture/.

Usage:
    python scripts/make_fixtures.py
"""

import csv
import datetime
import json
import math
import random
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageDraw

SEED = 42
OUT_DIR = Path("data_fixture")
FLOOD_DATE = datetime.date(2025, 9, 19)
YEARS = range(2021, 2026)

BASE_LAT = 19.0
BASE_LON = 74.0

PARCEL_SPECS: List[Dict] = [
    {"id": "P1", "role": "claim", "area_ha": 1.2, "crop": "Soybean", "label": "Ramesh, tenant farmer, 1.2 ha (SYNTHETIC)", "flooded_fraction": 0.75, "pure_pixels": 70, "damaged": True},
    {"id": "P2", "role": "claim", "area_ha": 0.9, "crop": "Soybean", "label": "Sunita, smallholder, 0.9 ha (SYNTHETIC)", "flooded_fraction": 0.02, "pure_pixels": 50, "damaged": False},
    {"id": "P3", "role": "claim", "area_ha": 0.16, "crop": "Cotton", "label": "Ajay, marginal plot, 0.16 ha (SYNTHETIC)", "flooded_fraction": 0.75, "pure_pixels": 3, "damaged": True},
    {"id": "C1", "role": "control", "area_ha": 1.0, "crop": "Soybean", "label": "Control C1, 1.0 ha (SYNTHETIC)", "flooded_fraction": 0.01, "pure_pixels": 58, "damaged": False},
    {"id": "C2", "role": "control", "area_ha": 1.0, "crop": "Soybean", "label": "Control C2, 1.0 ha (SYNTHETIC)", "flooded_fraction": 0.02, "pure_pixels": 62, "damaged": False},
    {"id": "C3", "role": "control", "area_ha": 1.0, "crop": "Cotton", "label": "Control C3, 1.0 ha (SYNTHETIC)", "flooded_fraction": 0.00, "pure_pixels": 60, "damaged": False},
    {"id": "C4", "role": "control", "area_ha": 1.0, "crop": "Soybean", "label": "Control C4, 1.0 ha (SYNTHETIC)", "flooded_fraction": 0.03, "pure_pixels": 59, "damaged": False},
    {"id": "C5", "role": "control", "area_ha": 1.0, "crop": "Soybean", "label": "Control C5, 1.0 ha (SYNTHETIC)", "flooded_fraction": 0.01, "pure_pixels": 61, "damaged": False},
    {"id": "C6", "role": "control", "area_ha": 1.0, "crop": "Cotton", "label": "Control C6, 1.0 ha (SYNTHETIC)", "flooded_fraction": 0.02, "pure_pixels": 57, "damaged": False},
    {"id": "C7", "role": "control", "area_ha": 1.0, "crop": "Soybean", "label": "Control C7, 1.0 ha (SYNTHETIC)", "flooded_fraction": 0.00, "pure_pixels": 63, "damaged": False},
    {"id": "C8", "role": "control", "area_ha": 1.0, "crop": "Soybean", "label": "Control C8, 1.0 ha (SYNTHETIC)", "flooded_fraction": 0.01, "pure_pixels": 60, "damaged": False},
]


def _square_coords(lon0: float, lat0: float, area_ha: float) -> List[List[List[float]]]:
    """Return closed GeoJSON Polygon coordinates for a square of area_ha near BASE_LAT."""
    side_m = math.sqrt(area_ha * 10_000.0)
    meters_per_deg_lat = 111_320.0
    meters_per_deg_lon = meters_per_deg_lat * math.cos(math.radians(BASE_LAT))
    d_lat = round(side_m / meters_per_deg_lat, 6)
    d_lon = round(side_m / meters_per_deg_lon, 6)
    return [[
        [round(lon0, 6), round(lat0, 6)],
        [round(lon0 + d_lon, 6), round(lat0, 6)],
        [round(lon0 + d_lon, 6), round(lat0 + d_lat, 6)],
        [round(lon0, 6), round(lat0 + d_lat, 6)],
        [round(lon0, 6), round(lat0, 6)],
    ]]


def _build_parcels() -> Tuple[Dict, List[float]]:
    features = []
    min_lon = float("inf")
    min_lat = float("inf")
    max_lon = float("-inf")
    max_lat = float("-inf")

    for idx, spec in enumerate(PARCEL_SPECS):
        col = idx % 4
        row = idx // 4
        lon0 = BASE_LON + col * 0.003
        lat0 = BASE_LAT + row * 0.003
        coords = _square_coords(lon0, lat0, spec["area_ha"])
        for lon, lat in coords[0]:
            min_lon = min(min_lon, lon)
            min_lat = min(min_lat, lat)
            max_lon = max(max_lon, lon)
            max_lat = max(max_lat, lat)

        features.append({
            "type": "Feature",
            "properties": {
                "id": spec["id"],
                "role": spec["role"],
                "label": spec["label"],
                "crop": spec["crop"],
            },
            "geometry": {
                "type": "Polygon",
                "coordinates": coords,
            },
        })

    pad = 0.002
    bounds = [
        round(min_lon - pad, 5),
        round(min_lat - pad, 5),
        round(max_lon + pad, 5),
        round(max_lat + pad, 5),
    ]
    return {"type": "FeatureCollection", "features": features}, bounds


def _baseline_ndvi(doy: int) -> float:
    base = 0.18 + 0.55 * math.exp(-((doy - 250) / 35.0) ** 2)
    if doy >= 290:
        # Fast post-harvest decline toward bare-soil baseline.
        base = 0.18 + (base - 0.18) * math.exp(-(doy - 290) / 10.0)
    return base


def _write_ndvi_csv(path: Path, rng: random.Random) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pid", "date", "ndvi", "n_pixels"])
        for spec in PARCEL_SPECS:
            pid = spec["id"]
            n_pixels = spec["pure_pixels"]
            for year in YEARS:
                dt = datetime.date(year, 1, 1)
                while dt.year == year:
                    doy = dt.timetuple().tm_yday
                    ndvi = _baseline_ndvi(doy)
                    if spec["damaged"] and dt > FLOOD_DATE:
                        days_after = (dt - FLOOD_DATE).days
                        frac = min(1.0, days_after / 10.0)
                        ndvi = ndvi * (1.0 - frac) + 0.15 * frac
                    ndvi += rng.gauss(0.0, 0.02)
                    ndvi = max(-0.2, min(1.0, ndvi))
                    writer.writerow([pid, dt.isoformat(), f"{ndvi:.4f}", n_pixels])
                    dt += datetime.timedelta(days=5)


def _write_flood_stats_csv(path: Path, rng: random.Random) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pid", "flooded_fraction", "vv_pre", "vv_post", "area_ha", "pure_pixels"])
        for spec in PARCEL_SPECS:
            vv_pre = -11.0 + rng.gauss(0.0, 0.3)
            drop = -6.0 if spec["damaged"] else -0.2
            vv_post = vv_pre + drop + rng.gauss(0.0, 0.2)
            writer.writerow([
                spec["id"],
                f"{spec['flooded_fraction']:.2f}",
                f"{vv_pre:.2f}",
                f"{vv_post:.2f}",
                f"{spec['area_ha']:.2f}",
                spec["pure_pixels"],
            ])


def _write_placeholder_images(img_dir: Path) -> None:
    img_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("before.png", (46, 125, 50), "FIXTURE\nBEFORE"),
        ("after.png", (141, 110, 99), "FIXTURE\nAFTER"),
        ("flood.png", (21, 101, 192), "FIXTURE\nFLOOD"),
    ]
    for filename, color, text in specs:
        img = Image.new("RGB", (256, 256), color=color)
        draw = ImageDraw.Draw(img)
        draw.text((24, 110), text, fill=(255, 255, 255))
        img.save(img_dir / filename)


def main() -> None:
    rng = random.Random(SEED)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    parcels_geojson, bounds = _build_parcels()
    (OUT_DIR / "parcels.geojson").write_text(
        json.dumps(parcels_geojson, indent=2),
        encoding="utf-8",
    )

    event = {
        "name": "FIXTURE EVENT (SYNTHETIC)",
        "flood_date": FLOOD_DATE.isoformat(),
        "bounds": bounds,
        "harvest_window_mmdd": ["10-15", "11-30"],
        "synthetic_note": "All people, parcels, and observations are SYNTHETIC fixture data.",
    }
    (OUT_DIR / "event.json").write_text(
        json.dumps(event, indent=2),
        encoding="utf-8",
    )

    _write_ndvi_csv(OUT_DIR / "ndvi_timeseries.csv", rng)
    _write_flood_stats_csv(OUT_DIR / "flood_stats.csv", rng)
    _write_placeholder_images(OUT_DIR / "images")


if __name__ == "__main__":
    main()
