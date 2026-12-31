#!/usr/bin/env python3
"""Validate a SAKSHI data folder against the project data contract.

Usage:
    python scripts/check_data.py [folder]   (default: data_fixture)
"""

import csv
import datetime
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REQUIRED_FILES = [
    "parcels.geojson",
    "ndvi_timeseries.csv",
    "flood_stats.csv",
    "event.json",
    "images/before.png",
    "images/after.png",
    "images/flood.png",
]

EXPECTED_PARCEL_IDS = {
    "P1", "P2", "P3",
    "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8",
}

NDVI_COLUMNS = ["pid", "date", "ndvi", "n_pixels"]
NDVI_MIN = -0.2
NDVI_MAX = 1.0
MIN_ROWS_PER_YEAR = 15
NUM_CALENDAR_YEARS = 4

FLOOD_STATS_COLUMNS = [
    "pid", "flooded_fraction", "vv_pre", "vv_post", "area_ha", "pure_pixels",
]

EVENT_REQUIRED_KEYS = [
    "name", "flood_date", "bounds", "harvest_window_mmdd", "synthetic_note",
]

PNG_FILES = [
    "images/before.png",
    "images/after.png",
    "images/flood.png",
]


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _ring_signed_area(ring: Sequence[Sequence[float]]) -> float:
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        area += x1 * y2 - x2 * y1
    return 0.5 * area


def _polygon_centroid(ring: Sequence[Sequence[float]]) -> Tuple[float, float]:
    """Compute centroid of a closed polygon ring using the shoelace formula."""
    signed_area = _ring_signed_area(ring)
    if abs(signed_area) < 1e-12:
        pts = ring[:-1] if len(ring) > 1 else ring
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        return cx, cy

    cx = 0.0
    cy = 0.0
    for i in range(len(ring) - 1):
        x0, y0 = ring[i][0], ring[i][1]
        x1, y1 = ring[i + 1][0], ring[i + 1][1]
        cross = x0 * y1 - x1 * y0
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    factor = 1.0 / (6.0 * signed_area)
    return cx * factor, cy * factor


def _orient(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segments_properly_intersect(
    a: Sequence[float], b: Sequence[float], c: Sequence[float], d: Sequence[float]
) -> bool:
    """Return True if open segments (a, b) and (c, d) cross strictly in their interiors."""
    o1 = _orient(a[0], a[1], b[0], b[1], c[0], c[1])
    o2 = _orient(a[0], a[1], b[0], b[1], d[0], d[1])
    o3 = _orient(c[0], c[1], d[0], d[1], a[0], a[1])
    o4 = _orient(c[0], c[1], d[0], d[1], b[0], b[1])
    return (o1 * o2 < 0) and (o3 * o4 < 0)


def _point_on_segment(px: float, py: float, a: Sequence[float], b: Sequence[float]) -> bool:
    if abs(_orient(a[0], a[1], b[0], b[1], px, py)) > 1e-12:
        return False
    return (
        min(a[0], b[0]) - 1e-12 <= px <= max(a[0], b[0]) + 1e-12
        and min(a[1], b[1]) - 1e-12 <= py <= max(a[1], b[1]) + 1e-12
    )


def _point_strictly_in_ring(px: float, py: float, ring: Sequence[Sequence[float]]) -> bool:
    """Ray-casting point-in-polygon excluding boundary points."""
    for i in range(len(ring) - 1):
        if _point_on_segment(px, py, ring[i], ring[i + 1]):
            return False
    inside = False
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        if (y1 > py) != (y2 > py):
            x_intersect = (x2 - x1) * (py - y1) / (y2 - y1) + x1
            if px < x_intersect:
                inside = not inside
    return inside


def _ring_is_valid(ring: Any) -> Optional[str]:
    if not isinstance(ring, list) or len(ring) < 4:
        return "ring must have at least 4 coordinates"
    for pt in ring:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            return "coordinate must be [lon, lat]"
        if not (_is_number(pt[0]) and _is_number(pt[1])):
            return "coordinate contains non-numeric value"
    if ring[0][0] != ring[-1][0] or ring[0][1] != ring[-1][1]:
        return "ring is not closed"
    if abs(_ring_signed_area(ring)) < 1e-15:
        return "ring has zero area"

    n_edges = len(ring) - 1
    for i in range(n_edges):
        for j in range(i + 1, n_edges):
            # Adjacent edges share a vertex; skip unless they overlap collinearly.
            if j == i + 1 or (i == 0 and j == n_edges - 1):
                continue
            if _segments_properly_intersect(ring[i], ring[i + 1], ring[j], ring[j + 1]):
                return "ring self-intersects"
    return None


def _bbox(ring: Sequence[Sequence[float]]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _rings_overlap(ring_a: Sequence[Sequence[float]], ring_b: Sequence[Sequence[float]]) -> bool:
    """Return True if two polygon outer rings have overlapping interiors."""
    ax0, ay0, ax1, ay1 = _bbox(ring_a)
    bx0, by0, bx1, by1 = _bbox(ring_b)
    if ax1 <= bx0 or bx1 <= ax0 or ay1 <= by0 or by1 <= ay0:
        return False

    for i in range(len(ring_a) - 1):
        for j in range(len(ring_b) - 1):
            if _segments_properly_intersect(ring_a[i], ring_a[i + 1], ring_b[j], ring_b[j + 1]):
                return True

    for pt in ring_a[:-1]:
        if _point_strictly_in_ring(pt[0], pt[1], ring_b):
            return True
    for pt in ring_b[:-1]:
        if _point_strictly_in_ring(pt[0], pt[1], ring_a):
            return True

    # Handle identical or edge-aligned polygons where no vertex is strictly inside.
    for i in range(len(ring_a) - 1):
        mx = 0.5 * (ring_a[i][0] + ring_a[i + 1][0])
        my = 0.5 * (ring_a[i][1] + ring_a[i + 1][1])
        if _point_strictly_in_ring(mx, my, ring_b):
            return True
    cx_a, cy_a = _polygon_centroid(ring_a)
    if _point_strictly_in_ring(cx_a, cy_a, ring_b):
        return True

    return False


def _get_parcel_id(feature: Dict[str, Any]) -> Optional[str]:
    props = feature.get("properties") or {}
    if isinstance(props, dict):
        for key in ("id", "pid"):
            val = props.get(key)
            if isinstance(val, str) and val:
                return val
    fid = feature.get("id")
    if isinstance(fid, str) and fid:
        return fid
    return None


def _load_json(path: Path) -> Tuple[Optional[Any], Optional[str]]:
    if not path.is_file():
        return None, f"{path.name} does not exist"
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f), None
    except Exception as exc:
        return None, f"failed to parse {path.name}: {exc}"


def check_rule_1(folder: Path) -> Optional[str]:
    missing = [rel for rel in REQUIRED_FILES if not (folder / rel).is_file()]
    if missing:
        return f"missing files: {', '.join(missing)}"
    return None


def check_rule_2(parcels_data: Optional[Any], load_err: Optional[str]) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    if load_err:
        return load_err, []
    if not isinstance(parcels_data, dict) or parcels_data.get("type") != "FeatureCollection":
        return "parcels.geojson is not a GeoJSON FeatureCollection", []
    features = parcels_data.get("features")
    if not isinstance(features, list):
        return "parcels.geojson missing features list", []
    if len(features) != len(EXPECTED_PARCEL_IDS):
        return f"expected {len(EXPECTED_PARCEL_IDS)} features, found {len(features)}", []

    seen_ids: List[str] = []
    for idx, feat in enumerate(features):
        if not isinstance(feat, dict):
            return f"feature {idx} is not an object", features
        geom = feat.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") != "Polygon":
            return f"feature {idx} geometry is not a Polygon", features
        pid = _get_parcel_id(feat)
        if not pid:
            return f"feature {idx} missing parcel id", features
        seen_ids.append(pid)

        props = feat.get("properties") or {}
        role = props.get("role") if isinstance(props, dict) else None
        expected_role = "claim" if pid.startswith("P") else "control"
        if role != expected_role:
            return f"parcel {pid} has role {role!r}, expected {expected_role!r}", features

    if set(seen_ids) != EXPECTED_PARCEL_IDS:
        missing = sorted(EXPECTED_PARCEL_IDS - set(seen_ids))
        extra = sorted(set(seen_ids) - EXPECTED_PARCEL_IDS)
        return f"parcel id mismatch (missing={missing}, extra={extra})", features
    return None, features


def check_rule_3(features: List[Dict[str, Any]], load_err: Optional[str]) -> Optional[str]:
    if load_err:
        return load_err
    if not features:
        return "no parcel features to validate"

    outer_rings: List[Tuple[str, List[List[float]]]] = []
    for idx, feat in enumerate(features):
        pid = _get_parcel_id(feat) or f"feature[{idx}]"
        geom = feat.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") != "Polygon":
            return f"{pid} is not a Polygon"
        coords = geom.get("coordinates")
        if not isinstance(coords, list) or not coords:
            return f"{pid} has empty coordinates"
        for ring_idx, ring in enumerate(coords):
            err = _ring_is_valid(ring)
            if err:
                return f"{pid} ring {ring_idx}: {err}"
        outer_rings.append((pid, coords[0]))

    for i in range(len(outer_rings)):
        for j in range(i + 1, len(outer_rings)):
            pid_a, ring_a = outer_rings[i]
            pid_b, ring_b = outer_rings[j]
            if _rings_overlap(ring_a, ring_b):
                return f"parcels {pid_a} and {pid_b} overlap"
    return None


def check_rule_4(features: List[Dict[str, Any]], load_err: Optional[str]) -> Optional[str]:
    if load_err:
        return load_err
    claim_features = [
        f for f in features
        if (_get_parcel_id(f) or "").startswith("P")
    ]
    if not claim_features:
        return "no claim parcels found"
    for feat in claim_features:
        pid = _get_parcel_id(feat)
        props = feat.get("properties") or {}
        label = props.get("label") if isinstance(props, dict) else None
        if not isinstance(label, str) or "SYNTHETIC" not in label:
            return f"claim parcel {pid} label {label!r} does not contain 'SYNTHETIC'"
    return None


def _read_ndvi_csv(path: Path) -> Tuple[Optional[List[Dict[str, str]]], Optional[List[str]], Optional[str]]:
    if not path.is_file():
        return None, None, "ndvi_timeseries.csv does not exist"
    try:
        with path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if header is None:
                return None, None, "ndvi_timeseries.csv is empty"
            rows: List[Dict[str, str]] = []
            for row_num, raw in enumerate(reader, start=2):
                if len(raw) != len(header):
                    return None, header, f"row {row_num} has {len(raw)} columns, expected {len(header)}"
                rows.append(dict(zip(header, raw)))
            return rows, header, None
    except Exception as exc:
        return None, None, f"failed to read ndvi_timeseries.csv: {exc}"


def check_rule_5(
    ndvi_rows: Optional[List[Dict[str, str]]],
    header: Optional[List[str]],
    csv_err: Optional[str],
    parcel_ids: set,
) -> Tuple[Optional[str], List[Tuple[str, datetime.date]]]:
    if csv_err:
        return csv_err, []
    if header != NDVI_COLUMNS:
        return f"columns {header} != expected {NDVI_COLUMNS}", []
    if not ndvi_rows:
        return "ndvi_timeseries.csv has no data rows", []
    if not parcel_ids:
        return "no parcel IDs available from parcels.geojson", []

    parsed: List[Tuple[str, datetime.date]] = []
    for idx, row in enumerate(ndvi_rows, start=2):
        pid = row["pid"]
        if pid not in parcel_ids:
            return f"row {idx} pid {pid!r} not in parcels.geojson", []
        try:
            dt = datetime.date.fromisoformat(row["date"])
        except ValueError:
            return f"row {idx} invalid date {row['date']!r}", []
        parsed.append((pid, dt))
    return None, parsed


def check_rule_6(
    ndvi_rows: Optional[List[Dict[str, str]]],
    header: Optional[List[str]],
    csv_err: Optional[str],
) -> Optional[str]:
    if csv_err:
        return csv_err
    if not header or "ndvi" not in header:
        return "ndvi column missing"
    if not ndvi_rows:
        return "ndvi_timeseries.csv has no data rows"

    for idx, row in enumerate(ndvi_rows, start=2):
        try:
            val = float(row["ndvi"])
        except ValueError:
            return f"row {idx} non-numeric ndvi {row['ndvi']!r}"
        if not math.isfinite(val) or val < NDVI_MIN or val > NDVI_MAX:
            return f"row {idx} ndvi {val} outside [{NDVI_MIN}, {NDVI_MAX}]"
    return None


def check_rule_7(
    parsed_ndvi: List[Tuple[str, datetime.date]],
    parcel_ids: set,
    event_data: Optional[Any],
) -> Optional[str]:
    if not parcel_ids:
        return "no parcel IDs available from parcels.geojson"
    if not parsed_ndvi:
        return "no valid ndvi_timeseries.csv rows"

    end_year: Optional[int] = None
    if isinstance(event_data, dict) and isinstance(event_data.get("flood_date"), str):
        try:
            end_year = datetime.date.fromisoformat(event_data["flood_date"]).year
        except ValueError:
            end_year = None
    if end_year is None:
        end_year = max(dt.year for _, dt in parsed_ndvi)

    target_years = list(range(end_year - NUM_CALENDAR_YEARS + 1, end_year + 1))
    counts: Dict[Tuple[str, int], int] = {}
    for pid, dt in parsed_ndvi:
        counts[(pid, dt.year)] = counts.get((pid, dt.year), 0) + 1

    for pid in sorted(parcel_ids):
        for yr in target_years:
            c = counts.get((pid, yr), 0)
            if c < MIN_ROWS_PER_YEAR:
                return f"parcel {pid} has {c} rows in {yr} (need >= {MIN_ROWS_PER_YEAR})"
    return None


def check_rule_8(folder: Path, parcel_ids: set) -> Optional[str]:
    path = folder / "flood_stats.csv"
    if not path.is_file():
        return "flood_stats.csv does not exist"
    try:
        with path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if header is None:
                return "flood_stats.csv is empty"
            if header != FLOOD_STATS_COLUMNS:
                return f"columns {header} != expected {FLOOD_STATS_COLUMNS}"
            rows = list(reader)
    except Exception as exc:
        return f"failed to read flood_stats.csv: {exc}"

    if not parcel_ids:
        return "no parcel IDs available from parcels.geojson"

    seen_pids: List[str] = []
    for idx, raw in enumerate(rows, start=2):
        if len(raw) != len(FLOOD_STATS_COLUMNS):
            return f"row {idx} has {len(raw)} columns, expected {len(FLOOD_STATS_COLUMNS)}"
        row = dict(zip(FLOOD_STATS_COLUMNS, raw))
        seen_pids.append(row["pid"])

        try:
            ff = float(row["flooded_fraction"])
        except ValueError:
            return f"row {idx} invalid flooded_fraction {row['flooded_fraction']!r}"
        if not math.isfinite(ff) or ff < 0.0 or ff > 1.0:
            return f"row {idx} flooded_fraction {ff} outside [0, 1]"

        for col in ("vv_pre", "vv_post", "area_ha"):
            try:
                v = float(row[col])
            except ValueError:
                return f"row {idx} invalid {col} {row[col]!r}"
            if not math.isfinite(v):
                return f"row {idx} non-finite {col}"

        pp_str = row["pure_pixels"].strip()
        try:
            pp = int(pp_str)
        except ValueError:
            return f"row {idx} pure_pixels {row['pure_pixels']!r} is not a whole number"
        if pp < 0:
            return f"row {idx} pure_pixels {pp} < 0"

    if len(seen_pids) != len(parcel_ids) or set(seen_pids) != parcel_ids:
        return f"expected one row per parcel ({len(parcel_ids)}), got {len(seen_pids)} rows"
    return None


def check_rule_9(
    event_data: Optional[Any],
    event_err: Optional[str],
    features: List[Dict[str, Any]],
) -> Optional[str]:
    if event_err:
        return event_err
    if not isinstance(event_data, dict):
        return "event.json must be a JSON object"

    missing = [k for k in EVENT_REQUIRED_KEYS if k not in event_data]
    if missing:
        return f"missing keys: {', '.join(missing)}"

    if not isinstance(event_data["name"], str) or not event_data["name"].strip():
        return "name must be a non-empty string"
    if not isinstance(event_data["synthetic_note"], str) or not event_data["synthetic_note"].strip():
        return "synthetic_note must be a non-empty string"

    flood_date = event_data["flood_date"]
    if not isinstance(flood_date, str):
        return "flood_date must be a YYYY-MM-DD string"
    try:
        datetime.date.fromisoformat(flood_date)
    except ValueError:
        return f"invalid flood_date {flood_date!r}"

    hw = event_data["harvest_window_mmdd"]
    if not isinstance(hw, list) or len(hw) != 2:
        return "harvest_window_mmdd must be a 2-element list"
    for item in hw:
        if not isinstance(item, str):
            return f"invalid harvest_window_mmdd entry {item!r}"
        try:
            datetime.date.fromisoformat(f"2000-{item}")
        except ValueError:
            return f"invalid harvest_window_mmdd entry {item!r}"

    bounds = event_data["bounds"]
    if not isinstance(bounds, list) or len(bounds) != 4 or not all(_is_number(b) for b in bounds):
        return "bounds must be [west, south, east, north] numbers"
    west, south, east, north = bounds
    if not (west < east and south < north):
        return f"invalid bounds ordering: {bounds}"

    if not features:
        return "no parcels available to check centroids against bounds"
    for idx, feat in enumerate(features):
        pid = _get_parcel_id(feat) or f"feature[{idx}]"
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") if isinstance(geom, dict) else None
        if not isinstance(coords, list) or not coords or not coords[0]:
            return f"{pid} has no coordinates for centroid check"
        cx, cy = _polygon_centroid(coords[0])
        if not (west <= cx <= east and south <= cy <= north):
            return f"parcel {pid} centroid ({cx:.4f}, {cy:.4f}) outside bounds {bounds}"
    return None


def check_rule_10(folder: Path) -> Optional[str]:
    try:
        from PIL import Image
    except ImportError as exc:
        return f"Pillow not installed: {exc}"

    for rel in PNG_FILES:
        path = folder / rel
        if not path.is_file():
            return f"{rel} does not exist"
        try:
            with Image.open(path) as img:
                img.verify()
        except Exception as exc:
            return f"failed to open {rel} with Pillow: {exc}"
    return None


def run_checks(folder: Path) -> int:
    parcels_data, parcels_err = _load_json(folder / "parcels.geojson")
    event_data, event_err = _load_json(folder / "event.json")

    r1 = check_rule_1(folder)
    r2, features = check_rule_2(parcels_data, parcels_err)
    r3 = check_rule_3(features, parcels_err)
    r4 = check_rule_4(features, parcels_err)

    parcel_ids = {_get_parcel_id(f) for f in features if _get_parcel_id(f)}
    ndvi_rows, ndvi_header, ndvi_err = _read_ndvi_csv(folder / "ndvi_timeseries.csv")
    r5, parsed_ndvi = check_rule_5(ndvi_rows, ndvi_header, ndvi_err, parcel_ids)
    r6 = check_rule_6(ndvi_rows, ndvi_header, ndvi_err)
    r7 = check_rule_7(parsed_ndvi, parcel_ids, event_data)
    r8 = check_rule_8(folder, parcel_ids)
    r9 = check_rule_9(event_data, event_err, features)
    r10 = check_rule_10(folder)

    results = [
        ("1. files exist", r1),
        ("2. parcels.geojson features & roles", r2),
        ("3. parcel geometries valid & non-overlapping", r3),
        ("4. claim labels contain SYNTHETIC", r4),
        ("5. ndvi_timeseries.csv schema, dates & pids", r5),
        ("6. ndvi values in [-0.2, 1.0]", r6),
        ("7. >= 15 rows per parcel in last 4 calendar years", r7),
        ("8. flood_stats.csv schema & ranges", r8),
        ("9. event.json schema & centroids in bounds", r9),
        ("10. PNG files open with Pillow", r10),
    ]

    failures = 0
    for name, err in results:
        if err is None:
            print(f"PASS {name}")
        else:
            failures += 1
            print(f"FAIL {name}: {err}")

    if failures == 0:
        print("ALL CHECKS PASSED")
        return 0
    print(f"{failures} CHECKS FAILED")
    return 1


def main() -> int:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data_fixture")
    return run_checks(folder)


if __name__ == "__main__":
    sys.exit(main())
