import hashlib
import json


def canon(obj) -> bytes:
    """Deterministic JSON bytes so key order and whitespace never change hashes."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def leaf_hash(b: bytes) -> bytes:
    """Hash a leaf with a 0x00 prefix so leaves can never collide with inner nodes."""
    return hashlib.sha256(b"\x00" + b).digest()


def node_hash(left: bytes, right: bytes) -> bytes:
    """Hash an internal node with a 0x01 prefix."""
    return hashlib.sha256(b"\x01" + left + right).digest()


def merkle_root(leaves: list[bytes]) -> bytes:
    """Combine leaf hashes into one root using the largest power-of-two split."""
    n = len(leaves)
    if n == 0:
        return hashlib.sha256(b"").digest()
    if n == 1:
        return leaves[0]
    k = 1 << ((n - 1).bit_length() - 1)
    return node_hash(merkle_root(leaves[:k]), merkle_root(leaves[k:]))
