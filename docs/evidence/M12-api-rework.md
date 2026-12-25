# M12 H-04 — REWORK round 1: P2-1 idempotency + P3-1 archived title

- **Дата:** 2026-12-25
- **Ветка:** `m12-04-api` (поверх `c83e846`; история не переписана)
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`
- **Коммит исправления:** `956902c65fb9c635fc5cc43b3d03876e4e2b8a30` `fix(M12-H-04): make clientMessageId idempotency single-flight`
- **HEAD:** коммит с этим evidence поверх `956902c`
- **База:** `m12-integration @ 4427630`; `main` / `m12-integration` не изменялись, merge не выполнялся.

## Что исправлено

### P2-1 — `clientMessageId` single-flight + поиск вне окна 500

`backend/app/modules/copilot/service.py`:

1. **Поиск повтора без `LIMIT 500`** (`_existing_turn`): два запроса к `copilot.authorized_messages(user_id, customer_ids, session_id)`:
   - user-строка: `WHERE role = 'user' AND client_message_id = CAST(:cid AS uuid) ORDER BY seq LIMIT 1`;
   - assistant-строка: `WHERE role = 'assistant' AND seq = :user_seq + 1 LIMIT 1`;
   - DTO turn строится только из этих двух строк (suggestions подтягиваются по `message_id`), поэтому повтор работает при любом числе сообщений в сессии.
2. **Сериализация turn'а** (`post_message` + `_lock_message_client_id`):
   - после первой проверки статуса сессии и **до** idempotent lookup берётся `pg_advisory_xact_lock(hashtextextended(:lock_key, 0))` с ключом `copilot:message:{session_id}:{client_message_id}`;
   - после получения lock сессия перечитывается и статус `ARCHIVED` проверяется ещё раз; затем `_existing_turn`;
   - lock транзакционный (`pg_advisory_xact_lock`), держится до commit транзакции запроса (`deps.get_session` → `with session.begin()`), поэтому ожидающий конкурентный запрос после пробуждения видит уже закоммиченный полный turn и возвращает `200 created=false` без нового assistant/suggestions/аудита.
3. **Почему корректно при READ COMMITTED и без дедлоков:**
   - PostgreSQL default isolation — READ COMMITTED: после ожидания advisory lock каждый следующий statement получает свежий snapshot и видит закоммиченные строки первого запроса;
   - ключ включает `session_id` и `client_message_id`: разные сессии/пользователи и разные cid не сериализуются между собой (проверено тестом);
   - порядок локов: advisory lock берётся первым, затем `append_message` берёт `FOR UPDATE` строки сессии, `create_suggestion` — `FOR SHARE`; один запрос держит только один advisory-ключ и никогда не запрашивает второй, поэтому цикла ожидания нет. Разные cid одной сессии могут ждать только на строке сессии, не на advisory друг друга.
4. **Replay-путь** по-прежнему не вызывает `screen_content`, интентов/инструментов, LLM/egress и не пишет аудит; `ARCHIVED` проверяется до idempotent lookup (409).
5. **0047 не изменялась**: definer-функции, append-only/CAS-триггеры и миграции 0043–0047 не тронуты.

### P3-1 — PATCH title на ARCHIVED → 409

`patch_session`: при `previous_status != "OPEN"` и `context is not None or body.title is not None` сразу поднимается `CopilotSessionArchived` до вызова `copilot.update_session`; аудит не пишется, title в БД не меняется. Повторный `PATCH {"status":"ARCHIVED"}` остаётся идемпотентным 200.

## Тесты (новые, реальная БД)

`backend/tests/test_m12_api.py`:
- `test_client_message_id_replay_after_500_messages_and_scope`: 500 seeded сообщений → первый turn с cid `201` (seq 501/502, NOTE suggestion), повтор → `200` с теми же id/seq/suggestions/toolCalls, счётчики и строки не меняются, `screen_content` вызван 1 раз (на первом входе), тот же cid в другой сессии того же пользователя → `201` и seq 1.
- `test_client_message_id_concurrent_single_flight`: 6 параллельных воркеров (отдельные `create_app`/`TestClient`/DB-соединения, общий barrier) с одним cid → ровно `[200 × 5, 201 × 1]`, одинаковый turn, 2 сообщения (1 assistant), 1 `PROPOSED NOTE` suggestion, 2 audit `COPILOT_MESSAGE_APPENDED`.
- `test_client_message_id_single_flight_is_per_session`: два параллельных запроса с одним cid в разных сессиях одного пользователя → оба `201`, независимые turn'ы.
- `test_archived_session_rejects_cid_replay_and_title_patch`: cid-повтор в архиве → `409 COPILOT_SESSION_ARCHIVED`; `PATCH title` в архиве → `409 COPILOT_SESSION_ARCHIVED`, title не изменился, новых `COPILOT_CONTEXT_CHANGED`/`COPILOT_SESSION_ARCHIVED` аудитов нет.

## RED → GREEN (фактические exit codes)

| # | Команда | Exit | Результат |
|---|---|---:|---|
| R1 | RED до фикса: `pytest -q tests/test_m12_api.py -k "client_message_id or archived_session"` (shared TestClient) | **1** | `2 failed, 2 passed, 14 deselected` — replay после 500 вернул `201` с assistant seq 503; PATCH title archived вернул `200` |
| R2 | RED до фикса после перевода конкурентного теста на отдельные `TestClient`/соединения: `pytest -q tests/test_m12_api.py -k "concurrent_single_flight or single_flight_is_per_session"` | **1** | `1 failed, 1 passed, 16 deselected` — статусы `[200, 200, 201, 201, 201, 201]` вместо `[200×5, 201]` |
| G1 | После фикса: `pytest -q tests/test_m12_api.py -k "client_message_id or archived_session"` | **0** | `4 passed, 14 deselected, 1 warning in 9.35s` |
| G2 | `pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | `454 passed, 1 warning in 29.59s` |
| G3 | 3 повтора: `pytest -q tests/test_m12_api.py -k "concurrent_single_flight or single_flight_is_per_session"` | **0** (×3) | каждый прогон `2 passed, 16 deselected` |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies`; `Contracts: 2 kept, 0 broken.` |
| G7 | Контракт: `git diff --exit-code HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | файлы не менялись в rework |
| G8 | `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0** | `openapi-typescript 7.13.0`, diff пуст (byte-stable) |
| G9 | `git diff --exit-code m12-integration -- backend/alembic/versions/0043_m9_agent_control.py ... 0047_copilot_schema.py` | **0** | 0043–0047 не изменены, 0047 не тронута |
| G10 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 (raw rg), 0 matches** | `forbidden_matches=0` |

## Изменённые файлы

- `backend/app/modules/copilot/service.py` — single-flight lock, cid lookup без `LIMIT 500`, archived title guard.
- `backend/tests/test_m12_api.py` — 4 новых DB-теста (500+ replay/scope, concurrent 6, per-session 2, archived replay/title).
- `docs/evidence/M12-api-rework.md` — этот файл.

`contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, `0047` и замороженные файлы не изменялись.
