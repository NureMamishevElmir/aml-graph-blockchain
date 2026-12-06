import json

import pytest
from sqlalchemy import func, select

from api.chain import tx_hash_of, b32
from api.db import OracleOp, Processed, Score, StepMeta
from oracle.joblog import OracleLog
from oracle.scorer import FakeScorer
from oracle.service import ModelIntegrityError, OracleService
from oracle.tests.conftest import FakeChain, FakeSender
from oracle.txsender import TxReverted


def make(factory, tmp_path, chain=None, sender=None, **kw):
    scorer = FakeScorer(nodes=500, threshold=0.2)
    chain = chain or FakeChain({scorer.load_best_model()["sha256"]})
    sender = sender or FakeSender()
    log = OracleLog(factory, tmp_path / "log.jsonl")
    return OracleService(chain, factory, scorer, sender, log, **kw), chain, sender, scorer


def test_selects_top_n_above_threshold(factory, tmp_path):
    svc, chain, sender, scorer = make(factory, tmp_path, max_cases=5)
    res = svc.process_step(3)
    df = scorer.score_step(3)
    expected = df[df.prob >= 0.2].sort_values("prob", ascending=False).head(5)
    assert res["scored"] == 500 and res["flagged"] == 5 and res["casesOpened"] == 5
    assert len(res["txHashes"]) == 10
    assert set(chain.flagged) == {b32(tx_hash_of(t)) for t in expected.txId}
    best = expected.iloc[0]
    assert chain.flagged[b32(tx_hash_of(best.txId))]["scoreBp"] == round(best.prob * 10000)


def test_rerun_is_idempotent(factory, tmp_path):
    svc, chain, sender, _ = make(factory, tmp_path, max_cases=4)
    svc.process_step(5)
    sent = sender.n
    again = svc.process_step(5)
    assert sender.n == sent and again["flagged"] == 0 and again["casesOpened"] == 0 and again["skipped"] == 4


def test_resumes_when_flagged_but_case_missing(factory, tmp_path):
    svc, chain, sender, scorer = make(factory, tmp_path, max_cases=1)
    top = scorer.score_step(2).sort_values("prob", ascending=False).iloc[0]
    chain.flagged[b32(tx_hash_of(top.txId))] = {}
    res = svc.process_step(2)
    assert res["flagged"] == 0 and res["casesOpened"] == 1


def test_scores_and_processed_persisted(factory, tmp_path):
    svc, chain, _, scorer = make(factory, tmp_path, max_cases=3)
    res = svc.process_step(4)
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Score).where(Score.step == 4)) == 500
        meta = s.scalars(select(StepMeta)).one()
        assert meta.nodes == 500 and meta.input_hash == "0x" + scorer.input_hash(4)
        statuses = {r.status for r in s.scalars(select(Processed))}
        assert statuses == {"flagged", "case_opened"}
        assert s.scalar(select(func.count()).select_from(Processed)) == 6
        assert s.scalar(select(func.count()).select_from(OracleOp)) > 0
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {"model_verified", "step_scored", "entity_flagged", "case_opened", "step_done"} <= {l["event"] for l in lines}
    assert res["computeSeconds"] <= res["seconds"]


def test_inactive_model_blocks_run(factory, tmp_path):
    chain = FakeChain(active_models=())
    svc, _, sender, _ = make(factory, tmp_path, chain=chain)
    with pytest.raises(ModelIntegrityError):
        svc.process_step(1)
    assert sender.n == 0
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Score)) == 0  # оцінки до перевірки не рахувались


def test_revert_of_one_entity_does_not_stop_others(factory, tmp_path):
    sender = FakeSender(fail_on=lambda n: TxReverted("boom") if n in (1, 2) else None)  # обидві спроби першого вузла
    svc, chain, _, _ = make(factory, tmp_path, sender=sender, max_cases=3)
    res = svc.process_step(6)
    assert res["failed"] == 1 and res["flagged"] == 2 and res["casesOpened"] == 2


def test_single_transient_revert_is_retried_with_fresh_state(factory, tmp_path):
    sender = FakeSender(fail_on=lambda n: TxReverted("boom") if n == 1 else None)
    svc, chain, _, _ = make(factory, tmp_path, sender=sender, max_cases=3)
    res = svc.process_step(6)
    assert res["failed"] == 0 and res["flagged"] == 3 and res["casesOpened"] == 3


def test_threshold_env_override(factory, tmp_path, monkeypatch):
    monkeypatch.setenv("FLAG_THRESHOLD", "0.999999")
    svc, *_ = make(factory, tmp_path)
    assert svc.process_step(9)["candidates"] <= 1
