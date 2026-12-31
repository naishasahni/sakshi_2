import pytest

from backend.trust import signing


@pytest.fixture
def temp_keys(tmp_path, monkeypatch):
    keys_dir = tmp_path / "keys"
    monkeypatch.setattr(signing, "KEYS_DIR", keys_dir)
    monkeypatch.setattr(signing, "KEY_FILE", tmp_path / "server.key")
    return keys_dir


@pytest.mark.parametrize("role,filename", [("issuer", "issuer.key"), ("official", "official.key")])
def test_sign_and_verify_roundtrip(temp_keys, role, filename):
    data = b"sakshi-test-payload"
    sig = signing.sign(role, data)

    assert signing.verify(role, data, sig) is True
    assert signing.verify(role, data + b"x", sig) is False
    assert signing.verify(role, data, "00" * 64) is False

    key_path = temp_keys / filename
    assert key_path.exists()
    raw_hex = key_path.read_text(encoding="utf-8").strip()
    assert len(raw_hex) == 64
    bytes.fromhex(raw_hex)

    pub = signing.public_hex(role)
    assert len(pub) == 64
    bytes.fromhex(pub)


def test_cross_role_verification_fails(temp_keys):
    data = b"role-separation"
    sig = signing.sign("issuer", data)
    assert signing.verify("official", data, sig) is False


def test_unknown_role_raises(temp_keys):
    with pytest.raises(ValueError):
        signing.sign("stranger", b"nope")
