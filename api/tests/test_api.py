from api.chain import tx_hash_of
from api.tests.conftest import ANALYST, INPUT_HASH, MODEL_HASH


def test_tx_hash_matches_script_convention():
    # keccak256(utf8("123"))
    assert tx_hash_of(123) == "0x64e604787cbf194841e7b68d7cd28786f6c9a0a3ab9f8b0a0e87cb4387ab0107"


def test_health_and_config(client):
    h = client.get("/api/health").json()
    assert h == {"status": "ok", "chain": True, "db": True, "model": "lightgbm"}
    cfg = client.get("/api/config").json()
    assert cfg["chainId"] == 31337 and set(cfg["contracts"]) == {"AuditLog", "EntityRegistry", "CaseManager"}
    assert cfg["ipfsGateway"].endswith("/api/evidence/file/")


def test_model_endpoint_uses_registry(client, chain):
    chain.known_models.add(MODEL_HASH)
    m = client.get("/api/model").json()
    assert m["name"] == "lightgbm" and m["f1Bp"] == 7800 and m["registeredOnChain"] is True
    assert {x["name"]: x["onChain"] for x in m["all"]} == {"lr": False, "lightgbm": True}


def test_steps_and_scores_sorted(client, seeded):
    assert client.get("/api/steps").json() == [{"step": 7, "nodes": 3, "flagged": 1}]
    rows = client.get("/api/steps/7/scores?top=2").json()
    assert [r["txId"] for r in rows] == ["101", "103"]
    assert rows[0]["flagged"] is True and rows[0]["caseId"] == 1 and rows[0]["scoreBp"] == 9700
    assert rows[1]["flagged"] is False and rows[1]["caseId"] is None


def test_unknown_step_gives_error_format(client):
    r = client.get("/api/steps/99/scores")
    assert r.status_code == 404
    assert r.json()["error"] == "STEP_NOT_FOUND" and "message" in r.json()


def test_transaction_decision(client, seeded):
    d = client.get("/api/transactions/101").json()
    assert d["txHash"] == tx_hash_of(101) and d["step"] == 7 and d["scoreBp"] == 9700
    assert d["modelHash"] == MODEL_HASH and d["inputHash"] == INPUT_HASH and d["threshold"] == 0.8
    assert d["onChain"] == {"flagged": True, "scoreBp": 9700, "modelHash": MODEL_HASH, "caseId": 1}
    assert d["factors"] == [] and d["neighbors"] == []  # ML вимкнено в тестах
    assert client.get("/api/transactions/102").json()["onChain"]["flagged"] is False
    assert client.get("/api/transactions/555").status_code == 404


def test_cases_filters_and_sort(client, seeded):
    allc = client.get("/api/cases?sort=score").json()
    assert [c["id"] for c in allc] == [1, 2]
    assert allc[0]["txId"] == "101" and allc[0]["analyst"] == ANALYST
    assert [c["id"] for c in client.get(f"/api/cases?analyst={ANALYST.lower()}").json()] == [1]
    assert [c["id"] for c in client.get("/api/cases?status=Opened").json()] == [2]
    assert client.get("/api/cases?status=Bogus").status_code == 400


def test_case_detail(client, seeded):
    c = client.get("/api/cases/1").json()
    assert c["status"] == "InProgress" and c["evidence"][0]["cid"] == "bafyx"
    assert c["decision"]["txId"] == "101" and c["history"][0]["action"] == "CASE_OPENED"
    assert client.get("/api/cases/77").json()["error"] == "CASE_NOT_FOUND"


def test_cors_for_frontend_origin(client):
    r = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"
    r = client.options("/api/health", headers={"Origin": "http://localhost:3000",
                                               "Access-Control-Request-Method": "GET"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_evidence_upload_download_verify(client, chain):
    data = "звіт про підозрілу транзакцію".encode()
    up = client.post("/api/evidence/upload", files={"file": ("report.txt", data)}, data={"caseId": "1"})
    assert up.status_code == 200
    body = up.json()
    import hashlib
    digest = "0x" + hashlib.sha256(data).hexdigest()
    assert body["sha256"] == digest and body["encrypted"] is True and body["cid"].startswith("bafy")
    assert client.get(f"/api/evidence/file/{body['cid']}").content == data

    chain.evidence[(1, 0)] = bytes.fromhex(digest[2:])
    ok = client.post("/api/evidence/verify", files={"file": ("r.txt", data)}, data={"caseId": "1", "index": "0"}).json()
    assert ok == {"ok": True, "fileHash": digest, "chainHash": digest}
    bad = client.post("/api/evidence/verify", files={"file": ("r.txt", data + b"!")},
                      data={"caseId": "1", "index": "0"}).json()
    assert bad["ok"] is False and bad["chainHash"] == digest
    missing = client.post("/api/evidence/verify", files={"file": ("r.txt", data)}, data={"caseId": "1", "index": "5"})
    assert missing.status_code == 404


def test_upload_to_unknown_case_is_404(client):
    r = client.post("/api/evidence/upload", files={"file": ("a.txt", b"x")}, data={"caseId": "999"})
    assert r.status_code == 404 and r.json()["error"] == "CASE_NOT_FOUND"


def test_validation_error_uses_common_format(client):
    r = client.get("/api/steps/abc/scores")
    assert r.status_code == 400 and r.json()["error"] == "BAD_REQUEST"


def test_oracle_status_shape(client, seeded):
    s = client.get("/api/oracle/status").json()
    assert set(s) == {"address", "running", "lastStep", "processed", "pending", "lastError"}
    assert s["running"] is False and s["pending"] == 0
