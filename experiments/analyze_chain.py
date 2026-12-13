"""Графіки та зведення за результатами експериментів з ланцюгом і централізованим варіантом.
Запуск: python experiments/analyze_chain.py  ->  experiments/figures/*.png, experiments/results/chain_summary.json
"""
import csv
import json
import statistics as st
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

R = Path(__file__).resolve().parent / "results"
F = Path(__file__).resolve().parent / "figures"
F.mkdir(exist_ok=True)
OPS = ["flagEntity", "openCase", "assign", "addEvidence", "escalate", "close"]


def load(name):
    d = defaultdict(list)
    with open(R / name, encoding="utf8") as f:
        for row in csv.DictReader(f):
            d[row["operation"]].append(float(row["ms"]))
    return d


nets = {"Локальна мережа, автомайнінг": load("latency_local_auto.csv"),
        "Локальна мережа, блок кожні 2 с": load("latency_local_2s.csv"),
        "Централізований сервер (HTTP + SQLite)": load("central_latency.csv")}
if (R / "latency_sepolia.csv").exists():
    nets["Sepolia"] = load("latency_sepolia.csv")

summary = {}
for n, d in nets.items():
    allv = [v for ops in d.values() for v in ops]
    summary[n] = {"mean_ms": st.mean(allv), "sd_ms": st.pstdev(allv), "min_ms": min(allv), "max_ms": max(allv),
                  "p95_ms": sorted(allv)[int(0.95 * (len(allv) - 1))], "n": len(allv),
                  "per_op": {op: {"mean": st.mean(v), "sd": st.stdev(v) if len(v) > 1 else 0, "n": len(v)} for op, v in d.items()}}
(R / "chain_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8")

# 1. діаграма розмаху затримки по мережах (лог. шкала)
fig, ax = plt.subplots(figsize=(10, 5.5))
data = [[v for ops in d.values() for v in ops] for d in nets.values()]
ax.boxplot(data, tick_labels=[n.replace(", ", "\n").replace(" (", "\n(") for n in nets], showmeans=True)
ax.set_yscale("log")
ax.set_ylabel("Затримка підтвердження операції, мс (лог. шкала)")
ax.set_title("Затримка операцій: ланцюг проти централізованого сервера")
ax.grid(axis="y", alpha=0.3)
fig.tight_layout(); fig.savefig(F / "latency_boxplot.png", dpi=150); plt.close(fig)

# 2. гістограма для блоків 2 с
fig, ax = plt.subplots(figsize=(8, 4.5))
vals = [v for ops in nets["Локальна мережа, блок кожні 2 с"].values() for v in ops]
ax.hist(vals, bins=15, color="#3b6ea5")
ax.set_xlabel("Затримка, мс"); ax.set_ylabel("Кількість операцій")
ax.set_title(f"Розподіл затримки (блок кожні 2 с), n = {len(vals)}")
fig.tight_layout(); fig.savefig(F / "latency_hist_2s.png", dpi=150); plt.close(fig)

# 3. по операціях: ланцюг (2 с) проти сервера
fig, ax = plt.subplots(figsize=(9, 5))
x = range(len(OPS))
a = nets["Локальна мережа, блок кожні 2 с"]; c = nets["Централізований сервер (HTTP + SQLite)"]
series = [(a, "Блокчейн (блок 2 с)", "#c0504d"), (c, "Централізований", "#4f9d4f")]
if "Sepolia" in nets:
    series.insert(0, (nets["Sepolia"], "Sepolia", "#7b5ea7"))
wd = 0.8 / len(series)
for k, (d, lab, col) in enumerate(series):
    off = (k - (len(series) - 1) / 2) * wd
    ax.bar([i + off for i in x], [st.mean(d[o]) for o in OPS], wd, yerr=[st.stdev(d[o]) if len(d[o]) > 1 else 0 for o in OPS], label=lab, color=col)
ax.set_xticks(list(x)); ax.set_xticklabels(OPS, rotation=15)
ax.set_yscale("log"); ax.set_ylabel("Середня затримка, мс (лог. шкала)")
ax.set_title("Затримка по операціях")
ax.set_ylim(bottom=1); ax.legend(); ax.grid(axis="y", alpha=0.3)
fig.tight_layout(); fig.savefig(F / "latency_by_op.png", dpi=150); plt.close(fig)

# 4. газ від кількості записів і від довжини CID
sc = json.loads((R / "chain_scaling.json").read_text(encoding="utf8"))
fig, axs = plt.subplots(1, 2, figsize=(12, 4.8))
ks = sorted(sc["flagByRecords"], key=int)
axs[0].errorbar([int(k) for k in ks], [sc["flagByRecords"][k]["mean"] for k in ks], yerr=[sc["flagByRecords"][k]["sd"] for k in ks], marker="o", label="flagEntity")
axs[0].errorbar([int(k) for k in ks], [sc["openByRecords"][k]["mean"] for k in ks], yerr=[sc["openByRecords"][k]["sd"] for k in ks], marker="s", label="openCase")
axs[0].set_ylim(0, 160000); axs[0].set_xlabel("Кількість записів, що вже є в контракті"); axs[0].set_ylabel("Газ")
axs[0].set_title("Газ не залежить від кількості записів"); axs[0].legend(); axs[0].grid(alpha=0.3)
ks = sorted(sc["evidenceByCidLength"], key=int)
axs[1].errorbar([int(k) for k in ks], [sc["evidenceByCidLength"][k]["mean"] for k in ks], yerr=[sc["evidenceByCidLength"][k]["sd"] for k in ks], marker="o", color="#c0504d")
axs[1].set_xlabel("Довжина CID, байт"); axs[1].set_ylabel("Газ addEvidence")
axs[1].set_title("Газ зростає лінійно лише з довжиною CID (≈ 24 газу на байт)"); axs[1].grid(alpha=0.3)
fig.tight_layout(); fig.savefig(F / "gas_scaling.png", dpi=150); plt.close(fig)

# 5. газ від номера доказу (0..49)
fig, ax = plt.subplots(figsize=(8, 4.5))
ks = sorted(sc["evidenceByIndex"], key=int)
ax.plot([int(k) for k in ks], [sc["evidenceByIndex"][k]["mean"] for k in ks], marker=".")
ax.set_ylim(0, 150000); ax.set_xlabel("Номер доказу у справі"); ax.set_ylabel("Газ addEvidence")
ax.set_title("Газ addEvidence не залежить від кількості доказів у справі"); ax.grid(alpha=0.3)
fig.tight_layout(); fig.savefig(F / "gas_by_evidence_index.png", dpi=150); plt.close(fig)
print(json.dumps({k: round(v["mean_ms"], 1) for k, v in summary.items()}, ensure_ascii=False))
