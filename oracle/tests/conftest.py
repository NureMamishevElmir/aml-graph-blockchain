import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("ML_DISABLED", "1")

from api.db import init_db, make_engine, session_factory  # noqa: E402


class Fn:
    def __init__(self, value=None, effect=None):
        self.value, self.effect = value, effect

    def call(self):
        return self.value() if callable(self.value) else self.value


class FakeChain:
    """Підроблений ланцюг у пам'яті: прапорці позначок і справи."""

    def __init__(self, active_models=()):
        self.active = set(active_models)
        self.flagged: dict[bytes, dict] = {}
        self.cases_of: dict[bytes, int] = {}
        self.sent = []
        self.rpc = "http://fake"
        self.dep = {"chainId": 31337}
        self.audit = SimpleNamespace(functions=SimpleNamespace(
            isActiveModel=lambda h: Fn(bytes(h).hex() in self.active),
            isKnownModel=lambda h: Fn(bytes(h).hex() in self.active)))
        self.registry = SimpleNamespace(functions=SimpleNamespace(
            isFlagged=lambda h: Fn(lambda: bytes(h) in self.flagged),
            flagEntity=self._flag))
        self.cases = SimpleNamespace(functions=SimpleNamespace(
            caseOfTx=lambda h: Fn(lambda: self.cases_of.get(bytes(h), 0)),
            openCase=self._open))

    def _flag(self, h, score_bp, model, step, ih):
        def effect():
            self.flagged[bytes(h)] = {"scoreBp": score_bp, "step": step, "model": bytes(model), "input": bytes(ih)}
        return Fn(effect=effect)

    def _open(self, h):
        def effect():
            self.cases_of[bytes(h)] = len(self.cases_of) + 1
        return Fn(effect=effect)

    def chain_id(self):
        return self.dep["chainId"]

    def decode_error(self, exc):
        return str(exc)


class FakeSender:
    def __init__(self, fail_on=None):
        self.account = SimpleNamespace(address="0x70997970C51812dc3A010C7d01b50e0d17dc79C8")
        self.n = 0
        self.fail_on = fail_on or (lambda n: None)

    def send(self, fn, done=None):
        self.n += 1
        exc = self.fail_on(self.n)
        if exc:
            raise exc
        fn.effect()
        return {"transactionHash": bytes([self.n]) * 32, "gasUsed": 100000 + self.n, "status": 1}


@pytest.fixture()
def factory(tmp_path):
    engine = make_engine(f"sqlite:///{(tmp_path / 'o.db').as_posix()}")
    init_db(engine)
    return session_factory(engine)


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("ORACLE_LOG", str(tmp_path / "oracle.jsonl"))
    monkeypatch.delenv("FLAG_THRESHOLD", raising=False)
    monkeypatch.delenv("MAX_CASES_PER_STEP", raising=False)
    monkeypatch.setenv("MODELS_REGISTRY", str(tmp_path / "none.json"))


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: піднімає локальний вузол Hardhat (потрібен node/npx)")
