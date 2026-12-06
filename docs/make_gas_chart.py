"""Стовпчикова діаграма газу по функціях і діаграма «до/після» оптимізацій (docs/gas.json)."""
import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

root = Path(__file__).resolve().parent
d = json.loads((root / "gas.json").read_text(encoding="utf8"))
gas = {k: v for k, v in d["gas"].items() if not k.startswith("deploy:") and "grantRole" not in k and "setCaseManager" not in k}

fig, ax = plt.subplots(figsize=(10, 6))
items = sorted(gas.items(), key=lambda kv: kv[1])
ax.barh([k for k, _ in items], [v for _, v in items], color="#3b6ea5")
for i, (_, v) in enumerate(items):
    ax.text(v + 1500, i, f"{v:,}".replace(",", " "), va="center", fontsize=8)
ax.set_xlabel("Газ на одну транзакцію (включно з 21 000 базових)")
ax.set_title("Газ функцій, що змінюють стан")
ax.set_xlim(0, max(gas.values()) * 1.15)
fig.tight_layout()
fig.savefig(root / "gas_by_function.png", dpi=150)

b, a = d["optimizations"]["before"], d["optimizations"]["after"]
labels = {"flagEntity": "flagEntity", "addEvidence": "addEvidence (1-й)", "addEvidence2": "addEvidence (2-й)"}
fig, ax = plt.subplots(figsize=(8, 5))
x = range(len(b))
ax.bar([i - 0.2 for i in x], [b[k] for k in b], 0.4, label="До оптимізації", color="#c0504d")
ax.bar([i + 0.2 for i in x], [a[k] for k in b], 0.4, label="Після", color="#4f9d4f")
for i, k in enumerate(b):
    ax.text(i - 0.2, b[k] + 2000, f"{b[k]:,}".replace(",", " "), ha="center", fontsize=8)
    ax.text(i + 0.2, a[k] + 2000, f"{a[k]:,}".replace(",", " "), ha="center", fontsize=8)
    ax.text(i, max(b[k], a[k]) + 14000, f"−{(b[k]-a[k])/b[k]*100:.0f}%", ha="center", fontsize=10, fontweight="bold")
ax.set_xticks(list(x)); ax.set_xticklabels([labels[k] for k in b])
ax.set_ylabel("Газ"); ax.set_title("Оптимізація газу: пакування полів, CID у події, номер версії моделі")
ax.set_ylim(0, max(b.values()) * 1.2); ax.legend()
fig.tight_layout()
fig.savefig(root / "gas_optimization.png", dpi=150)
print("ok")
