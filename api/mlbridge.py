"""Необов'язковий місток до ml.src.scoring: ознаки, сусіди, мітка.

Якщо ML-пакет або дані недоступні (наприклад, у легкому образі API), функції повертають
порожні результати, а решта API працює з оцінками з БД.
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger("mlbridge")


def _scoring():
    if os.environ.get("ML_DISABLED") == "1":
        return None
    try:
        from ml.src import scoring
        return scoring
    except Exception as exc:  # відсутні torch / lightgbm / дані
        log.info("ML недоступний: %s", exc)
        return None


def factors(tx_id: int, k: int = 5) -> list[dict]:
    sc = _scoring()
    if sc is None:
        return []
    try:
        return [{"feature": f["feature"], "contribution": float(f["contribution"]), "value": float(f["value"])}
                for f in sc.explain(int(tx_id), k=k)]
    except Exception as exc:
        log.info("explain(%s): %s", tx_id, exc)
        return []


def label(tx_id: int) -> str:
    """illicit | licit | unknown за розміткою Elliptic."""
    sc = _scoring()
    if sc is None:
        return "unknown"
    try:
        ctx = sc._context()
        row = int(ctx["index"].loc[int(tx_id)])
        v = int(ctx["nodes"]["label"].to_numpy()[row])
        return {1: "illicit", 0: "licit"}.get(v, "unknown")
    except Exception:
        return "unknown"


def neighbors(tx_id: int, order: int = 2, limit: int = 40) -> list[dict]:
    """Сусіди до `order` кроків. direction: in — попередник (кошти надійшли), out — нащадок."""
    sc = _scoring()
    if sc is None:
        return []
    try:
        df = sc.neighbors(int(tx_id), order=order)
    except Exception as exc:
        log.info("neighbors(%s): %s", tx_id, exc)
        return []
    cols = set(df.columns)
    hop_col = "order" if "order" in cols else "hop"
    ancestors: set[int] = set()
    try:
        ctx = sc._context()
        ids = ctx["nodes"]["txId"].to_numpy()
        row = int(ctx["index"].loc[int(tx_id)])
        e = ctx["edges"]
        preds: dict[int, set[int]] = {}
        for a, b in e[ctx["steps"][e[:, 0]] == ctx["steps"][row]]:
            preds.setdefault(int(b), set()).add(int(a))
        frontier, seen = {row}, {row}
        for _ in range(order):
            frontier = {p for n in frontier for p in preds.get(n, ())} - seen
            seen |= frontier
        ancestors = {int(ids[n]) for n in seen if n != row}
    except Exception:
        pass
    out = []
    for r in df.sort_values([hop_col, "prob"], ascending=[True, False]).head(limit).itertuples(index=False):
        d = r._asdict()
        direction = d.get("direction") or ("in" if int(d["txId"]) in ancestors else "out")
        out.append({"txId": str(int(d["txId"])), "order": int(d[hop_col]), "prob": float(d["prob"]),
                    "direction": direction})
    return out
