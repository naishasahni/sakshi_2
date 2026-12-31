from backend.scoring import build_analysis_context, evaluate_checklist


def row5(geo):
    analysis = build_analysis_context("P1", "data_fixture")
    claim = {"geotag": geo} if geo else {}
    return evaluate_checklist(analysis, [], claim)["items"][4]


def test_geotag_row():
    lat, lon = build_analysis_context("P1", "data_fixture")["centre"]
    near = {"lat": lat, "lon": lon, "accuracy_m": 10, "synthetic": 1}
    assert row5(None)["status"] == "missing"
    assert row5(near)["status"] == "present"
    assert "SYNTHETIC" in row5(near)["reason"]
    assert row5({**near, "lat": lat + 1})["status"] == "uncertain"
    assert row5({**near, "accuracy_m": 900})["status"] == "uncertain"


def test_geotag_route(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("SAKSHI_DB", str(tmp_path / "t.db"))
    client = TestClient(app)
    cid = client.post("/api/claims", json={"parcel_id": "P1"}).json()["id"]
    body = {"lat": 0, "lon": 0, "accuracy_m": 10}
    assert client.post(f"/api/claims/{cid}/geotag", json=body).status_code == 200
    rows = client.get(f"/api/claims/{cid}").json()["checklist"]["items"]
    assert rows[4]["status"] == "uncertain"
