"""Обробка часового кроку: перевірка моделі, оцінка вузлів, запис позначок і відкриття справ."""
from __future__ import annotations

import hashlib
import json
import threading
import time

import numpy as np
from sqlalchemy import delete, insert, select
from web3 import Web3

from api import config as C
from api.chain import Chain, b32, hx, tx_hash_of
from api.db import Processed, Score, StepMeta, StepQueue, kv_get, kv_set, session_factory, init_db
from .joblog import OracleLog
from .scorer import get_scorer
from .signer import admin_account, oracle_account
from .txsender import NetworkExhausted, TxReverted, TxSender

_RUN_LOCK = threading.Lock()


class ModelIntegrityError(RuntimeError):
    """Файл ваг не збігається з хешем у реєстрі або модель не чинна в AuditLog."""


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_model_file(model: dict) -> None:
    """Незалежно перераховує SHA-256 файлу ваг і порівнює з хешем моделі."""
    entry = next((e for e in C.load_model_registry() if e["name"] == model["name"]), None)
    if entry is None or not entry.get("file"):
        return
    actual = sha256_file(C.ROOT / "ml" / entry["file"])
    if actual != model["sha256"].lower().removeprefix("0x"):
        raise ModelIntegrityError(f"SHA-256 файлу {entry['file']} ({actual}) не збігається з реєстром")


def ensure_model_registered(chain: Chain | None = None, model: dict | None = None, uri: str | None = None,
                            sender: TxSender | None = None) -> dict:
    """Реєструє найкращу модель в AuditLog, якщо її там немає (потрібна роль адміністратора).

    Використовується потоком розгортання/наповнення. Повторний виклик нічого не змінює.
    """
    chain = chain or Chain()
    model = model or get_scorer().load_best_model()
    mh = "0x" + model["sha256"].lower().removeprefix("0x")
    if chain.audit.functions.isKnownModel(b32(mh)).call():
        return {"modelHash": mh, "registered": False, "gasUsed": 0, "txHash": None}
    sender = sender or TxSender(chain.w3, admin_account(chain))
    uri = uri or f"file://ml/models/{model.get('file') or model['name']}"
    f1_bp = int(model.get("f1_bp", round(float(model.get("f1_test", 0)) * 10000)))
    r = sender.send(chain.audit.functions.registerModel(b32(mh), uri, f1_bp),
                    done=lambda: chain.audit.functions.isKnownModel(b32(mh)).call())
    return {"modelHash": mh, "registered": True, "gasUsed": r["gasUsed"] if r else 0,
            "txHash": hx(r["transactionHash"]) if r else None}


class OracleService:
    def __init__(self, chain: Chain, factory, scorer=None, sender: TxSender | None = None,
                 log: OracleLog | None = None, threshold: float | None = None, max_cases: int | None = None):
        self.chain, self.factory = chain, factory
        self.scorer = scorer or get_scorer()
        self.log = log or OracleLog(factory)
        self.sender = sender or TxSender(
            chain.w3, oracle_account(chain), retries=int(C.env("TX_RETRIES", "5")),
            base_delay=float(C.env("TX_BACKOFF", "1.0")),
            on_retry=lambda n, d, e: self.log.emit("tx_retry", "warn", attempt=n, delay=d, error=str(e)))
        self.threshold_override = threshold if threshold is not None else (
            float(C.env("FLAG_THRESHOLD")) if C.env("FLAG_THRESHOLD") else None)
        self.max_cases = max_cases if max_cases is not None else int(C.env("MAX_CASES_PER_STEP", "20"))

    # ------------------------------------------------------------------
    def _record(self, step: int, tx_hash: str, status: str, receipt):
        with self.factory() as s:
            row = s.get(Processed, (step, tx_hash, status))
            vals = dict(chain_tx=hx(receipt["transactionHash"]) if receipt else "",
                        gas_used=int(receipt["gasUsed"]) if receipt else 0, at=int(time.time()))
            if row is None:
                s.add(Processed(step=step, tx_hash=tx_hash, status=status, **vals))
            else:
                for k, v in vals.items():
                    setattr(row, k, v)
            s.commit()

    def _persist_scores(self, step: int, model_hash: str, df, input_hash: str, threshold: float, seconds: float):
        rows = [{"tx_id": int(t), "model_hash": model_hash, "step": step, "prob": float(p), "tx_hash": tx_hash_of(t)}
                for t, p in zip(df["txId"].to_numpy(), df["prob"].to_numpy())]
        with self.factory() as s:
            s.execute(delete(Score).where(Score.step == step, Score.model_hash == model_hash))
            for i in range(0, len(rows), 2000):
                s.execute(insert(Score), rows[i:i + 2000])
            meta = s.get(StepMeta, (step, model_hash))
            vals = dict(nodes=len(rows), input_hash=hx(input_hash), threshold=threshold,
                        compute_seconds=seconds, scored_at=int(time.time()))
            if meta is None:
                s.add(StepMeta(step=step, model_hash=model_hash, **vals))
            else:
                for k, v in vals.items():
                    setattr(meta, k, v)
            s.commit()

    # ------------------------------------------------------------------
    def process_step(self, step: int) -> dict:
        t_start = time.perf_counter()
        ch, log = self.chain, self.log
        log.emit("step_start", step=step, scorer=self.scorer.name)

        # 1. Перевірка моделі до будь-яких обчислень
        t0 = time.perf_counter()
        model = self.scorer.load_best_model()
        verify_model_file(model)
        model_hash = "0x" + model["sha256"].lower().removeprefix("0x")
        verify_s = time.perf_counter() - t0
        if not ch.audit.functions.isActiveModel(b32(model_hash)).call():
            log.emit("model_rejected", "error", step=step, model=model["name"], model_hash=model_hash)
            raise ModelIntegrityError(
                f"Модель {model['name']} ({model_hash}) не зареєстрована як чинна в AuditLog")
        threshold = self.threshold_override if self.threshold_override is not None else float(
            model.get("threshold") or 0.8)
        log.emit("model_verified", step=step, model=model["name"], model_hash=model_hash,
                 threshold=threshold, seconds=round(verify_s, 4))

        # 2. Оцінка всіх вузлів кроку (без запису в ланцюг)
        t1 = time.perf_counter()
        df = self.scorer.score_step(step)
        bad = ~np.isfinite(df["prob"].to_numpy(dtype=float))
        if bad.any():  # вузли з недопустимими вхідними ознаками (NaN, ±inf, поза межами) не оцінюються й не позначаються
            log.emit("input_rejected", "warn", step=step, count=int(bad.sum()),
                     tx_ids=[int(t) for t in df["txId"].to_numpy()[bad][:20]])
            df = df[~bad].reset_index(drop=True)
        ih = self.scorer.input_hash(step)
        cand = df[df["prob"] >= threshold].sort_values(["prob", "txId"], ascending=[False, True]).head(self.max_cases)
        score_s = time.perf_counter() - t1
        t2 = time.perf_counter()
        self._persist_scores(step, model_hash, df, ih, threshold, score_s)
        persist_s = time.perf_counter() - t2
        compute_s = verify_s + score_s + persist_s  # усе, окрім звернень до ланцюга
        log.emit("step_scored", step=step, nodes=len(df), above_threshold=int((df["prob"] >= threshold).sum()),
                 selected=len(cand), score_seconds=round(score_s, 4), persist_seconds=round(persist_s, 4),
                 compute_seconds=round(compute_s, 4), input_hash=hx(ih))

        # 3. Запис у ланцюг
        tx_hashes: list[str] = []
        flagged = opened = skipped = failed = 0
        gas_flag: list[int] = []
        gas_open: list[int] = []
        ih_b = b32(ih if ih.startswith("0x") else "0x" + ih)
        for tx_id, prob in zip(cand["txId"].to_numpy(), cand["prob"].to_numpy()):
            th = tx_hash_of(tx_id)
            th_b = b32(th)
            score_bp = round(float(prob) * 10000)
            for attempt in (1, 2):  # після відхилення (напр., дубль від перерваного запуску) стан перечитується й вузол обробляється ще раз
                try:
                    is_flagged = ch.registry.functions.isFlagged(th_b).call()
                    if not is_flagged:
                        r = self.sender.send(
                            ch.registry.functions.flagEntity(th_b, score_bp, b32(model_hash), int(step), ih_b),
                            done=lambda: ch.registry.functions.isFlagged(th_b).call())
                        if r is not None:
                            flagged += 1
                            tx_hashes.append(hx(r["transactionHash"]))
                            gas_flag.append(int(r["gasUsed"]))
                        self._record(step, th, "flagged", r)
                        log.emit("entity_flagged", step=step, tx_hash=th, tx_id=int(tx_id), score_bp=score_bp,
                                 chain_tx=hx(r["transactionHash"]) if r else None,
                                 gas_used=int(r["gasUsed"]) if r else None)
                    existing = ch.cases.functions.caseOfTx(th_b).call()
                    if existing == 0:
                        r = self.sender.send(ch.cases.functions.openCase(th_b),
                                             done=lambda: ch.cases.functions.caseOfTx(th_b).call() != 0)
                        if r is not None:
                            opened += 1
                            tx_hashes.append(hx(r["transactionHash"]))
                            gas_open.append(int(r["gasUsed"]))
                        self._record(step, th, "case_opened", r)
                        log.emit("case_opened", step=step, tx_hash=th, tx_id=int(tx_id),
                                 case_id=int(ch.cases.functions.caseOfTx(th_b).call()),
                                 chain_tx=hx(r["transactionHash"]) if r else None,
                                 gas_used=int(r["gasUsed"]) if r else None)
                    elif is_flagged:
                        skipped += 1
                        self._record(step, th, "case_opened", None)
                        log.emit("skipped_already_processed", step=step, tx_hash=th, case_id=int(existing))
                    break
                except TxReverted as exc:
                    if attempt == 2:
                        failed += 1
                    log.emit("tx_failed", "error", step=step, tx_hash=th, error=str(exc))
                except NetworkExhausted:
                    raise
                except Exception as exc:  # відхилення контракту: пишемо причину і йдемо далі
                    if attempt == 2:
                        failed += 1
                    log.emit("tx_failed", "error", step=step, tx_hash=th, error=ch.decode_error(exc))


        total_s = time.perf_counter() - t_start
        result = {"step": int(step), "scored": int(len(df)), "flagged": flagged, "casesOpened": opened,
                  "txHashes": tx_hashes, "seconds": round(total_s, 3), "computeSeconds": round(compute_s, 3),
                  "candidates": int(len(cand)), "skipped": skipped, "failed": failed, "modelHash": model_hash,
                  "threshold": threshold,
                  "gasFlag": gas_flag, "gasOpen": gas_open}
        with self.factory() as s:
            kv_set(s, "oracle_last_step", str(step))
            kv_set(s, "oracle_last_error", "")
            kv_set(s, "oracle_address", self.sender.account.address)
            s.commit()
        log.emit("step_done", step=step, **{k: v for k, v in result.items() if k not in ("step", "txHashes")})
        return result

    # ------------------------------------------------------------------ режим watch
    def watch(self, interval: float = 2.0, stop: threading.Event | None = None):
        stop = stop or threading.Event()
        with self.factory() as s:
            for row in s.scalars(select(StepQueue).where(StepQueue.status == "running")):
                row.status = "pending"  # перезапуск після збою
            kv_set(s, "oracle_address", self.sender.account.address)
            s.commit()

        def beat():
            while not stop.is_set():
                try:
                    with self.factory() as s:
                        kv_set(s, "oracle_heartbeat", str(time.time()))
                        s.commit()
                except Exception:
                    pass
                stop.wait(3)
        threading.Thread(target=beat, daemon=True).start()
        self.log.emit("watch_started", address=self.sender.account.address)
        while not stop.is_set():
            with self.factory() as s:
                row = s.scalars(select(StepQueue).where(StepQueue.status == "pending")
                                .order_by(StepQueue.requested_at)).first()
                step = row.step if row else None
                if row:
                    row.status = "running"
                    s.commit()
            if step is None:
                stop.wait(interval)
                continue
            try:
                with _RUN_LOCK:
                    res = self.process_step(step)
                status, payload, err = "done", json.dumps(res), ""
            except Exception as exc:
                self.log.emit("step_failed", "error", step=step, error=str(exc))
                status, payload, err = "error", "", str(exc)
                with self.factory() as s:
                    kv_set(s, "oracle_last_error", err)
                    s.commit()
            with self.factory() as s:
                row = s.get(StepQueue, step)
                row.status, row.result, row.error, row.finished_at = status, payload, err, time.time()
                s.commit()
        self.log.emit("watch_stopped")


def run_step_inline(step: int, chain: Chain | None = None, factory=None) -> dict:
    """Синхронний запуск у поточному процесі (використовує POST /api/oracle/run, якщо watch не працює)."""
    chain = chain or Chain()
    factory = factory or session_factory(init_db())
    with _RUN_LOCK:
        return OracleService(chain, factory).process_step(step)
