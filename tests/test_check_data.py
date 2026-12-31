import csv
import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_data  # noqa: E402


def _make_square(lon0: float, lat0: float, size: float = 0.01):
    return [[
        [lon0, lat0],
        [lon0 + size, lat0],
        [lon0 + size, lat0 + size],
        [lon0, lat0 + size],
        [lon0, lat0],
    ]]


def _build_valid_dataset(root: Path) -> None:
    ids = ["P1", "P2", "P3", "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8"]
    features = []
    for idx, pid in enumerate(ids):
        lon0 = 75.0 + idx * 0.02
        lat0 = 19.0
        role = "claim" if pid.startswith("P") else "control"
        label = f"{pid} SYNTHETIC parcel" if role == "claim" else f"{pid} control"
        features.append({
            "type": "Feature",
            "properties": {"id": pid, "role": role, "label": label},
            "geometry": {"type": "Polygon", "coordinates": _make_square(lon0, lat0)},
        })

    (root / "parcels.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features}),
        encoding="utf-8",
    )

    with (root / "ndvi_timeseries.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pid", "date", "ndvi", "n_pixels"])
        for pid in ids:
            for yr in (2021, 2022, 2023, 2024):
                for m_idx in range(15):
                    dt = datetime.date(yr, 1, 1) + datetime.timedelta(days=m_idx * 10)
                    writer.writerow([pid, dt.isoformat(), "0.45", "25"])

    with (root / "flood_stats.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pid", "flooded_fraction", "vv_pre", "vv_post", "area_ha", "pure_pixels"])
        for pid in ids:
            writer.writerow([pid, "0.5", "-10.2", "-15.4", "2.5", "12"])

    (root / "event.json").write_text(
        json.dumps({
            "name": "SYNTHETIC Test Flood",
            "flood_date": "2024-09-15",
            "bounds": [74.9, 18.9, 75.5, 19.2],
            "harvest_window_mmdd": ["10-15", "11-30"],
            "synthetic_note": "All parcels are SYNTHETIC",
        }),
        encoding="utf-8",
    )

    img_dir = root / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    for name in ("before.png", "after.png", "flood.png"):
        Image.new("RGB", (8, 8), color=(10, 20, 30)).save(img_dir / name)


class TestCheckData(unittest.TestCase):
    def test_empty_folder_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = check_data.run_checks(Path(tmp))
            self.assertEqual(code, 1)

    def test_valid_dataset_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_valid_dataset(root)
            code = check_data.run_checks(root)
            self.assertEqual(code, 0)

    def test_overlapping_parcels_fail_rule_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_valid_dataset(root)
            geo = json.loads((root / "parcels.geojson").read_text(encoding="utf-8"))
            # Make P2 overlap P1
            geo["features"][1]["geometry"]["coordinates"] = _make_square(75.005, 19.005)
            (root / "parcels.geojson").write_text(json.dumps(geo), encoding="utf-8")
            self.assertIsNotNone(check_data.check_rule_3(geo["features"], None))
            self.assertEqual(check_data.run_checks(root), 1)

    def test_bad_ndvi_range_fails_rule_6(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_valid_dataset(root)
            with (root / "ndvi_timeseries.csv").open("a", encoding="utf-8", newline="") as f:
                csv.writer(f).writerow(["P1", "2024-06-01", "1.2", "20"])
            self.assertEqual(check_data.run_checks(root), 1)

    def test_centroid_outside_bounds_fails_rule_9(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_valid_dataset(root)
            ev = json.loads((root / "event.json").read_text(encoding="utf-8"))
            ev["bounds"] = [74.9, 18.9, 75.05, 19.2]
            (root / "event.json").write_text(json.dumps(ev), encoding="utf-8")
            self.assertEqual(check_data.run_checks(root), 1)

    def test_corrupt_png_fails_rule_10(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_valid_dataset(root)
            (root / "images" / "flood.png").write_bytes(b"not a png")
            self.assertEqual(check_data.run_checks(root), 1)


if __name__ == "__main__":
    unittest.main()
