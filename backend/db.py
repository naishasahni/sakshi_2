"""SQLite helpers for SAKSHI: claims, attestations, statements and packets."""

import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from backend.trust.signing import is_intact, sign_fields

DB = str(Path(__file__).resolve().parent.parent / "sakshi.db")  # ignored by git

SCHEMA = """
CREATE TABLE IF NOT EXISTS signed_statements
    (pid TEXT, name TEXT, role TEXT, text TEXT, signature TEXT);
CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY, parcel_id TEXT NOT NULL, farmer_label TEXT NOT NULL,
    created_at TEXT NOT NULL, packet_started_at TEXT, packet_done_at TEXT);
CREATE TABLE IF NOT EXISTS claim_geotags (
    claim_id TEXT PRIMARY KEY, lat REAL NOT NULL, lon REAL NOT NULL,
    accuracy_m REAL NOT NULL, synthetic INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attest_links (
    token TEXT PRIMARY KEY, claim_id TEXT NOT NULL, role TEXT NOT NULL,
    created_at TEXT NOT NULL, used_at TEXT);
CREATE TABLE IF NOT EXISTS attestations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id TEXT NOT NULL, token TEXT,
    payload_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS packets (
    claim_id TEXT NOT NULL, version INTEGER NOT NULL, root_hex TEXT NOT NULL,
    signature_hex TEXT NOT NULL, items_json TEXT NOT NULL, created_at TEXT NOT NULL,
    supersedes INTEGER, PRIMARY KEY (claim_id, version));
"""

CLAIM_COLS = "id, parcel_id, farmer_label, created_at, packet_started_at, packet_done_at"


def _now():
    return datetime.now(timezone.utc).isoformat()


def connect():
    con = sqlite3.connect(os.environ.get("SAKSHI_DB") or DB)
    con.executescript(SCHEMA)
    return con


def init_db():
    connect().close()


def _query(sql, args=()):
    con = connect()
    rows = con.execute(sql, args).fetchall()
    con.close()
    return rows


def _claim_dict(row):
    """Turn a claims table row into an API dict with derived status."""
    claim_id, parcel_id, farmer_label, created_at, started_at, done_at = row
    return {
        "id": claim_id,
        "parcel_id": parcel_id,
        "farmer_label": farmer_label,
        "status": "packet_done" if done_at else "draft",
        "created_at": created_at,
        "packet_started_at": started_at,
        "packet_done_at": done_at,
    }


def create_claim(parcel_id, farmer_label):
    con = connect()
    with con:
        ids = [r[0] for r in con.execute("SELECT id FROM claims").fetchall()]
        numbers = [int(i[4:]) for i in ids if i.startswith("CLM-") and i[4:].isdigit()]
        claim_id = f"CLM-{max(numbers, default=0) + 1:04d}"
        con.execute(
            "INSERT INTO claims (id, parcel_id, farmer_label, created_at) VALUES (?, ?, ?, ?)",
            (claim_id, parcel_id, farmer_label, _now()),
        )
    con.close()
    return get_claim(claim_id)


def list_claims():
    return [_claim_dict(r) for r in _query(f"SELECT {CLAIM_COLS} FROM claims ORDER BY id")]


def get_claim(claim_id):
    rows = _query(f"SELECT {CLAIM_COLS} FROM claims WHERE id = ?", (claim_id,))
    if not rows:
        return None
    claim = _claim_dict(rows[0])
    geo = _query("SELECT lat, lon, accuracy_m, synthetic FROM claim_geotags WHERE claim_id = ?", (claim_id,))
    if geo:
        claim["geotag"] = dict(zip(("lat", "lon", "accuracy_m", "synthetic"), geo[0]))
    return claim


def set_geotag(claim_id, lat, lon, accuracy_m, synthetic):
    con = connect()
    with con:
        con.execute("INSERT OR REPLACE INTO claim_geotags VALUES (?, ?, ?, ?, ?)",
                    (claim_id, lat, lon, accuracy_m, int(synthetic)))
    con.close()


def create_attest_link(claim_id, role="neighbour"):
    token = secrets.token_urlsafe(16)
    created_at = _now()
    con = connect()
    with con:
        con.execute(
            "INSERT INTO attest_links (token, claim_id, role, created_at) VALUES (?, ?, ?, ?)",
            (token, claim_id, role, created_at),
        )
    con.close()
    return {"token": token, "claim_id": claim_id, "created_at": created_at, "used_at": None}


def get_attest_link(token):
    rows = _query(
        "SELECT token, claim_id, role, created_at, used_at FROM attest_links WHERE token = ?",
        (token,),
    )
    if not rows:
        return None
    return dict(zip(("token", "claim_id", "role", "created_at", "used_at"), rows[0]))


def add_attestation(claim_id, token, payload):
    created_at = _now()
    con = connect()
    with con:
        cur = con.execute(
            "INSERT INTO attestations (claim_id, token, payload_json, created_at) "
            "VALUES (?, ?, ?, ?)",
            (claim_id, token, json.dumps(payload), created_at),
        )
        if token is not None:
            con.execute("UPDATE attest_links SET used_at = ? WHERE token = ?", (created_at, token))
    con.close()
    return {"id": cur.lastrowid, "claim_id": claim_id, "token": token,
            "payload": payload, "created_at": created_at}


def get_attestations(claim_id):
    rows = _query(
        "SELECT id, claim_id, payload_json, created_at FROM attestations "
        "WHERE claim_id = ? ORDER BY id",
        (claim_id,),
    )
    return [
        {"id": i, "claim_id": c, "payload": json.loads(p), "created_at": t}
        for i, c, p, t in rows
    ]


list_attestations = get_attestations


def get_packets(claim_id):
    rows = _query(
        "SELECT version, root_hex, signature_hex, created_at, supersedes "
        "FROM packets WHERE claim_id = ? ORDER BY version",
        (claim_id,),
    )
    keys = ("version", "root_hex", "signature_hex", "created_at", "supersedes")
    return [dict(zip(keys, r)) for r in rows]


def save_packet(claim_id, root_hex, signature_hex, items_json, created_at):
    """Append a new packet version; never overwrite an existing version."""
    con = connect()
    with con:
        prev = con.execute(
            "SELECT MAX(version) FROM packets WHERE claim_id = ?", (claim_id,)
        ).fetchone()[0]
        version = 1 if prev is None else prev + 1
        con.execute(
            "INSERT INTO packets (claim_id, version, root_hex, signature_hex, items_json, "
            "created_at, supersedes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (claim_id, version, root_hex, signature_hex, items_json, created_at, prev),
        )
        con.execute(
            "UPDATE claims SET packet_started_at = COALESCE(packet_started_at, ?), "
            "packet_done_at = ? WHERE id = ?",
            (created_at, created_at, claim_id),
        )
    con.close()
    return {"claim_id": claim_id, "version": version, "root_hex": root_hex,
            "signature_hex": signature_hex, "created_at": created_at, "supersedes": prev}


def get_packet(claim_id, version):
    """Fetch one packet version including its stored evidence items."""
    rows = _query(
        "SELECT claim_id, version, root_hex, signature_hex, items_json, created_at, supersedes "
        "FROM packets WHERE claim_id = ? AND version = ?",
        (claim_id, version),
    )
    if not rows:
        return None
    keys = ("claim_id", "version", "root_hex", "signature_hex", "items", "created_at", "supersedes")
    packet = dict(zip(keys, rows[0]))
    packet["items"] = json.loads(packet["items"])
    return packet


def update_packet_items(claim_id, version, items):
    """Dev-only helper used by the tamper demo to edit stored items_json."""
    con = connect()
    with con:
        con.execute(
            "UPDATE packets SET items_json = ? WHERE claim_id = ? AND version = ?",
            (json.dumps(items), claim_id, version),
        )
    con.close()


def add_statement(pid, name, role, text):
    con = connect()
    with con:
        con.execute(
            "INSERT INTO signed_statements VALUES (?, ?, ?, ?, ?)",
            (pid, name, role, text, sign_fields([pid, name, role, text])),
        )
    con.close()


def get_statements(pid):
    rows = _query(
        "SELECT name, role, text, signature FROM signed_statements WHERE pid = ?", (pid,)
    )
    return [
        {"name": n, "role": r, "text": t, "intact": is_intact([pid, n, r, t], s)}
        for n, r, t, s in rows
    ]