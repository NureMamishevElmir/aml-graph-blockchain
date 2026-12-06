"""Замір централізованого варіанту сценарію та демонстрація непомітної підміни даних.

Запуск (з кореня репозиторію):  python -m experiments.central_bench
Результат: experiments/results/central_latency.csv, central_tamper.json
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
REPEATS = int(os.environ.get("REPEATS", 10))
PORT = 8100


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def main() -> None:
    RESULTS.mkdir(exist_ok=True)
    db = Path(tempfile.mkdtemp()) / "central.sqlite"
    env = {**os.environ, "CENTRAL_DB": str(db)}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "experiments.central.server:app", "--port", str(PORT), "--log-level", "warning"],
        cwd=ROOT.parent, env=env)
    try:
        c = httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=10)
        for _ in range(60):
            try:
                c.get("/audit")
                break
            except Exception:
                time.sleep(0.25)
        rows = []

        def timed(op: str, r: int, fn):
            t0 = time.perf_counter()
            resp = fn()
            ms = (time.perf_counter() - t0) * 1000
            assert resp.status_code == 200, (op, resp.text)
            rows.append((op, r, round(ms, 2)))
            return resp.json()

        for r in range(1, REPEATS + 1):
            tx = f"tx-{r}"
            timed("flagEntity", r, lambda: c.post("/flag", json=dict(tx=tx, score=9000, model="m", input_hash="i", step=43)))
            cid = timed("openCase", r, lambda: c.post(f"/cases/open/{tx}"))["caseId"]
            timed("assign", r, lambda: c.post(f"/cases/{cid}/assign", json=dict(actor="sup", role="supervisor", analyst="an1")))
            timed("addEvidence", r, lambda: c.post(f"/cases/{cid}/evidence", json=dict(actor="an1", role="analyst", cid="bafy", content_hash=sha(f"f{r}"))))
            timed("escalate", r, lambda: c.post(f"/cases/{cid}/escalate", json=dict(actor="an1", role="analyst", conclusion="ok")))
            timed("close", r, lambda: c.post(f"/cases/{cid}/close/true", json=dict(actor="sup", role="supervisor")))
        with open(RESULTS / "central_latency.csv", "w", newline="", encoding="utf8") as f:
            w = csv.writer(f)
            w.writerow(["operation", "repeat", "ms"])
            w.writerows(rows)

        # Підміна: адміністратор БД змінює рішення «Confirmed» на «Dismissed» і переписує журнал та його «дайджест».
        before = c.get("/audit/digest").json()["sha256"]
        con = sqlite3.connect(db)
        con.execute("UPDATE cases SET status='Dismissed' WHERE id=1")
        con.execute("UPDATE audit SET action='CASE_DISMISSED' WHERE ref=1 AND action='CLOSE_TRUE'")
        con.commit()
        con.close()
        after = c.get("/audit/digest").json()["sha256"]
        case_now = c.get("/cases/1").json()["status"]
        # Аудитор, який раніше не зберіг дайджест, не побачить жодної різниці: сервер сам обчислює новий.
        out = {
            "statusAfterTamper": case_now,
            "digestChanged": before != after,
            "serverRejectedChange": False,
            "auditorWithoutOwnCopyCanDetect": False,
            "note": "Зміна пройшла без жодної помилки; виявити її можна лише маючи власну копію старого дайджесту.",
        }
        (RESULTS / "central_tamper.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf8")
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
