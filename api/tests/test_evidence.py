import base64
import hashlib

import pytest

from api import evidence as ev


def test_encrypt_decrypt_roundtrip():
    key = b"1" * 32
    blob = ev.encrypt(b"secret report", key)
    assert b"secret report" not in blob
    assert ev.decrypt(blob, key) == b"secret report"


def test_tampered_ciphertext_is_rejected():
    key = b"2" * 32
    blob = bytearray(ev.encrypt(b"data", key))
    blob[-1] ^= 1
    with pytest.raises(ev.EvidenceError):
        ev.decrypt(bytes(blob), key)


def test_cid_is_content_addressed():
    blob = b"ciphertext"
    cid = ev.local_cid(blob)
    assert cid.startswith("bafy") and cid == ev.local_cid(blob)
    digest = hashlib.sha256(blob).digest()
    assert base64.b32decode(cid[4:].upper() + "====") == digest


def test_key_parsing_hex_and_base64(monkeypatch):
    raw = bytes(range(32))
    monkeypatch.setenv("EVIDENCE_KEY", raw.hex())
    assert ev.load_key() == raw
    monkeypatch.setenv("EVIDENCE_KEY", base64.b64encode(raw).decode())
    assert ev.load_key() == raw
    monkeypatch.setenv("EVIDENCE_KEY", "short")
    with pytest.raises(ev.EvidenceError):
        ev.load_key()


def test_store_put_get(tmp_path, monkeypatch):
    monkeypatch.delenv("PINATA_JWT", raising=False)
    store = ev.EvidenceStore(tmp_path, key=b"3" * 32)
    cid, backend = store.put(b"hello")
    assert backend == "local" and store.get(cid) == b"hello"
    assert b"hello" not in (tmp_path / cid).read_bytes()
    with pytest.raises(FileNotFoundError):
        store.get("bafymissing")
