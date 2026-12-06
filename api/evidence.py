"""Сховище доказів: шифрування AES-256-GCM і контентно-адресоване зберігання.

Файл шифрується перед записом; адреса (CID) обчислюється від шифртексту. Локальний режим:
cid = "bafy" + base32(sha256(шифртекст)). Якщо задано PINATA_JWT, шифртекст додатково
завантажується в IPFS через Pinata, а в ланцюг потрапляє справжній CID; локальна копія
лишається для швидкого читання. На ланцюг файли й персональні дані не потрапляють —
лише CID і SHA-256 оригіналу.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import secrets
from pathlib import Path

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import config as C

PINATA_URL = "https://api.pinata.cloud/pinning/pinFileToIPFS"
NONCE_LEN = 12


class EvidenceError(Exception):
    pass


class StorageUnavailable(EvidenceError):
    """Сховище недоступне (каталог відсутній, немає прав, диск заповнено)."""


def _parse_key(raw: str) -> bytes:
    raw = raw.strip()
    for decoder in (lambda r: bytes.fromhex(r), lambda r: base64.b64decode(r, validate=True)):
        try:
            key = decoder(raw)
            if len(key) == 32:
                return key
        except (ValueError, binascii.Error):
            continue
    raise EvidenceError("EVIDENCE_KEY має бути 32 байти (64 hex-символи або base64)")


def load_key() -> bytes:
    """Ключ із EVIDENCE_KEY; для розробки генерується і зберігається в api/storage/.devkey."""
    raw = C.env("EVIDENCE_KEY")
    if raw:
        return _parse_key(raw)
    path = C.storage_dir() / ".devkey"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    return _parse_key(path.read_text(encoding="utf-8"))


def sha256_hex(data: bytes) -> str:
    return "0x" + hashlib.sha256(data).hexdigest()


def encrypt(data: bytes, key: bytes, aad: bytes = b"") -> bytes:
    nonce = os.urandom(NONCE_LEN)
    return nonce + AESGCM(key).encrypt(nonce, data, aad)


def decrypt(blob: bytes, key: bytes, aad: bytes = b"") -> bytes:
    if len(blob) < NONCE_LEN + 16:  # менше за nonce + тег автентифікації: файл обрізано
        raise EvidenceError("Файл пошкоджено: шифртекст обрізано")
    try:
        return AESGCM(key).decrypt(blob[:NONCE_LEN], blob[NONCE_LEN:], aad)
    except InvalidTag as exc:
        raise EvidenceError("Файл пошкоджено або ключ шифрування не збігається") from exc


def local_cid(ciphertext: bytes) -> str:
    return "bafy" + base64.b32encode(hashlib.sha256(ciphertext).digest()).decode().lower().rstrip("=")


class EvidenceStore:
    def __init__(self, directory: Path | None = None, key: bytes | None = None):
        self.dir = Path(directory) if directory else C.storage_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.key = key or load_key()

    def _path(self, cid: str) -> Path:
        if not cid.isalnum():
            raise EvidenceError("Некоректний CID")
        return self.dir / cid

    def put(self, data: bytes) -> tuple[str, str]:
        """Шифрує й зберігає. Повертає (cid, backend)."""
        blob = encrypt(data, self.key)
        cid, backend = local_cid(blob), "local"
        jwt = C.env("PINATA_JWT")
        if jwt:
            try:
                cid, backend = self._pin(blob, cid, jwt), "pinata"
            except Exception:  # Pinata недоступна: лишаємо локальне сховище
                cid, backend = local_cid(blob), "local"
        try:
            self._path(cid).write_bytes(blob)
        except OSError as exc:
            raise StorageUnavailable(f"Сховище доказів недоступне: {exc.strerror or exc}") from exc
        return cid, backend

    @staticmethod
    def _pin(blob: bytes, name: str, jwt: str) -> str:
        r = httpx.post(PINATA_URL, headers={"Authorization": f"Bearer {jwt}"},
                       files={"file": (name, blob, "application/octet-stream")}, timeout=60)
        r.raise_for_status()
        return r.json()["IpfsHash"]

    def get(self, cid: str) -> bytes:
        p = self._path(cid)
        if not self.dir.is_dir():
            raise StorageUnavailable("Сховище доказів недоступне: каталог відсутній")
        if p.exists():
            try:
                blob = p.read_bytes()
            except OSError as exc:
                raise StorageUnavailable(f"Сховище доказів недоступне: {exc.strerror or exc}") from exc
            return decrypt(blob, self.key)
        gateway = C.env("PINATA_GATEWAY")
        if C.env("PINATA_JWT") and gateway:
            r = httpx.get(gateway.rstrip("/") + "/" + cid, timeout=60)
            if r.status_code == 200:
                return decrypt(r.content, self.key)
        raise FileNotFoundError(cid)
