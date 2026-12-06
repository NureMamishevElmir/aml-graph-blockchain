"""Trains and tunes LR, LightGBM and GraphSAGE: python -m ml.src.train (from the repo root)."""
import itertools
import json
import random
import time
from datetime import datetime, timezone

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
import torch
from sklearn.linear_model import LogisticRegression

from . import config as C
from . import data as D
from .common import (build_mean_adj, choose_threshold, metrics_at, sage_proba, set_seed,
                     sha256_file, train_sage)

LGB_BASE = dict(objective="binary", random_state=C.SEED, deterministic=True, force_row_wise=True,
                n_jobs=4, verbose=-1, subsample_freq=0)


def sample_grid(grid: dict, n: int, seed: int = C.SEED):
    keys = list(grid)
    combos = [dict(zip(keys, v)) for v in itertools.product(*grid.values())]
    random.Random(seed).shuffle(combos)
    return combos[:n]


def main():
    t_all = time.time()
    set_seed()
    nodes = D.load_nodes()
    edges = D.load_edges()
    masks = D.split_masks(nodes)
    X_raw = D.get_matrix(nodes)
    y_all = nodes["label"].to_numpy()
    scaler = D.fit_scaler(X_raw, masks["train"])
    X = scaler.transform(X_raw).astype(np.float32)
    joblib.dump(scaler, C.MODELS_DIR / "scaler.joblib")
    Xtr, ytr = X[masks["train"]], y_all[masks["train"]]
    Xva, yva = X[masks["val"]], y_all[masks["val"]]
    Xte, yte = X[masks["test"]], y_all[masks["test"]]
    results, registry = {}, []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def finish(name, file, p_val, p_test, train_time, extra=None):
        thr, reached = choose_threshold(yva, p_val)
        m_val, m_test = metrics_at(yva, p_val, thr), metrics_at(yte, p_test, thr)
        results[name] = {"threshold": thr, "precision_target_reached_on_val": reached,
                         "val": m_val, "test": m_test, "train_time_s": train_time, **(extra or {})}
        registry.append({
            "name": name, "file": f"models/{file}", "sha256": sha256_file(C.MODELS_DIR / file),
            "scaler_file": "models/scaler.joblib", "scaler_sha256": sha256_file(C.MODELS_DIR / "scaler.joblib"),
            "f1_test": m_test["f1"], "f1_bp": int(round(m_test["f1"] * 10000)), "threshold": thr,
            "trained_at": now, "seed": C.SEED,
            "data_split": {"train": list(C.TRAIN_STEPS), "val": list(C.VAL_STEPS), "test": list(C.TEST_STEPS)},
        })
        print(f"[{name}] thr={thr:.4f} reached={reached} val={m_val} test={m_test}", flush=True)

    # ---------------- Logistic regression ----------------
    t0 = time.time()
    rows = []
    for Cc in [0.001, 0.01, 0.1, 1, 10, 100]:
        m = LogisticRegression(C=Cc, class_weight="balanced", max_iter=3000, random_state=C.SEED).fit(Xtr, ytr)
        pv = m.predict_proba(Xva)[:, 1]
        thr, _ = choose_threshold(yva, pv)
        rows.append({"C": Cc, **{f"val_{k}": v for k, v in metrics_at(yva, pv, thr).items()}})
    hp = pd.DataFrame(rows)
    hp.to_csv(C.RESULTS_DIR / "hparam_lr.csv", index=False)
    bestC = float(hp.loc[hp.val_pr_auc.idxmax(), "C"])
    t1 = time.time()
    lr = LogisticRegression(C=bestC, class_weight="balanced", max_iter=3000, random_state=C.SEED).fit(Xtr, ytr)
    tt = time.time() - t1
    joblib.dump(lr, C.MODELS_DIR / "lr.joblib")
    finish("lr", "lr.joblib", lr.predict_proba(Xva)[:, 1], lr.predict_proba(Xte)[:, 1], tt,
           {"best_params": {"C": bestC}, "search_time_s": time.time() - t0})

    # ---------------- LightGBM ----------------
    t0 = time.time()
    spw = float((ytr == 0).sum() / (ytr == 1).sum())
    grid = {"num_leaves": [7, 15, 31, 63], "learning_rate": [0.03, 0.1], "n_estimators": [200, 500],
            "min_child_samples": [10, 20, 50]}
    rows = []
    for cfg in sample_grid(grid, 24):
        m = lgb.LGBMClassifier(**LGB_BASE, scale_pos_weight=spw, colsample_bytree=0.8, **cfg).fit(Xtr, ytr)
        pv = m.predict_proba(Xva)[:, 1]
        thr, _ = choose_threshold(yva, pv)
        rows.append({**cfg, **{f"val_{k}": v for k, v in metrics_at(yva, pv, thr).items()}})
    hp = pd.DataFrame(rows)
    hp.to_csv(C.RESULTS_DIR / "hparam_lgbm.csv", index=False)
    best = hp.loc[hp.val_pr_auc.idxmax(), list(grid)].to_dict()
    best = {k: (int(v) if k != "learning_rate" else float(v)) for k, v in best.items()}
    t1 = time.time()
    gbm = lgb.LGBMClassifier(**LGB_BASE, scale_pos_weight=spw, colsample_bytree=0.8, **best)
    gbm.fit(Xtr, ytr, eval_set=[(Xtr, ytr), (Xva, yva)], eval_names=["train", "val"],
            eval_metric=["binary_logloss", "average_precision"])
    tt = time.time() - t1
    ev = gbm.evals_result_
    curve = pd.DataFrame({"iteration": np.arange(1, best["n_estimators"] + 1)})
    for ds in ev:
        for met, vals in ev[ds].items():
            curve[f"{ds}_{met}"] = vals
    curve.to_csv(C.RESULTS_DIR / "lgbm_curve.csv", index=False)
    gbm.booster_.save_model(str(C.MODELS_DIR / "lgbm.txt"))
    # reload from disk so that the reported scores are those of the saved file
    booster = lgb.Booster(model_file=str(C.MODELS_DIR / "lgbm.txt"))
    finish("lightgbm", "lgbm.txt", booster.predict(Xva), booster.predict(Xte), tt,
           {"best_params": best, "scale_pos_weight": spw, "search_time_s": time.time() - t0})

    # ---------------- GraphSAGE ----------------
    t0 = time.time()
    xt = torch.from_numpy(X)
    adj = build_mean_adj(edges, len(nodes))
    grid = {"hidden": [32, 64, 128], "lr": [0.01, 0.003], "dropout": [0.2, 0.5], "epochs": [100, 200]}
    rows, best_row = [], None
    for cfg in sample_grid(grid, 8):
        t1 = time.time()
        model, cv = train_sage(xt, adj, y_all, masks, cfg["hidden"], cfg["lr"], cfg["dropout"], cfg["epochs"])
        pv = sage_proba(model, xt, adj)[masks["val"]]
        thr, _ = choose_threshold(yva, pv)
        row = {**cfg, "epochs_run": len(cv), "time_s": time.time() - t1,
               **{f"val_{k}": v for k, v in metrics_at(yva, pv, thr).items()}}
        rows.append(row)
        print("  sage", row, flush=True)
    hp = pd.DataFrame(rows)
    hp.to_csv(C.RESULTS_DIR / "hparam_sage.csv", index=False)
    b = hp.loc[hp.val_pr_auc.idxmax()]
    best = {"hidden": int(b.hidden), "lr": float(b.lr), "dropout": float(b.dropout), "epochs": int(b.epochs)}
    t1 = time.time()
    model, cv = train_sage(xt, adj, y_all, masks, best["hidden"], best["lr"], best["dropout"], best["epochs"])
    tt = time.time() - t1
    pd.DataFrame(cv).to_csv(C.RESULTS_DIR / "sage_curve.csv", index=False)
    torch.save({"state_dict": model.state_dict(), "cfg": model.cfg}, C.MODELS_DIR / "sage.pt")
    p_all = sage_proba(model, xt, adj)
    finish("graphsage", "sage.pt", p_all[masks["val"]], p_all[masks["test"]], tt,
           {"best_params": best, "epochs_run": len(cv), "search_time_s": time.time() - t0})

    (C.MODELS_DIR / "registry.json").write_text(json.dumps(registry, indent=2, ensure_ascii=False), encoding="utf-8")
    results["_meta"] = {"seed": C.SEED, "trained_at": now, "total_time_s": time.time() - t_all,
                        "n_features": int(X.shape[1])}
    (C.RESULTS_DIR / "metrics.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"total {time.time() - t_all:.0f}s")


if __name__ == "__main__":
    main()
