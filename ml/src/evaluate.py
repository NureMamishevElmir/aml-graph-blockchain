"""Test-set evaluation: python -m ml.src.evaluate (from the repo root).

Bootstrap: a cluster bootstrap over time steps. In each of the 1000 resamples the 15 test
steps (35-49) are drawn with replacement and all labelled nodes of the drawn steps are
pooled; the metrics are recomputed at the fixed validation-chosen threshold. The same
resamples are used for all models (paired), so differences can be compared directly.
"""
import json
import time

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

from . import config as C
from . import data as D
from . import scoring as S
from .common import metrics_at

MODELS = ["lr", "lightgbm", "graphsage"]
LABELS = {"lr": "Логістична регресія", "lightgbm": "LightGBM", "graphsage": "GraphSAGE"}


def prf(y, pred):
    tp = int(((pred == 1) & (y == 1)).sum()); fp = int(((pred == 1) & (y == 0)).sum()); fn = int(((pred == 0) & (y == 1)).sum())
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return (2 * p * r / (p + r) if p + r else 0.0), p, r


def main():
    t0 = time.time()
    nodes = D.load_nodes()
    masks = D.split_masks(nodes)
    test_idx = np.where(masks["test"])[0]
    y = nodes["label"].to_numpy()[test_idx]
    steps = nodes["step"].to_numpy()[test_idx]
    reg = {e["name"]: e for e in S.load_registry()}
    metrics_json = json.loads((C.RESULTS_DIR / "metrics.json").read_text(encoding="utf-8"))

    probs, per_step, agg, boot = {}, {}, {}, {}
    ustep = np.arange(C.TEST_STEPS[0], C.TEST_STEPS[1] + 1)
    rng = np.random.RandomState(C.SEED)
    draws = rng.randint(0, len(ustep), size=(C.N_BOOTSTRAP, len(ustep)))
    members = {s: np.where(steps == s)[0] for s in ustep}
    for m in MODELS:
        p = S.predict_all(m)[test_idx]
        probs[m] = p
        thr = reg[m]["threshold"]
        pred = (p >= thr).astype(int)
        per_step[m] = {int(s): prf(y[members[s]], pred[members[s]]) for s in ustep}
        agg[m] = {}
        for nm, sel in [("35-42", (steps <= 42)), ("43-49", (steps >= 43))]:
            f, pr, rc = prf(y[sel], pred[sel])
            agg[m][nm] = {"f1": f, "precision": pr, "recall": rc, "n": int(sel.sum()), "illicit": int(y[sel].sum())}
        rows = []
        for d in draws:
            idx = np.concatenate([members[ustep[i]] for i in d])
            yy, pp = y[idx], p[idx]
            f, pr, rc = prf(yy, pred[idx])
            rows.append((f, pr, rc, average_precision_score(yy, pp), roc_auc_score(yy, pp)))
        boot[m] = np.array(rows)
        print(m, "bootstrap done", f"{time.time() - t0:.0f}s", flush=True)

    names = ["f1", "precision", "recall", "pr_auc", "roc_auc"]
    out = {"bootstrap": {"n": C.N_BOOTSTRAP, "scheme": "cluster bootstrap over time steps 35-49, paired across models, seed 42"},
           "models": {}, "per_step": {}, "aggregated": agg}
    for m in MODELS:
        point = metrics_at(y, probs[m], reg[m]["threshold"])
        pred = (probs[m] >= reg[m]["threshold"]).astype(int)
        out["models"][m] = {"threshold": reg[m]["threshold"], "confusion": {
            "tn": int(((pred == 0) & (y == 0)).sum()), "fp": int(((pred == 1) & (y == 0)).sum()),
            "fn": int(((pred == 0) & (y == 1)).sum()), "tp": int(((pred == 1) & (y == 1)).sum())}}
        for j, nm in enumerate(names):
            lo, hi = np.percentile(boot[m][:, j], [2.5, 97.5])
            out["models"][m][nm] = {"value": point[nm], "ci_low": float(lo), "ci_high": float(hi)}
        out["per_step"][m] = {str(s): {"f1": v[0], "precision": v[1], "recall": v[2],
                                       "n": int(len(members[s])), "illicit": int(y[members[s]].sum())}
                              for s, v in per_step[m].items()}
    # paired differences of F1
    out["f1_diff"] = {}
    for a, b in [("lightgbm", "lr"), ("lightgbm", "graphsage"), ("graphsage", "lr")]:
        d = boot[a][:, 0] - boot[b][:, 0]
        out["f1_diff"][f"{a}-{b}"] = {"mean": float(d.mean()), "ci_low": float(np.percentile(d, 2.5)),
                                      "ci_high": float(np.percentile(d, 97.5)), "share_positive": float((d > 0).mean())}
    # curves data
    np.savez_compressed(C.RESULTS_DIR / "test_scores.npz", y=y, steps=steps, test_idx=test_idx,
                        **{m: probs[m] for m in MODELS})

    # latency of a single prediction, model size
    ctx = S._context()
    one = np.array([test_idx[0]])
    lat = {}
    for m in MODELS:
        if m == "graphsage":
            rows = S._step_rows(40)
            f = lambda: S._predict_rows(m, rows)
        else:
            f = lambda: S._predict_rows(m, one)
        f()
        ts = []
        for _ in range(30):
            t = time.perf_counter(); f(); ts.append((time.perf_counter() - t) * 1000)
        lat[m] = float(np.median(ts))
    out["latency_ms"] = lat
    (C.RESULTS_DIR / "evaluation.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    # comparison table
    rows = []
    for m in MODELS:
        r = out["models"][m]
        fmt = lambda k: f"{r[k]['value']:.3f} [{r[k]['ci_low']:.3f}; {r[k]['ci_high']:.3f}]"
        rows.append({
            "Модель": LABELS[m], "F1 (illicit)": fmt("f1"), "Precision": fmt("precision"), "Recall": fmt("recall"),
            "PR-AUC": fmt("pr_auc"), "ROC-AUC": fmt("roc_auc"),
            "F1 кроки 35-42": f"{agg[m]['35-42']['f1']:.3f}", "F1 кроки 43-49": f"{agg[m]['43-49']['f1']:.3f}",
            "Поріг": f"{reg[m]['threshold']:.3f}",
            "Час навчання, с": f"{metrics_json[m if m != 'lightgbm' else 'lightgbm']['train_time_s']:.1f}",
            "Затримка 1 прогнозу, мс": f"{lat[m]:.2f}" + (" (весь крок 40)" if m == "graphsage" else ""),
            "Розмір файлу, КБ": f"{(C.ML_DIR / reg[m]['file']).stat().st_size / 1024:.1f}",
        })
    df = pd.DataFrame(rows)
    df.to_csv(C.RESULTS_DIR / "comparison.csv", index=False, encoding="utf-8")
    md = "| " + " | ".join(df.columns) + " |\n|" + "---|" * len(df.columns) + "\n"
    for _, r in df.iterrows():
        md += "| " + " | ".join(str(v) for v in r) + " |\n"
    md += ("\nПоказники обчислено на тестових кроках 35-49 при порозі, обраному на валідації (кроки 30-34). "
           "У квадратних дужках 95 % довірчі інтервали (кластерний bootstrap за кроками часу, 1000 перевибірок).\n")
    (C.RESULTS_DIR / "comparison.md").write_text(md, encoding="utf-8")
    print(md)

    from . import figures
    figures.make_all()
    print(f"evaluate total {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
