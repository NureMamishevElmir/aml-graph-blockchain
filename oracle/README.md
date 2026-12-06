# Оракул

Читає ознаки кроку Elliptic, оцінює всі вузли моделлю, позначає найризикованіші в `EntityRegistry`
(`flagEntity`) і відкриває справи (`openCase`). Ключ оракула має роль `ORACLE_ROLE` у контрактах.

## Запуск

```bash
# з кореня репозиторію; вузол і контракти вже розгорнуті (див. docs/RUN.md)
python -m oracle.main run --step 43       # один крок, результат у JSON
python -m oracle.main watch               # довгоживучий режим: бере кроки з черги step_queue
python -m oracle.main enqueue --step 44   # додати крок у чергу
python -m oracle.main ensure-model        # зареєструвати модель з registry.json в AuditLog (роль адміністратора)
```

`POST /api/oracle/run?step=N` додає крок у чергу й чекає результат, якщо `watch` працює (серцебиття
в БД); інакше API виконує крок самостійно в своєму процесі.

## Алгоритм кроку

1. `load_best_model()` перевіряє SHA-256 ваг; оракул додатково перераховує хеш файлу й перевіряє
   `AuditLog.isActiveModel(modelHash)` **до** будь-яких обчислень. Інакше — `ModelIntegrityError`, жодного запису.
2. `score_step` оцінює всі вузли, `input_hash` рахує хеш вхідних даних; оцінки зберігаються в таблицях
   `scores` (txId, step, prob, modelHash) і `step_meta`.
3. Відбираються вузли з `prob >= поріг`, не більше `MAX_CASES_PER_STEP` найвищих.
4. Для кожного: якщо `isFlagged` — позначку пропускаємо; інакше `flagEntity(txHash, round(prob*10000),
   modelHash, step, inputHash)`; далі `openCase(txHash)`, якщо справи ще немає. Перед кожним повтором
   стан ланцюга перечитується, тому подвійної обробки немає (також після збою посеред кроку).
   Повторний запуск того самого кроку нічого не надсилає.
5. Надсилання: нонс береться з `pending`, мережеві помилки й конфлікти нонса повторюються з
   експоненційною затримкою (`TX_RETRIES`, `TX_BACKOFF`), відхилення контракту фіксується в журналі й не
   зупиняє решту вузлів.

Таблиця `processed (step, tx_hash, status)` фіксує виконане (`flagged`, `case_opened`); рішення про
пропуск ухвалюється за станом ланцюга, бо локальну мережу Hardhat можна перезапустити.

## Журнали

Кожна операція — JSON-рядок у `oracle/logs/oracle.jsonl` (`ORACLE_LOG`) і запис у таблиці `oracle_ops`.
Події: `model_verified`, `step_scored` (час обчислень без звернень до ланцюга: `compute_seconds`,
НФВ-03 ≤ 10 с на ~5000 вузлів), `entity_flagged`, `case_opened` (з `gas_used`), `skipped_already_processed`,
`tx_retry`, `tx_failed`, `step_done`.

## Змінні середовища

| Змінна | Призначення | Типово |
|---|---|---|
| `ORACLE_PRIVATE_KEY` | ключ оракула. Лише для localhost (chainId 31337) є запасний — відомий ключ акаунта №1 Hardhat | — |
| `ADMIN_PRIVATE_KEY` / `DEPLOYER_PRIVATE_KEY` | ключ адміністратора для `ensure-model` (на localhost — акаунт №0) | — |
| `FLAG_THRESHOLD` | поріг ймовірності | `threshold` моделі з реєстру |
| `MAX_CASES_PER_STEP` | максимум справ за крок | `20` |
| `TX_RETRIES`, `TX_BACKOFF` | кількість повторів і початкова затримка, с | `5`, `1.0` |
| `ORACLE_LOG` | файл журналу | `oracle/logs/oracle.jsonl` |
| `ORACLE_SCORER=fake` | детермінований тестовий постачальник оцінок (без ML) | — |
| `RPC_URL`, `NETWORK`, `DATABASE_URL` | як в API | див. `api/README.md` |

`ensure_model_registered(chain, model)` (модуль `oracle.service`) реєструє модель в `AuditLog`, якщо її
там немає; повторний виклик безпечний.

## Тести

```bash
python -m pytest oracle/tests -m "not integration" -q   # юніт-тести
python -m pytest oracle/tests -m integration -q         # піднімає npx hardhat node на порту 8547
```
