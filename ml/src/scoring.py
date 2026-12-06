"""Scoring API used by the oracle.

    load_best_model()      -> dict with the best model (by test F1), hash-verified
    score_step(step)       -> DataFrame[txId, prob] for all nodes of a time step
    explain(txId, k=5)     -> top-k features with signed LightGBM contributions
    input_hash(step)       -> SHA-256 (hex) of the canonical bytes of the step's features
    neighbors(txId, order) -> neighbours within `order` hops with their scores
"""
import functools
import hashlib
import json

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
import torch

from . import config as C
from . import data as D
from .common import SAGE, build_mean_adj, sage_proba, sha256_file


class IntegrityError(RuntimeError):
    pass


def load_registry() -> list:
    return json.loads((C.MODELS_DIR / "registry.json").read_text(encoding="utf-8"))


def _verify(rel_path: str, expected: str):
    actual = sha256_file(C.ML_DIR / rel_path)
    if actual != expected:
        raise IntegrityError(f"SHA-256 mismatch for {rel_path}: {actual} != {expected}")


@functools.lru_cache(maxsize=1)
def _context():
    nodes = D.load_nodes()
    return {
        "nodes": nodes,
        "raw": D.get_matrix(nodes),
        "index": pd.Series(np.arange(len(nodes)), index=nodes["txId"].to_numpy()),
        "edges": D.load_edges(),
        "steps": nodes["step"].to_numpy(),
    }


@functools.lru_cache(maxsize=1)
def _scaler(sha: str):
    return joblib.load(C.MODELS_DIR / "scaler.joblib")


def _scaled(rows) -> np.ndarray:
    entry = load_registry()[0]
    _verify(entry["scaler_file"], entry["scaler_sha256"])
    return _scaler(entry["scaler_sha256"]).transform(_context()["raw"][rows]).astype(np.float32)


@functools.lru_cache(maxsize=None)
def _load(name: str):
    entry = next(e for e in load_registry() if e["name"] == name)
    _verify(entry["file"], entry["sha256"])
    path = C.ML_DIR / entry["file"]
    if name == "lr":
        return joblib.load(path)
    if name == "lightgbm":
        return lgb.Booster(model_file=str(path))
    ck = torch.load(path, weights_only=True)
    m = SAGE(**ck["cfg"])
    m.load_state_dict(ck["state_dict"])
    m.eval()
    return m


def load_model(name: str):
    return _load(name)


def load_best_model() -> dict:
    """Model with the highest test F1 in registry.json; file hashes are verified."""
    reg = load_registry()
    entry = max(reg, key=lambda e: e["f1_test"])
    return {"name": entry["name"], "model": _load(entry["name"]), "threshold": entry["threshold"],
            "f1_test": entry["f1_test"], "f1_bp": entry["f1_bp"], "sha256": entry["sha256"]}


def _predict_rows(name: str, rows: np.ndarray) -> np.ndarray:
    """Probabilities for the given node rows (all of which belong to ONE time step
    when name == 'graphsage': the step graph is built from the edges inside it)."""
    model = _load(name)
    X = _scaled(rows)
    if name == "lr":
        return model.predict_proba(X)[:, 1]
    if name == "lightgbm":
        return model.predict(X)
    ctx = _context()
    pos = -np.ones(len(ctx["nodes"]), dtype=np.int64)
    pos[rows] = np.arange(len(rows))
    e = ctx["edges"]
    keep = (pos[e[:, 0]] >= 0) & (pos[e[:, 1]] >= 0)
    adj = build_mean_adj(np.stack([pos[e[keep, 0]], pos[e[keep, 1]]], 1), len(rows))
    return sage_proba(model, torch.from_numpy(X), adj)


def predict_all(name: str) -> np.ndarray:
    """Probabilities for ALL nodes (SAGE runs on the whole graph; edges never cross steps)."""
    ctx = _context()
    if name != "graphsage":
        return _predict_rows(name, np.arange(len(ctx["nodes"])))
    X = torch.from_numpy(_scaled(np.arange(len(ctx["nodes"]))))
    adj = build_mean_adj(ctx["edges"], len(ctx["nodes"]))
    return sage_proba(_load(name), X, adj)


def _step_rows(step: int) -> np.ndarray:
    rows = np.where(_context()["steps"] == step)[0]
    if len(rows) == 0:
        raise ValueError(f"unknown time step {step}")
    return rows


def score_step(step: int, model_name: str = None) -> pd.DataFrame:
    """Illicit probability for every transaction of a time step (best model by default)."""
    name = model_name or load_best_model()["name"]
    rows = _step_rows(int(step))
    prob = _predict_rows(name, rows)
    return pd.DataFrame({"txId": _context()["nodes"]["txId"].to_numpy()[rows], "prob": prob.astype(float)})


def input_hash(step: int) -> str:
    """SHA-256 of the canonical bytes of a step: txIds (int64 LE) followed by the
    feature matrix (165 features + in/out degree, float32 LE, C order), rows sorted by txId."""
    ctx = _context()
    rows = _step_rows(int(step))
    ids = ctx["nodes"]["txId"].to_numpy()[rows].astype("<i8")
    order = np.argsort(ids, kind="stable")
    mat = np.ascontiguousarray(ctx["raw"][rows][order].astype("<f4"))
    h = hashlib.sha256()
    h.update(ids[order].tobytes())
    h.update(mat.tobytes())
    return h.hexdigest()


def explain(txId: int, k: int = 5) -> list:
    """Top-k features by |contribution| from the LightGBM model (pred_contrib, log-odds)."""
    ctx = _context()
    row = int(ctx["index"].loc[int(txId)])
    booster = _load("lightgbm")
    contrib = booster.predict(_scaled(np.array([row])), pred_contrib=True)[0][:-1]
    cols = D.feature_columns(ctx["nodes"])
    top = np.argsort(-np.abs(contrib))[:k]
    return [{"feature": cols[i], "value": float(ctx["raw"][row, i]), "contribution": float(contrib[i])}
            for i in top]


def neighbors(txId: int, order: int = 2) -> pd.DataFrame:
    """Undirected neighbours within `order` hops, with hop distance and illicit probability."""
    ctx = _context()
    row = int(ctx["index"].loc[int(txId)])
    e = ctx["edges"]
    adj = {}
    for a, b in e[(ctx["steps"][e[:, 0]] == ctx["steps"][row])]:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    seen, frontier, hop_of = {row}, {row}, {}
    for hop in range(1, order + 1):
        frontier = {n for f in frontier for n in adj.get(f, ())} - seen
        seen |= frontier
        hop_of.update({n: hop for n in frontier})
    scores = score_step(int(ctx["steps"][row])).set_index("txId")["prob"]
    ids = ctx["nodes"]["txId"].to_numpy()
    out = pd.DataFrame({"txId": [int(ids[n]) for n in hop_of], "hop": list(hop_of.values())})
    out["prob"] = scores.reindex(out["txId"]).to_numpy()
    return out.sort_values(["hop", "txId"]).reset_index(drop=True)
