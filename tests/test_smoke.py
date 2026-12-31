"""Part 8 smoke test (Step 8.5, adapted to skip teammate's Part 7 link/submit stages 4-5)."""

from fastapi.testclient import TestClient

from backend import db, main
from backend.trust import signing


def test_smoke_part8_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", str(tmp_path / "smoke.db"))
    monkeypatch.setattr(signing, "KEY_FILE", tmp_path / "server.key")
    monkeypatch.setattr(signing, "KEYS_DIR", tmp_path / "keys")
    monkeypatch.setattr(main, "DATA", "data_fixture")
    client = TestClient(main.app)

    # 1. Create claim for P1
    r1 = client.post("/api/claims", json={"parcel_id": "P1"})
    assert r1.status_code == 200
    cid = r1.json()["id"]

    # 2. Fetch claim and verify analysis signal
    r2 = client.get(f"/api/claims/{cid}")
    assert r2.status_code == 200
    body = r2.json()
    assert body["analysis"]["signal"] == "supports_flood_loss"

    # 3. Checklist has 10 items with non-empty reasons
    items = body["checklist"]["items"]
    assert len(items) == 10
    assert all(row["reason"] for row in items)

    # 4 & 5. Skipped intentionally: Part 7 attestation links/submissions are built by teammate.

    # 6. Generate packet v1
    p1 = client.post(f"/api/claims/{cid}/packet")
    assert p1.status_code == 200
    assert p1.json()["version"] == 1

    # 7. Verify v1 is ok
    v1 = client.get(f"/api/verify/{cid}/1").json()
    assert v1["ok"] is True

    # 8. Generate packet v2 and verify both v1 and v2 are ok
    p2 = client.post(f"/api/claims/{cid}/packet")
    assert p2.status_code == 200
    assert p2.json()["version"] == 2
    assert p2.json()["supersedes"] == 1
    assert client.get(f"/api/verify/{cid}/1").json()["ok"] is True
    assert client.get(f"/api/verify/{cid}/2").json()["ok"] is True

    # 9. Tamper v1 -> v1 fails and names an item; v2 still passes
    tamper = client.post(f"/api/dev/tamper/{cid}").json()
    assert tamper["tampered"] is True
    v1_bad = client.get(f"/api/verify/{cid}/1").json()
    assert v1_bad["ok"] is False
    assert v1_bad["bad_items"]
    assert client.get(f"/api/verify/{cid}/2").json()["ok"] is True

    # 10. PDF endpoint returns bytes starting with %PDF
    pdf = client.get(f"/api/claims/{cid}/packet.pdf?version=2")
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")
