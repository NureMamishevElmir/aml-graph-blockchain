"""Ключі оракула та адміністратора. Приватні ключі беруться лише зі змінних середовища.

На локальній мережі Hardhat (chainId 31337) без змінних використовуються загальновідомі
тестові ключі акаунтів №1 (оракул) і №0 (адміністратор). Для будь-якої іншої мережі ключ
обов'язковий.
"""
from __future__ import annotations

from eth_account import Account

from api import config as C
from api.chain import Chain


class MissingKey(RuntimeError):
    pass


def is_local(chain: Chain) -> bool:
    try:
        return chain.chain_id() in C.LOCAL_CHAIN_IDS
    except Exception:
        return any(h in chain.rpc for h in ("127.0.0.1", "localhost"))


def resolve_key(chain: Chain, env_name: str, fallback: str) -> str:
    key = C.env(env_name)
    if key:
        return key if key.startswith("0x") else "0x" + key
    if is_local(chain):
        return fallback
    raise MissingKey(f"Не задано {env_name}: для не локальної мережі приватний ключ обов'язковий")


def oracle_account(chain: Chain):
    return Account.from_key(resolve_key(chain, "ORACLE_PRIVATE_KEY", C.HARDHAT_ORACLE_KEY))


def admin_account(chain: Chain):
    name = "ADMIN_PRIVATE_KEY" if C.env("ADMIN_PRIVATE_KEY") else "DEPLOYER_PRIVATE_KEY"
    return Account.from_key(resolve_key(chain, name, C.HARDHAT_ADMIN_KEY))


def oracle_address(chain: Chain) -> str:
    return oracle_account(chain).address
