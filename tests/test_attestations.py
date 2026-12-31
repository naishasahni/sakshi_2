import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.main import app  # noqa: E402


class TestAttestations(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = os.environ.get("SAKSHI_DB")
        self._old_data = os.environ.get("SAKSHI_DATA_DIR")
        os.environ["SAKSHI_DB"] = str(Path(self._tmp.name) / "test.db")
        os.environ["SAKSHI_DATA_DIR"] = str(REPO_ROOT / "data_fixture")
        self.client = TestClient(app)

    def tearDown(self):
        if self._old_db is None:
            os.environ.pop("SAKSHI_DB", None)
        else:
            os.environ["SAKSHI_DB"] = self._old_db
        if self._old_data is None:
            os.environ.pop("SAKSHI_DATA_DIR", None)
        else:
            os.environ["SAKSHI_DATA_DIR"] = self._old_data
        self._tmp.cleanup()

    def test_create_link_submit_and_view_in_claim(self):
        # Create a claim for parcel P1, then a link for it.
        cid = self.client.post("/api/claims", json={"parcel_id": "P1"}).json()["id"]
        res = self.client.post(f"/api/claims/{cid}/attest-links")
        self.assertEqual(res.status_code, 200)
        link = res.json()
        token = link["token"]
        self.assertIn(token, link["url"])

        # Fetch link details for UI.
        info = self.client.get(f"/api/attest-links/{token}")
        self.assertEqual(info.status_code, 200)
        self.assertEqual(info.json()["claim_id"], cid)
        self.assertIsNone(info.json()["used_at"])

        # Submit attestation payload.
        payload = {
            "respondent": {
                "name": "Mahesh Kale (SYNTHETIC)",
                "household_id": "HH-04",
                "relation": "neighbour",
            },
            "answers": {
                "cultivated_by_claimant": True,
                "flooded": True,
                "note": "Water stood for 3 days.",
            },
            "geo": None,
            "device_id": "dev-test-123",
            "submitted_at": "2026-12-31T04:00:00Z",
        }
        sub = self.client.post(f"/api/attest/{token}", json=payload)
        self.assertEqual(sub.status_code, 200)
        self.assertEqual(sub.json()["payload"], payload)

        # Reuse is rejected.
        dup = self.client.post(f"/api/attest/{token}", json=payload)
        self.assertEqual(dup.status_code, 409)

        # Record appears in GET /api/claims/P1.
        claim = self.client.get(f"/api/claims/{cid}")
        self.assertEqual(claim.status_code, 200)
        attestations = claim.json()["attestations"]
        self.assertEqual(len(attestations), 1)
        self.assertEqual(attestations[0]["payload"], payload)

    def test_serve_attest_html(self):
        res = self.client.get("/attest.html")
        self.assertEqual(res.status_code, 200)
        self.assertIn("SYNTHETIC", res.text)


if __name__ == "__main__":
    unittest.main()
