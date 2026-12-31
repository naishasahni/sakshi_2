import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import inject_damage  # noqa: E402


class TestInjectDamage(unittest.TestCase):
    def test_inject_damage_only_affects_target_post_flood(self):
        df = pd.DataFrame([
            {"pid": "P1", "date": "2025-09-21", "ndvi": 0.60, "n_pixels": 50},
            {"pid": "P1", "date": "2025-09-22", "ndvi": 0.60, "n_pixels": 50},
            {"pid": "P1", "date": "2025-12-21", "ndvi": 0.10, "n_pixels": 50},
            {"pid": "P1", "date": "2025-09-25", "ndvi": 0.05, "n_pixels": 50},
            {"pid": "P2", "date": "2025-09-22", "ndvi": 0.60, "n_pixels": 40},
        ])
        out = inject_damage.inject_damage(df, "P1", "2025-09-22", drop=0.35)

        # Pre-flood P1 and other parcel P2 unchanged.
        self.assertAlmostEqual(out.loc[0, "ndvi"], 0.60)
        self.assertAlmostEqual(out.loc[4, "ndvi"], 0.60)

        # On flood date (day 0): 0.60 - 0.35 = 0.25.
        self.assertAlmostEqual(out.loc[1, "ndvi"], 0.25, places=4)

        # Day 90: 0.10 - 0.35 * exp(-1).
        expected_90 = round(0.10 - 0.35 * math.exp(-1.0), 4)
        self.assertAlmostEqual(out.loc[2, "ndvi"], expected_90, places=4)

        # Clipping at -0.2.
        self.assertAlmostEqual(out.loc[3, "ndvi"], -0.2, places=4)

        # Original DataFrame not mutated.
        self.assertAlmostEqual(df.loc[1, "ndvi"], 0.60)

    def test_label_parcel_simulated_is_idempotent(self):
        parcels = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"id": "P1", "label": "Ramesh (SYNTHETIC)"}},
                {"type": "Feature", "properties": {"id": "P2", "label": "Sunita (SYNTHETIC)"}},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "parcels.geojson"
            path.write_text(json.dumps(parcels), encoding="utf-8")

            self.assertTrue(inject_damage.label_parcel_simulated(path, "P1"))
            after_first = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                after_first["features"][0]["properties"]["label"],
                "Ramesh (SYNTHETIC) (SIMULATED DAMAGE)",
            )
            self.assertEqual(
                after_first["features"][1]["properties"]["label"],
                "Sunita (SYNTHETIC)",
            )

            self.assertFalse(inject_damage.label_parcel_simulated(path, "P1"))
            after_second = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                after_second["features"][0]["properties"]["label"],
                "Ramesh (SYNTHETIC) (SIMULATED DAMAGE)",
            )


if __name__ == "__main__":
    unittest.main()
