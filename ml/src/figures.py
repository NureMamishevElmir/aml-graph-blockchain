"""Figures and captions: python -m ml.src.figures (after train and evaluate)."""
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import precision_recall_curve, roc_curve

from . import config as C
from . import data as D
from . import scoring as S

MODELS = ["lr", "lightgbm", "graphsage"]
LAB = {"lr": "Логістична регресія", "lightgbm": "LightGBM", "graphsage": "GraphSAGE"}
COL = {"lr": "#4C78A8", "lightgbm": "#54A24B", "graphsage": "#E45756"}
plt.rcParams.update({"font.size": 10, "axes.grid": True, "grid.alpha": 0.3, "figure.dpi": 100})


def _save(fig, name):
    fig.tight_layout()
    fig.savefig(C.FIGURES_DIR / name, dpi=150)
    plt.close(fig)


def _load():
    ev = json.loads((C.RESULTS_DIR / "evaluation.json").read_text(encoding="utf-8"))
    mt = json.loads((C.RESULTS_DIR / "metrics.json").read_text(encoding="utf-8"))
    sc = np.load(C.RESULTS_DIR / "test_scores.npz")
    return ev, mt, sc


def make_all():
    ev, mt, sc = _load()
    y, steps, test_idx = sc["y"], sc["steps"], sc["test_idx"]
    nodes = D.load_nodes()
    best = max(MODELS, key=lambda m: ev["models"][m]["f1"]["value"])
    cap = []  # (file, caption, conclusion)
    f = lambda m, k="f1": ev["models"][m][k]["value"]

    # 1. learning curves
    sg = pd.read_csv(C.RESULTS_DIR / "sage_curve.csv")
    gb = pd.read_csv(C.RESULTS_DIR / "lgbm_curve.csv")
    fig, ax = plt.subplots(2, 2, figsize=(11, 7))
    ax[0, 0].plot(sg.epoch, sg.train_loss, label="навчання"); ax[0, 0].plot(sg.epoch, sg.val_loss, label="валідація")
    ax[0, 0].set(title="GraphSAGE: функція втрат", xlabel="Епоха", ylabel="Зважена крос-ентропія"); ax[0, 0].legend()
    ax[0, 1].plot(sg.epoch, sg.val_pr_auc, color="#E45756")
    be = int(sg.loc[sg.val_pr_auc.idxmax(), "epoch"])
    ax[0, 1].axvline(be, ls="--", color="k"); ax[0, 1].set(title="GraphSAGE: PR-AUC на валідації", xlabel="Епоха", ylabel="PR-AUC")
    ax[1, 0].plot(gb.iteration, gb.train_binary_logloss, label="навчання"); ax[1, 0].plot(gb.iteration, gb.val_binary_logloss, label="валідація")
    ax[1, 0].set(title="LightGBM: logloss", xlabel="Ітерація (кількість дерев)", ylabel="Logloss"); ax[1, 0].legend()
    ax[1, 1].plot(gb.iteration, gb.train_average_precision, label="навчання"); ax[1, 1].plot(gb.iteration, gb.val_average_precision, label="валідація")
    ax[1, 1].set(title="LightGBM: середня точність (PR-AUC)", xlabel="Ітерація (кількість дерев)", ylabel="PR-AUC"); ax[1, 1].legend()
    _save(fig, "learning_curves.png")
    ml_ = int(gb.loc[gb.val_binary_logloss.idxmin(), "iteration"])
    cap.append(("learning_curves.png", "Криві навчання: GraphSAGE за епохами (втрати та PR-AUC на валідації) і LightGBM за ітераціями (logloss та PR-AUC).",
                f"GraphSAGE зупинено достроково на епосі {len(sg)} (максимум PR-AUC на валідації {sg.val_pr_auc.max():.3f} на епосі {be}). "
                f"У LightGBM мінімум валідаційного logloss ({gb.val_binary_logloss.min():.3f}) досягнуто на ітерації {ml_} із {len(gb)}, "
                f"а наприкінці logloss становить {gb.val_binary_logloss.iloc[-1]:.3f}; валідаційний PR-AUC наприкінці {gb.val_average_precision.iloc[-1]:.3f}."))

    # 2. confusion matrices
    fig, ax = plt.subplots(1, 3, figsize=(13, 4))
    for a, m in zip(ax, MODELS):
        c = ev["models"][m]["confusion"]; M = np.array([[c["tn"], c["fp"]], [c["fn"], c["tp"]]])
        a.imshow(M, cmap="Blues"); a.grid(False)
        for i in range(2):
            for j in range(2):
                a.text(j, i, f"{M[i, j]}", ha="center", va="center", color="white" if M[i, j] > M.max() / 2 else "black", fontsize=13)
        a.set_xticks([0, 1]); a.set_xticklabels(["legal", "illicit"]); a.set_yticks([0, 1]); a.set_yticklabels(["legal", "illicit"])
        a.set_xlabel("Передбачений клас"); a.set_ylabel("Справжній клас"); a.set_title(f"{LAB[m]} (поріг {ev['models'][m]['threshold']:.3f})")
    _save(fig, "confusion_matrices.png")
    cm = {m: ev["models"][m]["confusion"] for m in MODELS}
    cap.append(("confusion_matrices.png", "Матриці помилок трьох моделей на тестових кроках 35-49 при порозі, обраному на валідації.",
                " ".join(f"{LAB[m]}: TP={cm[m]['tp']}, FP={cm[m]['fp']}, FN={cm[m]['fn']}." for m in MODELS)
                + f" Із {cm[best]['tp'] + cm[best]['fn']} шахрайських транзакцій найкраща за F1 модель ({LAB[best]}) знаходить {cm[best]['tp']}, хибно позначаючи {cm[best]['fp']} легальних."))

    # 3-4. ROC and PR
    fig, a = plt.subplots(figsize=(6, 5))
    for m in MODELS:
        fpr, tpr, _ = roc_curve(y, sc[m]); a.plot(fpr, tpr, color=COL[m], label=f"{LAB[m]} (AUC={f(m, 'roc_auc'):.3f})")
    a.plot([0, 1], [0, 1], "k:"); a.set(title="ROC-криві (тест, кроки 35-49)", xlabel="Частка хибнопозитивних (FPR)", ylabel="Частка істинно позитивних (TPR)"); a.legend()
    _save(fig, "roc_curves.png")
    cap.append(("roc_curves.png", "ROC-криві трьох моделей на тесті.",
                "ROC-AUC: " + ", ".join(f"{LAB[m]} {f(m, 'roc_auc'):.3f}" for m in MODELS)
                + ". ROC-AUC менш чутлива до дисбалансу класів, ніж PR-AUC, тому головною залишається крива precision-recall."))
    fig, a = plt.subplots(figsize=(6, 5))
    for m in MODELS:
        p, r, _ = precision_recall_curve(y, sc[m]); a.plot(r, p, color=COL[m], label=f"{LAB[m]} (PR-AUC={f(m, 'pr_auc'):.3f})")
        a.plot(f(m, "recall"), f(m, "precision"), "o", color=COL[m], ms=8, mec="k")
    a.axhline(y.mean(), color="k", ls=":", label=f"випадковий класифікатор ({y.mean():.3f})")
    a.set(title="Криві precision-recall (тест; точки: робочі пороги)", xlabel="Recall (повнота)", ylabel="Precision (точність)"); a.legend(fontsize=8)
    _save(fig, "pr_curves.png")
    cap.append(("pr_curves.png", "Криві precision-recall; кружками позначено робочі точки при порогах, обраних на валідації.",
                "PR-AUC на тесті: " + ", ".join(f"{LAB[m]} {f(m, 'pr_auc'):.3f}" for m in MODELS)
                + f"; частка шахрайських на тесті {y.mean():.3f} задає рівень випадкового класифікатора. "
                + "Робочі точки (precision/recall): " + "; ".join(f"{LAB[m]} {f(m, 'precision'):.2f}/{f(m, 'recall'):.2f}" for m in MODELS) + "."))

    # 5-6. LightGBM importance and contributions
    booster = S.load_model("lightgbm")
    cols = D.feature_columns(nodes)
    gain = pd.Series(booster.feature_importance("gain"), index=cols).sort_values(ascending=False)
    top = gain.head(20)[::-1]
    fig, a = plt.subplots(figsize=(7, 6))
    a.barh(top.index, top.values / gain.sum() * 100, color="#54A24B")
    a.set(title="LightGBM: важливість ознак (gain, топ-20)", xlabel="Частка сумарного приросту (gain), %", ylabel="Ознака")
    _save(fig, "feature_importance.png")
    top5 = gain.head(5)
    cap.append(("feature_importance.png", "Топ-20 ознак LightGBM за сумарним приростом (gain).",
                f"Найважливіші ознаки: {', '.join(top5.index)}; перша дає {top5.iloc[0] / gain.sum() * 100:.1f} % сумарного gain, топ-5 разом {top5.sum() / gain.sum() * 100:.1f} %. "
                f"Ознаки анонімізовані, тому змістовна інтерпретація неможлива; ступені in/out-degree мають gain {gain['in_deg'] / gain.sum() * 100:.2f} % та {gain['out_deg'] / gain.sum() * 100:.2f} %."))

    X = S._scaled(test_idx)
    contrib = booster.predict(X, pred_contrib=True)[:, :-1]
    ill, lic = contrib[y == 1].mean(0), contrib[y == 0].mean(0)
    order = np.argsort(-np.abs(ill))[:15][::-1]
    fig, a = plt.subplots(figsize=(8, 6)); yy = np.arange(len(order))
    a.barh(yy + .2, ill[order], .4, color="#E45756", label="шахрайські (illicit)")
    a.barh(yy - .2, lic[order], .4, color="#4C78A8", label="легальні (licit)")
    a.set_yticks(yy); a.set_yticklabels([cols[i] for i in order]); a.axvline(0, color="k", lw=.8); a.legend()
    a.set(title="LightGBM: середній внесок ознак (pred_contrib, тест)", xlabel="Середній внесок у log-odds illicit (>0: підвищує ризик)", ylabel="Ознака")
    _save(fig, "feature_contributions.png")
    i0 = order[-1]
    cap.append(("feature_contributions.png", "Середні знакові внески ознак у логіт-оцінку LightGBM (pred_contrib) для істинно шахрайських і легальних тестових транзакцій.",
                f"Для шахрайських транзакцій найбільший за модулем середній внесок має {cols[i0]} ({ill[i0]:+.2f} проти {lic[i0]:+.2f} у легальних). "
                f"Із 15 показаних ознак {int((ill[order] > 0).sum())} у середньому підвищують оцінку ризику для illicit, а {int((ill[order] < 0).sum())} знижують; "
                f"для легальних середній внесок цієї ж ознаки становить {lic[i0]:+.2f}."))

    # 7. comparison bars
    mets = [("f1", "F1"), ("precision", "Precision"), ("recall", "Recall"), ("pr_auc", "PR-AUC")]
    fig, a = plt.subplots(figsize=(9, 5)); w = .25
    for i, m in enumerate(MODELS):
        v = np.array([ev["models"][m][k]["value"] for k, _ in mets]); lo = np.array([ev["models"][m][k]["ci_low"] for k, _ in mets]); hi = np.array([ev["models"][m][k]["ci_high"] for k, _ in mets])
        a.bar(np.arange(4) + (i - 1) * w, v, w, yerr=[np.maximum(v - lo, 0), np.maximum(hi - v, 0)], capsize=3, color=COL[m], label=LAB[m])
    a.set_xticks(range(4)); a.set_xticklabels([n for _, n in mets]); a.set(title="Порівняння моделей на тесті (95 % ДІ, bootstrap за кроками)", xlabel="Метрика", ylabel="Значення", ylim=(0, 1.05)); a.legend()
    _save(fig, "model_comparison.png")
    d = ev["f1_diff"]["lightgbm-lr"]; d2 = ev["f1_diff"]["lightgbm-graphsage"]
    cap.append(("model_comparison.png", "Порівняння F1, precision, recall та PR-AUC на тесті з 95 % довірчими інтервалами (кластерний bootstrap за кроками часу, 1000 перевибірок).",
                "F1: " + ", ".join(f"{LAB[m]} {f(m):.3f} [{ev['models'][m]['f1']['ci_low']:.3f}; {ev['models'][m]['f1']['ci_high']:.3f}]" for m in MODELS)
                + f". Парна різниця F1 LightGBM мінус LR: {d['mean']:+.3f} (ДІ [{d['ci_low']:.3f}; {d['ci_high']:.3f}]); LightGBM мінус GraphSAGE: {d2['mean']:+.3f} (ДІ [{d2['ci_low']:.3f}; {d2['ci_high']:.3f}]). "
                  "Інтервали широкі, бо на тесті лише 15 кроків часу, тому різницю слід читати з огляду на парні ДІ."))

    # 8. hyperparameter effects
    hl = pd.read_csv(C.RESULTS_DIR / "hparam_lgbm.csv"); hs = pd.read_csv(C.RESULTS_DIR / "hparam_sage.csv")
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.5))
    g = hl.groupby("num_leaves").val_f1.agg(["mean", "min", "max"])
    ax[0].errorbar(g.index, g["mean"], yerr=[g["mean"] - g["min"], g["max"] - g["mean"]], fmt="o-", capsize=4, color="#54A24B")
    ax[0].set(title="LightGBM: вплив num_leaves", xlabel="num_leaves", ylabel="F1 на валідації (середнє, мін-макс за конфігураціями)"); ax[0].set_xscale("log", base=2)
    g2 = hs.groupby("hidden").val_f1.agg(["mean", "min", "max"])
    ax[1].errorbar(g2.index, g2["mean"], yerr=[g2["mean"] - g2["min"], g2["max"] - g2["mean"]], fmt="o-", capsize=4, color="#E45756")
    ax[1].set(title="GraphSAGE: вплив розміру прихованого шару", xlabel="Розмір прихованого шару", ylabel="F1 на валідації (середнє, мін-макс)"); ax[1].set_xscale("log", base=2)
    _save(fig, "hparam_effect.png")
    cap.append(("hparam_effect.png", "Вплив num_leaves (LightGBM) і розміру прихованого шару (GraphSAGE) на F1 валідації; точки: середнє за конфігураціями пошуку, відрізки: мінімум-максимум.",
                f"LightGBM: середній валідаційний F1 змінюється від {g['mean'].min():.3f} до {g['mean'].max():.3f} залежно від num_leaves (кількість конфігурацій у пошуку: {len(hl)}). "
                f"GraphSAGE: від {g2['mean'].min():.3f} до {g2['mean'].max():.3f} залежно від розміру прихованого шару ({len(hs)} конфігурацій). "
                f"Розкид усередині груп: LightGBM до {(g['max'] - g['min']).max():.3f}, GraphSAGE до {(g2['max'] - g2['min']).max():.3f} (різниця мін-макс F1 за іншими гіперпараметрами)."))

    # 9. F1 per step
    fig, a = plt.subplots(figsize=(10, 4.5))
    ust = list(range(C.TEST_STEPS[0], C.TEST_STEPS[1] + 1))
    for m in MODELS:
        a.plot(ust, [ev["per_step"][m][str(s)]["f1"] for s in ust], "o-", color=COL[m], label=LAB[m])
    a.axvline(C.SHUTDOWN_STEP, color="k", ls="--"); a.text(C.SHUTDOWN_STEP + .2, .9, "крок 43", fontsize=9)
    a.set(title="F1 (illicit) за кроками часу на тесті", xlabel="Крок часу", ylabel="F1"); a.legend()
    _save(fig, "f1_by_step.png")
    ag = ev["aggregated"]
    cap.append(("f1_by_step.png", "F1 шахрайського класу на кожному тестовому кроці 35-49; пунктир: крок 43 (закриття dark-market).",
                "Агрегований F1 на кроках 35-42 / 43-49: " + "; ".join(f"{LAB[m]} {ag[m]['35-42']['f1']:.3f} / {ag[m]['43-49']['f1']:.3f}" for m in MODELS)
                + f". На кроках 43-49 у тесті лише {ag[best]['43-49']['illicit']} шахрайських транзакцій із {ag[best]['43-49']['n']}, тому F1 там нестабільний."))

    # 10. error analysis A: FN / FP by step (best model)
    thr = ev["models"][best]["threshold"]; pred = (sc[best] >= thr).astype(int)
    fn = [int(((pred == 0) & (y == 1) & (steps == s)).sum()) for s in ust]
    fp = [int(((pred == 1) & (y == 0) & (steps == s)).sum()) for s in ust]
    fig, a = plt.subplots(figsize=(10, 4.5))
    a.bar(np.array(ust) - .2, fn, .4, color="#E45756", label="FN (пропущені illicit)"); a.bar(np.array(ust) + .2, fp, .4, color="#F58518", label="FP (хибні тривоги)")
    a.axvline(C.SHUTDOWN_STEP - .5, color="k", ls="--"); a.set(title=f"Помилки {LAB[best]} за кроками часу", xlabel="Крок часу", ylabel="Кількість помилок"); a.legend()
    _save(fig, "errors_by_step.png")
    ib = int(np.argmax(fn)); ip = int(np.argmax(fp))
    cap.append(("errors_by_step.png", f"Кількість FN і FP моделі {LAB[best]} на тестових кроках.",
                f"Найбільше пропущених шахрайських ({fn[ib]}) припадає на крок {ust[ib]}, найбільше хибних тривог ({fp[ip]}) на крок {ust[ip]}. "
                f"Сумарно FN до кроку 43: {sum(fn[:C.SHUTDOWN_STEP - ust[0]])}, після: {sum(fn[C.SHUTDOWN_STEP - ust[0]:])}; FP до: {sum(fp[:C.SHUTDOWN_STEP - ust[0]])}, після: {sum(fp[C.SHUTDOWN_STEP - ust[0]:])}."))

    # 11. error analysis B: score distributions + recall by in-degree
    wrong = pred != y
    indeg = nodes["in_deg"].to_numpy()[test_idx]; outdeg = nodes["out_deg"].to_numpy()[test_idx]
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.5))
    bins = np.linspace(0, 1, 26)
    ax[0].hist(sc[best][~wrong], bins=bins, alpha=.6, label="правильні", color="#54A24B"); ax[0].hist(sc[best][wrong], bins=bins, alpha=.7, label="помилкові", color="#E45756")
    ax[0].axvline(thr, color="k", ls="--"); ax[0].set_yscale("log")
    ax[0].set(title=f"{LAB[best]}: розподіл оцінок", xlabel="Імовірність illicit", ylabel="Кількість транзакцій (лог. шкала)"); ax[0].legend()
    bk = np.minimum(indeg, 3).astype(int); rec = []
    for b in range(4):
        s = (y == 1) & (bk == b); rec.append((pred[s] == 1).mean() if s.sum() else np.nan)
    cnt = [int(((y == 1) & (bk == b)).sum()) for b in range(4)]
    ax[1].bar(range(4), rec, color="#E45756"); ax[1].set_xticks(range(4)); ax[1].set_xticklabels(["0", "1", "2", "3+"])
    for b in range(4): ax[1].text(b, (rec[b] if rec[b] == rec[b] else 0) + .01, f"n={cnt[b]}", ha="center")
    ax[1].set(title="Recall за вхідним ступенем (лише illicit)", xlabel="Вхідний ступінь вузла", ylabel="Recall", ylim=(0, 1.1))
    _save(fig, "errors_score_degree.png")
    near = ((sc[best][wrong] > .2) & (sc[best][wrong] < .98)).mean() if wrong.sum() else float("nan")
    cap.append(("errors_score_degree.png", f"Розподіл оцінок правильних і помилкових прогнозів {LAB[best]} та recall залежно від вхідного ступеня шахрайських вузлів.",
                f"Помилок усього {int(wrong.sum())} із {len(y)}; медіана оцінки помилкових {np.median(sc[best][wrong]):.3f}, правильних {np.median(sc[best][~wrong]):.3f}. "
                "Recall за вхідним ступенем 0 / 1 / 2 / 3+: " + " / ".join("н/д" if r != r else f"{r:.2f}" for r in rec)
                + f" (кількість illicit: {'/'.join(map(str, cnt))}). Вихідний ступінь шахрайських вузлів на тесті не перевищує {int(outdeg[y == 1].max())}."))

    out = "# Підписи до рисунків\n\nУсі значення прочитано з `results/evaluation.json`, `results/metrics.json` і `results/hparam_*.csv`.\n\n"
    for i, (fn_, c, concl) in enumerate(cap, 1):
        out += f"## Рисунок {i}. `figures/{fn_}`\n\n**Підпис.** {c}\n\n**Висновок.** {concl}\n\n"
    (C.FIGURES_DIR / "CAPTIONS.md").write_text(out, encoding="utf-8")
    print(f"figures: {len(cap)} written")


if __name__ == "__main__":
    make_all()
