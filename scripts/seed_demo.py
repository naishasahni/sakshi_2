"""Create three SYNTHETIC demo claims in a fresh demo database."""
from fastapi.testclient import TestClient
from shapely.geometry import shape

from backend.main import app, load_parcels

client = TestClient(app)
# parcel: (number of neighbours, official?, did the field flood?)
PLAN = {"P1": (2, True, True), "P2": (1, False, False), "P3": (2, False, True)}


def attest(claim_id, role, n, flooded):
    token = client.post(f"/api/claims/{claim_id}/attest-links?role={role}").json()["token"]
    client.post(f"/api/attest/{token}", json={
        "respondent": {"name": f"Demo {role} {n} (SYNTHETIC)", "household_id": f"{claim_id}-H{n}", "relation": role},
        "answers": {"cultivated_by_claimant": True, "flooded": flooded},
        "device_id": f"{claim_id}-device-{n}",
    }).raise_for_status()


for pid, (neighbours, official, flooded) in PLAN.items():
    claim_id = client.post("/api/claims", json={"parcel_id": pid}).json()["id"]
    for n in range(1, neighbours + 1):
        attest(claim_id, "neighbour", n, flooded)
    if official:
        attest(claim_id, "official", neighbours + 1, flooded)
    if pid == "P1":
        parcel = next(p for p in load_parcels() if p["properties"]["id"] == pid)
        centre = shape(parcel["geometry"]).centroid
        client.post(f"/api/claims/{claim_id}/geotag", json={
            "lat": centre.y, "lon": centre.x, "accuracy_m": 10, "synthetic": True}).raise_for_status()
    result = client.get(f"/api/claims/{claim_id}").json()["checklist"]
    print(claim_id, pid, result["summary"])
