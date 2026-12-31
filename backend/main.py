"""FastAPI backend for SAKSHI (SYNTHETIC flood-loss claim prototype)."""

import json
import os
from datetime import datetime, timezone
from typing import Literal, Optional

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.analysis.damage import analyse_parcel
from backend.db import (
    set_geotag,
    add_attestation,
    add_statement,
    create_attest_link,
    create_claim,
    get_attest_link,
    get_attestations,
    get_claim,
    get_packets,
    get_statements,
    list_claims,
)
from backend.trust.signing import official_bytes, public_hex, sign
from backend.packet import create_packet, make_pdf, tamper_packet, verify_packet
from backend.scoring import (
    build_analysis_context,
    checklist,
    data_mode_label,
    evaluate_checklist,
    next_evidence,
    plan_gaps,
)

app = FastAPI(title="SAKSHI API (SYNTHETIC)")
DATA = os.environ.get("SAKSHI_DATA", "data_fixture")


def load_json(name: str):
    with open(f"{DATA}/{name}") as f:
        return json.load(f)


def load_parcels():
    return load_json("parcels.geojson")["features"]


def get_claim_parcel(pid: str):
    """Return the GeoJSON feature for a claim parcel, or raise 404."""
    for feature in load_parcels():
        props = feature["properties"]
        if props["id"] == pid and props["role"] == "claim":
            return feature
    raise HTTPException(status_code=404, detail="Unknown claim parcel")


def require_claim(claim_id: str):
    claim = get_claim(claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")
    return claim


class ClaimCreate(BaseModel):
    parcel_id: str


class Respondent(BaseModel):
    name: str = Field(..., min_length=1)
    household_id: str = Field(..., min_length=1)
    relation: str = Field(..., min_length=1)


class AttestAnswers(BaseModel):
    cultivated_by_claimant: bool
    flooded: bool
    note: str = ""


class GeoInfo(BaseModel):
    lat: float
    lon: float
    accuracy_m: float
    captured_at: str


class AttestationPayload(BaseModel):
    respondent: Respondent
    answers: AttestAnswers
    geo: Optional[GeoInfo] = None
    device_id: str = Field(..., min_length=1)
    submitted_at: Optional[str] = None


class Geotag(BaseModel):
    lat: float
    lon: float
    accuracy_m: float
    synthetic: bool = False


@app.post("/api/claims/{claim_id}/geotag")
def api_set_geotag(claim_id: str, body: Geotag):
    require_claim(claim_id)
    set_geotag(claim_id, **body.model_dump())
    return {"saved": True}


class Statement(BaseModel):
    name: str
    role: Literal["Neighbour", "Village official"]
    text: str


@app.post("/api/claims")
def api_create_claim(body: ClaimCreate):
    feature = get_claim_parcel(body.parcel_id)
    return create_claim(body.parcel_id, feature["properties"]["label"])


@app.get("/api/claims")
def api_list_claims():
    return list_claims()


def claim_evidence(claim):
    parcel = get_claim_parcel(claim["parcel_id"])
    event = load_json("event.json")
    analysis = build_analysis_context(claim["parcel_id"], DATA)
    attestations = get_attestations(claim["id"])
    result = evaluate_checklist(analysis, attestations, claim)
    return parcel, event, analysis, attestations, result


@app.get("/api/claims/{claim_id}")
def api_get_claim(claim_id: str):
    claim = require_claim(claim_id)
    parcel, event, analysis, attestations, result = claim_evidence(claim)
    return {
        "claim": claim,
        "parcel": parcel,
        "event": event,
        "analysis": analysis,
        "attestations": attestations,
        "checklist": result,
        "gap_planner": plan_gaps(result),
        "packets": get_packets(claim_id),
        "data_mode": data_mode_label(DATA),
    }


@app.post("/api/claims/{claim_id}/attest-links")
def api_create_attest_link(claim_id: str, role: Literal["neighbour", "official"] = "neighbour"):
    require_claim(claim_id)
    link = create_attest_link(claim_id, role)
    return {**link, "url": f"/attest.html?token={link['token']}"}


@app.get("/api/attest-links/{token}")
def api_get_attest_link(token: str):
    link = get_attest_link(token)
    if not link:
        raise HTTPException(status_code=404, detail="Attestation link not found")
    claim = require_claim(link["claim_id"])
    crop = get_claim_parcel(claim["parcel_id"])["properties"].get("crop")
    return {
        **link,
        "claim": {**claim, "claimant_label": claim["farmer_label"], "crop": crop},
        "synthetic_note": "All names and parcels are SYNTHETIC.",
    }


@app.post("/api/attest/{token}")
def api_submit_attestation(token: str, body: AttestationPayload):
    link = get_attest_link(token)
    if not link:
        raise HTTPException(status_code=404, detail="Attestation link not found")
    if link["used_at"] is not None:
        raise HTTPException(status_code=409, detail="Attestation link already used")
    payload = body.model_dump()
    if not payload.get("submitted_at"):
        payload["submitted_at"] = datetime.now(timezone.utc).isoformat()
    if link["role"] == "official":
        payload["respondent"]["relation"] = "village official"
        payload["official"] = {
            "signature": sign("official", official_bytes(link["claim_id"], payload)),
            "public_key": public_hex("official"),
        }
    return add_attestation(link["claim_id"], token, payload)


@app.post("/api/claims/{claim_id}/packet")
def api_create_packet(claim_id: str):
    claim = require_claim(claim_id)
    return create_packet(claim, *claim_evidence(claim), DATA)


@app.get("/api/verify/{claim_id}/{version}")
def api_verify_packet(claim_id: str, version: int):
    result = verify_packet(claim_id, version)
    if not result:
        raise HTTPException(status_code=404, detail="Packet not found")
    return result


@app.post("/api/dev/tamper/{claim_id}")
def api_dev_tamper(claim_id: str, version: int = 1):
    if os.environ.get("DISABLE_TAMPER"):
        raise HTTPException(status_code=404, detail="Not available")
    result = tamper_packet(claim_id, version)
    if not result:
        raise HTTPException(status_code=404, detail="Packet not found")
    return result


@app.get("/api/claims/{claim_id}/packet.pdf")
def api_packet_pdf(claim_id: str, version: Optional[int] = None):
    try:
        pdf_bytes = make_pdf(claim_id, version)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    label = version if version is not None else "latest"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{claim_id}-v{label}.pdf"'},
    )


@app.get("/api/dashboard")
def api_dashboard():
    """One claim per parcel, most complete evidence first. Counts only, no score."""
    rows, seen = [], set()
    for claim in sorted(list_claims(), key=lambda c: c["id"]):
        if claim["parcel_id"] in seen:
            continue
        seen.add(claim["parcel_id"])
        result = claim_evidence(claim)[-1]
        row = {"parcel": claim["parcel_id"], "name": claim["farmer_label"],
               "next": plan_gaps(result)["next_action"]}
        for status in ("present", "uncertain", "missing"):
            row[status] = sum(item["status"] == status for item in result["items"])
        rows.append(row)
    return sorted(rows, key=lambda r: (-r["present"], r["missing"]))


@app.get("/api/map")
def api_map():
    geojson = load_json("parcels.geojson")
    for feature in geojson["features"]:
        props = feature["properties"]
        if props["role"] == "claim":
            props["signal"] = analyse_parcel(props["id"], DATA)["signal"]
    return {
        "parcels": geojson,
        "bounds": load_json("event.json")["bounds"],
        "images": {name: f"/data-images/{name}.png" for name in ("before", "after", "flood")},
        "data_mode": data_mode_label(DATA),
    }


@app.get("/parcels")
def parcels():
    return [
        {**p["properties"], "signal": analyse_parcel(p["properties"]["id"], DATA)["signal"]}
        for p in load_parcels()
        if p["properties"]["role"] == "claim"
    ]


@app.get("/parcels/{pid}/checklist")
def parcel_checklist(pid: str):
    get_claim_parcel(pid)
    return checklist(pid, DATA)


@app.get("/parcels/{pid}/next")
def parcel_next(pid: str):
    get_claim_parcel(pid)
    return next_evidence(pid, DATA)


@app.get("/parcels/{pid}/statements")
def list_statements(pid: str):
    get_claim_parcel(pid)
    return get_statements(pid)


@app.post("/parcels/{pid}/statements")
def new_statement(pid: str, s: Statement):
    get_claim_parcel(pid)
    add_statement(pid, f"{s.name} (SYNTHETIC)", s.role, s.text)
    return {"saved": True}


@app.get("/parcels/{pid}/ndvi")
def parcel_ndvi(pid: str):
    get_claim_parcel(pid)
    flood = load_json("event.json")["flood_date"]
    df = pd.read_csv(f"{DATA}/ndvi_timeseries.csv")
    rows = df[(df.pid == pid) & df.date.str.startswith(flood[:4])]
    return {"flood_date": flood, "points": rows[["date", "ndvi"]].to_dict("records")}


@app.get("/fields")
def fields():
    return load_json("parcels.geojson")


app.mount("/images", StaticFiles(directory=f"{DATA}/images"), name="images")
app.mount("/data-images", StaticFiles(directory=f"{DATA}/images"), name="data-images")
# Mount frontend last so it never shadows API routes.
app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")
