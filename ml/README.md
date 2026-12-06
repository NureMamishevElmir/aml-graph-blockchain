# ML-частина: AML на графі транзакцій Elliptic

Класифікація шахрайських (illicit) біткоїн-транзакцій на датасеті Elliptic (203 769 вузлів, 234 355 ребер, 49 кроків часу).
Усі команди запускаються з **кореня репозиторію** (`aml-graph-blockchain`).

## Встановлення

```bash
pip install -r requirements.txt
```

Дані мають лежати в `data/elliptic/` (`elliptic_txs_features.csv`, `elliptic_txs_classes.csv`, `elliptic_txs_edgelist.csv`); каталог `data/` не комітиться.

## Порядок запуску

| Крок | Команда | Результат |
|---|---|---|
| 1. Підготовка даних | `python -m ml.src.prepare` | `cache/nodes.parquet`, `cache/edges.npz`, `results/data_summary.json` |
| 2. EDA | `python -m jupyter nbconvert --to notebook --execute --inplace ml/notebooks/01_eda.ipynb` | виконаний зошит і `figures/eda_*.png` |
| 3. Навчання та підбір гіперпараметрів | `python -m ml.src.train` | `models/*`, `models/registry.json`, `results/metrics.json`, `results/hparam_*.csv` |
| 4. Оцінювання на тесті, рисунки | `python -m ml.src.evaluate` | `results/comparison.csv/.md`, `results/evaluation.json`, `figures/*.png`, `figures/CAPTIONS.md` |
| 5. Тести | `python -m pytest ml/tests` | |

## Постановка

- **Темпоральний поділ:** train = кроки 1-29, validation = 30-34, test = 35-49. Випадковий поділ не використовується.
- **Ознаки:** 165 вихідних ознак (локальні та агреговані) + вхідний і вихідний ступінь вузла = 167. Крок часу не є ознакою.
  (У специфікації згадувалось 166 ознак; у файлі фактично 165 ознак після колонок `txId` і `time step`.)
- **Стандартизація:** `StandardScaler`, обчислений лише на розмічених вузлах train.
- **Мітки:** клас illicit є позитивним; у функцію втрат і в метрики входять лише розмічені вузли, нерозмічені лишаються в графі для передачі повідомлень GraphSAGE.
- **Метрики:** F1 класу illicit (головна), precision, recall, PR-AUC, ROC-AUC. Accuracy не використовується.
- **Дисбаланс:** вагові коефіцієнти класів (LR: `balanced`, LightGBM: `scale_pos_weight`, GraphSAGE: зважена крос-ентропія).
- **Поріг:** обирається на валідації за PR-кривою: серед порогів із precision >= 0,8 береться той, що максимізує F1; якщо такого немає, береться поріг із максимальним F1 (прапорець у `results/metrics.json`).
- **Seed:** 42 скрізь.

## Моделі

1. Логістична регресія (L2, `class_weight=balanced`), підбір `C`.
2. LightGBM (модель 1, ансамбль дерев), випадковий пошук за `num_leaves`, `learning_rate`, `n_estimators`, `min_child_samples`.
3. GraphSAGE (модель 2, PyTorch): 2 шари, `h' = ReLU(W_self h + W_neigh mean(h сусідів))`, розріджена агрегація середнього за неорієнтованим графом, навчання на повному графі, ранній зупин за PR-AUC на валідації; пошук за розміром прихованого шару, `lr`, dropout, кількістю епох.

Усі спроби гіперпараметрів записано в `results/hparam_lr.csv`, `hparam_lgbm.csv`, `hparam_sage.csv` (відбір за PR-AUC на валідації).

## Реєстр моделей

`models/registry.json` містить для кожної моделі: `name`, `file`, `sha256`, `f1_test`, `f1_bp` (= round(F1 * 10000)), `threshold`, `trained_at`, `seed`, `data_split`, а також файл і хеш скейлера. `scoring.load_best_model()` обирає модель із найкращим `f1_test` і перевіряє SHA-256 файлів.

## API оцінювання (`src/scoring.py`)

```python
from ml.src import scoring as S
S.load_best_model()        # {'name', 'model', 'threshold', 'f1_test', 'f1_bp', 'sha256'}
S.score_step(40)           # DataFrame[txId, prob] для всіх вузлів кроку
S.explain(tx_id, k=5)      # top-k ознак зі знаковими внесками LightGBM (pred_contrib)
S.input_hash(40)           # SHA-256 канонічних байтів матриці ознак кроку
S.neighbors(tx_id, order=2)  # сусіди до order кроків з оцінками
```

`input_hash`: байти `txId` (int64, little-endian), потім матриця ознак (167 стовпців, float32, little-endian, порядок C), рядки за зростанням `txId`.

## Структура

```
ml/
  src/        config.py, data.py, prepare.py, common.py, train.py, evaluate.py, figures.py, scoring.py
  notebooks/  01_eda.ipynb
  models/     lr.joblib, lgbm.txt, sage.pt, scaler.joblib, registry.json
  results/    метрики, гіперпараметри, порівняння
  figures/    рисунки (PNG, 150 dpi) і CAPTIONS.md
  tests/      pytest
  cache/      оброблені дані (не комітяться)
  MODEL_CARD.md
```

## Експерименти (етап 2)

`python -m ml.src.experiments` (усі сім експериментів, близько 11 хв; `--only 1,4` для вибіркового запуску):
значущість і NFR-01/02, стійкість, залежність від обсягу даних, атаки ухилення й захист, версії моделі та дрейф, дослідження порогу, час оцінювання (NFR-03).
Результати: `results/exp_*.json|csv`, рисунки `figures/exp_*.png`, підписи `figures/EXP_CAPTIONS.md`, версії моделей `models/registry_versions.json` (`lgbm_v2.txt`).
Перенавчання й дрейф для оракула: `ml/src/versioning.py` (`retrain(upto_step)`, `drift_report`, `detect_drift`).
