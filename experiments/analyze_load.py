"""Графіки і зведення за результатами навантажувального експерименту.
Запуск: python -m experiments.analyze_load  ->  experiments/figures/load_*.png, experiments/results/load_summary.json
"""
from __future__ import annotations

import json
import statistics as st
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

R = Path(__file__).resolve().parent / "results"
F = Path(__file__).resolve().parent / "figures"
F.mkdir(exist_ok=True)
MODE_LABEL = {"auto": "автомайнінг", "2s": "блок кожні 2 с"}
COL = {"auto": "#2a6fb0", "2s": "#d9822b"}
OPS_UA = {"cases_mine": "список «мої справи» (API)", "assign": "assign (транзакція)", "case_card": "картка справи (API)",
          "decision": "рішення моделі (API+інференс)", "evidence_upload": "завантаження доказу (API)",
          "addEvidence": "addEvidence (транзакція)", "escalate": "escalate (транзакція)",
          "case_card2": "картка справи після змін (API)"}

data = json.loads((R / "load_results.json").read_text(encoding="utf-8"))
agg = data["aggregate"]
levels = sorted({a["users"] for a in agg})
modes = [m for m in ("auto", "2s") if any(a["mode"] == m for a in agg)]


def get(mode, n):
    return next(a for a in agg if a["mode"] == mode and a["users"] == n)


# 1. пропускна здатність
fig, ax = plt.subplots(figsize=(8, 5))
for m in modes:
    xs = [n for n in levels if any(a["mode"] == m and a["users"] == n for a in agg)]
    ax.errorbar(xs, [get(m, n)["throughput_mean"] for n in xs], yerr=[get(m, n)["throughput_sd"] for n in xs],
                marker="o", capsize=4, label=MODE_LABEL[m], color=COL[m])
ax.set_xlabel("Кількість одночасних користувачів")
ax.set_ylabel("Пропускна здатність, успішних операцій за секунду")
ax.set_title("Пропускна здатність залежно від навантаження (середнє ± σ за 5 повторень)")
ax.set_xticks(levels); ax.grid(alpha=0.3); ax.legend()
fig.tight_layout(); fig.savefig(F / "load_throughput.png", dpi=150); plt.close(fig)

# 2. затримка p50/p95/p99
fig, axs = plt.subplots(1, len(modes), figsize=(6.5 * len(modes), 5), sharey=False)
axs = [axs] if len(modes) == 1 else axs
for ax, m in zip(axs, modes):
    xs = [n for n in levels if any(a["mode"] == m and a["users"] == n for a in agg)]
    for key, lab, mk in (("p50_ms", "p50", "o"), ("p95_ms", "p95", "s"), ("p99_ms", "p99", "^")):
        ax.errorbar(xs, [get(m, n)[key + "_mean"] for n in xs], yerr=[get(m, n)[key + "_sd"] for n in xs],
                    marker=mk, capsize=3, label=lab)
    ax.set_yscale("log"); ax.set_xticks(levels)
    ax.set_xlabel("Кількість одночасних користувачів"); ax.set_ylabel("Затримка операції, мс (лог. шкала)")
    ax.set_title(f"Затримка: {MODE_LABEL[m]}"); ax.grid(alpha=0.3, which="both"); ax.legend()
fig.tight_layout(); fig.savefig(F / "load_latency.png", dpi=150); plt.close(fig)

# 3. середній час кроків сценарію (розбивка за операціями)
fig, axs = plt.subplots(1, len(modes), figsize=(7 * len(modes), 5.5), sharey=False)
axs = [axs] if len(modes) == 1 else axs
colors = plt.cm.tab10.colors
for ax, m in zip(axs, modes):
    xs = [n for n in levels if any(a["mode"] == m and a["users"] == n for a in agg)]
    bottom = [0.0] * len(xs)
    for i, op in enumerate(OPS_UA):
        vals = [get(m, n)["by_op_mean_ms"][op] / 1000 for n in xs]
        ax.bar([str(n) for n in xs], vals, bottom=bottom, label=OPS_UA[op], color=colors[i])
        bottom = [b + v for b, v in zip(bottom, vals)]
    ax.set_xlabel("Кількість одночасних користувачів"); ax.set_ylabel("Сума середніх затримок кроків, с")
    ax.set_title(f"Із чого складається сценарій: {MODE_LABEL[m]}"); ax.grid(axis="y", alpha=0.3)
axs[-1].legend(fontsize=7, loc="upper left")
fig.tight_layout(); fig.savefig(F / "load_breakdown.png", dpi=150); plt.close(fig)

# 4. процесорний час компонентів
fig, axs = plt.subplots(1, len(modes), figsize=(7 * len(modes), 5), sharey=True)
axs = [axs] if len(modes) == 1 else axs
names = {"node": "вузол Hardhat (RPC, майнінг)", "api": "API (FastAPI, SQLite, ML)", "loadgen": "генератор навантаження"}
for ax, m in zip(axs, modes):
    xs = [n for n in levels if any(a["mode"] == m and a["users"] == n for a in agg)]
    w = 0.27
    for j, k in enumerate(names):
        ax.bar([i + (j - 1) * w for i in range(len(xs))],
               [get(m, n)["cpu_s_mean_per_run"][k] / (get(m, n)["ops_total"] / get(m, n)["repeats"]) * 1000 for n in xs],
               width=w, label=names[k])
    ax.set_xticks(range(len(xs))); ax.set_xticklabels([str(n) for n in xs])
    ax.set_xlabel("Кількість одночасних користувачів"); ax.set_ylabel("Процесорний час на одну операцію, мс")
    ax.set_title(f"Витрати CPU за компонентами: {MODE_LABEL[m]}"); ax.grid(axis="y", alpha=0.3)
axs[0].legend(fontsize=8)
fig.tight_layout(); fig.savefig(F / "load_cpu.png", dpi=150); plt.close(fig)

# 5. наскрізний сценарій
scn_path = R / "load_scenario.json"
summary = {"aggregate": agg}
if scn_path.exists():
    scn = json.loads(scn_path.read_text(encoding="utf-8"))
    parts = [("oracle_verify_s", "оракул: перевірка ваг (SHA-256 + AuditLog)"),
             ("oracle_model_inference_s", "оракул: інференс моделі (5063 вузли)"),
             ("oracle_persist_s", "оракул: запис оцінок у БД"),
             ("oracle_chain_s", "оракул: flagEntity + openCase (транзакції)"),
             ("assign_s", "assign"), ("evidence_upload_s", "завантаження доказу (шифрування + збереження)"),
             ("addEvidence_s", "addEvidence"), ("escalate_s", "escalate"), ("close_s", "close"),
             ("api_reads_s", "читання API (список, картка, рішення, аудит)")]
    sc_sum = {}
    for m, blk in scn.items():
        rows = blk["runs"]
        for r in rows:
            r["api_reads_s"] = r["api_cases_list_s"] + r["api_case_card_s"] + (r["api_decision_s"] or 0) + \
                r["api_case_card_final_s"] + r["api_audit_s"]
        sc_sum[m] = {k: st.mean(r[k] for r in rows) for k, _ in parts}
        sc_sum[m]["oracle_other_s"] = st.mean(r["oracle_total_s"] for r in rows) - sum(
            sc_sum[m][k] for k in ("oracle_verify_s", "oracle_model_inference_s", "oracle_persist_s", "oracle_chain_s"))
        sc_sum[m]["total_s"] = st.mean(r["total_s"] for r in rows)
        sc_sum[m]["total_sd_s"] = st.stdev([r["total_s"] for r in rows]) if len(rows) > 1 else 0.0
        sc_sum[m]["repeats"] = len(rows)
        sc_sum[m]["oracle_txs"] = st.mean(r["oracle_txs"] for r in rows)
    summary["scenario"] = sc_sum
    parts.append(("oracle_other_s", "оракул: запуск процесу, імпорт ML, завантаження даних"))
    fig, ax = plt.subplots(figsize=(10, 5.5))
    ms = list(scn)
    bottom = [0.0] * len(ms)
    for i, (k, lab) in enumerate(parts):
        vals = [sc_sum[m][k] for m in ms]
        ax.barh([MODE_LABEL[m] for m in ms], vals, left=bottom, label=lab, color=plt.cm.tab20.colors[i % 20])
        bottom = [b + v for b, v in zip(bottom, vals)]
    ax.set_xlabel("Час, с"); ax.set_title("Наскрізний сценарій одного користувача: розбивка за компонентами (середнє за повторення)")
    ax.legend(fontsize=7, loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=2)
    fig.tight_layout(); fig.savefig(F / "load_scenario.png", dpi=150, bbox_inches="tight"); plt.close(fig)
(R / "load_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print("готово")
