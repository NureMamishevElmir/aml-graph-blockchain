# API (FastAPI)

REST-інтерфейс до оцінок моделі, справ, журналу аудиту та доказів. Контракт — `docs/API.md`,
інтерактивна документація — `http://localhost:8000/docs` (OpenAPI, українські описи).
Джерело істини для справ і журналу — ланцюг; БД зберігає оцінки всіх вузлів, кеш подій для списків
і метадані доказів.

## Запуск

```bash
pip install -r requirements.txt
npx hardhat node                                      # термінал 1
npm run deploy:local && npm run seed:local            # термінал 2 (з кореня репозиторію)
python -m uvicorn api.main:app --port 8000            # з кореня репозиторію
```

Кореневий `.env` підхоплюється автоматично (`.env.example` — шаблон). За замовчуванням БД — SQLite
`data/aml.db`; для PostgreSQL задайте `DATABASE_URL=postgresql+psycopg2://aml:aml@host:5432/aml`.

## Змінні середовища

| Змінна | Призначення | Типово |
|---|---|---|
| `RPC_URL` | вузол блокчейну | `http://127.0.0.1:8545` |
| `NETWORK` | ім'я файлу `deployments/<NETWORK>.json` з адресами | `localhost` |
| `AUDIT_LOG_ADDRESS`, `ENTITY_REGISTRY_ADDRESS`, `CASE_MANAGER_ADDRESS` | перевизначення адрес | з файлу розгортання |
| `DATABASE_URL` | SQLAlchemy URL | `sqlite:///data/aml.db` |
| `EVIDENCE_KEY` | ключ AES-256-GCM (64 hex або base64) | генерується в `api/storage/.devkey` |
| `EVIDENCE_DIR` | каталог сховища доказів | `api/storage` |
| `PINATA_JWT` | якщо задано, шифртекст додатково йде в IPFS через Pinata | порожньо (лише локально) |
| `PINATA_GATEWAY` | шлюз для читання з IPFS, якщо локальної копії немає | порожньо |
| `PUBLIC_API_URL`, `PUBLIC_RPC_URL`, `IPFS_GATEWAY`, `EXPLORER_TX_URL` | значення для `/api/config` | локальні |
| `MODELS_REGISTRY` | шлях до `registry.json` | `ml/models/registry.json` |
| `ORACLE_RUN_WAIT` | скільки секунд `POST /api/oracle/run` чекає на довгоживучий оракул | `300` |
| `ML_DISABLED=1` | не підключати `ml.src.scoring` (пояснення і сусіди будуть порожні) | — |

## Складові

* `main.py` — застосунок і ендпоінти; помилки мають вигляд `{ "error": "CODE", "message": "…" }`;
* `indexer.py` — фонова задача: читає події `CaseManager`/`EntityRegistry` від останнього проіндексованого
  блока (`kv.indexed_block`) і складає справи, докази та історію в БД; після кожної події стан справи
  перечитується з ланцюга. Після перезапуску локального вузла індекс будується заново;
* `evidence.py` — AES-256-GCM (nonce 12 байт + шифртекст + тег), контентно-адресоване сховище:
  `cid = "bafy" + base32(sha256(шифртекст))`. `sha256` у відповіді рахується від **оригіналу**: саме його
  аналітик записує в `addEvidence`. На ланцюг файли й персональні дані не потрапляють;
* `mlbridge.py` — ознаки (`explain`), сусіди (`neighbors`) і мітка з `ml.src.scoring`; якщо ML недоступний,
  відповідні поля порожні;
* `db.py`, `chain.py`, `config.py` — модель БД, обгортка web3, налаштування (використовуються й оракулом).

## Тести

```bash
python -m pytest api/tests -q            # юніт-тести (підроблений ланцюг, SQLite у тимчасовому каталозі)
python -m pytest oracle/tests api/tests  # разом з інтеграційними (потрібні node/npx, порт 8547 вільний)
```
