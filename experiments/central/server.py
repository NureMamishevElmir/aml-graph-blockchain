"""Централізований варіант головного сценарію: звичайний сервер і база даних без блокчейну.

Реалізує ті самі кроки (позначка → справа → призначення → доказ → висновок → закриття) і ті самі
правила автомата станів, але правила живуть у коді сервера, а журнал аудиту — у таблиці тієї ж бази.
Потрібен для експерименту «блокчейн проти централізованого рішення» (ЛР 4, крок 5).

Запуск:  python -m uvicorn experiments.central.server:app --port 8100
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

DB_PATH = os.environ.get("CENTRAL_DB", os.path.join(os.path.dirname(__file__), "central.sqlite"))

ALLOWED = {
    ("Opened", "assign"): "InProgress",
    ("InProgress", "escalate"): "Escalated",
    ("Escalated", "return"): "InProgress",
    ("Escalated", "close_true"): "Confirmed",
    ("Escalated", "close_false"): "Dismissed",
}
ROLES = {"assign": "supervisor", "return": "supervisor", "close_true": "supervisor",
         "close_false": "supervisor", "escalate": "analyst", "evidence": "analyst",
         "flag": "oracle", "open": "oracle"}

app = FastAPI(title="Централізований варіант (для порівняння)")


def _init() -> None:
    con = sqlite3.connect(DB_PATH)
    con.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS flags(tx TEXT PRIMARY KEY, score INTEGER, model TEXT, input_hash TEXT, step INTEGER);
        CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY AUTOINCREMENT, tx TEXT UNIQUE, status TEXT, analyst TEXT, conclusion TEXT);
        CREATE TABLE IF NOT EXISTS evidence(id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, cid TEXT, content_hash TEXT, author TEXT);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT, action TEXT, ref INTEGER, data_hash TEXT, ts REAL);
        """
    )
    con.commit()
    con.close()


_init()


@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def log(con: sqlite3.Connection, actor: str, action: str, ref: int, data_hash: str) -> None:
    con.execute("INSERT INTO audit(actor, action, ref, data_hash, ts) VALUES (?,?,?,?,?)",
                (actor, action, ref, data_hash, time.time()))


def need(role: str, action: str) -> None:
    if ROLES[action] != role:
        raise HTTPException(403, f"роль {role} не може виконати {action}")


class Flag(BaseModel):
    tx: str
    score: int
    model: str
    input_hash: str
    step: int
    actor: str = "oracle"


class Act(BaseModel):
    actor: str
    role: str
    analyst: str | None = None
    conclusion: str | None = None
    cid: str | None = None
    content_hash: str | None = None


@app.post("/flag")
def flag(b: Flag):
    with db() as con:
        if not 0 <= b.score <= 10000:
            raise HTTPException(400, "score out of range")
        try:
            con.execute("INSERT INTO flags VALUES (?,?,?,?,?)", (b.tx, b.score, b.model, b.input_hash, b.step))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "already flagged")
        log(con, b.actor, "ENTITY_FLAGGED", 0, b.model)
    return {"ok": True}


@app.post("/cases/open/{tx}")
def open_case(tx: str):
    with db() as con:
        if not con.execute("SELECT 1 FROM flags WHERE tx=?", (tx,)).fetchone():
            raise HTTPException(409, "not flagged")
        try:
            cur = con.execute("INSERT INTO cases(tx, status) VALUES (?, 'Opened')", (tx,))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "case already open")
        log(con, "oracle", "CASE_OPENED", cur.lastrowid, tx)
        return {"caseId": cur.lastrowid}


def _transition(case_id: int, action: str, b: Act, *, same_analyst: bool = False):
    need(b.role, action)
    with db() as con:
        c = con.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not c:
            raise HTTPException(404, "unknown case")
        new = ALLOWED.get((c["status"], action))
        if new is None:
            raise HTTPException(409, f"invalid transition {c['status']} -> {action}")
        if same_analyst and c["analyst"] != b.actor:
            raise HTTPException(403, "not assignee")
        if action == "assign":
            con.execute("UPDATE cases SET status=?, analyst=? WHERE id=?", (new, b.analyst, case_id))
        elif action == "escalate":
            con.execute("UPDATE cases SET status=?, conclusion=? WHERE id=?", (new, b.conclusion, case_id))
        else:
            con.execute("UPDATE cases SET status=? WHERE id=?", (new, case_id))
        log(con, b.actor, action.upper(), case_id, b.conclusion or "")
    return {"status": new}


@app.post("/cases/{case_id}/assign")
def assign(case_id: int, b: Act):
    return _transition(case_id, "assign", b)


@app.post("/cases/{case_id}/escalate")
def escalate(case_id: int, b: Act):
    return _transition(case_id, "escalate", b, same_analyst=True)


@app.post("/cases/{case_id}/close/{confirmed}")
def close(case_id: int, confirmed: bool, b: Act):
    return _transition(case_id, "close_true" if confirmed else "close_false", b)


@app.post("/cases/{case_id}/evidence")
def evidence(case_id: int, b: Act):
    need(b.role, "evidence")
    with db() as con:
        c = con.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not c or c["analyst"] != b.actor or c["status"] != "InProgress":
            raise HTTPException(403, "not assignee or case not in progress")
        con.execute("INSERT INTO evidence(case_id, cid, content_hash, author) VALUES (?,?,?,?)",
                    (case_id, b.cid, b.content_hash, b.actor))
        log(con, b.actor, "EVIDENCE_ADDED", case_id, b.content_hash or "")
    return {"ok": True}


@app.get("/cases/{case_id}")
def get_case(case_id: int):
    with db() as con:
        c = con.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if not c:
            raise HTTPException(404, "unknown case")
        return dict(c)


@app.get("/audit")
def audit():
    with db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM audit ORDER BY id")]


@app.get("/audit/digest")
def digest():
    """Хеш усього журналу: приклад «перевірки», яку адміністратор БД може підробити разом із даними."""
    with db() as con:
        h = hashlib.sha256()
        for r in con.execute("SELECT actor, action, ref, data_hash FROM audit ORDER BY id"):
            h.update("|".join(str(x) for x in tuple(r)).encode())
        return {"sha256": h.hexdigest()}
