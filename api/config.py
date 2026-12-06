"""Налаштування сервісів (API та оракул) зі змінних середовища.

Файл .env у корені репозиторію підхоплюється автоматично (у git не потрапляє).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

LOCAL_CHAIN_IDS = {31337, 1337}
# Загальновідомий ключ акаунта №1 локальної мережі Hardhat (оракул). Лише для localhost.
HARDHAT_ORACLE_KEY = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"
# Акаунт №0 (адміністратор) локальної мережі Hardhat.
HARDHAT_ADMIN_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"


def env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def rpc_url() -> str:
    return env("RPC_URL", "http://127.0.0.1:8545")


def network_name() -> str:
    return env("NETWORK", "localhost")


def database_url() -> str:
    default = "sqlite:///" + (ROOT / "data" / "aml.db").as_posix()
    return env("DATABASE_URL", default)


def storage_dir() -> Path:
    return Path(env("EVIDENCE_DIR", str(ROOT / "api" / "storage")))


def abi_dir() -> Path:
    return ROOT / "api" / "abi"


def deployment_file() -> Path:
    return Path(env("DEPLOYMENT_FILE", str(ROOT / "deployments" / f"{network_name()}.json")))


def models_registry_path() -> Path:
    return Path(env("MODELS_REGISTRY", str(ROOT / "ml" / "models" / "registry.json")))


def load_model_registry() -> list[dict]:
    """Записи ml/models/registry.json (список або {models: [...]}); порожній список, якщо файлу немає."""
    p = models_registry_path()
    if not p.exists():
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    items = raw if isinstance(raw, list) else raw.get("models", list(raw.values()))
    out = []
    for m in items:
        m = dict(m)
        sha = str(m.get("sha256", "")).lower().removeprefix("0x")
        m["sha256"] = sha
        m["f1_bp"] = int(m.get("f1_bp", round(float(m.get("f1_test", 0)) * 10000)))
        out.append(m)
    return out


def best_model_entry(registry: list[dict] | None = None) -> dict | None:
    """Активна модель: з найвищим F1 на тесті (як у ml.src.scoring.load_best_model)."""
    reg = load_model_registry() if registry is None else registry
    if not reg:
        return None
    return max(reg, key=lambda e: float(e.get("f1_test", e["f1_bp"] / 10000)))
