"""Журнал оракула: JSON-рядки в oracle/logs/oracle.jsonl і таблиця oracle_ops у БД."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from api import config as C
from api.db import OracleOp

DEFAULT_PATH = C.ROOT / "oracle" / "logs" / "oracle.jsonl"
COLUMNS = ("step", "tx_hash", "chain_tx", "gas_used")


class OracleLog:
    def __init__(self, factory=None, path: Path | None = None):
        self.factory = factory
        self.path = Path(path or C.env("ORACLE_LOG", str(DEFAULT_PATH)))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def emit(self, event: str, level: str = "info", **fields):
        ts = time.time()
        rec = {"ts": round(ts, 3), "level": level, "event": event, **fields}
        with self._lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        if self.factory is not None:
            detail = {k: v for k, v in fields.items() if k not in COLUMNS}
            try:
                with self.factory() as s:
                    s.add(OracleOp(ts=ts, level=level, event=event, detail=json.dumps(detail, ensure_ascii=False,
                                                                                      default=str),
                                   **{k: fields.get(k) for k in COLUMNS}))
                    s.commit()
            except Exception:  # журнал не повинен валити обробку
                pass
