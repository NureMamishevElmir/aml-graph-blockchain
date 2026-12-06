"""REST API системи AML на графі транзакцій Elliptic (FastAPI).

Контракт: docs/API.md. Запуск: uvicorn api.main:app --port 8000
"""
from __future__ import annotations

import contextlib
import json
import logging
import threading
import time

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select, text
from starlette.exceptions import HTTPException as StarletteHTTPException
from web3 import Web3

from . import config as C
from . import mlbridge
from .chain import ACTION_BY_HASH, CASE_STATUS, Chain, hx, tx_hash_of
from .db import (KV, CaseRow, EvidenceFile, EvidenceRow, FlagRow, HistoryRow, Processed, Score, StepMeta,
                 StepQueue, init_db, kv_get, session_factory)
from .evidence import EvidenceError, EvidenceStore, StorageUnavailable, sha256_hex
from .indexer import Indexer

log = logging.getLogger("api")
HEARTBEAT_TTL = 20.0
MAX_UPLOAD = 25 * 1024 * 1024
# Виконувані файли й скрипти не приймаються як докази (розширення та сигнатури початку файлу).
BLOCKED_EXT = {"exe", "dll", "bat", "cmd", "com", "msi", "scr", "ps1", "vbs", "js", "jar", "sh", "apk", "html", "htm"}
BLOCKED_MAGIC = (b"MZ", b"\x7fELF", b"#!", b"\xca\xfe\xba\xbe", b"<script", b"<!doctype html", b"<html")


def is_blocked_type(fname: str, data: bytes) -> bool:
    ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
    head = data.lstrip()[:16].lower()
    return ext in BLOCKED_EXT or data.startswith(BLOCKED_MAGIC[:4]) or head.startswith(
        tuple(m.lower() for m in BLOCKED_MAGIC[4:]))


def safe_filename(name: str | None) -> str:
    """Лише ім'я файлу (без шляху й керуючих символів), не довше 255 символів."""
    name = (name or "").replace("\\", "/").split("/")[-1]
    return "".join(ch for ch in name if ch.isprintable() and ch != '"')[:255]


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


class State:
    """Спільні об'єкти застосунку (ланцюг, БД, індексатор, сховище доказів)."""

    def __init__(self, chain: Chain, factory, store: EvidenceStore | None = None):
        self.chain = chain
        self.factory = factory
        self.indexer = Indexer(chain, factory)
        self._store = store
        self.stop = threading.Event()

    @property
    def store(self) -> EvidenceStore:
        if self._store is None:
            self._store = EvidenceStore()
        return self._store


def create_app(chain: Chain | None = None, factory=None, store: EvidenceStore | None = None,
               start_indexer: bool = True) -> FastAPI:
    if factory is None:
        factory = session_factory(init_db())
    else:
        init_db(factory.kw["bind"])
    st = State(chain or Chain(), factory, store)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        thread = None
        if start_indexer:
            thread = threading.Thread(target=st.indexer.run_forever, args=(2.0, st.stop), daemon=True)
            thread.start()
        yield
        st.stop.set()

    app = FastAPI(title="AML на графі транзакцій Elliptic", version="1.0.0", lifespan=lifespan,
                  description="REST API: оцінки моделі, справи, журнал аудиту та докази. "
                              "Джерело істини для справ і журналу — ланцюг.")
    app.state.st = st
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
                       allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError):
        return JSONResponse({"error": e.code, "message": e.message}, status_code=e.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError):
        first = e.errors()[0] if e.errors() else {}
        where = ".".join(str(x) for x in first.get("loc", ()) if x != "query")
        return JSONResponse({"error": "BAD_REQUEST", "message": f"Некоректний запит: {where}: {first.get('msg', '')}"},
                            status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, e: StarletteHTTPException):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(e.status_code, "ERROR")
        msg = "Ресурс не знайдено" if e.status_code == 404 else str(e.detail)
        return JSONResponse({"error": code, "message": msg}, status_code=e.status_code)

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, e: Exception):
        log.exception("Необроблена помилка")
        return JSONResponse({"error": "INTERNAL", "message": "Внутрішня помилка сервера"}, status_code=500)

    # ------------------------------------------------------------------ допоміжні
    def chain_call(fn):
        try:
            return fn()
        except ApiError:
            raise
        except Exception as exc:
            if not st.chain.connected():
                raise ApiError(503, "CHAIN_UNAVAILABLE", "Вузол блокчейну недоступний") from exc
            raise ApiError(503, "CHAIN_ERROR", f"Помилка читання ланцюга: {st.chain.decode_error(exc)}") from exc

    def active_model_hash() -> str | None:
        e = C.best_model_entry()
        return "0x" + e["sha256"] if e else None

    def case_item(row: CaseRow, tx_id: int | None) -> dict:
        return {"id": row.id, "txId": str(tx_id) if tx_id is not None else None, "txHash": row.tx_hash,
                "status": row.status, "analyst": row.analyst or None, "scoreBp": row.score_bp,
                "openedAt": row.opened_at, "openTx": row.open_tx}

    def decision(s, tx_id: int) -> dict:
        scores = s.scalars(select(Score).where(Score.tx_id == tx_id)).all()
        if not scores:
            raise ApiError(404, "TX_NOT_SCORED", "Для цієї транзакції немає оцінки: запустіть оракул для її кроку")
        want = active_model_hash()
        sc = next((x for x in scores if x.model_hash == want), scores[0])
        meta = s.get(StepMeta, (sc.step, sc.model_hash))
        txh = tx_hash_of(tx_id)
        on_chain = None
        try:
            f = st.chain.registry.functions.getFlag(txh).call()
            # (scoreBp, step, flaggedAt, exists, modelHash, inputHash)
            if f[3]:
                cid = st.chain.cases.functions.caseOfTx(txh).call()
                on_chain = {"flagged": True, "scoreBp": int(f[0]), "modelHash": hx(f[4]),
                            "caseId": int(cid) or None}
            else:
                on_chain = {"flagged": False, "scoreBp": None, "modelHash": None, "caseId": None}
        except Exception as exc:
            log.info("Читання позначки з ланцюга не вдалося: %s", exc)
        return {"txId": str(tx_id), "txHash": txh, "step": sc.step, "prob": sc.prob,
                "scoreBp": round(sc.prob * 10000), "threshold": meta.threshold if meta else None,
                "modelHash": sc.model_hash, "inputHash": meta.input_hash if meta else None,
                "label": mlbridge.label(tx_id), "factors": mlbridge.factors(tx_id),
                "neighbors": _neighbors(s, tx_id), "onChain": on_chain}

    def _neighbors(s, tx_id: int) -> list[dict]:
        out = mlbridge.neighbors(tx_id)
        if out:  # оцінки сусідів беремо з БД (узгоджено з оракулом), якщо вони там є
            ids = [int(n["txId"]) for n in out]
            probs = {r.tx_id: r.prob for r in s.scalars(select(Score).where(Score.tx_id.in_(ids)))}
            for n in out:
                n["prob"] = probs.get(int(n["txId"]), n["prob"])
        return out

    # ------------------------------------------------------------------ конфігурація
    @app.get("/api/config", summary="Конфігурація для інтерфейсу", tags=["Конфігурація"])
    def get_config():
        dep = st.chain.dep
        public_api = C.env("PUBLIC_API_URL", "http://localhost:8000")
        return {"chainId": int(dep.get("chainId") or chain_call(st.chain.chain_id)),
                "rpcUrl": C.env("PUBLIC_RPC_URL", st.chain.rpc),
                "explorerTxUrl": C.env("EXPLORER_TX_URL", ""),
                "contracts": {k: dep.get(k) for k in ("AuditLog", "EntityRegistry", "CaseManager")},
                "ipfsGateway": C.env("IPFS_GATEWAY", public_api.rstrip("/") + "/api/evidence/file/")}

    # ------------------------------------------------------------------ модель і оцінки
    @app.get("/api/health", summary="Стан сервісу", tags=["Модель і оцінки"])
    def health():
        db_ok = True
        try:
            with st.factory() as s:
                s.execute(text("select 1"))
        except Exception:
            db_ok = False
        entry = C.best_model_entry()
        return {"status": "ok", "chain": st.chain.connected(), "db": db_ok, "model": entry["name"] if entry else None}

    @app.get("/api/model", summary="Активна модель і її реєстрація в ланцюгу", tags=["Модель і оцінки"])
    def get_model():
        reg = C.load_model_registry()
        best = C.best_model_entry(reg)
        if not best:
            raise ApiError(503, "NO_MODEL", "ml/models/registry.json відсутній: навчіть модель")

        def on_chain(e) -> bool:
            try:
                return bool(st.chain.audit.functions.isActiveModel(Web3.to_bytes(hexstr="0x" + e["sha256"])).call())
            except Exception:
                return False
        flags = {e["name"]: on_chain(e) for e in reg}
        return {"name": best["name"], "sha256": "0x" + best["sha256"], "f1Bp": best["f1_bp"],
                "threshold": best.get("threshold"), "registeredOnChain": flags[best["name"]],
                "all": [{"name": e["name"], "sha256": "0x" + e["sha256"], "f1Bp": e["f1_bp"],
                         "onChain": flags[e["name"]]} for e in reg]}

    @app.get("/api/steps", summary="Часові кроки з оцінками", tags=["Модель і оцінки"])
    def steps():
        st.indexer.sync_if_stale()
        with st.factory() as s:
            nodes = dict(s.execute(select(Score.step, func.count(func.distinct(Score.tx_id)))
                                   .group_by(Score.step)).all())
            flagged = dict(s.execute(select(FlagRow.step, func.count()).group_by(FlagRow.step)).all())
        return [{"step": k, "nodes": nodes[k], "flagged": flagged.get(k, 0)} for k in sorted(nodes)]

    @app.get("/api/steps/{step}/scores", summary="Найризикованіші вузли кроку", tags=["Модель і оцінки"])
    def step_scores(step: int, top: int = Query(50, ge=1, le=5000)):
        st.indexer.sync_if_stale()
        want = active_model_hash()
        with st.factory() as s:
            q = select(Score).where(Score.step == step)
            if want and s.scalar(select(func.count()).select_from(Score).where(Score.step == step,
                                                                                Score.model_hash == want)):
                q = q.where(Score.model_hash == want)
            rows = s.scalars(q.order_by(Score.prob.desc(), Score.tx_id).limit(top)).all()
            if not rows:
                raise ApiError(404, "STEP_NOT_FOUND", f"Для кроку {step} немає оцінок")
            hashes = [r.tx_hash for r in rows]
            flagged = set(s.scalars(select(FlagRow.tx_hash).where(FlagRow.tx_hash.in_(hashes))))
            cases = dict(s.execute(select(CaseRow.tx_hash, CaseRow.id).where(CaseRow.tx_hash.in_(hashes))).all())
        return [{"txId": str(r.tx_id), "txHash": r.tx_hash, "prob": r.prob, "scoreBp": round(r.prob * 10000),
                 "flagged": r.tx_hash in flagged, "caseId": cases.get(r.tx_hash)} for r in rows]

    @app.get("/api/transactions/{tx_id}", summary="Рішення моделі щодо транзакції", tags=["Модель і оцінки"])
    def transaction(tx_id: int):
        with st.factory() as s:
            return decision(s, tx_id)

    # ------------------------------------------------------------------ справи
    @app.get("/api/cases", summary="Список справ", tags=["Справи"])
    def list_cases(analyst: str | None = None, status: str | None = None,
                   sort: str = Query("opened", pattern="^(score|opened|id)$")):
        if status and status not in CASE_STATUS[1:]:
            raise ApiError(400, "BAD_STATUS", f"Невідомий статус; допустимі: {', '.join(CASE_STATUS[1:])}")
        st.indexer.sync_if_stale()
        with st.factory() as s:
            q = select(CaseRow)
            if analyst:
                q = q.where(func.lower(CaseRow.analyst) == analyst.lower())
            if status:
                q = q.where(CaseRow.status == status)
            order = {"score": [CaseRow.score_bp.desc(), CaseRow.id], "opened": [CaseRow.id.desc()],
                     "id": [CaseRow.id]}[sort]
            rows = s.scalars(q.order_by(*order)).all()
            ids = dict(s.execute(select(Score.tx_hash, Score.tx_id).where(
                Score.tx_hash.in_([r.tx_hash for r in rows]))).all()) if rows else {}
            return [case_item(r, ids.get(r.tx_hash)) for r in rows]

    @app.get("/api/cases/{case_id}", summary="Картка справи", tags=["Справи"])
    def get_case(case_id: int):
        st.indexer.sync_if_stale(0.3)
        with st.factory() as s:
            row = s.get(CaseRow, case_id)
            if row is None:
                raise ApiError(404, "CASE_NOT_FOUND", f"Справу {case_id} не знайдено")
            tx = s.scalars(select(Score).where(Score.tx_hash == row.tx_hash)).first()
            item = case_item(row, tx.tx_id if tx else None)
            item["conclusionHash"] = row.conclusion_hash or None
            item["evidence"] = [{"index": e.idx, "cid": e.cid, "contentHash": e.content_hash, "author": e.author,
                                 "addedAt": e.added_at, "txHash": e.chain_tx}
                                for e in s.scalars(select(EvidenceRow).where(EvidenceRow.case_id == case_id)
                                                   .order_by(EvidenceRow.idx))]
            item["decision"] = decision(s, tx.tx_id) if tx else None
            item["history"] = [{"action": h.action, "actor": h.actor, "blockNumber": h.block_number,
                                "timestamp": h.timestamp, "txHash": h.chain_tx}
                               for h in s.scalars(select(HistoryRow).where(HistoryRow.case_id == case_id)
                                                  .order_by(HistoryRow.block_number, HistoryRow.log_index))]
            return item

    # ------------------------------------------------------------------ аудит (читання ланцюга)
    @app.get("/api/audit", summary="Журнал аудиту з ланцюга", tags=["Аудит"])
    def audit(caseId: int | None = None, limit: int = Query(200, ge=1, le=5000)):
        def read():
            kw = {"from_block": st.chain.start_block, "to_block": "latest"}
            if caseId is not None:
                kw["argument_filters"] = {"ref": caseId}
            return list(st.chain.audit.events.ActionLogged().get_logs(**kw))
        logs = chain_call(read)[-limit:]
        out = []
        for e in logs:
            a = e["args"]
            ah = hx(a["action"])
            out.append({"action": ACTION_BY_HASH.get(ah, ah), "actionHash": ah, "actor": a["actor"],
                        "ref": str(a["ref"]), "dataHash": hx(a["dataHash"]), "timestamp": int(a["timestamp"]),
                        "blockNumber": e["blockNumber"], "txHash": hx(e["transactionHash"])})
        return out

    @app.get("/api/audit/models", summary="Версії моделі з AuditLog", tags=["Аудит"])
    def audit_models():
        def read():
            n = st.chain.audit.functions.modelCount().call()
            res = []
            for i in range(1, n + 1):
                h = st.chain.audit.functions.modelHashOf(i).call()
                m = st.chain.audit.functions.getModel(h).call()
                # (registeredAt, f1Bp, exists, active, id, uri)
                res.append({"id": int(m[4]), "modelHash": hx(h), "uri": m[5], "f1Bp": int(m[1]),
                            "active": bool(m[3]), "registeredAt": int(m[0])})
            return res
        return chain_call(read)

    # ------------------------------------------------------------------ докази
    @app.post("/api/evidence/upload", summary="Завантажити доказ (шифрується AES-256-GCM)", tags=["Докази"])
    def evidence_upload(file: UploadFile = File(...), caseId: int = Form(...)):
        data = file.file.read(MAX_UPLOAD + 1)
        if not data:
            raise ApiError(400, "EMPTY_FILE", "Файл порожній")
        if len(data) > MAX_UPLOAD:
            raise ApiError(400, "FILE_TOO_LARGE", "Файл більший за 25 МБ")
        fname = safe_filename(file.filename)
        if is_blocked_type(fname, data):
            raise ApiError(415, "UNSUPPORTED_TYPE", "Виконувані файли й скрипти не приймаються як докази")
        if caseId < 1:
            raise ApiError(404, "CASE_NOT_FOUND", f"Справу {caseId} не знайдено")
        status = chain_call(lambda: st.chain.cases.functions.caseInfo(caseId).call())[0]
        if int(status) == 0:
            raise ApiError(404, "CASE_NOT_FOUND", f"Справу {caseId} не знайдено")
        try:
            cid, backend = st.store.put(data)
        except StorageUnavailable as exc:
            raise ApiError(503, "STORAGE_UNAVAILABLE", str(exc)) from exc
        digest = sha256_hex(data)
        with st.factory() as s:
            if s.get(EvidenceFile, cid) is None:
                s.add(EvidenceFile(cid=cid, case_id=caseId, sha256=digest, size=len(data),
                                   filename=fname, storage=backend, created_at=int(time.time())))
                s.commit()
        return {"cid": cid, "sha256": digest, "size": len(data), "encrypted": True}

    @app.get("/api/evidence/file/{cid}", summary="Розшифрований файл доказу", tags=["Докази"])
    def evidence_file(cid: str):
        try:
            data = st.store.get(cid)
        except FileNotFoundError:
            raise ApiError(404, "FILE_NOT_FOUND", "Файл із таким CID не знайдено")
        except StorageUnavailable as exc:
            raise ApiError(503, "STORAGE_UNAVAILABLE", str(exc))
        except EvidenceError as exc:
            raise ApiError(409, "DECRYPT_FAILED", str(exc))
        with st.factory() as s:
            meta = s.get(EvidenceFile, cid)
        if meta is not None and meta.sha256 and sha256_hex(data) != meta.sha256:
            raise ApiError(409, "INTEGRITY_FAILED", "Вміст файлу не збігається із записаним SHA-256: файл підмінено")
        name = safe_filename(meta.filename if meta else "") or cid
        from urllib.parse import quote
        ascii_name = name.encode("ascii", "ignore").decode() or "evidence"
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
                                 "X-Content-Type-Options": "nosniff"})

    @app.post("/api/evidence/verify", summary="Перевірка цілісності файлу за хешем у ланцюгу", tags=["Докази"])
    def evidence_verify(file: UploadFile = File(...), caseId: int = Form(...), index: int = Form(...)):
        data = file.file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise ApiError(400, "FILE_TOO_LARGE", "Файл більший за 25 МБ")
        if caseId < 0 or index < 0:
            raise ApiError(404, "EVIDENCE_NOT_FOUND", f"Доказ №{index} у справі {caseId} не знайдено")
        file_hash = sha256_hex(data)
        try:
            ev = st.chain.registry.functions.evidenceAt(caseId, index).call()
        except Exception as exc:
            if not st.chain.connected():
                raise ApiError(503, "CHAIN_UNAVAILABLE", "Вузол блокчейну недоступний") from exc
            raise ApiError(404, "EVIDENCE_NOT_FOUND", f"Доказ №{index} у справі {caseId} не знайдено") from exc
        chain_hash = hx(ev[0])
        return {"ok": file_hash == chain_hash, "fileHash": file_hash, "chainHash": chain_hash}

    # ------------------------------------------------------------------ оракул
    def heartbeat_alive(s) -> bool:
        try:
            return time.time() - float(kv_get(s, "oracle_heartbeat", "0")) < HEARTBEAT_TTL
        except ValueError:
            return False

    @app.get("/api/oracle/status", summary="Стан оракула", tags=["Оракул"])
    def oracle_status():
        with st.factory() as s:
            address = kv_get(s, "oracle_address") or None
            if not address:
                try:
                    from oracle.signer import oracle_address
                    address = oracle_address(st.chain)
                except Exception:
                    address = None
            return {"address": address, "running": heartbeat_alive(s),
                    "lastStep": int(kv_get(s, "oracle_last_step", "0")) or None,
                    "processed": s.scalar(select(func.count()).select_from(Processed).where(
                        Processed.status == "case_opened")) or 0,
                    "pending": s.scalar(select(func.count()).select_from(StepQueue).where(
                        StepQueue.status.in_(["pending", "running"]))) or 0,
                    "lastError": kv_get(s, "oracle_last_error") or None}

    @app.post("/api/oracle/run", summary="Запустити оракул для кроку", tags=["Оракул"])
    def oracle_run(step: int = Query(..., ge=1)):
        wait = float(C.env("ORACLE_RUN_WAIT", "300"))
        with st.factory() as s:
            alive = heartbeat_alive(s)
            if alive:
                row = s.get(StepQueue, step)
                if row is None:
                    s.add(StepQueue(step=step, status="pending", requested_at=time.time()))
                else:
                    if row.status == "running":
                        raise ApiError(409, "STEP_RUNNING", f"Крок {step} уже обробляється")
                    row.status, row.requested_at, row.error, row.result = "pending", time.time(), "", ""
                s.commit()
        if alive:  # довгоживучий оракул підбере крок із черги
            deadline = time.time() + wait
            while time.time() < deadline:
                time.sleep(0.5)
                with st.factory() as s:
                    row = s.get(StepQueue, step)
                    if row.status == "done":
                        return json.loads(row.result)
                    if row.status == "error":
                        raise ApiError(503, "ORACLE_FAILED", row.error)
            raise ApiError(409, "ORACLE_BUSY", "Оракул ще обробляє крок: перевірте /api/oracle/status")
        try:
            from oracle.service import run_step_inline
        except Exception as exc:
            raise ApiError(503, "ORACLE_UNAVAILABLE", f"Модуль оракула недоступний: {exc}") from exc
        try:
            result = run_step_inline(step, st.chain, st.factory)
        except Exception as exc:
            with st.factory() as s:
                from .db import kv_set
                kv_set(s, "oracle_last_error", str(exc))
                s.commit()
            raise ApiError(503, "ORACLE_FAILED", f"Оракул не зміг обробити крок: {exc}") from exc
        st.indexer.sync_if_stale(0)
        return result

    return app


_app: FastAPI | None = None


def __getattr__(name: str):
    """Ліниве створення `app`, щоб імпорт модуля не відкривав БД (uvicorn api.main:app)."""
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(name)
