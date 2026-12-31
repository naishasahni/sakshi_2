"""Evidence completeness table for the demo claims. Run run_demo.py once first."""
import os
import sys

sys.path.insert(0, ".")
os.environ.setdefault("SAKSHI_DATA", "data_sim")
os.environ["SAKSHI_DB"] = "demo.db"

from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)
lines = ["| Claim | Parcel | Present | Uncertain | Missing |", "|---|---|---|---|---|"]
for claim in client.get("/api/claims").json():
    items = client.get(f"/api/claims/{claim['id']}").json()["checklist"]["items"]
    counts = [sum(i["status"] == s for i in items) for s in ("present", "uncertain", "missing")]
    lines.append(f"| {claim['id']} | {claim['parcel_id']} | " + " | ".join(map(str, counts)) + " |")
table = "\n".join(lines)
print(table)
with open("eval/completeness.md", "w", encoding="utf-8") as f:
    f.write("Data: simulated scenario, synthetic claims.\n\n" + table + "\n")
