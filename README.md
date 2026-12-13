# Виявлення відмивання коштів на графі транзакцій: ML, оракул і смарт-контракти

Тема №12 курсу «Блокчейн-технології». Модель оцінює ймовірність того, що біткоїн-транзакція шахрайська (набір Elliptic).
Сервіс-оракул записує рішення вище порога в ланцюг разом із версією моделі та хешем вхідних даних. Справа ведеться в контракті
(скінченний автомат), докази лежать поза ланцюгом зашифрованими, у ланцюгу – їх SHA-256. Інтерфейс працює в браузері.

## Архітектура

```
Браузер (React, ethers v6, гаманець)
   │  HTTP/JSON                    │  підписані транзакції
   ▼                               ▼
API (FastAPI) ── БД, сховище доказів       Блокчейн (Hardhat / Sepolia)
   │                                        AuditLog · EntityRegistry · CaseManager
   ▼                                              ▲
Оракул (web3.py) ── ML-модуль (LightGBM, GraphSAGE, LR)
```

| Каталог | Зміст |
|---|---|
| `contracts/`, `test/`, `scripts/` | Контракти Solidity 0.8.28 (OpenZeppelin 5.1), 69 тестів, розгортання, сценарії |
| `ml/` | Конвеєр даних, навчання, оцінювання, експерименти, картка моделі (`ml/MODEL_CARD.md`) |
| `oracle/` | Сервіс-оракул: повтори, ідемпотентність, журнал JSONL |
| `api/` | REST API з індексатором подій і зашифрованим сховищем доказів (`docs/API.md`, `/docs`) |
| `frontend/` | Вебінтерфейс (ролі: аналітик, керівник, адміністратор, аудитор) |
| `experiments/` | Стенди для вимірювань: затримка, газ, навантаження, атаки, централізований варіант, вартість |
| `docs/` | Звіт газу, Slither, скриншоти наскрізного сценарію (`docs/screens/`), `RUN.md` |

## Запуск

Докладно: [`docs/RUN.md`](docs/RUN.md). Коротко:

```bash
docker compose up --build            # усе разом; потрібні data/elliptic/*.csv та ml/models/
```

або вручну:

```bash
pip install -r requirements.txt && npm ci
npx hardhat node
npm run deploy:local && npm run seed:local
python -m uvicorn api.main:app --port 8000
python -m oracle.main watch
cd frontend && npm install && npm run dev
```

Дані: завантажте набір Elliptic (`elliptic_txs_features.csv`, `elliptic_txs_classes.csv`, `elliptic_txs_edgelist.csv`) у `data/elliptic/`.

## Відтворення результатів

| Що | Команда |
|---|---|
| Підготовка даних і навчання моделей (seed 42) | `python -m ml.src.prepare && python -m ml.src.train && python -m ml.src.evaluate` |
| Експерименти з моделями (≈ 11 хв) | `python -m ml.src.experiments` |
| Тести контрактів і покриття | `npm test` · `npm run coverage` |
| Статичний аналіз | `npm run slither` |
| Газ | `npm run gas` · `npx hardhat run experiments/chain_scaling.ts` |
| Затримка в ланцюзі | `npx hardhat run experiments/chain_latency.ts` (локально) або `--network sepolia` |
| Централізований варіант | `python -m experiments.central_bench` |
| Навантаження | `python -m experiments.load_test` · `python -m experiments.analyze_load` |
| Атаки на контракти | `npx hardhat run experiments/attacks.ts` |
| Атаки на API, сховище, оракул | `python -m experiments.attacks_offchain` |
| Графіки й зведення | `python experiments/analyze_chain.py` · `python experiments/cost_model.py` |
| Тести Python | `python -m pytest ml/tests api/tests oracle/tests -q` |

Сирі результати вимірювань: `experiments/results/`, `ml/results/`. Графіки: `experiments/figures/`, `ml/figures/`.

## Sepolia

Розгортання потребує змінних середовища (див. `.env.example`): `SEPOLIA_RPC_URL`, `DEPLOYER_PRIVATE_KEY`, ключі ролей, `ETHERSCAN_API_KEY`.

```bash
npx hardhat run scripts/deploy.ts --network sepolia
npx hardhat run scripts/seed.ts --network sepolia
```

| Контракт | Адреса в Sepolia |
|---|---|
| AuditLog | [`0xFC54097ECFd58EeEADf4Dc82e4a6fF80D6aEBeDD`](https://sepolia.etherscan.io/address/0xFC54097ECFd58EeEADf4Dc82e4a6fF80D6aEBeDD#code) (код верифіковано) |
| EntityRegistry | [`0x716efAaD46737D014310c6eDE124844dc5F3558E`](https://sepolia.etherscan.io/address/0x716efAaD46737D014310c6eDE124844dc5F3558E#code) (код верифіковано) |
| CaseManager | [`0x2EB6b82B66471a879E4A521Aa8ef55379C786F17`](https://sepolia.etherscan.io/address/0x2EB6b82B66471a879E4A521Aa8ef55379C786F17#code) (код верифіковано) |

Головний сценарій (`scripts/scenario.ts --network sepolia`) пройдено повністю: позначка оракула → справа → призначення → доказ → ескалація → закриття, перевірка цілісності справжнього і підміненого файлу, історія з подій `ActionLogged`. Замір затримки: `experiments/results/latency_sepolia.csv` (запуск обірвався на 60-й операції через тайм-аут з'єднання з RPC, тому n = 59).

## Ключові результати

| Показник | Значення |
|---|---|
| F1 / PR-AUC найкращої моделі (LightGBM, тест, кроки 35–49) | 0,784 / 0,799 (логістична регресія: 0,381 / 0,214) |
| Газ flagEntity / addEvidence (після оптимізації) | ≈ 98 тис. / ≈ 117 тис. |
| Покриття контрактів тестами | 100 % рядків, 94,4 % гілок |
| Затримка (локально, блок 2 с) / централізований сервер | ≈ 2008 мс / ≈ 11 мс |
| Затримка в Sepolia (59 транзакцій) | середня ≈ 16,0 с, медіана ≈ 12,2 с, p95 ≈ 25,0 с (NFR-04: ≤ 30 с – виконано) |
| Пропускна здатність при 10–200 користувачах | ≈ 54–85 оп/с; вузьке місце – ML-кінцева точка API |
| Атаки: контракти / API, сховище, оракул | 8 з 8 / 19 з 19 (після виправлення 8 слабких місць) |

Обмеження: після кроку 43 (закриття dark-market) F1 усіх моделей падає до ≈ 0,03; у Sepolia окремі транзакції чекають 2–4 блоки (максимум ≈ 48 с), тому p95 близький до межі NFR-04.
