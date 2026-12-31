import io
import json
import os
from datetime import datetime, timezone

import qrcode
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

from backend.db import get_claim, get_packet, get_packets, save_packet, update_packet_items
from backend.scoring import data_mode_label, plan_gaps
from backend.trust.hashing import canon, leaf_hash, merkle_root
from backend.trust.signing import sign, verify

ANALYSIS_MODE = "damage_analysis (backend/analysis/damage.py)"

CLOSING_LINE = (
    "This packet is decision support. It does not establish legal ownership "
    "and does not approve compensation. The authorised officer decides."
)


def _strip_hash(item: dict) -> dict:
    return {k: v for k, v in item.items() if k != "hash_hex"}


def _find_analysis_item(items: list[dict]):
    """Read new 'analysis' packets while keeping legacy 'analysis_stub' packets readable."""
    for item_id in ("analysis", "analysis_stub"):
        found = next((i for i in items if i["id"] == item_id), None)
        if found is not None:
            return found
    return None


def _packet_data_mode(packet: dict) -> str:
    """Read data_mode from a stored packet, or derive it from stored source paths."""
    by_id = {item["id"]: item for item in packet["items"]}
    analysis_item = _find_analysis_item(packet["items"])
    if analysis_item and analysis_item.get("data", {}).get("data_mode"):
        return analysis_item["data"]["data_mode"]
    event_item = by_id.get("event_info")
    if event_item and event_item.get("data", {}).get("data_mode"):
        return event_item["data"]["data_mode"]
    for item_id in ("event_info", "parcel_info", "flood_stats"):
        src = (by_id.get(item_id) or {}).get("source", "")
        if "/" in src:
            folder = src.split(" ", 1)[0].rsplit("/", 1)[0]
            return data_mode_label(folder)
    return "UNKNOWN DATA MODE"


def build_evidence_items(claim, parcel, event, analysis, attestations, checklist_result, data_dir):
    """Build deterministic evidence items (each with id, type, status, reason, data, source, limits)."""
    data_mode = data_mode_label(data_dir)
    items = [
        {
            "id": "parcel_info",
            "type": "parcel",
            "status": "present",
            "reason": "Parcel boundary loaded from geojson",
            "data": parcel["properties"],
            "source": f"{data_dir}/parcels.geojson (SYNTHETIC)",
            "limits": "Synthetic parcel boundary for demo only.",
        },
        {
            "id": "event_info",
            "type": "event",
            "status": "present",
            "reason": "Flood event metadata loaded",
            "data": {
                "name": event["name"],
                "flood_date": event["flood_date"],
                "harvest_window_mmdd": event["harvest_window_mmdd"],
                "data_mode": data_mode,
                "synthetic_note": event.get("synthetic_note", "SYNTHETIC"),
            },
            "source": f"{data_dir}/event.json (SYNTHETIC)",
            "limits": "Single flood event; thresholds tuned for this prototype only.",
        },
        {
            "id": "analysis",
            "type": "analysis",
            "status": analysis["signal"],
            "reason": "Satellite NDVI difference-in-differences analysis (backend/analysis/damage.py)",
            "data": {
                "analysis_mode": ANALYSIS_MODE,
                "data_mode": data_mode,
                "signal": analysis["signal"],
                "D": analysis["D"],
                "ci_low": analysis["ci_low"],
                "ci_high": analysis["ci_high"],
                "pure_pixels": analysis["pure_pixels"],
                "flags": analysis["flags"],
                "pre_ndvi": analysis.get("pre_ndvi"),
                "in_harvest_window": analysis.get("in_harvest_window"),
            },
            "source": "backend/analysis/damage.py (analyse_parcel)",
            "limits": "Satellite-derived estimate; affected by cloud cover, mixed pixels, and harvest timing.",
        },
        {
            "id": "flood_stats",
            "type": "flood_stats",
            "status": "present",
            "reason": "Radar inundation summary loaded from flood_stats.csv",
            "data": {
                "flooded_fraction": analysis["flooded_fraction"],
                "pure_pixels": analysis["pure_pixels"],
                "area_ha": analysis.get("area_ha"),
            },
            "source": f"{data_dir}/flood_stats.csv (SYNTHETIC)",
            "limits": "Simple radar flood thresholds are less reliable over tall standing crops.",
        },
    ]

    for att in attestations:
        items.append(
            {
                "id": f"attestation_{att['id']}",
                "type": "attestation",
                "status": "present",
                "reason": "Attestation record included in packet",
                "data": {"payload": att["payload"], "created_at": att["created_at"]},
                "source": "attestations table (SYNTHETIC)",
                "limits": "Synthetic respondent; demo official key when countersigned.",
            }
        )

    for row in checklist_result["items"]:
        items.append(
            {
                "id": f"checklist_{row['id']}",
                "type": "checklist",
                "status": row["status"],
                "reason": row["reason"],
                "data": row,
                "source": "backend/scoring.py (rule-based)",
                "limits": "Decision support only; no score or approval decision.",
            }
        )

    return items


def create_packet(claim, parcel, event, analysis, attestations, checklist_result, data_dir):
    """Hash items, compute Merkle root, sign with issuer key, and store a new version."""
    raw_items = build_evidence_items(
        claim, parcel, event, analysis, attestations, checklist_result, data_dir
    )
    leaves = [leaf_hash(canon(item)) for item in raw_items]
    stored_items = [{**item, "hash_hex": leaf.hex()} for item, leaf in zip(raw_items, leaves)]

    root_bytes = merkle_root(leaves)
    root_hex = root_bytes.hex()
    signature_hex = sign("issuer", root_bytes)
    created_at = datetime.now(timezone.utc).isoformat()

    saved = save_packet(claim["id"], root_hex, signature_hex, json.dumps(stored_items), created_at)
    saved["items_count"] = len(stored_items)
    saved["analysis_mode"] = ANALYSIS_MODE
    saved["data_mode"] = data_mode_label(data_dir)
    return saved


def verify_packet(claim_id: str, version: int):
    """Recompute item hashes and Merkle root and verify the issuer signature."""
    packet = get_packet(claim_id, version)
    if not packet:
        return None

    bad_items = []
    leaves = []
    for entry in packet["items"]:
        stored_hash = entry.get("hash_hex", "")
        recomputed = leaf_hash(canon(_strip_hash(entry)))
        if recomputed.hex() != stored_hash:
            bad_items.append(entry["id"])
        leaves.append(recomputed)

    recomputed_root = merkle_root(leaves).hex()
    root_matches = recomputed_root == packet["root_hex"]
    signature_ok = verify("issuer", bytes.fromhex(packet["root_hex"]), packet["signature_hex"])
    ok = (not bad_items) and root_matches and signature_ok

    analysis_item = _find_analysis_item(packet["items"])
    return {
        "ok": ok,
        "bad_items": bad_items,
        "root_matches": root_matches,
        "signature_ok": signature_ok,
        "claim_id": claim_id,
        "version": version,
        "root_hex": packet["root_hex"],
        "supersedes": packet["supersedes"],
        "data_mode": _packet_data_mode(packet),
        "analysis_mode": (analysis_item or {}).get("data", {}).get("analysis_mode", ANALYSIS_MODE),
    }


def tamper_packet(claim_id: str, version: int = 1):
    """Dev-only demo: change one stored evidence value without updating its hash."""
    packet = get_packet(claim_id, version)
    if not packet:
        return None

    items = packet["items"]
    target = _find_analysis_item(items) or items[0]
    if "D" in target.get("data", {}):
        target["data"]["D"] = round(float(target["data"]["D"]) + 0.5, 2)
    else:
        target["data"]["tampered"] = True

    update_packet_items(claim_id, version, items)
    return {
        "tampered": True,
        "claim_id": claim_id,
        "version": version,
        "item_id": target["id"],
    }


def _draw_wrapped(pdf, text, x, y, max_width, font_name="Helvetica", font_size=8.5, leading=10.5):
    pdf.setFont(font_name, font_size)
    for line in simpleSplit(text, font_name, font_size, max_width):
        pdf.drawString(x, y, line)
        y -= leading
    return y


def _qr_image_reader(url: str) -> ImageReader:
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def make_pdf(claim_id: str, version: int | None = None) -> bytes:
    """Render one A4 PDF packet with checklist, uncertainty list, data mode, and QR code."""
    claim = get_claim(claim_id)
    if not claim:
        raise FileNotFoundError(f"Claim not found: {claim_id}")

    if version is None:
        all_packets = get_packets(claim_id)
        if not all_packets:
            raise FileNotFoundError(f"No packets found for claim: {claim_id}")
        version = all_packets[-1]["version"]

    packet = get_packet(claim_id, version)
    if not packet:
        raise FileNotFoundError(f"Packet not found: {claim_id} v{version}")

    by_id = {item["id"]: item for item in packet["items"]}
    parcel_props = by_id["parcel_info"]["data"]
    event_data = by_id["event_info"]["data"]
    analysis_item = _find_analysis_item(packet["items"])
    analysis_data = analysis_item["data"]
    data_mode = _packet_data_mode(packet)
    checklist_items = [
        item["data"]
        for item in sorted(
            (i for i in packet["items"] if i["type"] == "checklist"),
            key=lambda x: x["data"]["id"],
        )
    ]
    present = sum(1 for r in checklist_items if r["status"] == "present")
    uncertain = sum(1 for r in checklist_items if r["status"] == "uncertain")
    missing = sum(1 for r in checklist_items if r["status"] == "missing")
    summary = f"{present} of {len(checklist_items)} present, {uncertain} uncertain, {missing} missing"
    checklist_result = {"summary": summary, "items": checklist_items}
    gap_plan = plan_gaps(checklist_result)

    base_url = os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")
    verify_url = f"{base_url}/verify.html?claim={claim_id}&version={version}"

    buf = io.BytesIO()
    width, height = A4
    margin = 36
    usable = width - 2 * margin
    pdf = canvas.Canvas(buf, pagesize=A4)
    pdf.setTitle(f"SAKSHI Packet {claim_id} v{version}")

    y = height - margin
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(margin, y, "SAKSHI Claim Evidence Packet")
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawRightString(width - margin, y, "SYNTHETIC DEMO")
    y -= 14

    pdf.setFont("Helvetica-Bold", 8.5)
    pdf.drawString(
        margin,
        y,
        f"DATA MODE: {data_mode}   |   Farmers, parcels, and attestations are SYNTHETIC.",
    )
    y -= 18

    # Claim, parcel, farmer, flood date
    pdf.setFont("Helvetica", 9.5)
    pdf.drawString(margin, y, f"Claim ID: {claim_id}   |   Parcel: {parcel_props['id']} ({parcel_props.get('crop', '')})")
    y -= 13
    pdf.drawString(margin, y, f"Farmer: {claim['farmer_label']}   |   Flood date: {event_data['flood_date']}")
    y -= 13
    pdf.drawString(margin, y, f"Event: {event_data['name']}   |   Signal: {analysis_data['signal']}")
    y -= 18

    # Summary line
    pdf.setFont("Helvetica-Bold", 10.5)
    pdf.drawString(margin, y, f"Checklist summary: {summary}")
    y -= 16

    # 10-row checklist table (wrap both label and reason inside their columns)
    col_id = margin
    col_label = margin + 18
    col_status = margin + 188
    col_reason = margin + 246
    label_width = col_status - col_label - 8
    reason_width = width - margin - col_reason

    pdf.setFont("Helvetica-Bold", 8.5)
    pdf.drawString(col_id, y, "#")
    pdf.drawString(col_label, y, "Checklist item")
    pdf.drawString(col_status, y, "Status")
    pdf.drawString(col_reason, y, "Reason")
    y -= 5
    pdf.line(margin, y, width - margin, y)
    y -= 12

    row_font = "Helvetica"
    row_font_size = 8
    row_leading = 10
    for row in checklist_items:
        pdf.setFont(row_font, row_font_size)
        label_lines = simpleSplit(row["label"], row_font, row_font_size, label_width) or [""]
        reason_lines = simpleSplit(row["reason"], row_font, row_font_size, reason_width) or [""]
        line_count = max(len(label_lines), len(reason_lines))

        pdf.drawString(col_id, y, str(row["id"]))
        pdf.drawString(col_status, y, row["status"].upper())
        for idx in range(line_count):
            line_y = y - idx * row_leading
            if idx < len(label_lines):
                pdf.drawString(col_label, line_y, label_lines[idx])
            if idx < len(reason_lines):
                pdf.drawString(col_reason, line_y, reason_lines[idx])
        y -= line_count * row_leading + 4

    y -= 8
    pdf.line(margin, y, width - margin, y)
    y -= 14

    # Uncertainty list
    pdf.setFont("Helvetica-Bold", 9.5)
    pdf.drawString(margin, y, "Uncertainty list")
    y -= 12
    uncertain_rows = [r for r in checklist_items if r["status"] == "uncertain"]
    if uncertain_rows:
        for r in uncertain_rows:
            y = _draw_wrapped(pdf, f"- #{r['id']} {r['label']}: {r['reason']}", margin, y, usable, font_size=8, leading=10)
    else:
        y = _draw_wrapped(pdf, "- None flagged.", margin, y, usable, font_size=8, leading=10)

    y -= 8

    # Next cheapest evidence
    pdf.setFont("Helvetica-Bold", 9.5)
    pdf.drawString(margin, y, "Next cheapest evidence")
    y -= 12
    next_text = f"{gap_plan['next_action']} ({gap_plan['minutes']} min) — {gap_plan['why']}"
    y = _draw_wrapped(pdf, next_text, margin, y, usable, font_size=8.5, leading=11)

    y -= 10

    # Data sources and limitations (one line per evidence group)
    pdf.setFont("Helvetica-Bold", 9.5)
    pdf.drawString(margin, y, "Evidence sources and limitations")
    y -= 12
    group_lines = []
    seen_types = set()
    for item in packet["items"]:
        if item["type"] in seen_types:
            continue
        seen_types.add(item["type"])
        group_lines.append(f"{item['type']}: {item['source']} — Limit: {item['limits']}")
    for line in group_lines:
        y = _draw_wrapped(pdf, f"- {line}", margin, y, usable, font_size=8, leading=10)

    # QR code and signature metadata directly after evidence sources
    y -= 14
    qr_size = 92  # ~3.2 cm for reliable phone scanning
    qr_y = y - qr_size
    pdf.drawImage(_qr_image_reader(verify_url), margin, qr_y, width=qr_size, height=qr_size)

    meta_x = margin + qr_size + 16
    meta_y = qr_y + qr_size - 12
    pdf.setFont("Helvetica-Bold", 9.5)
    pdf.drawString(meta_x, meta_y, "Verification & packet metadata")
    meta_y -= 14
    supersedes = f"supersedes v{packet['supersedes']}" if packet["supersedes"] else "initial version"
    pdf.setFont("Helvetica", 8.5)
    pdf.drawString(meta_x, meta_y, f"Packet version: v{version} ({supersedes})")
    meta_y -= 12
    pdf.drawString(meta_x, meta_y, f"Root hash (first 16 hex): {packet['root_hex'][:16]}")
    meta_y -= 12
    pdf.drawString(meta_x, meta_y, "Signature note: demo key, synthetic official")
    meta_y -= 12
    meta_y = _draw_wrapped(pdf, f"Scan QR: {verify_url}", meta_x, meta_y, width - margin - meta_x, font_size=8, leading=10)

    # Closing disclaimer line directly after QR and metadata
    footer_y = min(qr_y, meta_y) - 16
    pdf.setFont("Helvetica-Oblique", 8)
    pdf.line(margin, footer_y, width - margin, footer_y)
    _draw_wrapped(pdf, CLOSING_LINE, margin, footer_y - 12, usable, font_name="Helvetica-Oblique", font_size=8, leading=10)

    pdf.showPage()
    pdf.save()
    return buf.getvalue()
