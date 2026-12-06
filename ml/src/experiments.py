"""Model experiments (stage 2): python -m ml.src.experiments [--only 1,2,...]

1 significance and NFR checks, 2 robustness, 3 learning curve vs training size,
4 evasion attacks and defences, 5 model versions and drift, 6 threshold study, 7 timing.
Each experiment writes results/exp_*.json|csv and figures/exp_*.png; captions are assembled
into figures/EXP_CAPTIONS.md from the saved caption fragments.
"""
import argparse
import json
import time

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import torch
from scipy.stats import binomtest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score

from . import config as C
from . import data as D
from . import scoring as S
from . import versioning as V
from .common import build_mean_adj, choose_threshold, metrics_at, sage_proba

plt.rcParams.update({"font.size": 10, "axes.grid": True, "grid.alpha": 0.3})
SEEDS = [0, 1, 2, 3, 4]
COL = {"lr": "#4C78A8", "lightgbm": "#54A24B", "graphsage": "#E45756"}
LAB = {"lr": "Логістична регресія", "lightgbm": "LightGBM", "graphsage": "GraphSAGE"}
CAP_FILE = C.RESULTS_DIR / "exp_captions.json"
NFR_F1, NFR_GAIN, NFR_SEC = 0.75, 0.15, 10.0

_CTX = {}


def ctx():
    if _CTX:
        return _CTX
    nodes = D.load_nodes()
    raw = D.get_matrix(nodes)
    masks = D.split_masks(nodes)
    scaler = joblib.load(C.MODELS_DIR / "scaler.joblib")
    X = scaler.transform(raw).astype(np.float32)
    _CTX.update(nodes=nodes, raw=raw, masks=masks, X=X, y=nodes["label"].to_numpy(), step=nodes["step"].to_numpy(),
                reg={e["name"]: e for e in S.load_registry()}, cols=D.feature_columns(nodes),
                test_idx=np.where(masks["test"])[0], sc=np.load(C.RESULTS_DIR / "test_scores.npz"))
    return _CTX


def jdump(name, obj):
    (C.RESULTS_DIR / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=float), encoding="utf-8")


def add_caption(key, fig, caption, conclusion):
    caps = json.loads(CAP_FILE.read_text(encoding="utf-8")) if CAP_FILE.exists() else {}
    caps[key] = {"file": fig, "caption": caption, "conclusion": conclusion}
    CAP_FILE.write_text(json.dumps(caps, indent=2, ensure_ascii=False), encoding="utf-8")


def savefig(fig, name):
    fig.tight_layout()
    fig.savefig(C.FIGURES_DIR / name, dpi=150)
    plt.close(fig)


def ev(y, p, thr):
    return metrics_at(y, p, thr)


def fit_lgbm(Xtr, ytr, seed, **kw):
    return V.make_lgbm(ytr, seed, **kw).fit(Xtr, ytr)


def ms(v):
    v = np.asarray(v, dtype=float)
    return float(np.nanmean(v)), float(np.nanstd(v))


def fmt(m, s, d=3):
    return f"{m:.{d}f} ± {s:.{d}f}"


# ============================ 1. significance ============================

def exp1():
    c = ctx(); sc = c["sc"]; y, steps = sc["y"], sc["steps"]
    ust = np.arange(C.TEST_STEPS[0], C.TEST_STEPS[1] + 1)
    members = {s: np.where(steps == s)[0] for s in ust}
    names = ["lr", "lightgbm", "graphsage"]
    thr = {m: c["reg"][m]["threshold"] for m in names}
    P = {m: sc[m] for m in names}
    PR = {m: (P[m] >= thr[m]).astype(int) for m in names}
    B = 1000
    rng = np.random.RandomState(C.SEED)
    draws = rng.randint(0, len(ust), size=(B, len(ust)))

    def f1_of(yy, pr):
        tp = ((pr == 1) & (yy == 1)).sum(); fp = ((pr == 1) & (yy == 0)).sum(); fn = ((pr == 0) & (yy == 1)).sum()
        return 2 * tp / max(2 * tp + fp + fn, 1)

    boot = {m: np.zeros((B, 2)) for m in names}
    for b, d in enumerate(draws):
        idx = np.concatenate([members[ust[i]] for i in d])
        for m in names:
            boot[m][b] = (average_precision_score(y[idx], P[m][idx]), f1_of(y[idx], PR[m][idx]))
    obs = {m: (average_precision_score(y, P[m]), f1_of(y, PR[m])) for m in names}
    out = {"bootstrap_resamples": B, "pairs": {}, "single": {}}
    perm_rng = np.random.RandomState(C.SEED + 1)
    NP = 500
    for a, b in [("lightgbm", "lr"), ("lightgbm", "graphsage"), ("graphsage", "lr")]:
        res = {}
        for j, met in enumerate(["pr_auc", "f1"]):
            d = boot[a][:, j] - boot[b][:, j]
            o = obs[a][j] - obs[b][j]
            p_boot = float(min(1.0, 2 * (min((d <= 0).sum(), (d >= 0).sum()) + 1) / (B + 1)))
            # permutation test: the scores of the two models are swapped inside randomly chosen steps
            null = np.zeros(NP)
            for r in range(NP):
                sw = perm_rng.rand(len(ust)) < 0.5
                pa, pb, ra, rb = P[a].copy(), P[b].copy(), PR[a].copy(), PR[b].copy()
                for s, w in zip(ust, sw):
                    if w:
                        i = members[s]
                        pa[i], pb[i] = P[b][i], P[a][i]
                        ra[i], rb[i] = PR[b][i], PR[a][i]
                null[r] = (average_precision_score(y, pa) - average_precision_score(y, pb)) if j == 0 else (f1_of(y, ra) - f1_of(y, rb))
            p_perm = float((np.sum(np.abs(null) >= abs(o)) + 1) / (NP + 1))
            res[met] = {"diff": float(o), "ci_low": float(np.percentile(d, 2.5)), "ci_high": float(np.percentile(d, 97.5)),
                        "p_bootstrap": p_boot, "p_permutation_by_step": p_perm}
        ca, cb = PR[a] == y, PR[b] == y
        n01, n10 = int((ca & ~cb).sum()), int((~ca & cb).sum())
        res["mcnemar"] = {"a_right_b_wrong": n01, "a_wrong_b_right": n10,
                          "p_value": float(binomtest(n01, n01 + n10, 0.5).pvalue) if n01 + n10 else 1.0}
        out["pairs"][f"{a}-{b}"] = res
        print("exp1 pair", a, b, res, flush=True)
    for m in names:
        out["single"][m] = {"pr_auc": obs[m][0], "f1": obs[m][1],
                            "pr_auc_ci": np.percentile(boot[m][:, 0], [2.5, 97.5]).tolist(), "f1_ci": np.percentile(boot[m][:, 1], [2.5, 97.5]).tolist()}
    # seed repeats of LightGBM trained on train, threshold from validation
    c_tr, c_va, c_te = c["masks"]["train"], c["masks"]["val"], c["masks"]["test"]
    seed_rows = []
    for s in SEEDS:
        mdl = fit_lgbm(c["X"][c_tr], c["y"][c_tr], s)
        thr_s = choose_threshold(c["y"][c_va], mdl.predict_proba(c["X"][c_va])[:, 1])[0]
        mt = ev(c["y"][c_te], mdl.predict_proba(c["X"][c_te])[:, 1], thr_s)
        seed_rows.append({"seed": s, "threshold": thr_s, **mt, "gain_over_lr": mt["pr_auc"] - obs["lr"][0]})
    out["lgbm_seeds"] = seed_rows
    gain_boot = boot["lightgbm"][:, 0] - boot["lr"][:, 0]
    out["nfr"] = {
        "NFR-01": {"requirement": f"F1 (illicit) >= {NFR_F1}", "value": obs["lightgbm"][1], "ci": out["single"]["lightgbm"]["f1_ci"],
                   "pass_point": bool(obs["lightgbm"][1] >= NFR_F1), "ci_low_above_threshold": bool(out["single"]["lightgbm"]["f1_ci"][0] >= NFR_F1),
                   "bootstrap_share_ge": float((boot["lightgbm"][:, 1] >= NFR_F1).mean()),
                   "seeds_mean_sd": ms([r["f1"] for r in seed_rows]), "seeds_passing": int(sum(r["f1"] >= NFR_F1 for r in seed_rows))},
        "NFR-02": {"requirement": f"PR-AUC(LightGBM) - PR-AUC(LR) >= {NFR_GAIN}", "value": obs["lightgbm"][0] - obs["lr"][0],
                   "ci": [float(np.percentile(gain_boot, 2.5)), float(np.percentile(gain_boot, 97.5))],
                   "pass_point": bool(obs["lightgbm"][0] - obs["lr"][0] >= NFR_GAIN), "ci_low_above_threshold": bool(np.percentile(gain_boot, 2.5) >= NFR_GAIN),
                   "bootstrap_share_ge": float((gain_boot >= NFR_GAIN).mean()),
                   "seeds_mean_sd": ms([r["gain_over_lr"] for r in seed_rows]), "seeds_passing": int(sum(r["gain_over_lr"] >= NFR_GAIN for r in seed_rows))},
    }
    jdump("exp_significance.json", out)

    fig, ax = plt.subplots(1, 3, figsize=(15, 4.6))
    pairs = list(out["pairs"])
    for a_, met, ttl in [(ax[0], "pr_auc", "Різниця PR-AUC (bootstrap за кроками)"), (ax[1], "f1", "Різниця F1 (bootstrap за кроками)")]:
        for i, pr in enumerate(pairs):
            r = out["pairs"][pr][met]
            a_.errorbar(r["diff"], i, xerr=[[r["diff"] - r["ci_low"]], [r["ci_high"] - r["diff"]]], fmt="o", capsize=5, color="k")
            a_.text(r["ci_high"] + .01, i, f"p={r['p_bootstrap']:.3f}", va="center", fontsize=9)
        a_.axvline(0, color="r", ls="--")
        if met == "pr_auc":
            a_.axvline(NFR_GAIN, color="g", ls=":", label="NFR-02: 0,15")
            a_.legend()
        a_.set_yticks(range(len(pairs)))
        a_.set_yticklabels([p.replace("lightgbm", "LGBM").replace("graphsage", "SAGE").replace("-", " − ").upper() for p in pairs])
        a_.set(title=ttl, xlabel="Різниця метрики (95 % ДІ)", ylabel="Пара моделей")
    sr = pd.DataFrame(seed_rows)
    ax[2].bar(sr.seed.astype(str), sr.f1, color="#54A24B")
    ax[2].axhline(NFR_F1, color="r", ls="--", label="NFR-01: 0,75")
    ax[2].legend()
    ax[2].set(title="LightGBM: F1 на тесті за 5 seed", xlabel="Seed", ylabel="F1 (illicit)", ylim=(0, 1))
    savefig(fig, "exp_significance.png")
    d1, d2 = out["pairs"]["lightgbm-lr"], out["pairs"]["lightgbm-graphsage"]
    n1, n2 = out["nfr"]["NFR-01"], out["nfr"]["NFR-02"]
    add_caption("exp1", "exp_significance.png",
                "Статистична значущість різниць між моделями на тесті: парні bootstrap-ДІ та p-значення для PR-AUC і F1 (кластерний bootstrap за кроками, 1000 перевибірок) та F1 LightGBM за 5 seed.",
                f"LightGBM проти LR: ΔPR-AUC={d1['pr_auc']['diff']:+.3f} (ДІ [{d1['pr_auc']['ci_low']:.3f}; {d1['pr_auc']['ci_high']:.3f}], p_bootstrap={d1['pr_auc']['p_bootstrap']:.3f}, p_перестановок={d1['pr_auc']['p_permutation_by_step']:.3f}), "
                f"ΔF1={d1['f1']['diff']:+.3f} (p_bootstrap={d1['f1']['p_bootstrap']:.3f}); тест Макнемара p={'< 1e-300' if d1['mcnemar']['p_value'] == 0 else format(d1['mcnemar']['p_value'], '.2g')} (дискордантні пари: {d1['mcnemar']['a_right_b_wrong']} проти {d1['mcnemar']['a_wrong_b_right']}). Мінімально досяжне p при 1000 bootstrap-вибірках становить близько 0,002. "
                f"LightGBM проти GraphSAGE: ΔPR-AUC={d2['pr_auc']['diff']:+.3f} (p_bootstrap={d2['pr_auc']['p_bootstrap']:.3f}), ΔF1={d2['f1']['diff']:+.3f} (p_bootstrap={d2['f1']['p_bootstrap']:.3f}, p_перестановок={d2['f1']['p_permutation_by_step']:.3f}). "
                f"NFR-02 (приріст PR-AUC над LR >= 0,15): {n2['value']:.3f}, ДІ [{n2['ci'][0]:.3f}; {n2['ci'][1]:.3f}], {'ВИКОНАНО' if n2['pass_point'] else 'НЕ ВИКОНАНО'}, "
                f"нижня межа ДІ {'вища' if n2['ci_low_above_threshold'] else 'нижча'} за поріг; 5 seed дали {fmt(*n2['seeds_mean_sd'])}. "
                f"NFR-01 (F1 >= 0,75): {n1['value']:.3f}, ДІ [{n1['ci'][0]:.3f}; {n1['ci'][1]:.3f}], {'ВИКОНАНО за точковою оцінкою' if n1['pass_point'] else 'НЕ ВИКОНАНО'}, "
                f"нижня межа ДІ {'вища' if n1['ci_low_above_threshold'] else 'нижча'} за поріг (частка bootstrap-вибірок з F1 >= 0,75: {n1['bootstrap_share_ge']:.2f}); 5 seed (поріг із валідації): {fmt(*n1['seeds_mean_sd'])}, {n1['seeds_passing']} з 5 досягли 0,75.")
    return out


# ============================ 2. robustness ============================

def sage_ctx():
    c = ctx()
    if "sage" not in c:
        c["sage"] = S.load_model("graphsage")
        c["adj"] = build_mean_adj(D.load_edges(), len(c["nodes"]))
    return c["sage"], c["adj"]


def exp2():
    c = ctx(); X, y, ti = c["X"], c["y"], c["test_idx"]
    booster = S.load_model("lightgbm")
    sage, adj = sage_ctx()
    thr = {m: c["reg"][m]["threshold"] for m in ["lightgbm", "graphsage"]}
    yt = y[ti]
    rows = []

    def rec(kind, model, level, rep, p):
        rows.append({"experiment": kind, "model": model, "level": level, "repeat": rep, **ev(yt, p, thr[model])})

    def run(kind, levels, make):
        for lv in levels:
            for rep in (SEEDS if lv else [0]):
                rng = np.random.RandomState(1000 + rep)
                Xl, Xs = make(lv, rng)
                rec(kind, "lightgbm", lv, rep, booster.predict(Xl[ti]))
                rec(kind, "graphsage", lv, rep, sage_proba(sage, torch.from_numpy(Xs), adj)[ti])

    def noise(lv, rng):
        Z = X + (lv * rng.randn(*X.shape)).astype(np.float32)
        return Z, Z

    def dropout(lv, rng):
        m = rng.rand(*X.shape) < lv
        Zl = X.copy(); Zl[m] = np.nan
        Zs = X.copy(); Zs[m] = 0.0
        return Zl, Zs

    run("noise", [0.0, 0.1, 0.3, 0.5], noise)
    print("exp2 noise done", flush=True)
    run("dropout", [0.0, 0.1, 0.3, 0.5], dropout)
    print("exp2 dropout done", flush=True)

    # label-flip noise in the training labels (LightGBM retrained)
    tr, va = c["masks"]["train"], c["masks"]["val"]
    for lv in [0.0, 0.05, 0.1, 0.2]:
        for rep in SEEDS:
            rng = np.random.RandomState(2000 + rep)
            ytr = y[tr].copy()
            if lv:
                f = rng.rand(len(ytr)) < lv
                ytr[f] = 1 - ytr[f]
            m = fit_lgbm(X[tr], ytr, rep)
            t = choose_threshold(y[va], m.predict_proba(X[va])[:, 1])[0]
            rows.append({"experiment": "labelflip", "model": "lightgbm", "level": lv, "repeat": rep,
                         **ev(yt, m.predict_proba(X[ti])[:, 1], t)})
    print("exp2 labelflip done", flush=True)

    # temporal windows: training on different 10-step windows, evaluation before / after step 43
    st_t = c["step"][ti]
    early, late = st_t <= 42, st_t >= 43
    wrows = []
    for w in [(1, 10), (10, 19), (20, 29), (1, 29)]:
        trw = c["masks"]["train"] & (c["step"] >= w[0]) & (c["step"] <= w[1])
        for rep in SEEDS:
            m = fit_lgbm(X[trw], y[trw], rep)
            t = choose_threshold(y[va], m.predict_proba(X[va])[:, 1])[0]
            p = m.predict_proba(X[ti])[:, 1]
            for nm, sel in [("35-42", early), ("43-49", late)]:
                wrows.append({"window": f"{w[0]}-{w[1]}", "eval_steps": nm, "repeat": rep, "n_train": int(trw.sum()), **ev(yt[sel], p[sel], t)})
    print("exp2 windows done", flush=True)
    df = pd.DataFrame(rows)
    dw = pd.DataFrame(wrows)
    df.to_csv(C.RESULTS_DIR / "exp_robustness.csv", index=False)
    dw.to_csv(C.RESULTS_DIR / "exp_temporal_windows.csv", index=False)
    summ = df.groupby(["experiment", "model", "level"])[["f1", "pr_auc", "precision", "recall"]].agg(["mean", "std"])
    summ.columns = ["_".join(k) for k in summ.columns]
    wsum = dw.groupby(["window", "eval_steps"])[["f1", "pr_auc"]].agg(["mean", "std"])
    wsum.columns = ["_".join(k) for k in wsum.columns]
    jdump("exp_robustness.json", {"summary": summ.reset_index().to_dict("records"), "windows": wsum.reset_index().to_dict("records")})

    fig, ax = plt.subplots(2, 2, figsize=(12, 8.5))
    for a, kind, ttl, xl in [(ax[0, 0], "noise", "Гауссів шум в ознаках", "σ шуму (в одиницях std ознаки)"),
                             (ax[0, 1], "dropout", "Випадкові пропуски ознак", "Частка ознак, обнулених/пропущених")]:
        for mname in ["lightgbm", "graphsage"]:
            g = df[(df.experiment == kind) & (df.model == mname)].groupby("level").f1.agg(["mean", "std"]).fillna(0)
            a.errorbar(g.index, g["mean"], yerr=g["std"], marker="o", capsize=4, color=COL[mname], label=LAB[mname])
        a.set(title=ttl + " (тест)", xlabel=xl, ylabel="F1 (illicit), середнє ± std за 5 повторів")
        a.legend()
    g = df[df.experiment == "labelflip"].groupby("level")[["f1", "pr_auc"]].agg(["mean", "std"])
    for met, col in [("f1", "#54A24B"), ("pr_auc", "#F58518")]:
        ax[1, 0].errorbar(g.index, g[(met, "mean")], yerr=g[(met, "std")], marker="o", capsize=4, color=col, label="F1" if met == "f1" else "PR-AUC")
    ax[1, 0].set(title="Шум міток у train (LightGBM перенавчено)", xlabel="Частка інвертованих міток", ylabel="Метрика на тесті, середнє ± std")
    ax[1, 0].legend()
    wins = ["1-10", "10-19", "20-29", "1-29"]
    wd = 0.38
    for i, (nm, col) in enumerate([("35-42", "#4C78A8"), ("43-49", "#E45756")]):
        g = dw[dw.eval_steps == nm].groupby("window").f1.agg(["mean", "std"]).reindex(wins)
        ax[1, 1].bar(np.arange(4) + (i - .5) * wd, g["mean"], wd, yerr=g["std"], capsize=3, color=col, label=f"оцінка на кроках {nm}")
    ax[1, 1].set_xticks(range(4))
    ax[1, 1].set_xticklabels(wins)
    ax[1, 1].legend()
    ax[1, 1].set(title="Часовий зсув: навчання на різних вікнах кроків", xlabel="Вікно навчання (кроки)", ylabel="F1 (illicit), середнє ± std")
    savefig(fig, "exp_robustness.png")

    def at(kind, m, lv, col="f1"):
        g = df[(df.experiment == kind) & (df.model == m) & (np.isclose(df.level, lv))][col]
        return g.mean(), g.std()
    wf = dw.groupby(["window", "eval_steps"]).f1.mean()
    lf = lambda lv: f"{at('labelflip','lightgbm',lv)[0]:.3f}±{at('labelflip','lightgbm',lv)[1]:.3f}"
    add_caption("exp2", "exp_robustness.png",
                "Стійкість до спотворень на тесті: шум в ознаках, пропуски ознак (для GraphSAGE пропуск замінено нулем після стандартизації, для LightGBM це NaN), шум міток у навчальній вибірці та навчання на різних вікнах кроків. Показано середнє ± std за 5 повторів.",
                f"Шум σ=0,1/0,3/0,5: F1 LightGBM {at('noise','lightgbm',0.1)[0]:.3f}/{at('noise','lightgbm',0.3)[0]:.3f}/{at('noise','lightgbm',0.5)[0]:.3f} (без шуму {at('noise','lightgbm',0.0)[0]:.3f}), GraphSAGE {at('noise','graphsage',0.1)[0]:.3f}/{at('noise','graphsage',0.3)[0]:.3f}/{at('noise','graphsage',0.5)[0]:.3f} (без шуму {at('noise','graphsage',0.0)[0]:.3f}). "
                f"За σ=0,1 recall LightGBM падає до {at('noise','lightgbm',0.1,'recall')[0]:.3f} (precision {at('noise','lightgbm',0.1,'precision')[0]:.3f}, PR-AUC {at('noise','lightgbm',0.1,'pr_auc')[0]:.3f} проти {at('noise','lightgbm',0.0,'pr_auc')[0]:.3f}), тобто при фіксованому порозі модель перестає виявляти шахрайські транзакції; GraphSAGE при σ=0,1 має recall {at('noise','graphsage',0.1,'recall')[0]:.3f}. "
                f"Пропуски 10/30/50 %: LightGBM {at('dropout','lightgbm',0.1)[0]:.3f}/{at('dropout','lightgbm',0.3)[0]:.3f}/{at('dropout','lightgbm',0.5)[0]:.3f}, GraphSAGE {at('dropout','graphsage',0.1)[0]:.3f}/{at('dropout','graphsage',0.3)[0]:.3f}/{at('dropout','graphsage',0.5)[0]:.3f}. "
                f"Інвертовані мітки 0/5/10/20 %: F1 LightGBM {lf(0.0)} / {lf(0.05)} / {lf(0.1)} / {lf(0.2)}. "
                f"Вікна навчання (F1 на кроках 35-42 / 43-49): 1-10: {wf['1-10','35-42']:.3f}/{wf['1-10','43-49']:.3f}; 10-19: {wf['10-19','35-42']:.3f}/{wf['10-19','43-49']:.3f}; 20-29: {wf['20-29','35-42']:.3f}/{wf['20-29','43-49']:.3f}; 1-29: {wf['1-29','35-42']:.3f}/{wf['1-29','43-49']:.3f}.")
    return summ


# ============================ 3. learning curve vs data size ============================

def exp3():
    c = ctx(); X, y, st = c["X"], c["y"], c["step"]
    tr, va, te = c["masks"]["train"], c["masks"]["val"], c["masks"]["test"]
    bestC = float(pd.read_csv(C.RESULTS_DIR / "hparam_lr.csv").sort_values("val_pr_auc").iloc[-1]["C"])
    rows = []
    for frac in [0.1, 0.25, 0.5, 0.75, 1.0]:
        for rep in SEEDS:
            rng = np.random.RandomState(3000 + rep * 7 + int(frac * 100))
            for _ in range(30):
                sel = rng.choice(np.arange(1, 30), max(2, int(round(frac * 29))), replace=False) if frac < 1 else np.arange(1, 30)
                m = tr & np.isin(st, sel)
                if (y[m] == 1).sum() >= 10 and (y[m] == 0).sum() >= 10:
                    break
            for name in ["lightgbm", "lr"]:
                if name == "lightgbm":
                    mdl = fit_lgbm(X[m], y[m], rep)
                else:
                    mdl = LogisticRegression(C=bestC, class_weight="balanced", max_iter=3000, random_state=rep).fit(X[m], y[m])
                t = choose_threshold(y[va], mdl.predict_proba(X[va])[:, 1])[0]
                rows.append({"fraction": frac, "repeat": rep, "model": name, "n_steps": int(len(sel)), "n_train": int(m.sum()),
                             "n_illicit": int((y[m] == 1).sum()), **ev(y[te], mdl.predict_proba(X[te])[:, 1], t)})
        print("exp3 frac", frac, flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(C.RESULTS_DIR / "exp_learning_size.csv", index=False)
    g = df.groupby(["model", "fraction"])[["f1", "pr_auc", "n_train"]].agg(["mean", "std"])
    g.columns = ["_".join(k) for k in g.columns]
    jdump("exp_learning_size.json", g.reset_index().to_dict("records"))
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.6))
    for a, met, nm in [(ax[0], "pr_auc", "PR-AUC"), (ax[1], "f1", "F1 (illicit)")]:
        for m in ["lightgbm", "lr"]:
            gg = df[df.model == m].groupby("fraction")[met].agg(["mean", "std"])
            a.errorbar(gg.index * 100, gg["mean"], yerr=gg["std"], marker="o", capsize=4, color=COL[m], label=LAB[m])
        a.set(title=f"{nm} на тесті залежно від обсягу навчальних даних", xlabel="Частка кроків train (випадкові блоки кроків), %", ylabel=f"{nm}, середнє ± std (5 повторів)")
        a.legend()
    savefig(fig, "exp_learning_size.png")
    lg = df[df.model == "lightgbm"].groupby("fraction")[["pr_auc", "f1"]].agg(["mean", "std"])
    lr_ = df[df.model == "lr"].groupby("fraction")[["pr_auc", "f1"]].agg(["mean", "std"])
    F = [0.1, 0.25, 0.5, 0.75, 1.0]
    add_caption("exp3", "exp_learning_size.png",
                "Крива залежності якості від обсягу навчальних даних: навчання на 10/25/50/75/100 % кроків train (випадкові блоки кроків, 5 повторів), метрики на тесті; поріг обирається на валідації.",
                "PR-AUC LightGBM за 10/25/50/75/100 %: " + " / ".join(f"{lg[('pr_auc','mean')][f]:.3f}±{lg[('pr_auc','std')][f]:.3f}" for f in F)
                + "; F1: " + " / ".join(f"{lg[('f1','mean')][f]:.3f}" for f in F)
                + ". PR-AUC LR: " + " / ".join(f"{lr_[('pr_auc','mean')][f]:.3f}±{lr_[('pr_auc','std')][f]:.3f}" for f in F)
                + f". Перехід від 50 % до 100 % змінює PR-AUC LightGBM на {lg[('pr_auc','mean')][1.0] - lg[('pr_auc','mean')][0.5]:+.3f} (std на 50 %: {lg[('pr_auc','std')][0.5]:.3f}), "
                  f"від 75 % до 100 %: {lg[('pr_auc','mean')][1.0] - lg[('pr_auc','mean')][0.75]:+.3f}.")
    return g


# ============================ 4. evasion attacks ============================

def top_features(model, k):
    return np.argsort(-model.booster_.feature_importance("gain"))[:k]


def static_attack(X, feats, eps, direction):
    """Shifts the given features by eps std units towards the licit class mean."""
    Xa = X.copy()
    Xa[:, feats] += eps * direction[feats]
    return Xa


def adaptive_attack(pred, X, feats, eps, checkpoints=None):
    """Greedy black-box coordinate attack: for every feature (in the given order) pick the shift
    +eps / -eps / 0 that lowers the score the most. Returns the attacked matrix, or a dict
    {k: matrix} when checkpoints (numbers of attacked features) are given."""
    Xa = X.copy()
    cur = pred(Xa)
    snaps = {}
    for n, j in enumerate(feats, 1):
        up, dn = Xa.copy(), Xa.copy()
        up[:, j] += eps
        dn[:, j] -= eps
        pu, pdn = pred(up), pred(dn)
        use_up, use_dn = (pu < cur) & (pu <= pdn), (pdn < cur) & (pdn < pu)
        Xa[use_up, j] += eps
        Xa[use_dn, j] -= eps
        cur = np.where(use_up, pu, np.where(use_dn, pdn, cur))
        if checkpoints and n in checkpoints:
            snaps[n] = Xa.copy()
    return snaps if checkpoints else Xa


def exp4():
    c = ctx(); X, y = c["X"], c["y"]
    tr, va, te = c["masks"]["train"], c["masks"]["val"], c["masks"]["test"]
    lo, hi = np.percentile(X[tr], 0.5, axis=0), np.percentile(X[tr], 99.5, axis=0)
    direction = np.sign(X[tr & (y == 0)].mean(0) - X[tr & (y == 1)].mean(0))
    KS, EPS = [5, 10, 20], [0.5, 1.0, 2.0]
    clip = lambda Z: np.clip(Z, lo, hi)
    rows = []
    rng0 = np.random.RandomState(7)
    for seed in SEEDS:
        base = fit_lgbm(X[tr], y[tr], seed)
        # adversarial augmentation: adaptive copies of training illicit nodes (k=10) at 3 budgets
        ill = np.where(tr & (y == 1))[0]
        f10 = top_features(base, 10)
        aug = [adaptive_attack(lambda Z: base.predict_proba(Z)[:, 1], X[ill], f10, e) for e in EPS]
        Xa = np.vstack([X[tr]] + aug)
        ya = np.concatenate([y[tr]] + [y[ill]] * len(EPS))
        adv = fit_lgbm(Xa, ya, seed)
        arms = {"base": (base, lambda Z: Z), "clip": (base, clip), "advtrain": (adv, lambda Z: Z)}
        for arm, (m, pre) in arms.items():
            f = lambda Z, m=m, pre=pre: m.predict_proba(pre(Z))[:, 1]
            thr = choose_threshold(y[va], f(X[va]))[0]
            clean = ev(y[te], f(X[te]), thr)
            det = np.where(te & (y == 1))[0]
            det = det[f(X[det]) >= thr]
            feats = top_features(m, max(KS))
            snaps = {e: adaptive_attack(f, X[det], feats, e, checkpoints=KS) for e in EPS}
            for k in KS:
                for e in EPS:
                    rf = rng0.choice(X.shape[1], k, replace=False)
                    sg = rng0.choice([-1.0, 1.0], k)
                    Xr = X[det].copy()
                    Xr[:, rf] += e * sg
                    rows.append({"seed": seed, "arm": arm, "k": k, "eps": e,
                                 "evasion_adaptive": float((f(snaps[e][k]) < thr).mean()),
                                 "evasion_static": float((f(static_attack(X[det], feats[:k], e, direction)) < thr).mean()),
                                 "evasion_random": float((f(Xr) < thr).mean()), "n_detected": int(len(det)),
                                 "clean_f1": clean["f1"], "clean_pr_auc": clean["pr_auc"]})
        print("exp4 seed", seed, flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(C.RESULTS_DIR / "exp_adversarial.csv", index=False)
    g = df.groupby(["arm", "k", "eps"])[["evasion_adaptive", "evasion_static", "evasion_random", "clean_f1", "clean_pr_auc"]].agg(["mean", "std"])
    g.columns = ["_".join(k) for k in g.columns]
    jdump("exp_adversarial.json", g.reset_index().to_dict("records"))
    fig, ax = plt.subplots(1, 3, figsize=(16, 4.8))
    cl = {"base": "#4C78A8", "clip": "#F58518", "advtrain": "#54A24B"}
    nm = {"base": "без захисту", "clip": "обрізання ознак", "advtrain": "адверсарне донавчання"}
    gg = df[df.arm == "base"]
    for k, ls in zip(KS, ["-", "--", ":"]):
        for att, a_, ttl in [("evasion_adaptive", ax[0], "Адаптивна атака (чорна скринька)"), ("evasion_static", ax[1], "Статична атака (зсув до легального класу)")]:
            x = gg[gg.k == k].groupby("eps")[att].agg(["mean", "std"])
            a_.errorbar(x.index, x["mean"], yerr=x["std"], marker="o", capsize=3, ls=ls, color="#4C78A8", label=f"k={k}")
            a_.set(title=ttl + ", LightGBM", xlabel="Бюджет ε (одиниці std на ознаку)", ylabel="Частка ухилень від виявлення")
    xr = gg.groupby(["k", "eps"]).evasion_random.mean()
    ax[0].plot(EPS, [xr[(10, e)] for e in EPS], ls="-", color="gray", alpha=.7, label="випадкове збурення, k=10")
    ax[0].legend(fontsize=8)
    ax[1].legend(fontsize=8)
    sub = df[(df.k == 10) & (df.eps == 1.0)]
    bw = 0.25
    for i, arm in enumerate(["base", "clip", "advtrain"]):
        s = sub[sub.arm == arm]
        ax[2].bar(np.arange(2) + (i - 1) * bw, [s.evasion_adaptive.mean(), s.clean_f1.mean()], bw,
                  yerr=[s.evasion_adaptive.std(), s.clean_f1.std()], capsize=3, color=cl[arm], label=nm[arm])
    ax[2].set_xticks(range(2))
    ax[2].set_xticklabels(["ухилення (адаптивна, k=10, ε=1)", "F1 без атаки"])
    ax[2].legend(fontsize=8)
    ax[2].set(title="Захист: ухилення та вплив на якість (5 seed)", xlabel="Показник", ylabel="Значення")
    savefig(fig, "exp_adversarial.png")
    q = lambda arm, k, e, col="evasion_adaptive": g.loc[(arm, k, e), col + "_mean"]
    add_caption("exp4", "exp_adversarial.png",
                "Атаки ухилення на LightGBM: частка виявлених шахрайських тестових транзакцій, що перестали бути виявленими, залежно від бюджету (k змінених ознак, зсув до ε std), для адаптивної та статичної атак; праворуч: захист (обрізання ознак за 0,5-99,5 перцентилями train та адверсарне донавчання). 5 seed.",
                f"Без захисту адаптивна атака при k=5/10/20 і ε=1 ухиляє {q('base',5,1.0):.2f}/{q('base',10,1.0):.2f}/{q('base',20,1.0):.2f} виявлених транзакцій, при ε=2: {q('base',5,2.0):.2f}/{q('base',10,2.0):.2f}/{q('base',20,2.0):.2f}; "
                f"статична атака (k=10, ε=1) {q('base',10,1.0,'evasion_static'):.2f}, випадкове збурення тих самих розмірів {q('base',10,1.0,'evasion_random'):.2f}. "
                f"Обрізання ознак: ухилення (k=10, ε=1) {q('clip',10,1.0):.2f}, F1 без атаки {g.loc[('clip',10,1.0),'clean_f1_mean']:.3f} проти {g.loc[('base',10,1.0),'clean_f1_mean']:.3f}. "
                f"Адверсарне донавчання: ухилення {q('advtrain',10,1.0):.2f} (k=10, ε=1), {q('advtrain',20,2.0):.2f} (k=20, ε=2, бюджет поза навчальним), F1 без атаки {g.loc[('advtrain',10,1.0),'clean_f1_mean']:.3f}±{g.loc[('advtrain',10,1.0),'clean_f1_std']:.3f}.")
    return g


# ============================ 5. versions and drift ============================

def exp5():
    import lightgbm as lgb
    c = ctx(); X, y, raw = c["X"], c["y"], c["raw"]
    tr, va, te = c["masks"]["train"], c["masks"]["val"], c["masks"]["test"]
    st_te = c["step"][te]
    yt = y[te]
    reg1 = c["reg"]["lightgbm"]
    v1 = {"version": "v1", "name": "lightgbm", "file": reg1["file"], "sha256": reg1["sha256"], "scaler_file": reg1["scaler_file"],
          "scaler_sha256": reg1["scaler_sha256"], "threshold": reg1["threshold"], "trained_at": reg1["trained_at"], "seed": reg1["seed"],
          "train_steps": [1, 29], "n_train": int(tr.sum()), "eval_steps": [35, 49], "f1_eval": reg1["f1_test"], "f1_bp": reg1["f1_bp"], "metrics": None}
    V.VERSIONS_JSON.write_text(json.dumps([v1], indent=2), encoding="utf-8")
    v2 = V.retrain(34, seed=C.SEED, tag="v2", register=True)
    b1 = S.load_model("lightgbm")
    sc1 = joblib.load(C.ML_DIR / reg1["scaler_file"])
    b2 = lgb.Booster(model_file=str(C.ML_DIR / v2["file"]))
    sc2 = joblib.load(C.ML_DIR / v2["scaler_file"])
    p1 = b1.predict(sc1.transform(raw[te]))
    p2 = b2.predict(sc2.transform(raw[te]))
    ust = np.arange(35, 50)
    mem = {s: np.where(st_te == s)[0] for s in ust}
    rng = np.random.RandomState(C.SEED)
    draws = rng.randint(0, 15, (1000, 15))
    bt = []
    for d in draws:
        idx = np.concatenate([mem[ust[i]] for i in d])
        a, b = ev(yt[idx], p1[idx], v1["threshold"]), ev(yt[idx], p2[idx], v2["threshold"])
        bt.append([a["f1"], b["f1"], a["pr_auc"], b["pr_auc"]])
    bt = np.array(bt)
    comp = {"v1": ev(yt, p1, v1["threshold"]), "v2": ev(yt, p2, v2["threshold"]),
            "v1_by_period": {n: ev(yt[s], p1[s], v1["threshold"]) for n, s in [("35-42", st_te <= 42), ("43-49", st_te >= 43)]},
            "v2_by_period": {n: ev(yt[s], p2[s], v2["threshold"]) for n, s in [("35-42", st_te <= 42), ("43-49", st_te >= 43)]},
            "diff_f1": {"mean": float((bt[:, 1] - bt[:, 0]).mean()), "ci": np.percentile(bt[:, 1] - bt[:, 0], [2.5, 97.5]).tolist()},
            "diff_pr_auc": {"mean": float((bt[:, 3] - bt[:, 2]).mean()), "ci": np.percentile(bt[:, 3] - bt[:, 2], [2.5, 97.5]).tolist()}}
    srows = []
    for s in SEEDS:
        m1 = fit_lgbm(X[tr], y[tr], s)
        t1 = choose_threshold(y[va], m1.predict_proba(X[va])[:, 1])[0]
        e1 = ev(yt, m1.predict_proba(X[te])[:, 1], t1)
        r2 = V.retrain(34, seed=s, tag=f"seed{s}", register=False, out_dir=C.CACHE_DIR / "versions_tmp")
        srows.append({"seed": s, "v1_f1": e1["f1"], "v1_pr_auc": e1["pr_auc"], "v2_f1": r2["metrics"]["f1"], "v2_pr_auc": r2["metrics"]["pr_auc"]})
    sd = pd.DataFrame(srows)
    comp["seeds"] = srows
    reg = json.loads(V.VERSIONS_JSON.read_text(encoding="utf-8"))
    for e in reg:
        if e["version"] == "v2":
            e["f1_eval"] = comp["v2"]["f1"]
            e["f1_bp"] = int(round(comp["v2"]["f1"] * 10000))
            e["metrics"] = comp["v2"]
        if e["version"] == "v1":
            e["metrics"] = comp["v1"]
    V.VERSIONS_JSON.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
    jdump("exp_versions.json", comp)
    print("exp5 versions done", flush=True)

    # drift: PSI with 5 random 80 % reference subsamples, KS from the full report
    t0 = time.time()
    rep = V.drift_report((1, 29), list(range(2, 50)))
    st_all = c["step"]
    ref_rows = np.where((st_all >= 1) & (st_all <= 29))[0]
    psi_runs = []
    for s in SEEDS:
        r = np.random.RandomState(s)
        sub = r.choice(ref_rows, int(.8 * len(ref_rows)), replace=False)
        psi_runs.append([np.mean([V.psi(raw[sub, j], raw[st_all == step][:, j]) > 0.25 for j in range(raw.shape[1])]) for step in range(2, 50)])
    psi_runs = np.array(psi_runs)
    rep["share_psi_mean"] = psi_runs.mean(0)
    rep["share_psi_std"] = psi_runs.std(0)
    rep.to_csv(C.RESULTS_DIR / "exp_drift.csv", index=False)
    ref_part = rep[rep.step <= 29]
    mid = rep[(rep.step >= 30) & (rep.step <= 42)]
    late = rep[rep.step >= 43]
    drift_sum = {"share_thr": 0.2, "psi_thr": 0.25, "alert_rate_reference_steps_2_29": float(ref_part.alert.mean()),
                 "alert_rate_steps_30_49": float(rep[rep.step >= 30].alert.mean()), "alert_rate_30_42": float(mid.alert.mean()),
                 "alert_rate_43_49": float(late.alert.mean()), "mean_share_psi_ref": float(ref_part.share_psi.mean()),
                 "mean_share_psi_30_42": float(mid.share_psi.mean()), "mean_share_psi_43_49": float(late.share_psi.mean()),
                 "time_s": time.time() - t0,
                 "top_features_after_43": late.top_features.str.split(",").explode().value_counts().head(3).to_dict()}
    jdump("exp_drift.json", drift_sum)

    fig, ax = plt.subplots(1, 3, figsize=(17, 4.8))
    bw = .35
    for i, (nm, col) in enumerate([("v1", "#4C78A8"), ("v2", "#54A24B")]):
        ax[0].bar(np.arange(2) + (i - .5) * bw, [sd[f"{nm}_f1"].mean(), sd[f"{nm}_pr_auc"].mean()], bw,
                  yerr=[sd[f"{nm}_f1"].std(), sd[f"{nm}_pr_auc"].std()], capsize=4, color=col,
                  label={"v1": "v1 (кроки 1-29)", "v2": "v2 (кроки 1-34)"}[nm])
    ax[0].set_xticks(range(2))
    ax[0].set_xticklabels(["F1", "PR-AUC"])
    ax[0].legend()
    ax[0].set(title="Версії LightGBM на тесті (5 seed)", xlabel="Метрика", ylabel="Значення, середнє ± std")
    ax[1].plot(rep.step, rep.share_psi, "o-", color="#E45756", label="частка ознак з PSI > 0,25")
    ax[1].fill_between(rep.step, rep.share_psi_mean - rep.share_psi_std, rep.share_psi_mean + rep.share_psi_std, alpha=.3, color="#E45756", label="±std за 5 піввибірками еталона")
    ax[1].plot(rep.step, rep.share_ks, "s--", ms=3, color="gray", label="частка ознак за KS (p<0,01, D>0,2)")
    ax[1].axhline(0.2, color="k", ls=":", label="поріг тривоги 0,2")
    ax[1].axvline(29.5, color="b", ls="--")
    ax[1].axvline(42.5, color="r", ls="--")
    al = rep[rep.alert]
    ax[1].plot(al.step, al.share_psi, "k^", ms=8, label="тривога")
    ax[1].set(title="Детектор дрейфу відносно кроків 1-29", xlabel="Крок часу (синя лінія: кінець train, червона: крок 43)", ylabel="Частка дрейфуючих ознак")
    ax[1].legend(fontsize=7)
    ax[2].bar(["кроки 2-29\n(еталон)", "кроки 30-42", "кроки 43-49"], [drift_sum["mean_share_psi_ref"], drift_sum["mean_share_psi_30_42"], drift_sum["mean_share_psi_43_49"]], color=["#4C78A8", "#F58518", "#E45756"])
    ax[2].set(title="Середня частка дрейфуючих ознак (PSI)", xlabel="Період", ylabel="Частка ознак з PSI > 0,25")
    savefig(fig, "exp_versions_drift.png")
    d = comp
    add_caption("exp5", "exp_versions_drift.png",
                "Версії моделі та дрейф: (ліворуч) LightGBM v1 (кроки 1-29) проти v2 (перенавчена на кроках 1-34), 5 seed; (посередині) частка ознак із PSI > 0,25 та за KS по кроках відносно кроків 1-29, трикутники: тривоги за порогом 0,2; (праворуч) середні частки за періодами.",
                f"Тест 35-49 (seed 42): v1 F1={d['v1']['f1']:.3f}, PR-AUC={d['v1']['pr_auc']:.3f}; v2 F1={d['v2']['f1']:.3f}, PR-AUC={d['v2']['pr_auc']:.3f}; різниця F1 v2-v1 {d['diff_f1']['mean']:+.3f} (ДІ [{d['diff_f1']['ci'][0]:.3f}; {d['diff_f1']['ci'][1]:.3f}]), PR-AUC {d['diff_pr_auc']['mean']:+.3f} (ДІ [{d['diff_pr_auc']['ci'][0]:.3f}; {d['diff_pr_auc']['ci'][1]:.3f}]). "
                f"За 5 seed: F1 v1 {fmt(sd.v1_f1.mean(), sd.v1_f1.std())}, v2 {fmt(sd.v2_f1.mean(), sd.v2_f1.std())}; PR-AUC v1 {fmt(sd.v1_pr_auc.mean(), sd.v1_pr_auc.std())}, v2 {fmt(sd.v2_pr_auc.mean(), sd.v2_pr_auc.std())}. "
                f"Детектор дрейфу: тривога на {drift_sum['alert_rate_reference_steps_2_29']:.0%} кроків еталонного вікна (хибні тривоги, оцінка зміщена, бо крок входить в еталон), {drift_sum['alert_rate_30_42']:.0%} кроків 30-42 і {drift_sum['alert_rate_43_49']:.0%} кроків 43-49; "
                f"середня частка дрейфуючих ознак {drift_sum['mean_share_psi_ref']:.3f} / {drift_sum['mean_share_psi_30_42']:.3f} / {drift_sum['mean_share_psi_43_49']:.3f}. Найчастіші ознаки з найбільшим PSI на кроках після 43: {', '.join(drift_sum['top_features_after_43'])}.")
    return comp


# ============================ 6. threshold study ============================

def exp6():
    c = ctx(); sc = c["sc"]; y, steps = sc["y"], sc["steps"]
    ust = np.arange(35, 50)
    members = {s: np.where(steps == s)[0] for s in ust}
    nodes_step = c["step"]
    grid = np.round(np.arange(0.05, 1.0, 0.05), 2)
    table, series = [], {}
    rng = np.random.RandomState(C.SEED)
    draws = rng.randint(0, 15, (200, 15))
    for m in ["lightgbm", "graphsage", "lr"]:
        pall = S.predict_all(m)
        pl = sc[m]
        cases = {t: np.array([(pall[nodes_step == s] >= t).sum() for s in ust]) for t in grid}
        fl = {t: np.array([(pl[members[s]] >= t).sum() for s in ust]) for t in grid}
        for t in grid:
            curve = []
            for d in draws:
                idx = np.concatenate([members[ust[i]] for i in d])
                mm = ev(y[idx], pl[idx], t) if (pl[idx] >= t).any() else {"f1": 0.0, "precision": 1.0, "recall": 0.0}
                curve.append([mm["precision"], mm["recall"], mm["f1"]])
            curve = np.array(curve)
            mt = ev(y, pl, t) if (pl >= t).any() else {"f1": 0.0, "precision": float("nan"), "recall": 0.0}
            table.append({"model": m, "threshold": float(t), "precision": mt["precision"], "recall": mt["recall"], "f1": mt["f1"],
                          "f1_ci_low": float(np.percentile(curve[:, 2], 2.5)), "f1_ci_high": float(np.percentile(curve[:, 2], 97.5)),
                          "precision_ci_low": float(np.percentile(curve[:, 0], 2.5)), "precision_ci_high": float(np.percentile(curve[:, 0], 97.5)),
                          "recall_ci_low": float(np.percentile(curve[:, 1], 2.5)), "recall_ci_high": float(np.percentile(curve[:, 1], 97.5)),
                          "cases_per_step_mean": float(cases[t].mean()), "cases_per_step_std": float(cases[t].std()),
                          "cases_per_step_median": float(np.median(cases[t])), "cases_per_step_p95": float(np.percentile(cases[t], 95)),
                          "cases_per_step_max": int(cases[t].max()), "labelled_flagged_per_step_mean": float(fl[t].mean())})
        series[m] = {float(t): cases[t].tolist() for t in grid}
    df = pd.DataFrame(table)
    df.to_csv(C.RESULTS_DIR / "exp_threshold.csv", index=False)
    jdump("exp_threshold.json", {"cases_per_step": series, "steps": ust.tolist(), "step_sizes": [int((nodes_step == s).sum()) for s in ust]})
    fig, ax = plt.subplots(1, 3, figsize=(17, 4.8))
    for m in ["lightgbm", "graphsage", "lr"]:
        d = df[df.model == m]
        ax[0].plot(d.threshold, d.precision, "-", color=COL[m], label=f"{LAB[m]}: precision")
        ax[0].plot(d.threshold, d.recall, "--", color=COL[m], label=f"{LAB[m]}: recall")
        ax[1].plot(d.threshold, d.f1, color=COL[m], label=LAB[m])
        ax[1].fill_between(d.threshold, d.f1_ci_low, d.f1_ci_high, color=COL[m], alpha=.2)
    ax[0].set(title="Precision і recall залежно від порогу (тест)", xlabel="Поріг", ylabel="Значення")
    ax[0].legend(fontsize=7)
    ax[1].set(title="F1 залежно від порогу (смуга: 95 % ДІ bootstrap за кроками)", xlabel="Поріг", ylabel="F1 (illicit)")
    ax[1].legend()
    ths = [0.5, 0.6, 0.7, 0.8, 0.9, 0.95]
    ax[2].boxplot([series["lightgbm"][t] for t in ths], tick_labels=[str(t) for t in ths])
    ax[2].set_yscale("symlog")
    ax[2].set(title="LightGBM: кейсів на крок (усі вузли кроку, 15 кроків)", xlabel="Поріг", ylabel="Кейсів на крок (лог. шкала)")
    savefig(fig, "exp_threshold.png")
    g = lambda m, t, col: df[(df.model == m) & (np.isclose(df.threshold, t))][col].iloc[0]
    T5 = [0.5, 0.7, 0.8, 0.9, 0.95]
    add_caption("exp6", "exp_threshold.png",
                "Дослідження порогу: precision, recall та F1 на тесті залежно від порогу для трьох моделей; кількість кейсів для аналітиків на один крок (усі вузли кроку, і розмічені, і ні) для LightGBM на порогах 0,5-0,95.",
                "LightGBM, поріг 0,5/0,7/0,8/0,9/0,95: precision " + "/".join(f"{g('lightgbm', t, 'precision'):.2f}" for t in T5)
                + ", recall " + "/".join(f"{g('lightgbm', t, 'recall'):.2f}" for t in T5)
                + ". Кейсів на крок (середнє / 95-й перцентиль / максимум): " + "; ".join(f"поріг {t}: {g('lightgbm', t, 'cases_per_step_mean'):.0f} / {g('lightgbm', t, 'cases_per_step_p95'):.0f} / {g('lightgbm', t, 'cases_per_step_max'):.0f}" for t in T5)
                + f". Робочий поріг LightGBM 0,795 лежить між 0,75 (p95 кейсів {g('lightgbm', 0.75, 'cases_per_step_p95'):.0f}) і 0,8 (p95 {g('lightgbm', 0.8, 'cases_per_step_p95'):.0f}, максимум {g('lightgbm', 0.8, 'cases_per_step_max'):.0f}); це орієнтир для MAX_CASES_PER_STEP.")
    return df


# ============================ 7. timing ============================

def exp7():
    c = ctx(); st = c["step"]
    sizes = pd.Series(st).value_counts().sort_index()
    big, med = int(sizes.idxmax()), int(sizes.index[np.argsort(sizes.values)[len(sizes) // 2]])
    rows = []
    for m in ["lr", "lightgbm", "graphsage"]:
        S._load.cache_clear(); S._context.cache_clear(); S._scaler.cache_clear()
        t = time.perf_counter()
        S.score_step(med, m)
        cold = time.perf_counter() - t
        every = []
        for s in sizes.index:
            t = time.perf_counter()
            S.score_step(int(s), m)
            every.append(time.perf_counter() - t)
        for label, s in [("найбільший", big), ("медіанний", med)]:
            ts = []
            for _ in range(5):
                t = time.perf_counter()
                S.score_step(s, m)
                ts.append(time.perf_counter() - t)
            rows.append({"model": m, "step_kind": label, "step": s, "nodes": int(sizes[s]), "mean_s": float(np.mean(ts)), "std_s": float(np.std(ts)),
                         "min_s": float(np.min(ts)), "max_s": float(np.max(ts)), "cold_start_s": cold,
                         "max_over_all_49_steps_s": float(np.max(every)), "mean_over_all_49_steps_s": float(np.mean(every))})
        print("exp7", m, rows[-1], flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(C.RESULTS_DIR / "exp_timing.csv", index=False)
    nfr = {}
    for m in ["lr", "lightgbm", "graphsage"]:
        d = df[df.model == m]
        worst = float(max(d.max_over_all_49_steps_s.max(), d.cold_start_s.max()))
        nfr[m] = {"pass": bool(worst <= NFR_SEC), "worst_s": worst}
    jdump("exp_timing.json", {"rows": rows, "NFR-03": {"requirement": f"scoring of one step <= {NFR_SEC} s", "result": nfr}, "largest_step": big, "median_step": med})
    fig, ax = plt.subplots(figsize=(8, 4.8))
    w = .25
    for i, m in enumerate(["lr", "lightgbm", "graphsage"]):
        d = df[df.model == m].set_index("step_kind").reindex(["медіанний", "найбільший"])
        ax.bar(np.arange(2) + (i - 1) * w, d.mean_s, w, yerr=d.std_s, capsize=3, color=COL[m], label=LAB[m])
        ax.plot(np.arange(2) + (i - 1) * w, [d.cold_start_s.iloc[0]] * 2, "k_", ms=8)
    ax.axhline(NFR_SEC, color="r", ls="--", label="NFR-03: 10 с")
    ax.set_yscale("log")
    ax.legend(fontsize=8)
    ax.set_xticks(range(2))
    ax.set_xticklabels([f"медіанний крок ({med}, {sizes[med]} вузлів)", f"найбільший крок ({big}, {sizes[big]} вузлів)"])
    ax.set(title="Час оцінювання одного кроку (5 повторів; риска: холодний старт)", xlabel="Крок", ylabel="Час, с (лог. шкала)")
    savefig(fig, "exp_timing.png")
    t_ = lambda m, k, col: df[(df.model == m) & (df.step_kind == k)][col].iloc[0]
    add_caption("exp7", "exp_timing.png",
                "Час оцінювання одного кроку часу (score_step) для кожної моделі, 5 повторів на найбільшому та медіанному кроках; риска позначає холодний старт (завантаження даних, моделі, перевірка SHA-256).",
                f"Найбільший крок {big} має {sizes[big]} вузлів: LR {t_('lr','найбільший','mean_s'):.3f}±{t_('lr','найбільший','std_s'):.3f} с, LightGBM {t_('lightgbm','найбільший','mean_s'):.3f}±{t_('lightgbm','найбільший','std_s'):.3f} с, GraphSAGE {t_('graphsage','найбільший','mean_s'):.3f}±{t_('graphsage','найбільший','std_s'):.3f} с. "
                f"Холодний старт: LR {t_('lr','медіанний','cold_start_s'):.2f} с, LightGBM {t_('lightgbm','медіанний','cold_start_s'):.2f} с, GraphSAGE {t_('graphsage','медіанний','cold_start_s'):.2f} с. "
                "NFR-03 (<= 10 с на крок): " + ", ".join(f"{LAB[m]} {'ВИКОНАНО' if nfr[m]['pass'] else 'НЕ ВИКОНАНО'} (гірший випадок {nfr[m]['worst_s']:.2f} с)" for m in nfr) + ".")
    return df


def assemble_captions():
    caps = json.loads(CAP_FILE.read_text(encoding="utf-8"))
    titles = {"exp1": "Експеримент 1. Статистична значущість і перевірка NFR-01/NFR-02", "exp2": "Експеримент 2. Стійкість LightGBM і GraphSAGE",
              "exp3": "Експеримент 3. Залежність якості від обсягу навчальних даних", "exp4": "Експеримент 4. Атаки ухилення та захист",
              "exp5": "Експеримент 5. Версії моделі та детектор дрейфу", "exp6": "Експеримент 6. Дослідження порогу та навантаження на аналітиків",
              "exp7": "Експеримент 7. Час оцінювання (NFR-03)"}
    out = "# Підписи до рисунків експериментів\n\nУсі значення прочитано з `results/exp_*.json|csv`.\n\n"
    for k in sorted(caps):
        v = caps[k]
        out += f"## {titles[k]}: `figures/{v['file']}`\n\n**Підпис.** {v['caption']}\n\n**Висновок.** {v['conclusion']}\n\n"
    (C.FIGURES_DIR / "EXP_CAPTIONS.md").write_text(out, encoding="utf-8")


EXPS = {1: exp1, 2: exp2, 3: exp3, 4: exp4, 5: exp5, 6: exp6, 7: exp7}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="1,2,3,4,5,6,7")
    a = ap.parse_args()
    t_all = time.time()
    times = {}
    for k in [int(x) for x in a.only.split(",")]:
        t = time.time()
        EXPS[k]()
        times[k] = time.time() - t
        print(f"experiment {k}: {times[k]:.0f}s", flush=True)
    assemble_captions()
    rt = C.RESULTS_DIR / "exp_runtime.json"
    old = json.loads(rt.read_text()) if rt.exists() else {}
    old.update({str(k): v for k, v in times.items()})
    jdump("exp_runtime.json", old)
    print(f"total {time.time() - t_all:.0f}s")


if __name__ == "__main__":
    main()
