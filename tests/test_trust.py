import base64
import re
import zlib

import pytest
from fastapi.testclient import TestClient

from backend import db, main
from backend.trust import signing
from backend.trust.hashing import canon, leaf_hash, merkle_root


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(signing, "KEY_FILE", tmp_path / "server.key")
    monkeypatch.setattr(signing, "KEYS_DIR", tmp_path / "keys")
    monkeypatch.setattr(main, "DATA", "data_fixture")
    return TestClient(main.app)


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    chunks = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\n?endstream", pdf_bytes, re.DOTALL):
        raw = match.group(1)
        try:
            decoded = base64.a85decode(raw, adobe=True) if raw.endswith(b"~>") else raw
            chunks.append(zlib.decompress(decoded).decode("latin-1", errors="ignore"))
        except (zlib.error, ValueError):
            chunks.append(raw.decode("latin-1", errors="ignore"))
    return "\n".join(chunks)


def test_merkle_and_canon_properties():
    assert canon({"b": 1, "a": 2}) == canon({"a": 2, "b": 1})
    assert len(merkle_root([])) == 32

    single = leaf_hash(canon({"i": 0}))
    assert merkle_root([single]) == single

    leaves = [leaf_hash(canon({"i": i})) for i in range(5)]
    r1 = merkle_root(leaves)
    assert r1 == merkle_root(list(leaves))

    changed = list(leaves)
    changed[3] = leaf_hash(canon({"i": 99}))
    assert r1 != merkle_root(changed)

    swapped = list(leaves)
    swapped[0], swapped[1] = swapped[1], swapped[0]
    assert r1 != merkle_root(swapped)


def test_packet_verify_versioning_and_tamper(client):
    claim = client.post("/api/claims", json={"parcel_id": "P1"}).json()
    cid = claim["id"]

    p1 = client.post(f"/api/claims/{cid}/packet").json()
    assert p1["version"] == 1
    assert p1["supersedes"] is None
    assert len(p1["root_hex"]) == 64
    assert p1["data_mode"] == "FIXTURE DATA"
    assert "STUB" not in p1["analysis_mode"]

    v1 = client.get(f"/api/verify/{cid}/1").json()
    assert v1["ok"] is True
    assert v1["bad_items"] == []
    assert v1["root_matches"] is True
    assert v1["signature_ok"] is True
    assert v1["data_mode"] == "FIXTURE DATA"

    # Confirm the stored packet uses 'analysis', records data_mode, and has no STUB label.
    stored = db.get_packet(cid, 1)
    analysis_item = next(i for i in stored["items"] if i["id"] == "analysis")
    assert analysis_item["data"]["data_mode"] == "FIXTURE DATA"
    assert "damage.py" in analysis_item["source"]
    assert "STUB" not in analysis_item["reason"]
    assert "STUB" not in analysis_item["source"]
    assert "STUB" not in analysis_item["data"]["analysis_mode"]

    # Generating v2 supersedes v1 without overwriting it.
    p2 = client.post(f"/api/claims/{cid}/packet").json()
    assert p2["version"] == 2
    assert p2["supersedes"] == 1
    assert client.get(f"/api/verify/{cid}/1").json()["ok"] is True
    assert client.get(f"/api/verify/{cid}/2").json()["ok"] is True

    # Tamper v1: v1 must fail naming the edited item while v2 stays intact.
    tampered = client.post(f"/api/dev/tamper/{cid}").json()
    assert tampered["tampered"] is True
    assert tampered["item_id"] == "analysis"

    v1_after = client.get(f"/api/verify/{cid}/1").json()
    assert v1_after["ok"] is False
    assert v1_after["root_matches"] is False
    assert "analysis" in v1_after["bad_items"]
    assert client.get(f"/api/verify/{cid}/2").json()["ok"] is True


def test_pdf_is_single_page_and_shows_data_mode_and_qr_url(client):
    claim = client.post("/api/claims", json={"parcel_id": "P1"}).json()
    cid = claim["id"]
    pkt = client.post(f"/api/claims/{cid}/packet").json()

    resp = client.get(f"/api/claims/{cid}/packet.pdf?version=1")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    pdf_bytes = resp.content
    assert pdf_bytes.startswith(b"%PDF")
    assert len(re.findall(rb"/Type\s*/Page\b", pdf_bytes)) == 1
    assert b"/Subtype /Image" in pdf_bytes  # QR code image embedded

    text = _extract_pdf_text(pdf_bytes)
    assert "SYNTHETIC DEMO" in text
    assert "FIXTURE DATA" in text
    assert "STUB" not in text
    assert "At least 2 independent attestations" in text
    assert "Packet version: v1" in text
    assert pkt["root_hex"][:16] in text
    assert "demo key, synthetic official" in text
    assert f"verify.html?claim={cid}&version=1" in text
    assert "This packet is decision support." in text
    assert "The authorised officer decides." in text


def test_legacy_analysis_stub_packet_remains_readable(client):
    claim = client.post("/api/claims", json={"parcel_id": "P1"}).json()
    cid = claim["id"]
    client.post(f"/api/claims/{cid}/packet")

    stored = db.get_packet(cid, 1)
    for item in stored["items"]:
        if item["id"] == "analysis":
            item["id"] = "analysis_stub"
            item["data"].pop("data_mode", None)
        if item["id"] == "event_info":
            item["data"].pop("data_mode", None)
    db.update_packet_items(cid, 1, stored["items"])

    resp = client.get(f"/api/claims/{cid}/packet.pdf?version=1")
    assert resp.status_code == 200
    text = _extract_pdf_text(resp.content)
    assert "FIXTURE DATA" in text
    assert "STUB" not in text

    verify_resp = client.get(f"/api/verify/{cid}/1").json()
    assert verify_resp["data_mode"] == "FIXTURE DATA"


def test_pdf_wraps_long_label_and_reason_without_truncation(client):
    claim = client.post("/api/claims", json={"parcel_id": "P1"}).json()
    cid = claim["id"]
    client.post(f"/api/claims/{cid}/packet")

    stored = db.get_packet(cid, 1)
    long_label_tail = "LONG_LABEL_END"
    long_reason_tail = "LONG_REASON_END"
    for item in stored["items"]:
        if item["id"] == "checklist_7":
            item["data"]["label"] = (
                "At least 2 independent attestations from separate households "
                f"and devices verified {long_label_tail}"
            )
            item["data"]["reason"] = (
                "First sentence explaining why evidence is missing. "
                "Second sentence with extra detail about household IDs and device IDs. "
                f"Third sentence that must still wrap cleanly onto another line {long_reason_tail}"
            )
    db.update_packet_items(cid, 1, stored["items"])

    resp = client.get(f"/api/claims/{cid}/packet.pdf?version=1")
    assert resp.status_code == 200
    pdf_bytes = resp.content
    assert len(re.findall(rb"/Type\s*/Page\b", pdf_bytes)) == 1

    text = _extract_pdf_text(pdf_bytes)
    assert long_label_tail in text
    assert long_reason_tail in text


def test_packet_negative_cases(client):
    assert client.post("/api/claims/CLM-9999/packet").status_code == 404
    assert client.get("/api/verify/CLM-9999/1").status_code == 404
    assert client.post("/api/dev/tamper/CLM-9999").status_code == 404
    assert client.get("/api/claims/CLM-9999/packet.pdf?version=1").status_code == 404
