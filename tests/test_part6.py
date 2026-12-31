import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend import db, main
from backend.scoring import evaluate_checklist, plan_gaps
from backend.trust import signing


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(signing, "KEY_FILE", tmp_path / "server.key")
    monkeypatch.setattr(main, "DATA", "data_fixture")
    return TestClient(main.app)


def test_tables_created_and_claim_lifecycle(client):
    resp = client.post("/api/claims", json={"parcel_id": "P1"})
    assert resp.status_code == 200
    created = resp.json()
    assert created["id"] == "CLM-0001"
    assert created["parcel_id"] == "P1"
    assert created["status"] == "draft"
    assert "SYNTHETIC" in created["farmer_label"]

    con = sqlite3.connect(db.DB)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert {"claims", "attest_links", "attestations", "packets"}.issubset(tables)

    listed = client.get("/api/claims").json()
    assert [c["id"] for c in listed] == ["CLM-0001"]

    detail = client.get("/api/claims/CLM-0001")
    assert detail.status_code == 200
    body = detail.json()
    assert body["parcel"]["properties"]["id"] == "P1"
    assert body["analysis"]["signal"] == "supports_flood_loss"
    assert body["attestations"] == []
    assert body["packets"] == []


def test_claim_negative_cases(client):
    assert client.get("/api/claims/CLM-9999").status_code == 404
    assert client.post("/api/claims", json={"parcel_id": "ZZ"}).status_code == 404
    assert client.post("/api/claims", json={"parcel_id": "C1"}).status_code == 404


def test_map_endpoint_and_static_routes(client):
    resp = client.get("/api/map")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["parcels"]["features"]) == 11
    assert len(data["bounds"]) == 4
    assert data["images"]["before"] == "/data-images/before.png"
    assert client.get("/data-images/before.png").status_code == 200
    assert client.get("/").status_code == 200


def test_p1_ten_item_checklist_and_gap_planner(client):
    claim = client.post("/api/claims", json={"parcel_id": "P1"}).json()
    body = client.get(f"/api/claims/{claim['id']}").json()
    checklist = body["checklist"]
    items = checklist["items"]

    assert [row["id"] for row in items] == list(range(1, 11))
    assert all(row["status"] in {"present", "missing", "uncertain"} for row in items)
    assert all(row["reason"] for row in items)

    by_id = {row["id"]: row for row in items}
    assert by_id[1]["status"] == "present"
    assert by_id[2]["status"] == "present"
    assert by_id[3]["status"] == "present"
    assert by_id[4]["status"] == "uncertain"  # post window overlaps harvest window
    assert by_id[5]["status"] == "missing"    # Part 7 location not collected
    assert by_id[6]["status"] == "missing"    # Part 7 cultivator attestation
    assert by_id[7]["status"] == "missing"    # Part 7 household + device ids
    assert by_id[8]["status"] == "missing"    # Part 7 official signature
    assert by_id[9]["status"] == "present"
    assert by_id[10]["status"] == "present"
    assert checklist["summary"] == "5 of 10 present, 1 uncertain, 4 missing"

    planner = body["gap_planner"]
    assert planner["next_action"] == "Get the village official's countersignature (one phone call)"
    assert planner["minutes"] == 5
    assert "5 min" in planner["why"]
    assert all(alt["action"] != planner["next_action"] for alt in planner["alternatives"])
    assert all(alt["minutes"] > 0 and "min" in alt["why"] for alt in planner["alternatives"])

    # No forbidden score/approval wording anywhere in the response.
    raw = json.dumps(body).lower()
    assert [w for w in ["score", "probab", "approve", "%"] if w in raw] == []


def test_p3_low_pure_pixels_and_conflict_detection(client):
    claim = client.post("/api/claims", json={"parcel_id": "P3"}).json()
    body = client.get(f"/api/claims/{claim['id']}").json()
    by_id = {row["id"]: row for row in body["checklist"]["items"]}
    assert by_id[9]["status"] == "uncertain"
    assert by_id[9]["reason"] == "only 3 uncontaminated pixels"
    assert by_id[3]["status"] == "uncertain"

    # A conflicting attestation makes item 10 uncertain.
    analysis = body["analysis"]
    conflict_att = {
        "respondent": {"name": "A", "household_id": "H1"},
        "device_id": "D1",
        "answers": {"cultivated_by_claimant": True, "flooded": False},
    }
    res = evaluate_checklist(analysis, [conflict_att])
    r10 = {r["id"]: r for r in res["items"]}[10]
    assert r10["status"] == "uncertain"
    assert "send to human review" in r10["reason"]


def test_plan_gaps_handles_no_open_gaps():
    all_present = {
        "items": [
            {"id": i, "label": f"Item {i}", "status": "present", "reason": "ok"}
            for i in range(1, 11)
        ]
    }
    plan = plan_gaps(all_present)
    assert plan["next_action"] == "No further evidence needed."
    assert plan["minutes"] == 0
    assert plan["alternatives"] == []
