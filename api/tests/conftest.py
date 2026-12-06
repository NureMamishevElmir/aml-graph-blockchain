"""Спільні фікстури: тимчасова БД, підроблений ланцюг, застосунок без фонового індексатора."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("ML_DISABLED", "1")

from fastapi.testclient import TestClient  # noqa: E402

from api.db import Score, StepMeta, FlagRow, CaseRow, EvidenceRow, HistoryRow, make_engine, init_db, session_factory  # noqa: E402
from api.chain import tx_hash_of  # noqa: E402
from api.evidence import EvidenceStore  # noqa: E402
from api.main import create_app  # noqa: E402

MODEL_HASH = "0x" + "ab" * 32
INPUT_HASH = "0x" + "cd" * 32
ANALYST = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"


class Call:
    def __init__(self, value=None, exc=None):
        self.value, self.exc = value, exc

    def call(self):
        if self.exc:
            raise self.exc
        return self.value


class FakeChain:
    """Мінімальна заміна api.chain.Chain: лише читання, що потрібне ендпоінтам."""

    def __init__(self):
        self.dep = {"chainId": 31337, "AuditLog": "0x1", "EntityRegistry": "0x2", "CaseManager": "0x3"}
        self.rpc = "http://fake:8545"
        self.up = True
        self.evidence = {}      # (caseId, index) -> bytes32
        self.flags = {}         # txHash -> (scoreBp, step, flaggedAt, exists, modelHash, inputHash)
        self.case_of = {}
        self.known_models = set()
        self.registry = SimpleNamespace(functions=SimpleNamespace(
            getFlag=lambda h: Call(self.flags.get(h, (0, 0, 0, False, b"\0" * 32, b"\0" * 32))),
            evidenceAt=self._evidence_at))
        self.cases = SimpleNamespace(functions=SimpleNamespace(
            caseOfTx=lambda h: Call(self.case_of.get(h, 0)),
            caseInfo=lambda cid: Call((2, ANALYST, b"\0" * 32) if cid in (1, 2) else (0, "0x" + "0" * 40, b"\0" * 32))))
        self.audit = SimpleNamespace(functions=SimpleNamespace(
            isActiveModel=lambda h: Call("0x" + bytes(h).hex() in self.known_models)))

    def _evidence_at(self, cid, idx):
        if (cid, idx) not in self.evidence:
            return Call(exc=IndexError("out of range"))
        return Call((self.evidence[(cid, idx)], ANALYST, 1))

    def connected(self):
        return self.up

    def chain_id(self):
        return 31337

    def decode_error(self, exc):
        return str(exc)


@pytest.fixture()
def registry_file(tmp_path, monkeypatch):
    p = tmp_path / "registry.json"
    p.write_text(json.dumps([
        {"name": "lr", "file": "models/lr.joblib", "sha256": "11" * 32, "f1_test": 0.4, "f1_bp": 4000, "threshold": 0.9},
        {"name": "lightgbm", "file": "models/lgbm.txt", "sha256": MODEL_HASH[2:], "f1_test": 0.78, "f1_bp": 7800,
         "threshold": 0.8}]), encoding="utf-8")
    monkeypatch.setenv("MODELS_REGISTRY", str(p))
    return p


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "storage"))
    monkeypatch.delenv("PINATA_JWT", raising=False)
    monkeypatch.delenv("EVIDENCE_KEY", raising=False)
    return tmp_path


@pytest.fixture()
def factory(env):
    engine = make_engine(f"sqlite:///{(env / 'test.db').as_posix()}")
    init_db(engine)
    return session_factory(engine)


@pytest.fixture()
def chain():
    return FakeChain()


@pytest.fixture()
def client(factory, chain, env, registry_file):
    app = create_app(chain=chain, factory=factory, store=EvidenceStore(env / "storage", key=b"k" * 32),
                     start_indexer=False)
    # індексатор у юніт-тестах не звертається до мережі
    app.state.st.indexer.sync_if_stale = lambda *a, **k: None
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def seeded(factory, chain):
    """Крок 7: три вузли, один позначено і має справу №1; ще одна справа №2 без оцінки."""
    ids = [101, 102, 103]
    probs = [0.97, 0.55, 0.91]
    with factory() as s:
        for t, p in zip(ids, probs):
            s.add(Score(tx_id=t, model_hash=MODEL_HASH, step=7, prob=p, tx_hash=tx_hash_of(t)))
        s.add(StepMeta(step=7, model_hash=MODEL_HASH, nodes=3, input_hash=INPUT_HASH, threshold=0.8))
        h = tx_hash_of(101)
        s.add(FlagRow(tx_hash=h, score_bp=9700, model_hash=MODEL_HASH, step=7, input_hash=INPUT_HASH,
                      block_number=5, chain_tx="0x" + "01" * 32))
        s.add(CaseRow(id=1, tx_hash=h, status="InProgress", analyst=ANALYST, score_bp=9700, opened_at=100,
                      open_tx="0x" + "02" * 32))
        s.add(CaseRow(id=2, tx_hash="0x" + "ee" * 32, status="Opened", analyst="", score_bp=8000, opened_at=200,
                      open_tx="0x" + "03" * 32))
        s.add(EvidenceRow(case_id=1, idx=0, cid="bafyx", content_hash="0x" + "aa" * 32, author=ANALYST,
                          added_at=150, chain_tx="0x" + "04" * 32))
        s.add(HistoryRow(case_id=1, action="CASE_OPENED", actor="0xOracle", block_number=5, log_index=0,
                         timestamp=100, chain_tx="0x" + "02" * 32))
        s.commit()
    chain.flags[h] = (9700, 7, 100, True, bytes.fromhex(MODEL_HASH[2:]), bytes.fromhex(INPUT_HASH[2:]))
    chain.case_of[h] = 1
    chain.known_models.add(MODEL_HASH)
