# Контракт між інтерфейсом, API та оракулом

Усі шляхи під префіксом `/api`. Відповіді JSON, UTF-8. Базова адреса за замовчуванням `http://localhost:8000`.
Джерело істини для станів справ і журналу — **ланцюг**; API лише швидко віддає те, чого в ланцюгу немає
(оцінки всіх вузлів, ознаки, пояснення, сусіди, файли) і кеш подій для списків.

## Конфігурація

`GET /api/config`
```json
{ "chainId": 31337, "rpcUrl": "http://127.0.0.1:8545", "explorerTxUrl": "",
  "contracts": { "AuditLog": "0x…", "EntityRegistry": "0x…", "CaseManager": "0x…" },
  "ipfsGateway": "http://localhost:8000/api/evidence/file/" }
```
`explorerTxUrl` — шаблон, наприклад `https://sepolia.etherscan.io/tx/` (порожній для локальної мережі).

## Модель і оцінки

* `GET /api/health` → `{ "status": "ok", "chain": true, "db": true, "model": "lightgbm" }`
* `GET /api/model` → активна модель: `{ "name", "sha256", "f1Bp", "threshold", "registeredOnChain": true, "all": [ {name, sha256, f1Bp, onChain} ] }`
* `GET /api/steps` → `[ { "step": 43, "nodes": 4100, "flagged": 12 } ]`
* `GET /api/steps/{step}/scores?top=50` → `[ { "txId": "123", "txHash": "0x…", "prob": 0.93, "scoreBp": 9300, "flagged": true, "caseId": 5|null } ]` за спаданням оцінки
* `GET /api/transactions/{txId}` →
```json
{ "txId": "123", "txHash": "0x…", "step": 43, "prob": 0.93, "scoreBp": 9300, "threshold": 0.8,
  "modelHash": "0x…", "inputHash": "0x…", "label": "illicit|licit|unknown",
  "factors": [ { "feature": "local_feat_12", "contribution": 1.27, "value": 3.1 } ],
  "neighbors": [ { "txId": "456", "order": 1, "prob": 0.7, "direction": "in|out" } ],
  "onChain": { "flagged": true, "scoreBp": 9300, "modelHash": "0x…", "caseId": 5 } }
```
`txHash` = `keccak256(utf8(txId))` (десятковий рядок), як у `scripts/lib/common.ts`.

## Справи (кеш подій + читання ланцюга)

* `GET /api/cases?analyst=0x…&status=InProgress&sort=score` → `[ { "id", "txId", "txHash", "status", "analyst", "scoreBp", "openedAt", "openTx" } ]`
* `GET /api/cases/{id}` → як елемент списку + `conclusionHash`, `evidence: [ { "index", "cid", "contentHash", "author", "addedAt", "txHash" } ]`, `decision` (як відповідь `/api/transactions/{txId}`), `history: [ { "action", "actor", "blockNumber", "timestamp", "txHash" } ]`

## Аудит

* `GET /api/audit?caseId=5&limit=200` → записи `ActionLogged`, прочитані **з ланцюга**: `{ "action": "CASE_OPENED", "actionHash", "actor", "ref", "dataHash", "timestamp", "blockNumber", "txHash" }`
* `GET /api/audit/models` → версії моделі з `AuditLog` (хеш, uri, F1, активна)

## Докази (файли поза ланцюгом)

* `POST /api/evidence/upload` (multipart `file`, поле `caseId`) → `{ "cid", "sha256", "size", "encrypted": true }`. Файл шифрується AES-256-GCM перед збереженням; `sha256` рахується **від оригіналу** і саме його підписує аналітик у `addEvidence`. Сховище: Pinata (якщо `PINATA_JWT`), інакше локальне контентно-адресоване сховище `api/storage/`.
* `GET /api/evidence/file/{cid}` → розшифрований файл
* `POST /api/evidence/verify` (multipart `file`, поля `caseId`, `index`) → `{ "ok": false, "fileHash": "0x…", "chainHash": "0x…" }` — порівнює з `EntityRegistry.evidenceAt`

## Оракул

* `GET /api/oracle/status` → `{ "address", "running", "lastStep", "processed", "pending", "lastError" }`
* `POST /api/oracle/run?step=43` → `{ "step", "scored", "flagged", "casesOpened", "txHashes": [...], "seconds": 3.2 }`

## Помилки

`{ "error": "CODE", "message": "Опис українською" }` з відповідним HTTP-статусом (400, 404, 409, 503).

## Ролі та екрани інтерфейсу

| Роль (з ланцюга) | Екрани |
|---|---|
| ANALYST_ROLE | «Мої справи» (список за спаданням оцінки), картка справи (рішення моделі, сусіди, докази, завантаження доказу, передача керівнику) |
| SUPERVISOR_ROLE | «Усі справи», призначення, повернення на доопрацювання, закриття |
| DEFAULT_ADMIN_ROLE | «Адміністрування»: ролі, версії моделі, пауза, заміна оракула |
| будь-хто (аудитор) | «Рішення моделі», «Журнал аудиту» (з ланцюга), перевірка цілісності файлу |

Помилки контрактів декодуються з ABI (`AccessControlUnauthorizedAccount`, `InvalidTransition`, …) і показуються українською.

## Примітки реалізації

* `ref` у `GET /api/audit` — рядок (для `ENTITY_FLAGGED` це `uint256(txHash)`, що не вміщується в JSON-число).
* `GET /api/audit/models` повертає `{ id, modelHash, uri, f1Bp, active, registeredAt }`.
* `GET /api/cases`: `sort=score` (за спаданням оцінки), `sort=opened` (типово, нові першими), `sort=id`.
  `txId` у елементах списку — `null`, якщо вузол ще не оцінювався в цьому середовищі.
* `POST /api/oracle/run` повертає, крім зазначених, додаткові поля `computeSeconds` (час обчислень без запису в
  ланцюг), `candidates`, `skipped`, `failed`, `modelHash`, `threshold`, `gasFlag`, `gasOpen`.
* `neighbors[].direction`: `in` — попередник (ancestor) у графі, `out` — нащадок.
* Додаткові коди помилок: `TX_NOT_SCORED`, `STEP_NOT_FOUND`, `CASE_NOT_FOUND`, `EVIDENCE_NOT_FOUND`,
  `FILE_NOT_FOUND`, `NO_MODEL`, `CHAIN_UNAVAILABLE`, `ORACLE_UNAVAILABLE`, `ORACLE_FAILED`, `BAD_REQUEST`.
