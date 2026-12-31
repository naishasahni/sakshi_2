import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import fetch_ndvi  # noqa: E402


class TestFetchNdvi(unittest.TestCase):
    def test_years_to_fetch(self):
        self.assertEqual(
            fetch_ndvi.years_to_fetch("2025-09-22"),
            [2022, 2023, 2024, 2025],
        )

    def test_deduplicate_drops_none_and_merges_overlaps(self):
        raw = [
            {"pid": "P2", "date": "2024-05-01", "median": 0.40, "count": 10},
            {"pid": "P1", "date": "2024-05-02", "median": None, "count": 0},
            {"pid": "P1", "date": "2024-05-01", "median": 0.30, "count": 8},
            {"pid": "P1", "date": "2024-05-01", "median": 0.50, "count": 15},
            {"pid": "P1", "date": "2024-05-01", "median": 0.40, "count": 12},
        ]
        merged = fetch_ndvi.deduplicate_rows(raw)
        self.assertEqual(
            merged,
            [
                ("P1", "2024-05-01", 0.40, 15),
                ("P2", "2024-05-01", 0.40, 10),
            ],
        )

    def test_write_ndvi_csv_and_counts(self):
        rows = [
            ("P1", "2024-01-05", 0.21234, 12),
            ("P1", "2025-01-05", 0.31234, 14),
            ("P2", "2025-01-10", 0.5, 20),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ndvi_timeseries.csv"
            fetch_ndvi.write_ndvi_csv(out, rows)
            with out.open("r", encoding="utf-8", newline="") as f:
                data = list(csv.reader(f))
        self.assertEqual(
            data,
            [
                ["pid", "date", "ndvi", "n_pixels"],
                ["P1", "2024-01-05", "0.2123", "12"],
                ["P1", "2025-01-05", "0.3123", "14"],
                ["P2", "2025-01-10", "0.5000", "20"],
            ],
        )
        self.assertEqual(fetch_ndvi.count_rows_by_year(rows), {2024: 1, 2025: 2})


if __name__ == "__main__":
    unittest.main()
