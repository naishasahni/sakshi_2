import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import fetch_images  # noqa: E402


class TestFetchImages(unittest.TestCase):
    def test_compute_padded_bounds(self):
        parcels = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"id": "P1"},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[
                            [76.20, 19.14],
                            [76.22, 19.14],
                            [76.22, 19.16],
                            [76.20, 19.16],
                            [76.20, 19.14],
                        ]],
                    },
                }
            ],
        }
        bounds = fetch_images.compute_padded_bounds(parcels, pad_deg=0.01)
        self.assertEqual(bounds, [76.19, 19.13, 76.23, 19.17])

    def test_write_event_bounds_preserves_other_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event.json"
            path.write_text(
                json.dumps({"name": "Test Event", "flood_date": "2025-09-22", "bounds": [0, 0, 0, 0]}),
                encoding="utf-8",
            )
            fetch_images.write_event_bounds(path, [76.19, 19.13, 76.23, 19.17])
            updated = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(updated["name"], "Test Event")
        self.assertEqual(updated["flood_date"], "2025-09-22")
        self.assertEqual(updated["bounds"], [76.19, 19.13, 76.23, 19.17])


if __name__ == "__main__":
    unittest.main()
