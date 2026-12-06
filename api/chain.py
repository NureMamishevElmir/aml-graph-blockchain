"""Доступ до контрактів через web3: адреси, ABI, допоміжні функції."""
from __future__ import annotations

import json
from functools import cached_property

from web3 import Web3

from . import config as C

ACTION_NAMES = ["ENTITY_FLAGGED", "CASE_OPENED", "CASE_ASSIGNED", "CASE_REASSIGNED", "EVIDENCE_ADDED",
                "CASE_ESCALATED", "CASE_RETURNED", "CASE_CONFIRMED", "CASE_DISMISSED"]
CASE_STATUS = ["None", "Opened", "InProgress", "Escalated", "Confirmed", "Dismissed"]


def tx_hash_of(tx_id) -> str:
    """txHash = keccak256(utf8(десятковий рядок txId)), як у scripts/lib/common.ts."""
    return "0x" + Web3.keccak(text=str(int(tx_id))).hex().removeprefix("0x")


def action_hash(name: str) -> str:
    return "0x" + Web3.keccak(text=name).hex().removeprefix("0x")


ACTION_BY_HASH = {action_hash(n): n for n in ACTION_NAMES}


def b32(value: str | bytes) -> bytes:
    if isinstance(value, bytes):
        return value
    return bytes.fromhex(value.removeprefix("0x"))


def hx(value: bytes | str) -> str:
    if isinstance(value, str):
        return value if value.startswith("0x") else "0x" + value
    return "0x" + value.hex()


def load_abi(name: str) -> list:
    return json.loads((C.abi_dir() / f"{name}.json").read_text(encoding="utf-8"))


def load_deployment() -> dict:
    """deployments/<мережа>.json або адреси зі змінних *_ADDRESS."""
    dep: dict = {}
    p = C.deployment_file()
    if p.exists():
        dep = json.loads(p.read_text(encoding="utf-8"))
    for key, env_name in (("AuditLog", "AUDIT_LOG_ADDRESS"), ("EntityRegistry", "ENTITY_REGISTRY_ADDRESS"),
                          ("CaseManager", "CASE_MANAGER_ADDRESS")):
        if C.env(env_name):
            dep[key] = C.env(env_name)
    return dep


class Chain:
    """Обгортка над web3 з трьома контрактами системи."""

    def __init__(self, rpc: str | None = None, deployment: dict | None = None, w3: Web3 | None = None):
        self.rpc = rpc or C.rpc_url()
        self.w3 = w3 or Web3(Web3.HTTPProvider(self.rpc, request_kwargs={"timeout": 30}))
        self.dep = deployment if deployment is not None else load_deployment()

    def _contract(self, name: str):
        addr = self.dep.get(name)
        if not addr:
            raise RuntimeError(f"Адресу {name} не знайдено: розгорніть контракти (deployments/*.json)")
        return self.w3.eth.contract(address=Web3.to_checksum_address(addr), abi=load_abi(name))

    @cached_property
    def audit(self):
        return self._contract("AuditLog")

    @cached_property
    def registry(self):
        return self._contract("EntityRegistry")

    @cached_property
    def cases(self):
        return self._contract("CaseManager")

    @property
    def start_block(self) -> int:
        blocks = self.dep.get("blocks") or {}
        return min(blocks.values()) if blocks else 0

    def connected(self) -> bool:
        try:
            return bool(self.w3.is_connected())
        except Exception:
            return False

    def chain_id(self) -> int:
        return int(self.dep.get("chainId") or self.w3.eth.chain_id)

    def error_selectors(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for c in (self.audit, self.registry, self.cases):
            for item in c.abi:
                if item.get("type") == "error":
                    sig = f"{item['name']}({','.join(i['type'] for i in item['inputs'])})"
                    out["0x" + Web3.keccak(text=sig)[:4].hex().removeprefix("0x")] = item["name"]
        return out

    def decode_error(self, exc: Exception) -> str:
        """Назва кастомної помилки контракту (AccessControlUnauthorizedAccount, …) або текст винятку."""
        data = None
        for a in getattr(exc, "args", ()):
            if isinstance(a, str) and a.startswith("0x") and len(a) >= 10:
                data = a
            elif isinstance(a, (tuple, list)):
                for x in a:
                    if isinstance(x, str) and x.startswith("0x") and len(x) >= 10:
                        data = x
        if data is None and getattr(exc, "data", None) and isinstance(exc.data, str):
            data = exc.data
        if data:
            return self.error_selectors().get(data[:10].lower(), str(exc))
        return str(exc)
