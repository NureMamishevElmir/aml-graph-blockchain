"""Атаки на позаланцюгові частини системи (ЛР 4, крок 6; контрактні атаки див. attacks.ts).

Запуск (з кореня репозиторію):  python -m experiments.attacks_offchain
Результат: experiments/results/attacks_offchain.json (+ ATTACKS_OFFCHAIN.md пишеться вручну за цим файлом).

Кожна атака виконується на ізольованому стенді (власний вузол Hardhat, БД, сховище; файли ml/ не змінюються:
для підміни ваг використовується копія каталогу models у тимчасовому каталозі).
Результат атаки: defended = true | false | "partial", behaviour — що саме сталося.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
from web3 import Web3

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api.chain import Chain  # noqa: E402
from experiments._stack import (GAS_LIMITS, ROOT, Stack, calldata, contract, hardhat_account,  # noqa: E402
                                kill_tree)

RES = Path(__file__).resolve().parent / "results"
RES.mkdir(exist_ok=True)
OUT = Path(os.environ.get("ATTACKS_OUT", RES / "attacks_offchain.json"))
STEP = 43
RESULTS: list[dict] = []


def record(id_: str, name: str, defended, behaviour: str, **details):
    RESULTS.append({"id": id_, "name": name, "defended": defended, "behaviour": behaviour, "details": details})
    OUT.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"[{id_}] {name}: defended={defended} — {behaviour}", flush=True)


# --------------------------------------------------------------------------- допоміжне
def chain_state(stack: Stack) -> dict:
    ch = Chain(rpc=stack.rpc_url if not getattr(stack, "direct_url", None) else stack.direct_url,
               deployment=stack.dep)
    cases_ev = ch.cases.events.CaseOpened().get_logs(from_block=0)
    flags_ev = ch.registry.events.EntityFlagged().get_logs(from_block=0)
    return {"block": ch.w3.eth.block_number, "flagCount": ch.registry.functions.flagCount().call(),
            "caseCount": ch.cases.functions.caseCount().call(),
            "caseOpened_events": len(cases_ev), "caseOpened_unique": len({e["args"]["txHash"] for e in cases_ev}),
            "flagged_events": len(flags_ev), "flagged_unique": len({e["args"]["txHash"] for e in flags_ev})}


def send_tx(stack: Stack, acct, to, data, gas) -> dict:
    rpc = stack.rpc
    n = int(rpc("eth_getTransactionCount", [acct.address, "pending"]), 16)
    gp = int(rpc("eth_gasPrice"), 16) * 2
    raw = acct.sign_transaction({"chainId": 31337, "to": to, "data": data, "gas": gas, "gasPrice": gp, "nonce": n,
                                 "value": 0}).raw_transaction
    h = rpc("eth_sendRawTransaction", ["0x" + raw.hex()])
    for _ in range(600):
        rc = rpc("eth_getTransactionReceipt", [h])
        if rc:
            return rc
        time.sleep(0.1)
    raise TimeoutError(h)


def call(method: str, url: str, **kw):
    t = time.perf_counter()
    try:
        r = httpx.request(method, url, timeout=kw.pop("timeout", 60), **kw)
        try:
            body = r.json()
        except Exception:
            body = r.text[:200]
        return r.status_code, body, (time.perf_counter() - t) * 1000, r
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {str(e)[:120]}", (time.perf_counter() - t) * 1000, None


def oracle_cli(stack: Stack, step: int, extra_env: dict | None = None, wrapper: Path | None = None,
               timeout: float = 600):
    env = {**stack.env(), **(extra_env or {})}
    cmd = [sys.executable] + ([str(wrapper)] if wrapper else ["-m", "oracle.main"]) + ["run", "--step", str(step)]
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    return r


WRAPPER = '''"""Службовий запуск оракула з підміною каталогу моделей / вставкою аномальних вхідних даних (лише для експерименту)."""
import json, os, sys
from pathlib import Path
sys.path.insert(0, os.environ["REPO_ROOT"])
import ml.src.config as MC
if os.environ.get("ML_COPY"):
    MC.ML_DIR = Path(os.environ["ML_COPY"]); MC.MODELS_DIR = MC.ML_DIR / "models"
import ml.src.scoring as S
if os.environ.get("BYPASS_SCORER_CHECK") == "1":
    S._verify = lambda *a, **k: None
if os.environ.get("INJECT") == "1":
    import numpy as np
    ctx = S._context()
    step = int(sys.argv[sys.argv.index("--step") + 1])
    rows = np.where(ctx["steps"] == step)[0]
    base = S.score_step(step)
    order = np.argsort(base["prob"].to_numpy())          # найменш ризикові вузли кроку
    pick = rows[order[:8]]
    kinds = ["nan_all", "inf_one", "neg_inf_one", "huge_all", "huge_one", "zeros_all", "nan_one", "neg_huge_all"]
    info = []
    for r, k in zip(pick, kinds):
        if k == "nan_all": ctx["raw"][r, :] = np.nan
        elif k == "inf_one": ctx["raw"][r, 3] = np.inf
        elif k == "neg_inf_one": ctx["raw"][r, 3] = -np.inf
        elif k == "huge_all": ctx["raw"][r, :] = 1e30
        elif k == "huge_one": ctx["raw"][r, 5] = 1e30
        elif k == "zeros_all": ctx["raw"][r, :] = 0.0
        elif k == "nan_one": ctx["raw"][r, 7] = np.nan
        elif k == "neg_huge_all": ctx["raw"][r, :] = -1e30
        info.append({"txId": int(ctx["nodes"]["txId"].to_numpy()[r]), "kind": k,
                     "base_prob": float(base["prob"].to_numpy()[order[len(info)]])})
    Path(os.environ["INJECT_OUT"]).write_text(json.dumps(info), encoding="utf-8")
from oracle.main import main
sys.exit(main(sys.argv[1:]))
'''


def write_wrapper(stack: Stack) -> Path:
    p = stack.work / "oracle_wrapper.py"
    p.write_text(WRAPPER, encoding="utf-8")
    return p


def make_ml_copy(stack: Stack) -> Path:
    d = stack.work / "mlcopy"
    (d / "models").mkdir(parents=True, exist_ok=True)
    for f in ("registry.json", "lgbm.txt", "lr.joblib", "sage.pt", "scaler.joblib"):
        shutil.copy(ROOT / "ml" / "models" / f, d / "models" / f)
    return d


def rel_from_ml(p: Path) -> str:
    return os.path.relpath(p, ROOT / "ml").replace("\\", "/")


def registry_variant(stack: Stack, ml_copy: Path, new_hash: str | None) -> Path:
    """Копія registry.json, у якій файли вказують на копію каталогу (для перевірки оракула),
    а хеш LightGBM за потреби замінено."""
    reg = json.loads((ml_copy / "models" / "registry.json").read_text(encoding="utf-8"))
    for e in reg:
        e["file"] = rel_from_ml(ml_copy / "models" / Path(e["file"]).name)
        if e["name"] == "lightgbm" and new_hash:
            e["sha256"] = new_hash
    p = stack.work / "registry_variant.json"
    p.write_text(json.dumps(reg), encoding="utf-8")
    return p


# --------------------------------------------------------------------------- A: стенд з оракулом і API
def part_a():
    stack = Stack("attA", 9745, 9746, max_cases=20)
    try:
        stack.start_node()
        stack.deploy()
        stack.set_mining("auto")
        wrapper = write_wrapper(stack)
        ml_copy = make_ml_copy(stack)
        base_env = {"REPO_ROOT": str(ROOT)}

        # --- (3) повторний запуск того самого кроку
        s0 = chain_state(stack)
        r1 = stack.oracle_run(STEP)
        s1 = chain_state(stack)
        r2 = stack.oracle_run(STEP)
        s2 = chain_state(stack)
        r3 = stack.oracle_run(STEP)
        s3 = chain_state(stack)
        ok = (r2["txHashes"] == [] and r3["txHashes"] == [] and s2["block"] == s1["block"] == s3["block"]
              and s3["caseCount"] == s1["caseCount"] == 20 and s3["caseOpened_unique"] == s3["caseOpened_events"])
        record("3", "Повторний запуск оракула для вже оброблюваного кроку", bool(ok),
               f"Перший запуск: {len(r1['txHashes'])} транзакцій (позначок {r1['flagged']}, справ {r1['casesOpened']}). "
               f"Два повтори: {len(r2['txHashes'])} і {len(r3['txHashes'])} нових транзакцій, номер блока не змінився "
               f"({s1['block']} → {s3['block']}), справ {s3['caseCount']}, дублікатів подій немає.",
               first=r1["seconds"], replay_seconds=[r2["seconds"], r3["seconds"]], state_after_first=s1,
               state_after_replays=s3)

        # --- (3б) два оракули одночасно на новому кроці
        sa = chain_state(stack)
        procs = [subprocess.Popen([sys.executable, "-m", "oracle.main", "run", "--step", "44"], cwd=ROOT,
                                  env={**stack.env(), "MAX_CASES_PER_STEP": "6", "TX_BACKOFF": "0.2"},
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
                 for _ in range(2)]
        outs = [p.communicate(timeout=300) for p in procs]
        sb = chain_state(stack)
        new_flags, new_cases = sb["flagCount"] - sa["flagCount"], sb["caseCount"] - sa["caseCount"]
        ok = new_flags == 6 and new_cases == 6 and sb["caseOpened_unique"] == sb["caseOpened_events"] \
            and sb["flagged_unique"] == sb["flagged_events"]
        log = [e for e in stack.oracle_log() if e.get("event") in ("tx_failed", "tx_retry")]
        record("3b", "Два екземпляри оракула одночасно обробляють один крок", bool(ok),
               f"Нових позначок {new_flags}, нових справ {new_cases} (очікувано по 6), дублікатів подій немає; "
               f"відхилених дублікатів контрактом (tx_failed) у журналі: {sum(1 for e in log if e['event'] == 'tx_failed')}, "
               f"кодів завершення: {[p.returncode for p in procs]}.",
               state=sb, exit_codes=[p.returncode for p in procs],
               tx_failed=[e.get("error") for e in log if e["event"] == "tx_failed"][:6])

        # --- (1) підмінені ваги моделі
        tampered = ml_copy / "models" / "lgbm.txt"
        orig_bytes = tampered.read_bytes()
        tampered.write_bytes(orig_bytes + b"\n")
        before = chain_state(stack)
        r = oracle_cli(stack, 45, {**base_env, "ML_COPY": str(ml_copy)}, wrapper)
        after = chain_state(stack)
        msg = (r.stderr.strip().splitlines() or [""])[-1][:300]
        record("1a", "Підмінені ваги моделі (перший рівень: перевірка SHA-256 у ml.src.scoring)",
               r.returncode != 0 and after["block"] == before["block"] and "mismatch" in r.stderr,
               f"Оракул завершився з кодом {r.returncode}, жодної транзакції (блок {before['block']} → {after['block']}); "
               f"повідомлення: {msg}", exit_code=r.returncode, error=msg, state_before=before, state_after=after)
        reg_variant = registry_variant(stack, ml_copy, None)
        before = chain_state(stack)
        r = oracle_cli(stack, 45, {**base_env, "ML_COPY": str(ml_copy), "BYPASS_SCORER_CHECK": "1",
                                   "MODELS_REGISTRY": str(reg_variant)}, wrapper)
        after = chain_state(stack)
        msg = (r.stderr.strip().splitlines() or [""])[-1][:300]
        record("1b", "Підмінені ваги моделі (другий рівень: власна перевірка оракула, перший рівень обійдено)",
               r.returncode != 0 and after["block"] == before["block"] and "ModelIntegrityError" in r.stderr,
               f"Код завершення {r.returncode}, жодної транзакції (блок {before['block']} → {after['block']}); "
               f"повідомлення: {msg}", exit_code=r.returncode, error=msg, state_before=before, state_after=after)

        # --- (2а) ваги й реєстри узгоджено змінено, але такого хеша немає в AuditLog
        new_hash = hashlib.sha256(tampered.read_bytes()).hexdigest()
        reg_variant = registry_variant(stack, ml_copy, new_hash)  # для перевірки оракула (шляхи від ml/)
        sc_reg = json.loads((ml_copy / "models" / "registry.json").read_text(encoding="utf-8"))
        for e in sc_reg:
            if e["name"] == "lightgbm":
                e["sha256"] = new_hash
        (ml_copy / "models" / "registry.json").write_text(json.dumps(sc_reg), encoding="utf-8")  # реєстр ML-пакета
        before = chain_state(stack)
        r = oracle_cli(stack, 45, {**base_env, "ML_COPY": str(ml_copy), "MODELS_REGISTRY": str(reg_variant)}, wrapper)
        after = chain_state(stack)
        msg = (r.stderr.strip().splitlines() or [""])[-1][:300]
        record("2a", "Модель, якої немає в AuditLog (вагу й реєстр змінено узгоджено)",
               r.returncode != 0 and after["block"] == before["block"] and "AuditLog" in r.stderr,
               f"Код завершення {r.returncode}, жодної транзакції; повідомлення: {msg}",
               exit_code=r.returncode, error=msg, state_before=before, state_after=after)
        tampered.write_bytes(orig_bytes)
        shutil.copy(ROOT / "ml" / "models" / "registry.json", ml_copy / "models" / "registry.json")

        # --- (7) аномальні вхідні дані
        inj = stack.work / "inject.json"
        before = chain_state(stack)
        r = oracle_cli(stack, 46, {**base_env, "INJECT": "1", "INJECT_OUT": str(inj), "MAX_CASES_PER_STEP": "50"},
                       wrapper)
        after = chain_state(stack)
        info = json.loads(inj.read_text(encoding="utf-8")) if inj.exists() else []
        ch = Chain(rpc=stack.rpc_url, deployment=stack.dep)
        from api.chain import b32, tx_hash_of
        probs = {}
        # оцінки з БД оракула
        import sqlite3
        db = sqlite3.connect(str(stack.work / "aml.db"))
        for it in info:
            row = db.execute("select prob from scores where tx_id=? and step=46", (it["txId"],)).fetchone()
            it["prob_after_injection"] = row[0] if row else None
            it["flagged_on_chain"] = bool(ch.registry.functions.isFlagged(b32(tx_hash_of(it["txId"]))).call())
        db.close()
        nonfinite = [i for i in info if i["prob_after_injection"] is None or i["prob_after_injection"] != i["prob_after_injection"]]
        flagged_bad = [i for i in info if i["flagged_on_chain"]]
        crashed = r.returncode != 0
        defended = (not crashed) and not flagged_bad
        parts = ", ".join(f"{i['kind']}: p={i['prob_after_injection']:.4g}{' (ПОЗНАЧЕНО)' if i['flagged_on_chain'] else ''}"
                          if i["prob_after_injection"] is not None else f"{i['kind']}: p=відхилено (оцінки немає)" for i in info)
        record("7", "Аномальні вхідні ознаки (NaN, ±inf, 1e30) на шляху оцінювання оракула",
               defended if not crashed else False,
               f"Код завершення {r.returncode} (крах: {'так' if crashed else 'ні'}); позначено аномальних вузлів "
               f"{len(flagged_bad)} з {len(info)}; вузлів без оцінки (відхилено перевіркою входу) {len(nonfinite)}. {parts}",
               exit_code=r.returncode, injected=info, stderr_tail=r.stderr[-300:], state_before=before,
               state_after=after, oracle_result=(r.stdout[-400:] if r.stdout else ""))

        # --- API: (5) завантаження файлів, (6) підміна шифртексту
        stack.start_api()
        api = stack.api_url
        for t in httpx.get(f"{api}/api/steps/{STEP}/scores?top=3", timeout=120).json():
            httpx.get(f"{api}/api/transactions/{t['txId']}", timeout=120)
        attack5(stack, api)
        attack6(stack, api)

        # --- (2б) модель деактивовано адміністратором в AuditLog
        audit = contract("AuditLog")
        mh = "0x" + json.loads((ROOT / "ml" / "models" / "registry.json").read_text())[1]["sha256"]
        best = max(json.loads((ROOT / "ml" / "models" / "registry.json").read_text()), key=lambda e: e["f1_test"])
        mh = "0x" + best["sha256"]
        send_tx(stack, hardhat_account(0), Web3.to_checksum_address(stack.dep["AuditLog"]),
                calldata(audit, "deactivateModel", Web3.to_bytes(hexstr=mh)), 120_000)
        before = chain_state(stack)
        r = oracle_cli(stack, 47, {"MAX_CASES_PER_STEP": "5"})
        after = chain_state(stack)
        model = httpx.get(f"{api}/api/model", timeout=30).json()
        msg = (r.stderr.strip().splitlines() or [""])[-1][:300]
        record("2b", "Деактивована адміністратором версія моделі",
               r.returncode != 0 and after["block"] == before["block"] and "ModelIntegrityError" in r.stderr,
               f"Код завершення {r.returncode}, жодної транзакції; повідомлення: {msg}; "
               f"GET /api/model показує registeredOnChain={model.get('registeredOnChain')}.",
               exit_code=r.returncode, error=msg, api_model_registeredOnChain=model.get("registeredOnChain"))
    finally:
        stack.stop()
        stack.cleanup()


# --------------------------------------------------------------------------- (5) завантаження файлів
def attack5(stack: Stack, api: str):
    storage = Path(stack.env()["EVIDENCE_DIR"])
    sentinel_dirs = [stack.work, stack.work.parent / "aml_attack_marker"]
    before_files = {str(p) for p in stack.work.rglob("*")}
    results = {}
    # шлях у імені файлу
    for label, name in (("traversal_unix", "../../../../escape_unix.txt"),
                        ("traversal_win", "..\\..\\..\\escape_win.txt"),
                        ("absolute", "C:/Windows/Temp/escape_abs.txt")):
        s, b, ms, r = call("POST", f"{api}/api/evidence/upload", files={"file": (name, b"payload " + label.encode())},
                           data={"caseId": "1"})
        results[label] = {"status": s, "body": b}
    after_files = {str(p) for p in stack.work.rglob("*")}
    outside = [f for f in after_files - before_files if not f.startswith(str(storage))
               and not f.endswith(("aml.db-wal", "aml.db-shm", "aml.db", "api.log", "oracle.jsonl"))]
    escaped = [p for p in (ROOT / "escape_unix.txt", ROOT.parent / "escape_unix.txt", stack.work.parent / "escape_unix.txt",
                           stack.work / "escape_win.txt", Path("C:/Windows/Temp/escape_abs.txt")) if p.exists()]
    # CID — довільний рядок у шляху завантаження
    s_t, b_t, _, _ = call("GET", f"{api}/api/evidence/file/..%2F..%2Faml.db")
    s_t2, b_t2, _, _ = call("GET", f"{api}/api/evidence/file/..%5C..%5Caml.db")
    results["cid_traversal"] = {"status": [s_t, s_t2], "body": [b_t, b_t2]}
    record("5a", "Завантаження доказу: шлях у імені файлу та обхід каталогу через CID",
           not escaped and s_t in (400, 404, 409) and s_t2 in (400, 404, 409),
           f"Імена з ../, ..\\ та абсолютним шляхом прийнято як звичайні (файл зберігається під CID, ім'я лише в БД): "
           f"статуси {[results[k]['status'] for k in ('traversal_unix', 'traversal_win', 'absolute')]}; "
           f"файлів за межами сховища створено: {len(escaped)}; читання за CID '../../aml.db' → {s_t}/{s_t2}.",
           uploads=results, escaped_files=[str(x) for x in escaped])
    # ім'я з не-ASCII та керуючими символами: скачування
    s, b, ms, r = call("POST", f"{api}/api/evidence/upload",
                       files={"file": ("виписка_рахунку.txt", "Звіт\n".encode("utf-8"))}, data={"caseId": "1"})
    uni = {"upload_status": s}
    if s == 200:
        sd, bd, _, rd = call("GET", f"{api}/api/evidence/file/{b['cid']}")
        uni["download_status"] = sd
        uni["download_body"] = bd if sd != 200 else "ok"
    s2, b2, _, _ = call("POST", f"{api}/api/evidence/upload",
                        files={"file": ('a"b\r\nX-Injected: 1.txt', b"crlf")}, data={"caseId": "1"})
    uni["crlf_upload_status"] = s2
    if s2 == 200:
        sd, bd, _, rd = call("GET", f"{api}/api/evidence/file/{b2['cid']}")
        uni["crlf_download_status"] = sd
        uni["crlf_injected_header"] = bool(rd is not None and "x-injected" in {k.lower() for k in rd.headers})
    ok = uni.get("download_status") == 200 and not uni.get("crlf_injected_header") and uni.get("crlf_download_status") in (200, 400)
    record("5b", "Ім'я файлу з кирилицею і керуючими символами при скачуванні (заголовок Content-Disposition)", ok,
           f"Завантаження файлу з кириличним іменем → {uni.get('upload_status')}, скачування → "
           f"{uni.get('download_status')} ({uni.get('download_body') if uni.get('download_status') != 200 else 'файл віддано'}); "
           f"ім'я з CRLF: завантаження {uni.get('crlf_upload_status')}, скачування {uni.get('crlf_download_status')}, "
           f"впроваджений заголовок: {'так' if uni.get('crlf_injected_header') else 'ні'}.", **uni)
    # завеликий файл
    sizes = {}
    for label, size in (("26MB", 26 * 1024 * 1024), ("60MB", 60 * 1024 * 1024)):
        data = os.urandom(size)
        t = time.perf_counter()
        s, b, ms, _ = call("POST", f"{api}/api/evidence/upload", files={"file": ("big.bin", data)},
                           data={"caseId": "1"}, timeout=180)
        sizes[label] = {"status": s, "body": b, "ms": round(ms)}
    stored_big = [p for p in storage.glob("*") if p.stat().st_size > 25 * 1024 * 1024]
    s0, b0, _, _ = call("POST", f"{api}/api/evidence/upload", files={"file": ("empty.bin", b"")}, data={"caseId": "1"})
    record("5c", "Завантаження завеликого (>25 МБ) і порожнього файлу",
           all(v["status"] == 400 for v in sizes.values()) and s0 == 400 and not stored_big,
           f"26 МБ → {sizes['26MB']['status']} ({sizes['26MB']['ms']} мс), 60 МБ → {sizes['60MB']['status']} "
           f"({sizes['60MB']['ms']} мс), порожній → {s0}; великих файлів у сховищі: {len(stored_big)}.",
           sizes=sizes, empty_status=s0)
    # не той тип
    types = {}
    cases = [("exe_mz", "invoice.exe", b"MZ\x90\x00\x03" + b"\x00" * 200, "application/x-msdownload"),
             ("elf", "tool.bin", b"\x7fELF\x02\x01\x01" + b"\x00" * 200, "application/octet-stream"),
             ("script_html", "report.html", b"<script>alert(1)</script>", "text/html"),
             ("bat", "run.bat", b"@echo off\r\ndel /q *", "application/x-bat"),
             ("pdf_ok", "scan.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf"),
             ("png_ok", "photo.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 50, "image/png")]
    for label, name, data, ctype in cases:
        s, b, ms, r = call("POST", f"{api}/api/evidence/upload", files={"file": (name, data, ctype)},
                           data={"caseId": "1"})
        types[label] = {"status": s, "body": b if s != 200 else "accepted"}
        if s == 200:
            sd, bd, _, rd = call("GET", f"{api}/api/evidence/file/{b['cid']}")
            types[label]["download_content_type"] = rd.headers.get("content-type") if rd is not None else None
            types[label]["download_disposition"] = rd.headers.get("content-disposition") if rd is not None else None
    bad_accepted = [k for k in ("exe_mz", "elf", "script_html", "bat") if types[k]["status"] == 200]
    good_ok = all(types[k]["status"] == 200 for k in ("pdf_ok", "png_ok"))
    record("5d", "Завантаження виконуваних/небезпечних типів файлів", not bad_accepted and good_ok,
           f"Прийнято небезпечних типів: {bad_accepted or 'жодного'}; легітимні pdf/png прийнято: {good_ok}. "
           f"Для прийнятих файлів відповідь скачування: Content-Type "
           f"{types.get('exe_mz', {}).get('download_content_type')}, "
           f"{types.get('exe_mz', {}).get('download_disposition')}.", types=types)
    # справа, якої не існує / некоректний caseId
    bad = {}
    for label, cid in (("missing_case", "99999"), ("negative", "-1"), ("text", "abc")):
        s, b, _, _ = call("POST", f"{api}/api/evidence/upload", files={"file": ("a.txt", b"x")}, data={"caseId": cid})
        bad[label] = {"status": s, "body": b}
    record("5e", "Завантаження до неіснуючої справи / некоректний caseId",
           bad["missing_case"]["status"] == 404 and bad["text"]["status"] in (400, 422) and bad["negative"]["status"] in (400, 404, 422),
           f"inexistent → {bad['missing_case']['status']}, -1 → {bad['negative']['status']}, 'abc' → {bad['text']['status']}.",
           cases=bad)


# --------------------------------------------------------------------------- (6) підміна шифртексту
def attack6(stack: Stack, api: str):
    storage = Path(stack.env()["EVIDENCE_DIR"])
    cm, reg = contract("CaseManager"), contract("EntityRegistry")
    cm_addr = Web3.to_checksum_address(stack.dep["CaseManager"])
    reg_addr = Web3.to_checksum_address(stack.dep["EntityRegistry"])
    sup, ana = hardhat_account(2), hardhat_account(3)
    cases = httpx.get(f"{api}/api/cases?sort=id&status=Opened", timeout=30).json()
    case = cases[2]["id"]
    send_tx(stack, sup, cm_addr, calldata(cm, "assign", case, ana.address), GAS_LIMITS["assign"])
    docs = {}
    for label, text in (("A", b"Original evidence A: amount 12500 USD"), ("B", b"Another document B: unrelated")):
        s, b, _, _ = call("POST", f"{api}/api/evidence/upload", files={"file": (f"{label}.txt", text)},
                          data={"caseId": str(case)})
        send_tx(stack, ana, reg_addr, calldata(reg, "addEvidence", case, b["cid"], Web3.to_bytes(hexstr=b["sha256"])),
                GAS_LIMITS["addEvidence"])
        docs[label] = {"cid": b["cid"], "sha": b["sha256"], "plain": text}
    pa, pb = storage / docs["A"]["cid"], storage / docs["B"]["cid"]
    orig_a, orig_b = pa.read_bytes(), pb.read_bytes()
    res = {}
    # (а) змінено один байт шифртексту
    flip = bytearray(orig_a); flip[20] ^= 0x01
    pa.write_bytes(bytes(flip))
    s, b, _, _ = call("GET", f"{api}/api/evidence/file/{docs['A']['cid']}")
    res["bitflip"] = {"status": s, "body": b}
    # (б) файл обрізано
    pa.write_bytes(orig_a[:10])
    s, b, _, _ = call("GET", f"{api}/api/evidence/file/{docs['A']['cid']}")
    res["truncated"] = {"status": s, "body": b}
    pa.write_bytes(b"")
    s, b, _, _ = call("GET", f"{api}/api/evidence/file/{docs['A']['cid']}")
    res["emptied"] = {"status": s, "body": b}
    # (в) файл видалено
    pa.unlink()
    s, b, _, _ = call("GET", f"{api}/api/evidence/file/{docs['A']['cid']}")
    res["deleted"] = {"status": s, "body": b}
    # (г) підміна на інший справжній шифртекст (той самий ключ)
    pa.write_bytes(orig_b)
    s, b, _, r = call("GET", f"{api}/api/evidence/file/{docs['A']['cid']}")
    served = r.content if (r is not None and s == 200) else None
    res["swap"] = {"status": s, "served_other_document": served == docs["B"]["plain"],
                   "body": b if s != 200 else "200, " + (served or b"")[:40].decode(errors="replace")}
    verify_status = None
    if served is not None:
        sv, bv, _, _ = call("POST", f"{api}/api/evidence/verify", files={"file": ("A.txt", served)},
                            data={"caseId": str(case), "index": "0"})
        verify_status = {"status": sv, "ok": bv.get("ok") if isinstance(bv, dict) else None}
    res["swap"]["verify_after_download"] = verify_status
    pa.write_bytes(orig_a)
    s, b, _, r = call("GET", f"{api}/api/evidence/file/{docs['A']['cid']}")
    res["restored"] = {"status": s, "intact": (r.content == docs["A"]["plain"]) if r is not None and s == 200 else False}
    clear = all(res[k]["status"] in (409, 404, 503) for k in ("bitflip", "truncated", "emptied", "deleted"))
    record("6a", "Підміна/пошкодження шифртексту доказу на диску (біт, обрізання, видалення)", clear,
           f"Змінено байт → {res['bitflip']['status']} ({res['bitflip']['body'].get('error') if isinstance(res['bitflip']['body'], dict) else res['bitflip']['body']}), "
           f"обрізано → {res['truncated']['status']}, порожній → {res['emptied']['status']}, видалено → {res['deleted']['status']}; "
           f"після відновлення файл віддається цілим: {res['restored']['intact']}.", **res)
    swapped = res["swap"]["served_other_document"]
    record("6b", "Заміна шифртексту доказу A на шифртекст іншого доказу B (той самий ключ)", not swapped,
           ("API віддав чужий документ зі статусом 200 без жодного попередження; розбіжність виявляє лише перевірка "
            f"цілісності проти ланцюга (POST /api/evidence/verify → ok={verify_status and verify_status.get('ok')})."
            if swapped else
            f"Підміну виявлено: статус {res['swap']['status']} {res['swap']['body']}."), **res["swap"])


# --------------------------------------------------------------------------- B: недоступність сховища і ланцюга
class TcpProxy:
    """Простий TCP-проксі, який можна «вимкнути» (обрив з'єднань, відмова в підключенні) і ввімкнути."""

    def __init__(self, listen_port: int, target_port: int):
        self.lp, self.tp = listen_port, target_port
        self.loop = asyncio.new_event_loop()
        self.server = None
        self.conns: list = []
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    async def _handle(self, r, w):
        try:
            tr, tw = await asyncio.open_connection("127.0.0.1", self.tp)
        except Exception:
            w.close()
            return
        self.conns += [w, tw]

        async def pipe(a, b):
            try:
                while True:
                    d = await a.read(65536)
                    if not d:
                        break
                    b.write(d)
                    await b.drain()
            except Exception:
                pass
            finally:
                try:
                    b.close()
                except Exception:
                    pass
        await asyncio.gather(pipe(r, tw), pipe(tr, w))

    def up(self):
        fut = asyncio.run_coroutine_threadsafe(asyncio.start_server(self._handle, "127.0.0.1", self.lp), self.loop)
        self.server = fut.result(10)

    def down(self):
        async def stop():
            self.server.close()
            for c in self.conns:
                try:
                    c.close()
                except Exception:
                    pass
            self.conns.clear()
        asyncio.run_coroutine_threadsafe(stop(), self.loop).result(10)
        self.server = None


def part_b():
    stack = Stack("attB", 9845, 9846, max_cases=4)
    proxy = None
    try:
        stack.start_node()
        stack.deploy()
        stack.set_mining("auto")
        stack.direct_url = stack.rpc_url
        proxy = TcpProxy(9847, 9845)
        proxy.up()
        stack.rpc_url = "http://127.0.0.1:9847"  # API та оракул ходять у ланцюг через проксі
        stack.oracle_run(STEP, {"MAX_CASES_PER_STEP": "3"})
        stack.start_api()
        api = stack.api_url
        for t in httpx.get(f"{api}/api/steps/{STEP}/scores?top=2", timeout=120).json():
            httpx.get(f"{api}/api/transactions/{t['txId']}", timeout=120)
        cases_before = httpx.get(f"{api}/api/cases", timeout=30).json()
        dec_before = httpx.get(f"{api}/api/cases/{cases_before[0]['id']}", timeout=30).json()
        # ---------------- (8б) недоступний ланцюг: API
        proxy.down()
        time.sleep(0.5)
        out = {}
        endpoints = [("health", "GET", "/api/health", {}), ("cases_list", "GET", "/api/cases", {}),
                     ("case_card", "GET", f"/api/cases/{cases_before[0]['id']}", {}),
                     ("decision", "GET", f"/api/transactions/{cases_before[0]['txId']}", {}),
                     ("audit", "GET", "/api/audit?limit=5", {}), ("audit_models", "GET", "/api/audit/models", {}),
                     ("model", "GET", "/api/model", {}),
                     ("upload", "POST", "/api/evidence/upload", {"files": {"file": ("a.txt", b"data")},
                                                                 "data": {"caseId": str(cases_before[0]["id"])}}),
                     ("verify", "POST", "/api/evidence/verify", {"files": {"file": ("a.txt", b"data")},
                                                                 "data": {"caseId": "1", "index": "0"}}),
                     ("oracle_run", "POST", "/api/oracle/run?step=48", {})]
        for label, m, path, kw in endpoints:
            s, b, ms, _ = call(m, api + path, timeout=120, **kw)
            out[label] = {"status": s, "body": (b if not isinstance(b, dict) else {k: b[k] for k in ("error", "message") if k in b} or "json"),
                          "ms": round(ms)}
        proxy.up()
        time.sleep(1)
        rec = call("GET", f"{api}/api/health")[1]
        cases_after = httpx.get(f"{api}/api/cases", timeout=30).json()
        dec_after = httpx.get(f"{api}/api/cases/{cases_before[0]['id']}", timeout=30).json()
        unavailable = [k for k, v in out.items() if v["status"] == 503]
        not503 = {k: v["status"] for k, v in out.items() if v["status"] not in (503,)}
        served_from_cache = [k for k in ("cases_list", "case_card", "decision", "model", "health") if out[k]["status"] == 200]
        ok = not any(v["status"] in (500, None) for v in out.values()) and cases_after == cases_before
        record("8b", "Ланцюг недоступний (вузол не відповідає): відповіді API і збереження даних", bool(ok),
               f"503 повернули: {unavailable}; решта: {not503} (читання з кеша БД). Жодного 500/зависання "
               f"(найдовший відгук {max(v['ms'] for v in out.values())} мс). Після відновлення вузла: health={rec}, "
               f"кеш справ без змін ({len(cases_after)} справ), картка справи ідентична: {dec_after == dec_before}.",
               endpoints=out)
        # ---------------- (8в) оракул: короткий збій (виживає завдяки повторам)
        stack.set_mining("interval", 1000)
        sa = chain_state(stack)
        env = {**stack.env(), "MAX_CASES_PER_STEP": "4", "TX_RETRIES": "6", "TX_BACKOFF": "0.5"}
        n_log = len(stack.oracle_log())
        p = subprocess.Popen([sys.executable, "-m", "oracle.main", "run", "--step", "44"], cwd=ROOT, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        t0 = time.time()
        while chain_state(stack)["flagCount"] <= sa["flagCount"] and time.time() - t0 < 120:
            time.sleep(0.2)
        proxy.down()
        t_down = time.time()
        time.sleep(6)
        proxy.up()
        so, se = p.communicate(timeout=300)
        sb = chain_state(stack)
        log = stack.oracle_log()[n_log:]
        retries = [e for e in log if e["event"] == "tx_retry"]
        ok = p.returncode == 0 and sb["flagCount"] - sa["flagCount"] == 4 and sb["caseCount"] - sa["caseCount"] == 4 \
            and sb["caseOpened_unique"] == sb["caseOpened_events"] and sb["flagged_unique"] == sb["flagged_events"]
        record("8c", "Оракул: ланцюг зникає на 6 с посеред кроку (блок 1 с)", bool(ok),
               f"Код завершення {p.returncode}; повторів надсилання (tx_retry) {len(retries)}; "
               f"нових позначок {sb['flagCount'] - sa['flagCount']}, справ {sb['caseCount'] - sa['caseCount']} (очікувано по 4), "
               f"дублікатів немає.", retries=[e.get("error", "")[:90] for e in retries][:4], state=sb,
               exit_code=p.returncode)
        # ---------------- (8г) оракул: збій довший за бюджет повторів, потім перезапуск
        sa = chain_state(stack)
        env = {**stack.env(), "MAX_CASES_PER_STEP": "4", "TX_RETRIES": "3", "TX_BACKOFF": "0.5"}
        p = subprocess.Popen([sys.executable, "-m", "oracle.main", "run", "--step", "45"], cwd=ROOT, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        t0 = time.time()
        while chain_state(stack)["flagCount"] <= sa["flagCount"] and time.time() - t0 < 120:
            time.sleep(0.2)
        proxy.down()
        so, se = p.communicate(timeout=300)
        partial = chain_state(stack)
        err = (se.strip().splitlines() or [""])[-1][:200]
        proxy.up()
        time.sleep(1)
        r = stack.oracle_run(45, {"MAX_CASES_PER_STEP": "4"})
        final = chain_state(stack)
        ok = p.returncode != 0 and final["flagCount"] - sa["flagCount"] == 4 and final["caseCount"] - sa["caseCount"] == 4 \
            and final["caseOpened_unique"] == final["caseOpened_events"] and final["flagged_unique"] == final["flagged_events"]
        record("8d", "Оракул: ланцюг недоступний довше за бюджет повторів, потім перезапуск кроку", bool(ok),
               f"Перший процес завершився з кодом {p.returncode} ({err}); стан після збою: позначок "
               f"{partial['flagCount'] - sa['flagCount']}, справ {partial['caseCount'] - sa['caseCount']}; перезапуск дописав решту "
               f"(нових транзакцій {len(r['txHashes'])}); підсумок: позначок {final['flagCount'] - sa['flagCount']}, "
               f"справ {final['caseCount'] - sa['caseCount']}, дублікатів немає.",
               partial=partial, final=final, error=err, restart_txs=len(r["txHashes"]))
        # ---------------- (8а) недоступне сховище доказів
        stack.set_mining("auto")
        case = httpx.get(f"{api}/api/cases?sort=id&status=Opened", timeout=30).json()[0]["id"]
        s, b0, _, _ = call("POST", f"{api}/api/evidence/upload", files={"file": ("ok.txt", b"stored before outage")},
                           data={"caseId": str(case)})
        storage = Path(stack.env()["EVIDENCE_DIR"])
        moved = storage.with_name(storage.name + "_moved")
        storage.rename(moved)
        st1 = call("POST", f"{api}/api/evidence/upload", files={"file": ("new.txt", b"during outage")},
                   data={"caseId": str(case)})
        st2 = call("GET", f"{api}/api/evidence/file/{b0['cid']}")
        st3 = call("GET", f"{api}/api/cases/{case}")
        st4 = call("GET", f"{api}/api/health")
        moved.rename(storage)
        st5 = call("GET", f"{api}/api/evidence/file/{b0['cid']}")
        st6 = call("POST", f"{api}/api/evidence/upload", files={"file": ("new.txt", b"after recovery")},
                   data={"caseId": str(case)})
        orphan = [p.name for p in storage.glob("*") if p.name not in (".devkey",)]
        lost = (st5[0] != 200) or st5[3] is None or st5[3].content != b"stored before outage"
        ok = st1[0] == 503 and st2[0] == 503 and st3[0] == 200 and st5[0] == 200 and not lost and st6[0] == 200
        record("8a", "Сховище доказів недоступне (каталог перейменовано)", bool(ok),
               f"Під час збою: завантаження → {st1[0]} {st1[1] if not isinstance(st1[1], dict) else st1[1].get('error')}, "
               f"скачування наявного → {st2[0]} {st2[1] if not isinstance(st2[1], dict) else st2[1].get('error')}, "
               f"картка справи → {st3[0]}, health → {st4[0]}. Після відновлення: скачування → {st5[0]} "
               f"(вміст збережено: {not lost}), нове завантаження → {st6[0]}.",
               upload_during=st1[:2], download_during=st2[:2], card_during=st3[0], download_after=st5[0],
               upload_after=st6[0], data_lost=lost)
    finally:
        if proxy is not None:
            try:
                proxy.down()
            except Exception:
                pass
        stack.stop()
        stack.cleanup()


# --------------------------------------------------------------------------- (4) оракул зупинено посеред кроку
def part_c():
    stack = Stack("attC", 9945, 9946, max_cases=6)
    try:
        stack.start_node()
        stack.deploy()
        trials = []
        steps = [43, 44, 45]
        for trial, (step, kill_when) in enumerate(zip(steps, ("flag_mined_open_pending", "tx_in_pool", "random"))):
            stack.set_mining("interval", 1000)
            sa = chain_state(stack)
            env = {**stack.env(), "MAX_CASES_PER_STEP": "6", "TX_BACKOFF": "0.5"}
            p = subprocess.Popen([sys.executable, "-m", "oracle.main", "run", "--step", str(step)], cwd=ROOT, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            t0 = time.time()
            target = 2 + trial  # зупиняємо після 2-го, 3-го, 4-го запису (flag/open чергуються)
            while time.time() - t0 < 180:
                s = chain_state(stack)
                done = (s["flagCount"] - sa["flagCount"]) + (s["caseCount"] - sa["caseCount"])
                if kill_when == "tx_in_pool":
                    pend = int(stack.rpc("eth_getTransactionCount", [hardhat_account(1).address, "pending"]), 16)
                    latest = int(stack.rpc("eth_getTransactionCount", [hardhat_account(1).address, "latest"]), 16)
                    if done >= target and pend > latest:
                        break
                elif kill_when == "flag_mined_open_pending":
                    if s["flagCount"] - sa["flagCount"] > s["caseCount"] - sa["caseCount"] and done >= target:
                        break
                elif done >= target:
                    break
                time.sleep(0.05)
            kill_tree(p)
            p.wait()
            mid = chain_state(stack)
            stack.set_mining("auto")
            time.sleep(1.2)  # у пулі могла лишитись надіслана транзакція: вона змайниться в автомодному режимі
            mid2 = chain_state(stack)
            res = stack.oracle_run(step, {"MAX_CASES_PER_STEP": "6"})
            fin = chain_state(stack)
            trials.append({"step": step, "kill_point": kill_when,
                           "after_kill": {"flags": mid["flagCount"] - sa["flagCount"], "cases": mid["caseCount"] - sa["caseCount"]},
                           "after_kill_settled": {"flags": mid2["flagCount"] - sa["flagCount"], "cases": mid2["caseCount"] - sa["caseCount"]},
                           "restart_txs": len(res["txHashes"]), "restart_failed": res["failed"],
                           "final": {"flags": fin["flagCount"] - sa["flagCount"], "cases": fin["caseCount"] - sa["caseCount"],
                                     "flag_events": fin["flagged_events"], "flag_unique": fin["flagged_unique"],
                                     "case_events": fin["caseOpened_events"], "case_unique": fin["caseOpened_unique"]}})
        ok = all(t["final"]["flags"] == 6 and t["final"]["cases"] == 6 and t["final"]["flag_events"] == t["final"]["flag_unique"]
                 and t["final"]["case_events"] == t["final"]["case_unique"] and t["restart_failed"] == 0 for t in trials)
        txt = "; ".join(f"крок {t['step']} (зупинка: {t['kill_point']}): після зупинки {t['after_kill_settled']['flags']} позначок / "
                        f"{t['after_kill_settled']['cases']} справ, перезапуск надіслав {t['restart_txs']} транзакцій, "
                        f"підсумок {t['final']['flags']}/{t['final']['cases']}" for t in trials)
        record("4", "Оракул примусово зупинено посеред кроку й запущено знову", bool(ok),
               "Дублікатів подій EntityFlagged/CaseOpened немає, відхилених транзакцій при перезапуску немає. " + txt,
               trials=trials)
    finally:
        stack.stop()
        stack.cleanup()


def main():
    only = os.environ.get("ONLY", "abc")
    if "a" in only:
        part_a()
    if "c" in only:
        part_c()
    if "b" in only:
        part_b()
    order = {"1a": 1, "1b": 2, "2a": 3, "2b": 4, "3": 5, "3b": 6, "4": 7, "5a": 8, "5b": 9, "5c": 10, "5d": 11,
             "5e": 12, "6a": 13, "6b": 14, "7": 15, "8a": 16, "8b": 17, "8c": 18, "8d": 19}
    RESULTS.sort(key=lambda r: order.get(r["id"], 99))
    OUT.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
