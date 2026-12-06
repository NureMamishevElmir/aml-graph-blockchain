"""Індексатор подій: переносить події контрактів у БД для швидких списків.

Читає CaseManager / EntityRegistry від останнього проіндексованого блока. Стан справи після
кожної події перечитується з ланцюга (caseInfo), тож розбіжність між БД і ланцюгом неможлива
довше за один цикл індексації.
"""
from __future__ import annotations

import logging
import threading
import time

from sqlalchemy import func, select

from .chain import CASE_STATUS, Chain, hx
from .db import CaseRow, EvidenceRow, FlagRow, HistoryRow, kv_get, kv_set

log = logging.getLogger("indexer")
CHUNK = 2000

CASE_EVENTS = {
    "CaseOpened": "CASE_OPENED",
    "CaseAssigned": "CASE_ASSIGNED",
    "CaseReassigned": "CASE_REASSIGNED",
    "CaseEscalated": "CASE_ESCALATED",
    "CaseReturned": "CASE_RETURNED",
}


class Indexer:
    def __init__(self, chain: Chain, factory):
        self.chain = chain
        self.factory = factory
        self._lock = threading.Lock()
        self._last_sync = 0.0
        self._ts: dict[int, int] = {}
        self._senders: dict[str, str] = {}

    # --- допоміжні -----------------------------------------------------------------
    def _timestamp(self, block: int) -> int:
        if block not in self._ts:
            self._ts[block] = int(self.chain.w3.eth.get_block(block)["timestamp"])
            if len(self._ts) > 5000:
                self._ts.clear()
        return self._ts[block]

    def _sender(self, tx_hash: str) -> str:
        if tx_hash not in self._senders:
            self._senders[tx_hash] = self.chain.w3.eth.get_transaction(tx_hash)["from"]
            if len(self._senders) > 5000:
                self._senders.clear()
        return self._senders[tx_hash]

    def _collect(self, frm: int, to: int) -> list:
        ch = self.chain
        logs = []
        for name in ("EntityFlagged", "EvidenceAdded"):
            logs += list(getattr(ch.registry.events, name)().get_logs(from_block=frm, to_block=to))
        for name in list(CASE_EVENTS) + ["CaseClosed"]:
            logs += list(getattr(ch.cases.events, name)().get_logs(from_block=frm, to_block=to))
        logs.sort(key=lambda e: (e["blockNumber"], e["logIndex"]))
        return logs

    # --- застосування подій -----------------------------------------------------------
    def _apply(self, s, ev, touched: set[int]):
        name, a, blk = ev["event"], ev["args"], ev["blockNumber"]
        txh = hx(ev["transactionHash"])
        ts = self._timestamp(blk)
        if name == "EntityFlagged":
            h = hx(a["txHash"])
            if s.get(FlagRow, h) is None:
                s.add(FlagRow(tx_hash=h, score_bp=a["scoreBp"], model_hash=hx(a["modelHash"]), step=int(a["step"]),
                              input_hash=hx(a["inputHash"]), block_number=blk, chain_tx=txh))
            return
        if name == "EvidenceAdded":
            cid = int(a["caseId"])
            idx = s.scalar(select(func.count()).select_from(EvidenceRow).where(EvidenceRow.case_id == cid)) or 0
            s.add(EvidenceRow(case_id=cid, idx=idx, cid=a["cid"], content_hash=hx(a["contentHash"]),
                              author=a["author"], added_at=ts, chain_tx=txh))
            s.add(HistoryRow(case_id=cid, action="EVIDENCE_ADDED", actor=a["author"], block_number=blk,
                             log_index=ev["logIndex"], timestamp=ts, chain_tx=txh))
            touched.add(cid)
            return
        cid = int(a["caseId"])
        if name == "CaseOpened":
            h = hx(a["txHash"])
            flag = s.get(FlagRow, h)
            if s.get(CaseRow, cid) is None:
                s.add(CaseRow(id=cid, tx_hash=h, status="Opened", score_bp=flag.score_bp if flag else 0,
                              opened_at=ts, open_tx=txh))
        action = "CASE_OPENED" if name == "CaseOpened" else CASE_EVENTS.get(name)
        if name == "CaseClosed":
            action = "CASE_CONFIRMED" if a["confirmed"] else "CASE_DISMISSED"
        s.add(HistoryRow(case_id=cid, action=action, actor=self._sender(txh), block_number=blk,
                         log_index=ev["logIndex"], timestamp=ts, chain_tx=txh))
        touched.add(cid)

    def _refresh_cases(self, s, ids: set[int]):
        for cid in ids:
            row = s.get(CaseRow, cid)
            if row is None:
                continue
            c = self.chain.cases.functions.getCase(cid).call()
            # (txHash, analyst, openedAt, assignedAt, status, conclusionHash)
            row.status = CASE_STATUS[int(c[4])]
            row.analyst = c[1] if int(c[1], 16) else ""
            row.conclusion_hash = hx(c[5]) if int.from_bytes(c[5], "big") else ""

    # --- публічний API ---------------------------------------------------------------
    def sync(self) -> int:
        """Один прохід індексації. Повертає кількість оброблених подій."""
        with self._lock:
            ch = self.chain
            latest = ch.w3.eth.block_number
            total = 0
            with self.factory() as s:
                default = str(max(ch.start_block - 1, -1))
                last = int(kv_get(s, "indexed_block", default))
                if last > latest:  # локальну мережу перезапустили: починаємо спочатку
                    last = max(ch.start_block - 1, -1)
                    log.warning("Висота ланцюга менша за проіндексовану: повторна індексація")
                    for m in (CaseRow, EvidenceRow, HistoryRow, FlagRow):
                        s.query(m).delete()
                frm = last + 1
                while frm <= latest:
                    to = min(latest, frm + CHUNK - 1)
                    touched: set[int] = set()
                    events = self._collect(frm, to)
                    for ev in events:
                        self._apply(s, ev, touched)
                    s.flush()
                    self._refresh_cases(s, touched)
                    total += len(events)
                    kv_set(s, "indexed_block", str(to))
                    s.commit()
                    frm = to + 1
                s.commit()
            self._last_sync = time.time()
            return total

    def sync_if_stale(self, max_age: float = 1.0) -> None:
        if time.time() - self._last_sync > max_age:
            try:
                self.sync()
            except Exception as exc:  # ланцюг недоступний: віддаємо кеш
                log.warning("Індексація пропущена: %s", exc)

    def run_forever(self, interval: float = 2.0, stop: threading.Event | None = None):
        stop = stop or threading.Event()
        while not stop.is_set():
            try:
                self.sync()
            except Exception as exc:
                log.warning("Помилка індексації: %s", exc)
            stop.wait(interval)
