import json

import pytest
from fastapi.testclient import TestClient

from backend import db, main
from backend.analysis_stub import analyse_parcel
from backend.scoring import checklist
from backend.trust import signing


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Redirect DB and signing key so tests never touch the real sakshi.db or keys/.
    monkeypatch.setattr(db, "DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(signing, "KEY_FILE", tmp_path / "server.key")
    monkeypatch.setattr(main, "DATA", "data_fixture")
    return TestClient(main.app)


@pytest.mark.parametrize("pid", ["UNKNOWN", "C1"])
def test_non_claim_parcel_returns_404(client, pid):
    for path in ("checklist", "next", "ndvi", "statements"):
        assert client.get(f"/parcels/{pid}/{path}").status_code == 404

    payload = {"name": "Test User", "role": "Neighbour", "text": "Water stood here"}
    assert client.post(f"/parcels/{pid}/statements", json=payload).status_code == 404


def test_neighbour_statement_does_not_satisfy_official_row(client):
    payload = {"name": "Ravi", "role": "Neighbour", "text": "Saw water on plot"}
    assert client.post("/parcels/P1/statements", json=payload).status_code == 200

    rows = {row["item"]: row for row in client.get("/parcels/P1/checklist").json()}
    assert rows["Neighbour statement"]["status"] == "present"
    assert rows["Official statement"]["status"] == "missing"

    gaps = {step["gap"] for step in client.get("/parcels/P1/next").json()}
    assert "Neighbour statement" not in gaps
    assert "Official statement" in gaps


def test_official_statement_satisfies_official_row(client):
    payload = {"name": "Meera", "role": "Village official", "text": "Visited flooded field"}
    assert client.post("/parcels/P1/statements", json=payload).status_code == 200

    rows = {row["item"]: row for row in client.get("/parcels/P1/checklist").json()}
    assert rows["Neighbour statement"]["status"] == "missing"
    assert rows["Official statement"]["status"] == "present"


def test_invalid_statement_role_rejected(client):
    payload = {"name": "Sam", "role": "Friend", "text": "Heard about it"}
    assert client.post("/parcels/P1/statements", json=payload).status_code == 422


def test_weak_crop_and_flood_are_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(signing, "KEY_FILE", tmp_path / "server.key")

    (tmp_path / "event.json").write_text(json.dumps({"flood_date": "2025-09-19"}))
    (tmp_path / "flood_stats.csv").write_text(
        "pid,flooded_fraction,vv_pre,vv_post,area_ha,pure_pixels\n"
        "P1,0.05,-10.0,-10.1,1.0,20\n"
    )
    (tmp_path / "ndvi_timeseries.csv").write_text(
        "pid,date,ndvi,n_pixels\n"
        "P1,2025-09-10,0.10,20\n"
    )

    rows = {row["item"]: row for row in checklist("P1", tmp_path)}
    assert rows["Crop before flood"]["status"] == "missing"
    assert rows["Flood on field"]["status"] == "missing"


def test_analyse_parcel_and_parcels_endpoint(client):
    result = analyse_parcel("P3", "data_fixture")
    for key in ("signal", "D", "ci_low", "ci_high", "pure_pixels", "flags"):
        assert key in result
    assert result["signal"] == "low_confidence"
    assert result["pure_pixels"] == 3
    assert "low_pure_pixels" in result["flags"]

    resp = client.get("/parcels")
    assert resp.status_code == 200
    signals = {p["id"]: p["signal"] for p in resp.json()}
    assert signals == {
        "P1": "supports_flood_loss",
        "P2": "seasonal_pattern",
        "P3": "low_confidence",
    }
