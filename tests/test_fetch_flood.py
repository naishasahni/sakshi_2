import csv
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import fetch_flood  # noqa: E402


class TestFetchFlood(unittest.TestCase):
    def test_inclusive_end_date(self):
        self.assertEqual(fetch_flood._inclusive_end_date("2025-09-30"), "2025-10-01")

    def test_format_acquisition_table_sorted(self):
        rows = [
            {"date": "2025-09-25", "orbit_pass": "DESCENDING", "relative_orbit": 34},
            {"date": "2025-09-13", "orbit_pass": "ASCENDING", "relative_orbit": 100},
        ]
        table = fetch_flood.format_acquisition_table(rows)
        lines = table.splitlines()
        self.assertIn("2025-09-13", lines[2])
        self.assertIn("2025-09-25", lines[3])

    def test_compute_area_ha_square(self):
        # 100 m x 100 m approx near lat 19.0, lon 76.2 -> ~1.0 ha
        d_lat = 100.0 / 111_320.0
        d_lon = 100.0 / (111_320.0 * math.cos(math.radians(19.0)))
        geom = {
            "type": "Polygon",
            "coordinates": [[
                [76.2, 19.0],
                [76.2 + d_lon, 19.0],
                [76.2 + d_lon, 19.0 + d_lat],
                [76.2, 19.0 + d_lat],
                [76.2, 19.0],
            ]],
        }
        area = fetch_flood.compute_area_ha(geom)
        self.assertAlmostEqual(area, 1.0, delta=0.05)

    def test_write_flood_stats_csv(self):
        rows = [
            {"pid": "P2", "flooded_fraction": 0.02, "vv_pre": -11.2, "vv_post": -11.4, "area_ha": 0.9, "pure_pixels": 50},
            {"pid": "P1", "flooded_fraction": 0.75, "vv_pre": -10.8, "vv_post": -17.1, "area_ha": 1.2, "pure_pixels": 70},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "flood_stats.csv"
            fetch_flood.write_flood_stats_csv(out, rows)
            with out.open("r", encoding="utf-8", newline="") as f:
                data = list(csv.reader(f))
        self.assertEqual(
            data[0],
            ["pid", "flooded_fraction", "vv_pre", "vv_post", "area_ha", "pure_pixels"],
        )
        self.assertEqual(data[1][0], "P1")
        self.assertEqual(data[1][5], "70")
        self.assertEqual(data[2][0], "P2")


if __name__ == "__main__":
    unittest.main()
