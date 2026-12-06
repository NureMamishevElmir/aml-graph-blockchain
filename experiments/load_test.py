"""Навантажувальний експеримент (ЛР 4, крок 3).

Імітує 10, 50, 100 і 200 одночасних користувачів. Кожен виконує міні-сценарій аналітика:
  1) GET /api/cases?analyst=<я>        (мої справи)
  2) assign(справа, я)                 (підписана транзакція; акаунт має роль керівника тільки для стенда)
  3) GET /api/cases/{id}               (картка справи)
  4) GET /api/transactions/{txId}      (рішення моделі: ознаки + сусіди, інференс LightGBM)
  5) POST /api/evidence/upload         (шифрування AES-256-GCM + збереження, 50 КБ)
  6) addEvidence(справа, cid, sha256)  (підписана транзакція)
  7) escalate(справа, хеш висновку)    (підписана транзакція)
  8) GET /api/cases/{id}               (картка після змін)
Оракул (flagEntity/openCase) відкриває справи на етапі підготовки кожного повторення і вимірюється окремо.

Режими вузла: auto (автомайнінг) і 2s (блок кожні 2 с). Стенд піднімається заново для кожної пари
(режим, рівень), щоб розмір БД не плутав рівні.

Запуск (з кореня репозиторію):
  python -m experiments.load_test                       # усі рівні, обидва режими, 5 повторень
  python -m experiments.load_test --levels 10,50 --repeats 5 --modes auto
  python -m experiments.load_test --only-scenario       # лише наскрізний сценарій з розбивкою за компонентами
Результати: experiments/results/load_runs.csv, load_results.json, load_scenario.json, load_components.json
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import os
import statistics as st
import sys
import time
from pathlib import Path

import httpx
import psutil
from eth_account import Account
from web3 import Web3

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from experiments._stack import (GAS_LIMITS, Stack, calldata, contract, hardhat_account, mine_until_empty,  # noqa: E402
                                tree_cpu)

RES = Path(__file__).resolve().parent / "results"
RES.mkdir(exist_ok=True)
STEP = 43
CHAIN_ID = 31337
FLOW_STEPS = ["cases_mine", "assign", "case_card", "decision", "evidence_upload", "addEvidence", "escalate",
              "case_card2"]


def _own_cpu() -> float:
    t = psutil.Process().cpu_times()  # лише сам генератор навантаження, без дочірніх процесів стенда
    return t.user + t.system


def pct(v: list[float], p: float) -> float:
    if not v:
        return float("nan")
    s = sorted(v)
    k = (len(s) - 1) * p / 100
    f, c = int(k), min(int(k) + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def user_account(i: int):
    return Account.from_key(Web3.keccak(text=f"aml-load-user-{i}"))


# --------------------------------------------------------------------------- підготовка стенда
def setup_stack(stack: Stack, n_users: int, mining_ms: int | None = None):
    """Вузол, контракти, оцінка кроку 43 реальним оракулом, фінансування акаунтів і ролі."""
    stack.start_node()
    stack.deploy()
    stack.set_mining("auto")
    t0 = time.time()
    stack.oracle_run(STEP)  # справжній крок: оцінки в БД + 20 справ у ланцюзі (для читання рішень моделі)
    stack.setup_oracle_s = time.time() - t0
    stack.start_api()
    rpc = stack.rpc
    cm = contract("CaseManager")
    cm_addr = Web3.to_checksum_address(stack.dep["CaseManager"])
    admin = hardhat_account(0)
    stack.set_mining("manual")
    nonce = int(rpc("eth_getTransactionCount", [admin.address, "pending"]), 16)
    gp = int(rpc("eth_gasPrice"), 16) * 2
    from api.chain import Chain  # ролі беремо з ланцюга
    chain = Chain(rpc=stack.rpc_url, deployment=stack.dep)
    analyst_role = chain.cases.functions.ANALYST_ROLE().call()
    supervisor_role = chain.cases.functions.SUPERVISOR_ROLE().call()
    hashes = []
    for i in range(n_users):
        a = user_account(i)
        rpc("hardhat_setBalance", [a.address, hex(100 * 10 ** 18)])
        for role in (analyst_role, supervisor_role):
            data = calldata(cm, "grantRole", role, a.address)
            tx = {"chainId": CHAIN_ID, "to": cm_addr, "data": data, "gas": GAS_LIMITS["grantRole"], "gasPrice": gp,
                  "nonce": nonce, "value": 0}
            raw = admin.sign_transaction(tx).raw_transaction
            hashes.append(rpc("eth_sendRawTransaction", ["0x" + raw.hex()]))
            nonce += 1
    rcs = mine_until_empty(rpc, hashes)
    bad = [h for h, r in rcs.items() if r["status"] != "0x1"]
    if bad or len(rcs) != len(hashes):
        raise RuntimeError(f"не вдалося видати ролі: {len(bad)} відхилено, {len(rcs)}/{len(hashes)} змайнено")
    stack.set_mining("manual")


def prepare_cases(stack: Stack, n: int, tag: str) -> list[int]:
    """Оракул відкриває n нових справ (flagEntity + openCase), режим manual (пакетно). Повертає номери справ."""
    rpc = stack.rpc
    from api.chain import Chain
    chain = Chain(rpc=stack.rpc_url, deployment=stack.dep)
    base = chain.cases.functions.caseCount().call()
    oracle = hardhat_account(1)
    model_hash = Web3.to_bytes(hexstr=_active_model(chain))
    reg, cm = contract("EntityRegistry"), contract("CaseManager")
    reg_addr = Web3.to_checksum_address(stack.dep["EntityRegistry"])
    cm_addr = Web3.to_checksum_address(stack.dep["CaseManager"])
    nonce = int(rpc("eth_getTransactionCount", [oracle.address, "pending"]), 16)
    gp = int(rpc("eth_gasPrice"), 16) * 2
    hashes = []
    for i in range(n):
        th = Web3.keccak(text=f"synthetic-{tag}-{i}")
        ih = Web3.keccak(text=f"input-{tag}-{i}")
        for to, data, g in ((reg_addr, calldata(reg, "flagEntity", th, 9000, model_hash, 900, ih), "flagEntity"),
                            (cm_addr, calldata(cm, "openCase", th), "openCase")):
            tx = {"chainId": CHAIN_ID, "to": to, "data": data, "gas": GAS_LIMITS[g], "gasPrice": gp, "nonce": nonce,
                  "value": 0}
            hashes.append(rpc("eth_sendRawTransaction", ["0x" + oracle.sign_transaction(tx).raw_transaction.hex()]))
            nonce += 1
    rcs = mine_until_empty(rpc, hashes)
    if len(rcs) != len(hashes) or any(r["status"] != "0x1" for r in rcs.values()):
        raise RuntimeError("не вдалося підготувати справи")
    return list(range(base + 1, base + n + 1))


def _active_model(chain) -> str:
    import api.config as C
    e = C.best_model_entry()
    return "0x" + e["sha256"]


# --------------------------------------------------------------------------- користувач
class Recorder:
    def __init__(self):
        self.rows: list[dict] = []

    def add(self, **kw):
        self.rows.append(kw)


async def user_flow(uid: int, case_id: int, tx_id: str, ctx: dict, rec: Recorder, barrier: asyncio.Event):
    acct = user_account(uid)
    api: httpx.AsyncClient = ctx["api"]
    chain: httpx.AsyncClient = ctx["chain"]
    cm, reg = ctx["cm"], ctx["reg"]
    gp = ctx["gp"]
    payload = os.urandom(50_000)
    sha = "0x" + hashlib.sha256(payload).hexdigest()
    nonce = None
    await barrier.wait()

    async def rpc(method, params):
        r = await chain.post(ctx["rpc_url"], json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        j = r.json()
        if "error" in j:
            raise RuntimeError(str(j["error"]))
        return j["result"]

    async def read(op, url):
        t = time.perf_counter()
        ok, err = True, ""
        try:
            r = await api.get(url)
            ok = r.status_code == 200
            err = "" if ok else f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            ok, err = False, type(e).__name__
        rec.add(user=uid, op=op, kind="api_read", ok=ok, ms=(time.perf_counter() - t) * 1000, err=err, t_end=time.time())
        return ok

    async def send(op, to, data, gas):
        nonlocal nonce
        t0 = time.perf_counter()
        ok, err, sign_ms, send_ms, wait_ms = True, "", 0.0, 0.0, 0.0
        try:
            if nonce is None:
                nonce = int(await rpc("eth_getTransactionCount", [acct.address, "pending"]), 16)
            ts = time.perf_counter()
            tx = {"chainId": CHAIN_ID, "to": to, "data": data, "gas": gas, "gasPrice": gp, "nonce": nonce, "value": 0}
            raw = "0x" + acct.sign_transaction(tx).raw_transaction.hex()
            sign_ms = (time.perf_counter() - ts) * 1000
            ts = time.perf_counter()
            h = await rpc("eth_sendRawTransaction", [raw])
            nonce += 1
            send_ms = (time.perf_counter() - ts) * 1000
            ts = time.perf_counter()
            rc = None
            for _ in range(600):  # до ~120 с
                rc = await rpc("eth_getTransactionReceipt", [h])
                if rc is not None:
                    break
                await asyncio.sleep(0.2)
            wait_ms = (time.perf_counter() - ts) * 1000
            ok = rc is not None and rc["status"] == "0x1"
            if not ok:
                err = "reverted" if rc else "timeout"
        except Exception as e:  # noqa: BLE001
            ok, err = False, type(e).__name__ + ":" + str(e)[:80]
        rec.add(user=uid, op=op, kind="chain_tx", ok=ok, ms=(time.perf_counter() - t0) * 1000, err=err,
                sign_ms=sign_ms, send_ms=send_ms, wait_ms=wait_ms, t_end=time.time())
        return ok

    flow_t0 = time.perf_counter()
    await read("cases_mine", f"/api/cases?analyst={acct.address}")
    ok = await send("assign", ctx["cm_addr"], calldata(cm, "assign", case_id, acct.address), GAS_LIMITS["assign"])
    await read("case_card", f"/api/cases/{case_id}")
    await read("decision", f"/api/transactions/{tx_id}")
    t = time.perf_counter()
    cid, up_ok, err = None, True, ""
    try:
        r = await api.post("/api/evidence/upload", files={"file": (f"ev{uid}.bin", payload)},
                           data={"caseId": str(case_id)})
        up_ok = r.status_code == 200
        if up_ok:
            cid = r.json()["cid"]
            sha = r.json()["sha256"]
        else:
            err = f"HTTP {r.status_code}"
    except Exception as e:  # noqa: BLE001
        up_ok, err = False, type(e).__name__
    rec.add(user=uid, op="evidence_upload", kind="api_upload", ok=up_ok, ms=(time.perf_counter() - t) * 1000,
            err=err, t_end=time.time())
    if ok and cid:
        ok2 = await send("addEvidence", ctx["reg_addr"], calldata(reg, "addEvidence", case_id, cid,
                                                                  Web3.to_bytes(hexstr=sha)), GAS_LIMITS["addEvidence"])
        if ok2:
            await send("escalate", ctx["cm_addr"], calldata(cm, "escalate", case_id, os.urandom(32)),
                       GAS_LIMITS["escalate"])
    await read("case_card2", f"/api/cases/{case_id}")
    rec.add(user=uid, op="FLOW", kind="flow", ok=True, ms=(time.perf_counter() - flow_t0) * 1000, err="",
            t_end=time.time())


async def run_level(stack: Stack, n: int, case_ids: list[int], tx_ids: list[str]) -> dict:
    cm, reg = contract("CaseManager"), contract("EntityRegistry")
    rpc_gp = int(stack.rpc("eth_gasPrice"), 16) * 2
    ctx_common = {"cm": cm, "reg": reg, "gp": rpc_gp, "rpc_url": stack.rpc_url,
                  "cm_addr": Web3.to_checksum_address(stack.dep["CaseManager"]),
                  "reg_addr": Web3.to_checksum_address(stack.dep["EntityRegistry"])}
    limits = httpx.Limits(max_connections=n * 2 + 10, max_keepalive_connections=n * 2 + 10)
    rec = Recorder()
    barrier = asyncio.Event()
    async with httpx.AsyncClient(base_url=stack.api_url, timeout=180, limits=limits) as api, \
            httpx.AsyncClient(timeout=180, limits=limits) as chain:
        ctx = {**ctx_common, "api": api, "chain": chain}
        tasks = [asyncio.create_task(user_flow(i, case_ids[i], tx_ids[i % len(tx_ids)], ctx, rec, barrier))
                 for i in range(n)]
        await asyncio.sleep(0.5)
        cpu0 = {"node": tree_cpu(stack.node.pid), "api": tree_cpu(stack.api.pid), "loadgen": _own_cpu()}
        wall0 = time.perf_counter()
        t_start = time.time()
        barrier.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        wall = time.perf_counter() - wall0
        cpu1 = {"node": tree_cpu(stack.node.pid), "api": tree_cpu(stack.api.pid), "loadgen": _own_cpu()}
    return {"rows": rec.rows, "wall_s": wall, "t_start": t_start,
            "cpu_s": {k: cpu1[k] - cpu0[k] for k in cpu0}}


def summarize_run(res: dict, n: int) -> dict:
    ops = [r for r in res["rows"] if r["kind"] != "flow"]
    flows = [r for r in res["rows"] if r["kind"] == "flow"]
    ok_ops = [r for r in ops if r["ok"]]
    lat = [r["ms"] for r in ok_ops]
    by_op = {}
    for name in FLOW_STEPS:
        v = [r["ms"] for r in ops if r["op"] == name and r["ok"]]
        e = sum(1 for r in ops if r["op"] == name and not r["ok"])
        by_op[name] = {"n": len(v), "errors": e, "mean_ms": st.mean(v) if v else None,
                       "p50_ms": pct(v, 50), "p95_ms": pct(v, 95)}
    tx = [r for r in ops if r["kind"] == "chain_tx" and r["ok"]]
    comp = {
        "api_read_ms": sum(r["ms"] for r in ops if r["kind"] == "api_read"),
        "api_upload_ms": sum(r["ms"] for r in ops if r["kind"] == "api_upload"),
        "chain_sign_ms": sum(r["sign_ms"] for r in tx),
        "chain_send_ms": sum(r["send_ms"] for r in tx),
        "chain_wait_ms": sum(r["wait_ms"] for r in tx),
    }
    errs = {}
    for r in ops:
        if not r["ok"]:
            errs[r["err"]] = errs.get(r["err"], 0) + 1
    return {"users": n, "ops": len(ops), "ok_ops": len(ok_ops), "errors": len(ops) - len(ok_ops),
            "error_rate": (len(ops) - len(ok_ops)) / max(1, len(ops)),
            "wall_s": res["wall_s"], "throughput_ops_s": len(ok_ops) / res["wall_s"],
            "flows_done": len(flows), "flows_per_s": len(flows) / res["wall_s"],
            "p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95), "p99_ms": pct(lat, 99),
            "flow_p50_ms": pct([f["ms"] for f in flows], 50), "flow_p95_ms": pct([f["ms"] for f in flows], 95),
            "by_op": by_op, "component_ms_total": comp, "cpu_s": res["cpu_s"], "error_kinds": errs}


# --------------------------------------------------------------------------- основний цикл
def run_combo(mode: str, n: int, repeats: int, port_base: int, api_env: dict | None = None) -> dict:
    stack = Stack(f"load_{mode}_{n}", port_base, port_base + 1, api_env=api_env)
    out = {"mode": mode, "users": n, "runs": []}
    try:
        print(f"[{mode}/{n}] підготовка стенда…", flush=True)
        setup_stack(stack, n)
        txs = [str(x["txId"]) for x in httpx.get(stack.api_url + f"/api/steps/{STEP}/scores?top=20", timeout=60).json()]
        # прогрів API: індексатор, завантаження ML-контексту (холодний старт не вимірюється)
        for t in txs[:3]:
            httpx.get(f"{stack.api_url}/api/transactions/{t}", timeout=120)
        httpx.get(stack.api_url + "/api/cases", timeout=60)
        for rep in range(repeats):
            stack.set_mining("manual")
            cases = prepare_cases(stack, n, f"{mode}-{n}-{rep}")
            httpx.get(stack.api_url + "/api/cases/1", timeout=120)  # індексація подій підготовки
            if mode == "auto":
                stack.set_mining("auto")
            else:
                stack.set_mining("interval", 2000)
            res = asyncio.run(run_level(stack, n, cases, txs))
            sm = summarize_run(res, n)
            sm["repeat"] = rep + 1
            out["runs"].append(sm)
            print(f"[{mode}/{n}] #{rep + 1}: {sm['throughput_ops_s']:.1f} оп/с, p50 {sm['p50_ms']:.0f} мс, "
                  f"p95 {sm['p95_ms']:.0f}, p99 {sm['p99_ms']:.0f}, помилок {sm['errors']}/{sm['ops']}", flush=True)
            stack.set_mining("auto")  # довершити можливі «зависі» транзакції
            stack.rpc("evm_mine")
    finally:
        stack.stop()
        stack.cleanup()
    return out


def aggregate(combo: dict) -> dict:
    runs = combo["runs"]
    thr = [r["throughput_ops_s"] for r in runs]
    comp = {}
    for k in runs[0]["component_ms_total"]:
        comp[k] = st.mean(r["component_ms_total"][k] for r in runs)
    cpu = {k: st.mean(r["cpu_s"][k] for r in runs) for k in runs[0]["cpu_s"]}
    agg = {"mode": combo["mode"], "users": combo["users"], "repeats": len(runs),
           "throughput_mean": st.mean(thr), "throughput_sd": st.stdev(thr) if len(thr) > 1 else 0.0,
           "flows_per_s_mean": st.mean(r["flows_per_s"] for r in runs),
           "p50_ms_mean": st.mean(r["p50_ms"] for r in runs), "p50_ms_sd": st.stdev([r["p50_ms"] for r in runs]),
           "p95_ms_mean": st.mean(r["p95_ms"] for r in runs), "p95_ms_sd": st.stdev([r["p95_ms"] for r in runs]),
           "p99_ms_mean": st.mean(r["p99_ms"] for r in runs), "p99_ms_sd": st.stdev([r["p99_ms"] for r in runs]),
           "flow_p50_ms_mean": st.mean(r["flow_p50_ms"] for r in runs),
           "error_rate_mean": st.mean(r["error_rate"] for r in runs),
           "errors_total": sum(r["errors"] for r in runs), "ops_total": sum(r["ops"] for r in runs),
           "wall_s_mean": st.mean(r["wall_s"] for r in runs),
           "component_ms_mean_per_run": comp, "cpu_s_mean_per_run": cpu,
           "by_op_mean_ms": {op: st.mean([r["by_op"][op]["mean_ms"] for r in runs if r["by_op"][op]["mean_ms"] is not None] or [float("nan")])
                             for op in FLOW_STEPS},
           "error_kinds": {}}
    for r in runs:
        for k, v in r["error_kinds"].items():
            agg["error_kinds"][k] = agg["error_kinds"].get(k, 0) + v
    return agg


# --------------------------------------------------------------------------- наскрізний сценарій
def run_scenario(mode: str, repeats: int, port_base: int) -> dict:
    """Головний сценарій одного користувача з розбивкою за компонентами."""
    stack = Stack(f"scn_{mode}", port_base, port_base + 1, max_cases=3)
    rows = []
    try:
        stack.start_node()
        stack.deploy()
        stack.set_mining("auto")
        stack.oracle_run(STEP)  # прогрів ML-пакета в процесі оракула не потрібен: кожен запуск — новий процес
        stack.start_api()
        cm, reg = contract("CaseManager"), contract("EntityRegistry")
        cm_addr = Web3.to_checksum_address(stack.dep["CaseManager"])
        reg_addr = Web3.to_checksum_address(stack.dep["EntityRegistry"])
        sup, ana = hardhat_account(2), hardhat_account(3)
        nonces = {}
        api = httpx.Client(base_url=stack.api_url, timeout=180)
        for t in api.get(f"/api/steps/{STEP}/scores?top=3").json():
            api.get(f"/api/transactions/{t['txId']}")  # прогрів
        if mode == "auto":
            stack.set_mining("auto")
        else:
            stack.set_mining("interval", 2000)

        def tx(acct, to, data, gas):
            n = int(stack.rpc("eth_getTransactionCount", [acct.address, "pending"]), 16)
            gp = int(stack.rpc("eth_gasPrice"), 16) * 2
            t0 = time.perf_counter()
            raw = acct.sign_transaction({"chainId": CHAIN_ID, "to": to, "data": data, "gas": gas, "gasPrice": gp,
                                         "nonce": n, "value": 0}).raw_transaction
            sign = time.perf_counter() - t0
            t1 = time.perf_counter()
            h = stack.rpc("eth_sendRawTransaction", ["0x" + raw.hex()])
            send = time.perf_counter() - t1
            t2 = time.perf_counter()
            while stack.rpc("eth_getTransactionReceipt", [h]) is None:
                time.sleep(0.05)
            return {"sign": sign, "send": send, "wait": time.perf_counter() - t2, "total": time.perf_counter() - t0, "hash": h}

        for rep in range(repeats):
            step = 44 + rep
            m = {"mode": mode, "repeat": rep + 1, "step": step}
            n_log = len(stack.oracle_log())
            t0 = time.perf_counter()
            res = stack.oracle_run(step)
            m["oracle_total_s"] = time.perf_counter() - t0  # разом із запуском процесу Python
            m["oracle_internal_s"] = res["seconds"]
            m["oracle_compute_s"] = res["computeSeconds"]
            m["oracle_txs"] = len(res["txHashes"])
            ev = [e for e in stack.oracle_log()[n_log:]]
            sc = next((e for e in ev if e.get("event") == "step_scored"), {})
            mv = next((e for e in ev if e.get("event") == "model_verified"), {})
            m["oracle_verify_s"] = mv.get("seconds")
            m["oracle_model_inference_s"] = sc.get("score_seconds")
            m["oracle_persist_s"] = sc.get("persist_seconds")
            m["oracle_chain_s"] = res["seconds"] - res["computeSeconds"]
            m["oracle_per_tx_s"] = m["oracle_chain_s"] / max(1, m["oracle_txs"])
            cases = api.get("/api/cases?sort=id&status=Opened").json()
            case = cases[-1]
            cid = case["id"]
            t = time.perf_counter(); api.get("/api/cases?status=Opened&sort=score"); m["api_cases_list_s"] = time.perf_counter() - t
            t = time.perf_counter(); api.get(f"/api/cases/{cid}"); m["api_case_card_s"] = time.perf_counter() - t
            tid = case["txId"]
            m["api_decision_s"] = None
            if tid:
                t = time.perf_counter(); api.get(f"/api/transactions/{tid}"); m["api_decision_s"] = time.perf_counter() - t
            m["assign_s"] = tx(sup, cm_addr, calldata(cm, "assign", cid, ana.address), GAS_LIMITS["assign"])["total"]
            data = os.urandom(50_000)
            t = time.perf_counter()
            up = api.post("/api/evidence/upload", files={"file": ("e.bin", data)}, data={"caseId": str(cid)}).json()
            m["evidence_upload_s"] = time.perf_counter() - t
            m["addEvidence_s"] = tx(ana, reg_addr, calldata(reg, "addEvidence", cid, up["cid"],
                                                            Web3.to_bytes(hexstr=up["sha256"])), GAS_LIMITS["addEvidence"])["total"]
            m["escalate_s"] = tx(ana, cm_addr, calldata(cm, "escalate", cid, os.urandom(32)), GAS_LIMITS["escalate"])["total"]
            m["close_s"] = tx(sup, cm_addr, calldata(cm, "close", cid, True), GAS_LIMITS["close"])["total"]
            t = time.perf_counter(); api.get(f"/api/cases/{cid}"); m["api_case_card_final_s"] = time.perf_counter() - t
            t = time.perf_counter(); api.get(f"/api/audit?caseId={cid}"); m["api_audit_s"] = time.perf_counter() - t
            m["user_part_s"] = (m["assign_s"] + m["evidence_upload_s"] + m["addEvidence_s"] + m["escalate_s"] +
                                m["close_s"])
            m["total_s"] = m["oracle_total_s"] + m["user_part_s"] + m["api_cases_list_s"] + m["api_case_card_s"] + \
                (m["api_decision_s"] or 0) + m["api_case_card_final_s"] + m["api_audit_s"]
            rows.append(m)
            print(f"[scenario/{mode}] #{rep + 1}: oracle {m['oracle_total_s']:.1f} с, користувач {m['user_part_s']:.1f} с, "
                  f"усього {m['total_s']:.1f} с", flush=True)
    finally:
        stack.stop()
        stack.cleanup()
    return {"mode": mode, "runs": rows}


# --------------------------------------------------------------------------- мікрозаміри компонентів
def component_microbench(port_base: int, repeats: int = 7) -> dict:
    """Ізольовані заміри: RPC вузла, шифрування+збереження, інференс/пояснення, холодне й тепле читання API."""
    import numpy as np
    from api.evidence import EvidenceStore, encrypt
    out = {}
    stack = Stack("micro", port_base, port_base + 1)
    try:
        stack.start_node()
        stack.deploy()
        stack.set_mining("auto")
        stack.oracle_run(STEP)
        stack.start_api()
        r = stack.rpc
        lat = []
        for _ in range(200):
            t = time.perf_counter(); r("eth_blockNumber"); lat.append((time.perf_counter() - t) * 1000)
        out["rpc_eth_blockNumber_ms"] = {"p50": pct(lat, 50), "p95": pct(lat, 95), "n": len(lat)}
        lat = []
        for _ in range(200):
            t = time.perf_counter(); r("eth_getBalance", ["0x" + "11" * 20, "latest"]); lat.append((time.perf_counter() - t) * 1000)
        out["rpc_eth_getBalance_ms"] = {"p50": pct(lat, 50), "p95": pct(lat, 95), "n": len(lat)}
        # шифрування і збереження
        store = EvidenceStore(directory=stack.work / "mb_store", key=b"\x11" * 32)
        enc = {}
        for size in (10_000, 50_000, 1_000_000, 10_000_000):
            data = os.urandom(size)
            e, p = [], []
            for _ in range(repeats):
                t = time.perf_counter(); encrypt(data, store.key); e.append((time.perf_counter() - t) * 1000)
                t = time.perf_counter(); store.put(data); p.append((time.perf_counter() - t) * 1000)
            enc[str(size)] = {"encrypt_ms_p50": pct(e, 50), "encrypt_store_ms_p50": pct(p, 50),
                              "n": repeats}
        out["evidence_encrypt_store"] = enc
        # API: рішення моделі (інференс/пояснення + сусіди), холодний і теплий виклики
        api = httpx.Client(base_url=stack.api_url, timeout=180)
        tops = [x["txId"] for x in api.get(f"/api/steps/{STEP}/scores?top=20").json()]
        t = time.perf_counter(); api.get(f"/api/transactions/{tops[0]}"); cold = (time.perf_counter() - t) * 1000
        warm = []
        for tid in tops[1:]:
            t = time.perf_counter(); api.get(f"/api/transactions/{tid}"); warm.append((time.perf_counter() - t) * 1000)
        out["api_decision_ms"] = {"cold_first_call": cold, "warm_p50": pct(warm, 50), "warm_p95": pct(warm, 95), "n": len(warm)}
        # той самий виклик, але без ML (лише БД)
        stack.stop_api()
        stack.extra_env["ML_DISABLED"] = "1"
        stack.start_api()
        api = httpx.Client(base_url=stack.api_url, timeout=180)
        api.get(f"/api/transactions/{tops[0]}")
        nm = []
        for tid in tops[1:]:
            t = time.perf_counter(); api.get(f"/api/transactions/{tid}"); nm.append((time.perf_counter() - t) * 1000)
        out["api_decision_no_ml_ms"] = {"warm_p50": pct(nm, 50), "warm_p95": pct(nm, 95), "n": len(nm)}
        lat = []
        for _ in range(100):
            t = time.perf_counter(); api.get("/api/health"); lat.append((time.perf_counter() - t) * 1000)
        out["api_health_ms"] = {"p50": pct(lat, 50), "p95": pct(lat, 95), "n": len(lat)}
        lat = []
        for _ in range(100):
            t = time.perf_counter(); api.get("/api/cases/1"); lat.append((time.perf_counter() - t) * 1000)
        out["api_case_card_idle_ms"] = {"p50": pct(lat, 50), "p95": pct(lat, 95), "n": len(lat)}
        # оракул: повторний запуск (нуль транзакцій) = перевірка + оцінка + запис оцінок
        orc = []
        for _ in range(repeats):
            n_log = len(stack.oracle_log())
            res = stack.oracle_run(STEP)
            ev = stack.oracle_log()[n_log:]
            sc = next((e for e in ev if e.get("event") == "step_scored"), {})
            mv = next((e for e in ev if e.get("event") == "model_verified"), {})
            orc.append({"seconds": res["seconds"], "verify_s": mv.get("seconds"), "score_s": sc.get("score_seconds"),
                        "persist_s": sc.get("persist_seconds")})
        out["oracle_replay_step43"] = {k: {"mean": st.mean(o[k] for o in orc), "min": min(o[k] for o in orc),
                                            "max": max(o[k] for o in orc)} for k in orc[0]}
        out["oracle_replay_step43"]["nodes"] = 5063
        # ряд блоків інтервального майнінгу: перевірка режиму 2 с
        stack.set_mining("interval", 2000)
        stack.stop_api()
        b0 = int(r("eth_blockNumber"), 16)
        time.sleep(7)
        b1 = int(r("eth_blockNumber"), 16)
        out["interval_mode_blocks_in_7s"] = b1 - b0
    finally:
        stack.stop()
        stack.cleanup()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", default="10,50,100,200")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--modes", default="auto,2s")
    ap.add_argument("--only-scenario", action="store_true")
    ap.add_argument("--only-micro", action="store_true")
    ap.add_argument("--skip-scenario", action="store_true")
    ap.add_argument("--port", type=int, default=9645)
    ap.add_argument("--ablation-noml", action="store_true",
                    help="те саме навантаження, але API з ML_DISABLED=1 (без інференсу/сусідів) -> load_ablation.json")
    args = ap.parse_args()
    modes = args.modes.split(",")
    levels = [int(x) for x in args.levels.split(",")]

    if args.ablation_noml:
        out = []
        for n in levels:
            combo = run_combo(modes[0], n, args.repeats, args.port, {"ML_DISABLED": "1"})
            out.append(aggregate(combo))
            (RES / "load_ablation.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    if args.only_micro:
        (RES / "load_components.json").write_text(json.dumps(component_microbench(args.port), ensure_ascii=False,
                                                             indent=2), encoding="utf-8")
        return
    if not args.only_scenario:
        all_runs, aggs = [], []
        path = RES / "load_results.json"
        for mode in modes:
            for n in levels:
                combo = run_combo(mode, n, args.repeats, args.port)
                all_runs.append(combo)
                aggs.append(aggregate(combo))
                path.write_text(json.dumps({"aggregate": aggs, "runs": all_runs}, ensure_ascii=False, indent=2),
                                encoding="utf-8")
        with open(RES / "load_runs.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["mode", "users", "repeat", "ops", "errors", "error_rate", "wall_s", "throughput_ops_s",
                        "p50_ms", "p95_ms", "p99_ms", "flow_p50_ms", "cpu_node_s", "cpu_api_s", "cpu_loadgen_s"])
            for combo in all_runs:
                for r in combo["runs"]:
                    w.writerow([combo["mode"], combo["users"], r["repeat"], r["ops"], r["errors"],
                                f"{r['error_rate']:.4f}", f"{r['wall_s']:.2f}", f"{r['throughput_ops_s']:.2f}",
                                f"{r['p50_ms']:.1f}", f"{r['p95_ms']:.1f}", f"{r['p99_ms']:.1f}",
                                f"{r['flow_p50_ms']:.1f}", f"{r['cpu_s']['node']:.2f}", f"{r['cpu_s']['api']:.2f}",
                                f"{r['cpu_s']['loadgen']:.2f}"])
    if not args.skip_scenario:
        scn = {m: run_scenario(m, args.repeats, args.port) for m in modes}
        (RES / "load_scenario.json").write_text(json.dumps(scn, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.only_scenario:
        (RES / "load_components.json").write_text(json.dumps(component_microbench(args.port), ensure_ascii=False,
                                                             indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
