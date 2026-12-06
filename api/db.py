"""Модель бази даних (SQLAlchemy). SQLite за замовчуванням, PostgreSQL через DATABASE_URL.

База — лише кеш і службові дані (оцінки, пояснення, індекс подій, черга оракула, метадані файлів).
Джерело істини для справ і журналу — ланцюг.
"""
from __future__ import annotations

import time
from contextlib import contextmanager

from sqlalchemy import BigInteger, Float, Integer, String, Text, create_engine, event, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from . import config as C


class Base(DeclarativeBase):
    pass


class Score(Base):
    """Оцінка вузла на кроці: txId, крок, ймовірність, хеш моделі."""
    __tablename__ = "scores"
    tx_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    model_hash: Mapped[str] = mapped_column(String(66), primary_key=True)
    step: Mapped[int] = mapped_column(Integer, index=True)
    prob: Mapped[float] = mapped_column(Float)
    tx_hash: Mapped[str] = mapped_column(String(66), index=True, default="")


class StepMeta(Base):
    __tablename__ = "step_meta"
    step: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_hash: Mapped[str] = mapped_column(String(66), primary_key=True)
    nodes: Mapped[int] = mapped_column(Integer)
    input_hash: Mapped[str] = mapped_column(String(66))
    threshold: Mapped[float] = mapped_column(Float)
    compute_seconds: Mapped[float] = mapped_column(Float, default=0)
    scored_at: Mapped[int] = mapped_column(BigInteger, default=0)


class Processed(Base):
    """Локальна таблиця «вже оброблено»: (крок, txHash, статус) — захист від повторної обробки."""
    __tablename__ = "processed"
    step: Mapped[int] = mapped_column(Integer, primary_key=True)
    tx_hash: Mapped[str] = mapped_column(String(66), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), primary_key=True)  # flagged | case_opened
    chain_tx: Mapped[str] = mapped_column(String(66), default="")
    gas_used: Mapped[int] = mapped_column(BigInteger, default=0)
    at: Mapped[int] = mapped_column(BigInteger, default=0)


class OracleOp(Base):
    """Журнал операцій оракула (дублює oracle/logs/oracle.jsonl)."""
    __tablename__ = "oracle_ops"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[float] = mapped_column(Float)
    level: Mapped[str] = mapped_column(String(10), default="info")
    event: Mapped[str] = mapped_column(String(48))
    step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tx_hash: Mapped[str | None] = mapped_column(String(66), nullable=True)
    chain_tx: Mapped[str | None] = mapped_column(String(66), nullable=True)
    gas_used: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="{}")


class StepQueue(Base):
    """Черга кроків для оракула (watch)."""
    __tablename__ = "step_queue"
    step: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|running|done|error
    requested_at: Mapped[float] = mapped_column(Float, default=0)
    finished_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    result: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")


class KV(Base):
    __tablename__ = "kv"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class FlagRow(Base):
    __tablename__ = "flags"
    tx_hash: Mapped[str] = mapped_column(String(66), primary_key=True)
    score_bp: Mapped[int] = mapped_column(Integer)
    model_hash: Mapped[str] = mapped_column(String(66))
    step: Mapped[int] = mapped_column(Integer, index=True)
    input_hash: Mapped[str] = mapped_column(String(66))
    block_number: Mapped[int] = mapped_column(BigInteger)
    chain_tx: Mapped[str] = mapped_column(String(66))


class CaseRow(Base):
    __tablename__ = "cases"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tx_hash: Mapped[str] = mapped_column(String(66), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True, default="Opened")
    analyst: Mapped[str] = mapped_column(String(42), index=True, default="")
    score_bp: Mapped[int] = mapped_column(Integer, default=0)
    opened_at: Mapped[int] = mapped_column(BigInteger, default=0)
    open_tx: Mapped[str] = mapped_column(String(66), default="")
    conclusion_hash: Mapped[str] = mapped_column(String(66), default="")


class EvidenceRow(Base):
    __tablename__ = "evidence"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(Integer, index=True)
    idx: Mapped[int] = mapped_column(Integer)
    cid: Mapped[str] = mapped_column(String(128))
    content_hash: Mapped[str] = mapped_column(String(66))
    author: Mapped[str] = mapped_column(String(42))
    added_at: Mapped[int] = mapped_column(BigInteger)
    chain_tx: Mapped[str] = mapped_column(String(66))


class HistoryRow(Base):
    __tablename__ = "history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(42))
    block_number: Mapped[int] = mapped_column(BigInteger)
    log_index: Mapped[int] = mapped_column(Integer, default=0)
    timestamp: Mapped[int] = mapped_column(BigInteger)
    chain_tx: Mapped[str] = mapped_column(String(66))


class EvidenceFile(Base):
    """Метадані зашифрованого файлу (самі файли лежать у сховищі, не в базі)."""
    __tablename__ = "evidence_files"
    cid: Mapped[str] = mapped_column(String(128), primary_key=True)
    case_id: Mapped[int] = mapped_column(Integer, index=True)
    sha256: Mapped[str] = mapped_column(String(66))
    size: Mapped[int] = mapped_column(BigInteger)
    filename: Mapped[str] = mapped_column(String(255), default="")
    storage: Mapped[str] = mapped_column(String(16), default="local")  # local | pinata
    created_at: Mapped[int] = mapped_column(BigInteger, default=0)


_engines: dict[str, object] = {}


def make_engine(url: str | None = None):
    url = url or C.database_url()
    kwargs: dict = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _pragma(conn, _):  # noqa: ANN001
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()
    return engine


def get_engine(url: str | None = None):
    url = url or C.database_url()
    if url not in _engines:
        if url.startswith("sqlite:///"):
            from pathlib import Path
            Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        _engines[url] = make_engine(url)
    return _engines[url]


def init_db(engine=None):
    engine = engine or get_engine()
    Base.metadata.create_all(engine)
    return engine


def session_factory(engine=None):
    return sessionmaker(bind=engine or get_engine(), expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory=None):
    s = (factory or session_factory())()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def kv_get(s, key: str, default: str = "") -> str:
    row = s.get(KV, key)
    return row.value if row else default


def kv_set(s, key: str, value: str):
    row = s.get(KV, key)
    if row:
        row.value = value
    else:
        s.add(KV(key=key, value=value))


def now() -> float:
    return time.time()


__all__ = [n for n in dir() if not n.startswith("_")] + ["select"]
