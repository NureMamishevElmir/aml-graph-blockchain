"""Постачальник оцінок: реальний (ml.src.scoring) або детермінований тестовий.

Інтерфейс: load_best_model(), score_step(step) -> DataFrame[txId, prob], input_hash(step) -> hex sha256.
Тестовий постачальник вмикається лише явно: ORACLE_SCORER=fake.
"""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

from api import config as C


class FakeScorer:
    """Детермінований набір для тестів і розробки без ML-артефактів (~5000 вузлів на крок)."""
    name = "fake"
    MODEL_BYTES = b"fake-model-v1"

    def __init__(self, nodes: int | None = None, threshold: float = 0.8):
        self.nodes = nodes or int(C.env("FAKE_NODES", "5000"))
        self.threshold = threshold

    def load_best_model(self) -> dict:
        return {"name": "fake", "model": None, "threshold": self.threshold, "f1_bp": 7500,
                "sha256": hashlib.sha256(self.MODEL_BYTES).hexdigest(), "file": None}

    def score_step(self, step: int) -> pd.DataFrame:
        rng = np.random.default_rng(int(step))
        prob = np.clip(rng.beta(0.4, 6.0, self.nodes), 0, 1)
        return pd.DataFrame({"txId": np.arange(self.nodes, dtype=np.int64) + int(step) * 1_000_000, "prob": prob})

    def input_hash(self, step: int) -> str:
        return hashlib.sha256(f"fake-input-{int(step)}-{self.nodes}".encode()).hexdigest()


class MlScorer:
    """Обгортка над ml.src.scoring."""
    name = "ml"

    def __init__(self):
        from ml.src import scoring
        self._s = scoring

    def load_best_model(self) -> dict:
        return self._s.load_best_model()

    def score_step(self, step: int) -> pd.DataFrame:
        """Оцінка кроку. Вузли з недопустимими ознаками (NaN, ±inf, |x| > FEATURE_ABS_MAX) не передаються моделі
        (інакше один такий рядок валить оцінку всього кроку): їхня оцінка NaN, оракул їх не позначає."""
        step = int(step)
        limit = float(C.env("FEATURE_ABS_MAX", "1e6"))
        try:
            ctx = self._s._context()
            rows = self._s._step_rows(step)
            raw = ctx["raw"][rows].astype(np.float64)
        except Exception:
            return self._s.score_step(step)
        bad = ~np.isfinite(raw).all(axis=1) | (np.abs(raw) > limit).any(axis=1)
        if not bad.any():
            return self._s.score_step(step)
        name = self._s.load_best_model()["name"]
        prob = np.full(len(rows), np.nan)
        prob[~bad] = self._s._predict_rows(name, rows[~bad])
        return pd.DataFrame({"txId": ctx["nodes"]["txId"].to_numpy()[rows], "prob": prob})

    def input_hash(self, step: int) -> str:
        return self._s.input_hash(int(step))


def get_scorer():
    if C.env("ORACLE_SCORER").lower() == "fake":
        return FakeScorer()
    return MlScorer()
