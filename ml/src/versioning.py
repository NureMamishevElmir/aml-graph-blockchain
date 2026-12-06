"""Model versions, retraining and drift detection (used by the oracle).

    retrain(upto_step, ...) -> dict   new LightGBM version trained on labelled steps 1..upto_step
    psi(ref, cur)                     population stability index of one feature
    drift_report(...)                 per-step share of drifted features + alert flag
    detect_drift(step, ...)           the same for a single step
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.stats import ks_2samp

from . import config as C
from . import data as D
from .common import choose_threshold, metrics_at, sha256_file

VERSIONS_JSON = C.MODELS_DIR / "registry_versions.json"
HOLDOUT_STEPS = 5


def lgbm_params() -> dict:
    """Best LightGBM hyperparameters found by train.py (falls back to a sane default)."""
    try:
        m = json.loads((C.RESULTS_DIR / "metrics.json").read_text(encoding="utf-8"))
        return dict(m["lightgbm"]["best_params"])
    except Exception:
        return {"num_leaves": 15, "learning_rate": 0.1, "n_estimators": 500, "min_child_samples": 50}


def make_lgbm(y, seed=C.SEED, n_jobs=8, **override):
    p = {**lgbm_params(), **override}
    spw = float((y == 0).sum() / max((y == 1).sum(), 1))
    return lgb.LGBMClassifier(objective="binary", random_state=seed, deterministic=True, force_row_wise=True,
                              n_jobs=n_jobs, verbose=-1, scale_pos_weight=spw, colsample_bytree=0.8, **p)


def retrain(upto_step: int, seed: int = C.SEED, tag: str = None, register: bool = True,
            out_dir=None, n_jobs: int = 8) -> dict:
    """Trains a new LightGBM version on all labelled nodes of steps 1..upto_step.

    The scaler is refit on these rows. The threshold is chosen (precision >= 0.8 rule) on the
    last 5 steps by a helper model trained on the earlier steps only, so it is never chosen on
    data the final model has seen. Metrics are computed on labelled nodes of steps > upto_step.
    Returns the registry entry (file, sha256, threshold, metrics, ...)."""
    out_dir = Path(out_dir) if out_dir else C.MODELS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = tag or f"upto{upto_step}"
    nodes = D.load_nodes()
    raw = D.get_matrix(nodes)
    step = nodes["step"].to_numpy()
    y = nodes["label"].to_numpy()
    lab = y != C.LABEL_UNKNOWN
    full = lab & (step <= upto_step)
    thr, reached = 0.5, False
    if upto_step >= 10:
        a = lab & (step <= upto_step - HOLDOUT_STEPS)
        h = lab & (step > upto_step - HOLDOUT_STEPS) & (step <= upto_step)
        sc_a = D.fit_scaler(raw, a)
        m_a = make_lgbm(y[a], seed, n_jobs).fit(sc_a.transform(raw[a]), y[a])
        thr, reached = choose_threshold(y[h], m_a.predict_proba(sc_a.transform(raw[h]))[:, 1])
    scaler = D.fit_scaler(raw, full)
    model = make_lgbm(y[full], seed, n_jobs).fit(scaler.transform(raw[full]), y[full])
    mf, sf = out_dir / f"lgbm_{tag}.txt", out_dir / f"scaler_{tag}.joblib"
    model.booster_.save_model(str(mf))
    joblib.dump(scaler, sf)
    booster = lgb.Booster(model_file=str(mf))
    ev = lab & (step > upto_step)
    metrics = None
    if ev.any():
        metrics = metrics_at(y[ev], booster.predict(scaler.transform(raw[ev])), thr)
    entry = {
        "version": tag, "name": "lightgbm", "file": f"{mf.parent.name}/{mf.name}", "sha256": sha256_file(mf),
        "scaler_file": f"{sf.parent.name}/{sf.name}", "scaler_sha256": sha256_file(sf),
        "threshold": thr, "precision_target_reached": reached, "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": seed, "train_steps": [1, upto_step], "n_train": int(full.sum()), "eval_steps": [upto_step + 1, 49],
        "metrics": metrics, "f1_eval": None if metrics is None else metrics["f1"],
        "f1_bp": None if metrics is None else int(round(metrics["f1"] * 10000)),
    }
    if register:
        reg = json.loads(VERSIONS_JSON.read_text(encoding="utf-8")) if VERSIONS_JSON.exists() else []
        reg = [e for e in reg if e["version"] != tag] + [entry]
        VERSIONS_JSON.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
    return entry


# ----------------------------- drift -----------------------------

def psi(ref: np.ndarray, cur: np.ndarray, bins: int = 10) -> float:
    """Population stability index with bins taken from the reference quantiles."""
    edges = np.unique(np.quantile(ref, np.linspace(0, 1, bins + 1)[1:-1]))
    if len(edges) == 0:
        return 0.0
    r = np.bincount(np.searchsorted(edges, ref, side="right"), minlength=len(edges) + 1) / len(ref)
    c = np.bincount(np.searchsorted(edges, cur, side="right"), minlength=len(edges) + 1) / len(cur)
    r, c = np.clip(r, 1e-4, None), np.clip(c, 1e-4, None)
    return float(np.sum((c - r) * np.log(c / r)))


def drift_report(ref_steps=(1, 29), steps=None, psi_thr: float = 0.25, share_thr: float = 0.2,
                 ks_sample: int = 5000, seed: int = C.SEED, return_matrix: bool = False):
    """For every step: share of features with PSI > psi_thr (and the same for a KS test with
    p < 0.01 and D > 0.2) against the reference window; alert if the PSI share > share_thr."""
    nodes = D.load_nodes()
    raw = D.get_matrix(nodes)
    cols = D.feature_columns(nodes)
    st = nodes["step"].to_numpy()
    ref = raw[(st >= ref_steps[0]) & (st <= ref_steps[1])]
    rng = np.random.RandomState(seed)
    ref_s = ref[rng.choice(len(ref), min(ks_sample, len(ref)), replace=False)]
    steps = list(range(ref_steps[1] + 1, 50)) if steps is None else list(steps)
    rows, mat = [], {}
    for s in steps:
        cur = raw[st == s]
        p = np.array([psi(ref[:, j], cur[:, j]) for j in range(raw.shape[1])])
        ks = [ks_2samp(ref_s[:, j], cur[:, j], method="asymp") for j in range(raw.shape[1])]
        d = np.array([k.statistic for k in ks]); pv = np.array([k.pvalue for k in ks])
        share = float((p > psi_thr).mean())
        top = np.argsort(-p)[:3]
        rows.append({"step": s, "n_nodes": int(len(cur)), "share_psi": share,
                     "share_ks": float(((pv < 0.01) & (d > 0.2)).mean()), "alert": bool(share > share_thr),
                     "top_features": ",".join(cols[i] for i in top)})
        mat[s] = p
    df = pd.DataFrame(rows)
    return (df, pd.DataFrame(mat, index=cols)) if return_matrix else df


def detect_drift(step: int, ref_steps=(1, 29), psi_thr: float = 0.25, share_thr: float = 0.2) -> dict:
    r = drift_report(ref_steps, [step], psi_thr, share_thr).iloc[0]
    return {"step": int(step), "share_psi": float(r.share_psi), "share_ks": float(r.share_ks),
            "alert": bool(r.alert), "top_features": r.top_features}
