import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.analysis.damage import analyse_claim, analyse_parcel  # noqa: E402

FIXTURE_DIR = REPO_ROOT / "data_fixture"


class TestAnalyseClaim(unittest.TestCase):
    def test_p1_supports_flood_loss(self):
        res = analyse_claim("P1", FIXTURE_DIR)
        self.assertEqual(res["signal"], "supports_flood_loss")
        self.assertLess(res["ci_high"], -0.10)
        self.assertGreaterEqual(res["flooded_fraction"], 0.30)
        self.assertTrue(len(res["reasons"]) > 0)
        self.assertIn("series", res)
        self.assertTrue(len(res["series"]["dates"]) > 0)

    def test_p2_seasonal_pattern(self):
        res = analyse_claim("P2", FIXTURE_DIR)
        self.assertEqual(res["signal"], "seasonal_pattern")
        self.assertLess(res["flooded_fraction"], 0.30)

    def test_p3_low_confidence(self):
        res = analyse_claim("P3", FIXTURE_DIR)
        self.assertEqual(res["signal"], "low_confidence")
        self.assertLess(res["pure_pixels"], 10)

    def test_reproducible_with_seed(self):
        r1 = analyse_claim("P1", FIXTURE_DIR)
        r2 = analyse_claim("P1", FIXTURE_DIR)
        self.assertEqual(r1["D"], r2["D"])
        self.assertEqual(r1["ci_low"], r2["ci_low"])
        self.assertEqual(r1["ci_high"], r2["ci_high"])
        self.assertEqual(r1["pre_D"], r2["pre_D"])

    def test_analyse_parcel_simulated_flag(self):
        sim_res = analyse_parcel("P1", "data_sim")
        real_res = analyse_parcel("P1", "data")
        self.assertTrue(sim_res["simulated"])
        self.assertFalse(real_res["simulated"])


if __name__ == "__main__":
    unittest.main()
