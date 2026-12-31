import json
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

KEY_FILE = Path("keys/server.key")  # legacy statement key; keys/ is ignored by git
KEYS_DIR = Path("keys")             # issuer.key and official.key live here (hex)
ROLE_KEYS = {
    "issuer": "issuer.key",
    "official": "official.key",
}


def _role_key(role: str) -> Ed25519PrivateKey:
    """Load or create a hex-encoded Ed25519 key for the given role."""
    if role not in ROLE_KEYS:
        raise ValueError(f"Unknown signing role: {role}")
    path = KEYS_DIR / ROLE_KEYS[role]
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = Ed25519PrivateKey.generate().private_bytes_raw()
        path.write_text(raw.hex(), encoding="utf-8")
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(path.read_text(encoding="utf-8").strip()))


def sign(role: str, data: bytes) -> str:
    """Sign raw bytes with the role's Ed25519 key and return hex signature."""
    return _role_key(role).sign(data).hex()


def verify(role: str, data: bytes, sig_hex: str) -> bool:
    """Verify a hex Ed25519 signature against raw bytes for the given role."""
    try:
        _role_key(role).public_key().verify(bytes.fromhex(sig_hex), data)
        return True
    except (InvalidSignature, ValueError):
        return False


def official_bytes(claim_id, payload) -> bytes:
    """The exact text the demo official key signs."""
    body = {k: v for k, v in payload.items() if k != "official"}
    return json.dumps([claim_id, body], sort_keys=True).encode()


def public_hex(role: str) -> str:
    """Return the role's raw Ed25519 public key encoded as hex."""
    return _role_key(role).public_key().public_bytes_raw().hex()


# --- Legacy helpers kept for backend/db.py signed_statements ---


def _key() -> Ed25519PrivateKey:
    if not KEY_FILE.exists():
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        KEY_FILE.write_bytes(Ed25519PrivateKey.generate().private_bytes_raw())
    return Ed25519PrivateKey.from_private_bytes(KEY_FILE.read_bytes())


def sign_fields(fields) -> str:
    return _key().sign(json.dumps(fields).encode()).hex()


def is_intact(fields, signature: str) -> bool:
    try:
        _key().public_key().verify(bytes.fromhex(signature), json.dumps(fields).encode())
        return True
    except (InvalidSignature, ValueError):
        return False
