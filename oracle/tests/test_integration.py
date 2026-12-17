"""Інтеграція: локальний вузол Hardhat -> розгортання скриптами -> оракул -> API."""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import time

import pytest
from fastapi.testclient import TestClient
from web3 import Web3

from api.chain import Chain, b32, tx_hash_of
from api.db import init_db, make_engine, session_factory
from api.evidence import EvidenceStore
from api.main import create_app
from oracle.joblog import OracleLog
from oracle.scorer import FakeScorer
from oracle.service import OracleService, ensure_model_registered
from oracle.tests.conftest import ROOT

pytestmark = pytest.mark.integration
PORT = 8547
URL = f"http://127.0.0.1:{PORT}"
CONFIG = "docker/hardhat.itest.config.ts"
# ключі Sepolia з .env не повинні потрапити в локальну мережу: там ролі мають акаунти Hardhat
SEPOLIA_KEYS = ("DEPLOYER_PRIVATE_KEY", "ADMIN_PRIVATE_KEY", "ORACLE_PRIVATE_KEY", "SUPERVISOR_PRIVATE_KEY",
                "ANALYST_PRIVATE_KEY")


def _port_free() -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) != 0


def _kill(proc):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()


@pytest.fixture(scope="module")
def node(tmp_path_factory):
    npx = shutil.which("npx")
    if not npx or not (ROOT / "node_modules").exists() or not (ROOT / "artifacts").exists():
        pytest.skip("node/npx або зібрані контракти недоступні")
    if not _port_free():
        pytest.skip(f"порт {PORT} зайнятий")
    log = open(tmp_path_factory.mktemp("hh") / "node.log", "wb")
    proc = subprocess.Popen([npx, "hardhat", "--config", CONFIG, "node", "--port", str(PORT)], cwd=ROOT,
                            stdout=log, stderr=subprocess.STDOUT)
    w3 = Web3(Web3.HTTPProvider(URL))
    try:
        for _ in range(90):
            if w3.is_connected():
                break
            time.sleep(1)
        else:
            pytest.skip("вузол Hardhat не запустився")
        accounts = w3.eth.accounts
        env = {**os.environ, **{k: "" for k in SEPOLIA_KEYS}, "HARDHAT_URL": URL, "ORACLE_ADDRESS": accounts[1], "SUPERVISOR_ADDRESS": accounts[2],
               "ANALYST_ADDRESSES": f"{accounts[3]},{accounts[4]}"}
        r = subprocess.run([npx, "hardhat", "--config", CONFIG, "run", "scripts/deploy.ts", "--network", "itest"],
                           cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, r.stderr
        dep = json.loads((ROOT / "deployments" / "itest.json").read_text(encoding="utf-8"))
        yield Chain(rpc=URL, deployment=dep)
    finally:
        _kill(proc)
        log.close()


@pytest.fixture()
def stack(node, tmp_path, monkeypatch):
    monkeypatch.setenv("ORACLE_LOG", str(tmp_path / "oracle.jsonl"))
    monkeypatch.setenv("MODELS_REGISTRY", str(tmp_path / "none.json"))
    monkeypatch.setenv("TX_BACKOFF", "0.1")
    for k in SEPOLIA_KEYS:
        monkeypatch.setenv(k, "")
    engine = make_engine(f"sqlite:///{(tmp_path / 'i.db').as_posix()}")
    init_db(engine)
    return node, session_factory(engine), tmp_path


def test_oracle_opens_cases_and_api_serves_them(stack):
    chain, factory, tmp = stack
    scorer = FakeScorer(nodes=400, threshold=0.3)
    model = scorer.load_best_model()
    reg = ensure_model_registered(chain, model)
    assert reg["registered"] is True or chain.audit.functions.isKnownModel(b32("0x" + model["sha256"])).call()
    assert ensure_model_registered(chain, model)["registered"] is False  # повторно нічого не робить

    svc = OracleService(chain, factory, scorer, log=OracleLog(factory, tmp / "j.jsonl"), max_cases=6)
    base = chain.cases.functions.caseCount().call()
    res = svc.process_step(11)
    assert res["flagged"] == 6 and res["casesOpened"] == 6 and res["failed"] == 0
    assert chain.cases.functions.caseCount().call() == base + 6
    assert all(g > 0 for g in res["gasFlag"] + res["gasOpen"])
    again = svc.process_step(11)
    assert again["flagged"] == 0 and again["casesOpened"] == 0 and again["skipped"] == 6

    top = scorer.score_step(11).sort_values("prob", ascending=False).iloc[0]
    flag = chain.registry.functions.getFlag(tx_hash_of(top.txId)).call()
    assert flag[3] is True and flag[0] == round(top.prob * 10000)
    assert flag[4].hex() == model["sha256"] and flag[5].hex() == scorer.input_hash(11)

    app = create_app(chain=chain, factory=factory, store=EvidenceStore(tmp / "st", key=b"i" * 32), start_indexer=False)
    with TestClient(app) as api:
        cases = api.get("/api/cases?sort=score").json()
        assert len(cases) == 6 and cases[0]["scoreBp"] == flag[0] and cases[0]["status"] == "Opened"
        assert {c["txId"] for c in cases} >= {str(int(top.txId))}
        audit = api.get("/api/audit?limit=500").json()
        assert {"ENTITY_FLAGGED", "CASE_OPENED"} <= {a["action"] for a in audit}
        assert api.get("/api/audit/models").json()[-1]["modelHash"] == "0x" + model["sha256"]
        top_scores = api.get("/api/steps/11/scores?top=3").json()
        assert top_scores[0]["flagged"] is True and top_scores[0]["caseId"] == cases[0]["id"]

        # життєвий цикл справи: призначення -> доказ -> перевірка цілісності
        w3 = chain.w3
        sup, analyst = w3.eth.accounts[2], w3.eth.accounts[3]
        cid = cases[0]["id"]
        w3.eth.wait_for_transaction_receipt(chain.cases.functions.assign(cid, analyst).transact({"from": sup}))
        data = "доказ".encode()
        up = api.post("/api/evidence/upload", files={"file": ("e.txt", data)}, data={"caseId": str(cid)}).json()
        w3.eth.wait_for_transaction_receipt(chain.registry.functions.addEvidence(
            cid, up["cid"], b32(up["sha256"])).transact({"from": analyst}))
        app.state.st.indexer.sync()
        detail = api.get(f"/api/cases/{cid}").json()
        assert detail["status"] == "InProgress" and detail["analyst"] == analyst
        assert detail["evidence"][0]["cid"] == up["cid"]
        assert [h["action"] for h in detail["history"]] == ["CASE_OPENED", "CASE_ASSIGNED", "EVIDENCE_ADDED"]
        ok = api.post("/api/evidence/verify", files={"file": ("e.txt", data)},
                      data={"caseId": str(cid), "index": "0"}).json()
        assert ok["ok"] is True and ok["chainHash"] == "0x" + hashlib.sha256(data).hexdigest()
        bad = api.post("/api/evidence/verify", files={"file": ("e.txt", data + b"x")},
                       data={"caseId": str(cid), "index": "0"}).json()
        assert bad["ok"] is False
        mine = api.get(f"/api/cases?analyst={analyst}&status=InProgress").json()
        assert [c["id"] for c in mine] == [cid]


def test_unregistered_model_cannot_flag(stack):
    from oracle.service import ModelIntegrityError
    chain, factory, tmp = stack

    class Other(FakeScorer):
        MODEL_BYTES = b"another-unregistered-model"

        def load_best_model(self):
            m = super().load_best_model()
            m["sha256"] = hashlib.sha256(self.MODEL_BYTES).hexdigest()
            return m

    svc = OracleService(chain, factory, Other(nodes=50), log=OracleLog(factory, tmp / "j.jsonl"))
    before = chain.registry.functions.flagCount().call()
    with pytest.raises(ModelIntegrityError):
        svc.process_step(12)
    assert chain.registry.functions.flagCount().call() == before
