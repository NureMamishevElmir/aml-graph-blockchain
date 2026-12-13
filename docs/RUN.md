# Запуск

## Одна команда (Docker)

```bash
docker compose up --build
```

Сервіси: `chain` (вузол Hardhat, :8545), `deploy` (одноразово розгортає контракти й реєструє моделі з
`ml/models/registry.json`), `db` (PostgreSQL 16), `api` (:8000, документація `/docs`), `oracle` (режим `watch`),
`frontend` (:5173, збірка з `./frontend`). Потрібні змонтовані `data/elliptic/*.csv` і `ml/models/`
(`registry.json` з навчання). Запуск кроку: `curl -X POST "http://localhost:8000/api/oracle/run?step=43"`.
Секрети (`EVIDENCE_KEY`, `PINATA_JWT`) беруться із середовища або файлу `.env`; без них працюють локальні тестові
значення. Оракул у Docker підписує транзакції акаунтом №1 Hardhat; інший ключ задається змінною
`DOCKER_ORACLE_PRIVATE_KEY` (не `ORACLE_PRIVATE_KEY`, щоб ключ для Sepolia з `.env` не потрапив у локальну мережу). Вузол Hardhat не зберігає стан між запусками: при перезапуску `chain`
контейнер `deploy` потрібно виконати знову (`docker compose up deploy`).

## Вручну (розробка)

```bash
pip install -r requirements.txt && npm ci
npx hardhat node                                   # термінал 1: локальний ланцюг
npm run deploy:local && npm run seed:local         # термінал 2: контракти і версії моделі
python -m uvicorn api.main:app --port 8000         # термінал 3: API
python -m oracle.main watch                        # термінал 4: оракул (або `run --step 43` разово)
cd frontend && npm install && npm run dev          # термінал 5: інтерфейс, http://localhost:5173
```

Ролі локальної мережі: акаунт 0 — адміністратор, 1 — оракул, 2 — керівник, 3 і 4 — аналітики.
Тести: `python -m pytest api/tests oracle/tests -q` (інтеграційні піднімають власний вузол на порту 8547;
виключити: `-m "not integration"`).
