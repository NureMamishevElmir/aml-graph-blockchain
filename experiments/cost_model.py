"""Оцінка вартості експлуатації: на одну операцію і на місяць (основна мережа Ethereum та мережа другого рівня).

Газ беремо з виміряного docs/gas.json. Ціна газу, курс ETH і коефіцієнт здешевлення L2 — ПРИПУЩЕННЯ,
тому наводимо чутливість до них, а не одне число. Запуск: python experiments/cost_model.py
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
g = json.loads((ROOT / "docs" / "gas.json").read_text(encoding="utf8"))
scenario_gas = g["scenario"]["gas"]
steps = g["scenario"]["steps"]
n_tx = len(steps) + 1  # у сценарії два докази
avg_tx_gas = scenario_gas / n_tx
ETH_USD = 3000
L1_GWEI = {"низька (2 gwei)": 2, "середня (5 gwei)": 5, "висока (30 gwei)": 30}
# L2 здешевлює транзакцію в кілька десятків разів (виконання дешевше, дані публікуються пакетами)
L2_FACTOR = {"у 10 разів дешевше": 10, "у 50 разів дешевше": 50, "у 100 разів дешевше": 100}

usd = lambda gas, gwei: gas * gwei * 1e9 / 1e18 * ETH_USD  # noqa: E731
out = {"assumptions": {"ETH_USD": ETH_USD, "L1_GWEI": L1_GWEI, "L2_FACTOR": L2_FACTOR},
       "scenarioGas": scenario_gas, "txPerScenario": n_tx, "avgTxGas": avg_tx_gas, "perOperation": {}, "perMonth": {}}
for name, gwei in L1_GWEI.items():
    one_tx = usd(avg_tx_gas, gwei)
    one_case = usd(scenario_gas, gwei)
    out["perOperation"][name] = {"L1_tx_usd": one_tx, "L1_case_usd": one_case,
                                 "L2": {k: {"tx_usd": one_tx / f, "case_usd": one_case / f} for k, f in L2_FACTOR.items()}}
    # 1000 транзакцій на добу = 30 000 на місяць; 1000 справ на добу = 30 000 справ
    out["perMonth"][name] = {"L1_1000tx_per_day_usd": one_tx * 30000, "L1_1000cases_per_day_usd": one_case * 30000,
                             "L2": {k: {"tx_usd": one_tx * 30000 / f, "cases_usd": one_case * 30000 / f} for k, f in L2_FACTOR.items()}}
(ROOT / "experiments" / "results" / "cost_model.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf8")

fig, ax = plt.subplots(figsize=(9, 5))
names = list(L1_GWEI)
l1 = [out["perMonth"][n]["L1_1000tx_per_day_usd"] for n in names]
l2 = [out["perMonth"][n]["L2"]["у 50 разів дешевше"]["tx_usd"] for n in names]
x = range(len(names))
ax.bar([i - 0.2 for i in x], l1, 0.4, label="Основна мережа (L1)", color="#c0504d")
ax.bar([i + 0.2 for i in x], l2, 0.4, label="Мережа другого рівня (припущення: у 50 разів дешевше)", color="#4f9d4f")
for i, (a, b) in enumerate(zip(l1, l2)):
    ax.text(i - 0.2, a, f"${a:,.0f}", ha="center", va="bottom", fontsize=9)
    ax.text(i + 0.2, b, f"${b:,.0f}", ha="center", va="bottom", fontsize=9)
ax.set_xticks(list(x)); ax.set_xticklabels(names)
ax.set_ylabel("Вартість газу на місяць, USD"); ax.set_yscale("log")
ax.set_title("Вартість місяця при 1000 транзакцій на добу (курс 3000 USD/ETH – припущення)")
ax.legend(); ax.grid(axis="y", alpha=0.3)
fig.tight_layout(); fig.savefig(ROOT / "experiments" / "figures" / "cost_month.png", dpi=150)
print(json.dumps({k: round(v["L1_1000tx_per_day_usd"]) for k, v in out["perMonth"].items()}, ensure_ascii=False), round(avg_tx_gas))
