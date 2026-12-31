import json

import pytest
from fastapi.testclient import TestClient

from backend import db, main
from backend.trust import signing


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(signing, "KEY_FILE", tmp_path / "server.key")
    monkeypatch.setattr(signing, "KEYS_DIR", tmp_path / "keys")
    monkeypatch.setattr(main, "DATA", "data_fixture")
    return TestClient(main.app)


def test_map_includes_signals_for_claim_parcels(client):
    resp = client.get("/api/map")
    assert resp.status_code == 200
    data = resp.json()
    claim_signals = {
        f["properties"]["id"]: f["properties"].get("signal")
        for f in data["parcels"]["features"]
        if f["properties"]["role"] == "claim"
    }
    assert claim_signals == {
        "P1": "supports_flood_loss",
        "P2": "seasonal_pattern",
        "P3": "low_confidence",
    }
    assert data["images"]["flood"] == "/data-images/flood.png"


def test_claim_analysis_includes_aligned_chart_series(client):
    claim = client.post("/api/claims", json={"parcel_id": "P1"}).json()
    body = client.get(f"/api/claims/{claim['id']}").json()
    series = body["analysis"]["series"]

    event = json.load(open("data_fixture/event.json"))
    assert series["flood_date"] == event["flood_date"]

    n = len(series["dates"])
    assert n > 10
    assert len(series["parcel"]) == n
    assert len(series["expected"]) == n
    assert len(series["controls_median"]) == n

    for key in ("parcel", "expected", "controls_median"):
        for v in series[key]:
            assert v is None or (-0.2 <= v <= 1.0)

    # After the flood date, P1's parcel curve drops below its expected curve.
    post_drops = [
        e - p
        for d, p, e in zip(series["dates"], series["parcel"], series["expected"])
        if d > series["flood_date"] and p is not None and e is not None
    ]
    assert post_drops and max(post_drops) > 0.2


def test_officer_and_verify_pages_served(client):
    home = client.get("/")
    assert home.status_code == 200
    html = home.text
    assert "SYNTHETIC DEMO" in html
    assert "data-mode-badge" in html
    assert "STUB" not in html
    assert "maplibre-gl@4.7.1" in html
    assert "chart.js@4.4.4" in html
    assert "/api/map" in html
    assert "/api/claims" in html
    assert "Create neighbour link" in html
    assert "/attest-links" in html
    assert "Add statement" not in html

    verify = client.get("/verify.html")
    assert verify.status_code == 200
    vhtml = verify.text
    assert "/api/verify/" in vhtml
    assert "SYNTHETIC DEMO" in vhtml
    assert "data-mode-badge" in vhtml
    assert "STUB" not in vhtml
    assert "Packet verified, no edits" in vhtml
    assert "Mismatch" in vhtml
