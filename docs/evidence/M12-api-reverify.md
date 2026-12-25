# M12 H-04 — независимая проверка REWORK round 1 (Verifier, round 2)

- **Вердикт:** **READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 0. Оба замечания прошлого раунда (**P2-1** идемпотентность `clientMessageId`, **P3-1** `PATCH title` архивной сессии) закрыты; регресс всего прежнего набора зелёный, новых дефектов не выявлено.
- **Проверенный HEAD:** `532c8c1fb4d35937471f328b75788be11cfd9ea1` (`docs(M12-H-04): add CLEAN round 2 evidence (no comment changes)`), ветка `m12-04-api` = `origin/m12-04-api`.
- **Проверяемый код:** `956902c65fb9c635fc5cc43b3d03876e4e2b8a30` (`fix(M12-H-04): make clientMessageId idempotency single-flight`); `git diff --exit-code 956902c 532c8c1 -- '*.py'` = **0**; `git diff --exit-code 2ed27a2 532c8c1 -- '*.py'` = **0**. Поверх кода — только evidence-коммиты (`2ed27a2`, `532c8c1`) и этот отчёт.
- **База:** `m12-integration @ 44276308f93d522565d699e7650a48f4b854e574`; `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`; `main`/`m12-integration` не изменялись, merge не выполнялся.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`.
- **БД:** disposable `cyberjab_test` (localhost:5432, PostgreSQL 18), runtime-роль `cyberjab_app`, владелец `cyberjab_migrator`, head `0047`; пересобрана `m3-e2e-prepare.mjs` (exit 0, `M3 test database prepared at head 0047.`).
- **Дата:** 2026-12-25 UTC / 2026-12-24 Pacific.
- **Артефакты проверки (вне репозитория):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-04-verify\` (probe-скрипты, логи; SHA-256 в §6); секретов/сырых логов/URL с паролями в evidence нет.

## 1. Дельта rework и границы изменений

| Проверка | Exit | Факт |
| --- | ---: | --- |
| `git diff --name-only c83e846..956902c` | 0 | только `backend/app/modules/copilot/service.py`, `backend/tests/test_m12_api.py` (production-код и тесты) |
| `git diff --numstat c83e846..956902c -- backend/tests/test_m12_api.py` | 0 | **335 добавлено, 0 удалено** (чисто аддитивные тесты; старые проверки не ослаблены) |
| `git diff --exit-code 956902c 532c8c1 -- '*.py'` / `2ed27a2 532c8c1 -- '*.py'` | **0 / 0** | evidence/CLEAN-коммиты не меняли Python-код |
| `git diff --exit-code c83e846..956902c -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | 0 | контракты/`generated.ts` не изменялись в rework |
| `git diff --exit-code m12-integration -- backend/alembic/versions/0043_m9_agent_control.py 0044_m10_hunt_hypotheses.py 0045_harness_schema.py 0046_hunt_report_product.py 0047_copilot_schema.py` | 0 | `0043–0047` не тронуты; `0047` не изменялась |
| `git diff --exit-code 4427630..HEAD -- <замороженные harness/hunting/customers/memory/products/relevance + modules/copilot/{contracts,policy,intents,redaction,templates,agents,errors,retention}.py + 0047>` | 0 | замороженные файлы H-01/H-03 не изменялись |
| `rg -n 'pytest\.mark\.(skip\|xfail)\|pytest\.skip\|time\.sleep' backend/tests/test_m12_api.py` | 0 (только существующий `db = pytest.mark.skipif(...)` на строке 158) | новых skip/xfail/сон-обходов в тестах нет |

Аудит новых тестов Engineer: 4 DB-теста (`replay_after_500...`, `concurrent_single_flight`, `single_flight_is_per_session`, `archived_session_rejects_cid_replay_and_title_patch`) — чистые добавления, без удаления/ослабления прежних ассертов. Конкурентный тест использует **отдельные `create_app`/`TestClient` на каждый из 6 воркеров** и `threading.Barrier` (реальные отдельные соединения), а не общий клиент; ассерты проверяют статусы, идентичность turn, счётчики строк/предложений и аудит. Наши независимые пробы ниже подтверждают это поведение отдельно от тестов Engineer.

## 2. Независимые команды и фактические exit codes (round 2)

| # | Команда (worktree; для БД экспортированы `TEST_DATABASE_URL(_MIGRATOR)` на `cyberjab_test`) | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| R0 | `EXPECTED_HEAD=0047 node scripts/m3-e2e-prepare.mjs` | **0** | down/up до `0047 (head)`, seed/fixtures/relevance; `M3 test database prepared at head 0047.` |
| R1 | `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | **`454 passed, 1 warning in 29.01s`** (ожидалось ≥454; warning StarletteDeprecationWarning) |
| R2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.97s` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies`; `Contracts: 2 kept, 0 broken.` |
| R6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 (raw rg), matches = 0** | 0 совпадений (raw `rg` exit 1 = «нет матчей») |
| R7 | `uv run --project backend python backend/export_openapi.py` → нормализация CRLF→LF → `git diff --exit-code -- contracts/analyst/openapi.json` | **0 / 0** | export перезаписал (CRLF), после LF diff с `HEAD` пуст |
| R8 | `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0** | `openapi-typescript 7.13.0`, diff пуст (byte-stable) |
| R9 | собственный `openapi_diff.py` (`4427630` vs `HEAD`) | **0** | `added_paths=5`, `removed_paths=0`, `changed_existing_paths=0`; `added_schemas=15`, `removed_schemas=0`, `changed_schemas=0`; `other_changed=[]` (идентично прошлому раунду) |
| R10 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без ошибок |
| R11 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; `built in 372ms`; только pre-existing warning о chunk >500 kB |
| R12 | собственный прежний **`verify_probes.py`** (тот же файл, SHA-256 неизменён; 13 секций, ASGI TestClient + реальный Postgres под `cyberjab_app`, свои фикстуры/cleanup) | **0** | **`SUMMARY checks_passed=447 sections_failed=0`**; наблюдение прошлого раунда теперь: `PATCH title on archived session -> 409 {"code":"COPILOT_SESSION_ARCHIVED",...}` |
| R13 | собственный новый **`round2_probes.py`** (341 проверка: >500 replay, 6-воркерная конкурентность на отдельных клиентах/соединениях с barrier, разные сессии/cid, архив) | **0** | **`ROUND2_CHECKS=341`**, JSON-сводка в §3 |
| R14 | `git diff --exit-code 956902c 532c8c1 -- '*.py'`; `2ed27a2 532c8c1 -- '*.py'` | **0 / 0** | проверяемый код `956902c` не изменён evidence/CLEAN-коммитами |

## 3. Независимые round-2 HTTP/DB-пробы (`round2_probes.py`, 341 проверка, exit 0)

Все запросы — через ASGI (`TestClient(create_app(...))`) и реальный Postgres под runtime-ролью `cyberjab_app`; мигратор — только фикстуры/cleanup/проверка строк. `screen_content` обёрнут счётчиком, `post_message` — spy для фактического `PostMessageOut.created`.

| Область | Фактически проверено и результат |
| --- | --- |
| **P2-1 replay после >500 сообщений** | 250 turn'ов через `POST /messages` → в БД ровно 500 сообщений. Первый turn с `clientMessageId=X` (NOTE): **201**, `created=true`, seq `501/502`, 1 `PROPOSED NOTE`, `screen_content` вызван 1 раз; повтор того же `X`: **200**, `created=false`, `screen_content` **не** вызван, turn идентичен по user/assistant id+seq+suggestions+toolCalls и assistant content; `copilot.messages/suggestions` и аудит не изменились (502 сообщения, 1 suggestion, 502 `COPILOT_MESSAGE_APPENDED`); session detail counts прежние (502/1). Тот же `X` в **другой сессии** того же пользователя → **201**, `created=true`, seq `1/2`, другие id. |
| **P2-1 конкурентность (6 клиентов/соединений + barrier)** | NOTE-интент, 3 независимых прогона: в каждом статусы ровно `[200×5, 201]`, `created` = `[true×1, false×5]`, `screen_content` вызван **1 раз** суммарно, все 6 ответов дают идентичный turn (одни id/seq/1 suggestion/один toolCall), в БД ровно 2 сообщения (`user seq 1`, `assistant seq 2`) и 1 `PROPOSED NOTE` suggestion, 2 audit `COPILOT_MESSAGE_APPENDED`. Другой suggestion-интент — `simplify_aql` (`QUERY_DRAFT`) на RUN_H1: те же `[200×5, 201]`, 1 `created=true`, 2 сообщения, ровно 1 `PROPOSED QUERY_DRAFT`, `screen_content` 1 раз; harness/hunting/customers таблицы не изменились. |
| **P2-1 разные сессии/разные cid** | Один и тот же cid одновременно в **двух разных сессиях** одного пользователя — 3/3 прогона: оба **201**, независимые user/assistant id, в каждой сессии seq `1/2`. Разные cid одновременно в **одной сессии** — 3/3 прогона: оба **201**, без 500/дедлока, seq строго `[1,2,3,4]`, роли `user/assistant/user/assistant`, 2 разных user cid, 2 `PROPOSED NOTE` suggestion. |
| **P2-1 архивная сессия** | После `PATCH {"status":"ARCHIVED"}` (200): повтор ранее использованного cid → **409 `COPILOT_SESSION_ARCHIVED`**; новый cid → **409**; `screen_content` не вызывался ни разу, 0 новых строк/аудита. |
| **P3-1 PATCH title/context архивной** | `PATCH {"title": ...}` → **409 `COPILOT_SESSION_ARCHIVED`**, title в БД не изменился, 0 новых строк/аудита; `PATCH {"context": REPORT}` → **409**, context в БД не изменился, 0 новых строк/аудита; повторный `PATCH {"status":"ARCHIVED"}` → **200**, статус ARCHIVED, новых `COPILOT_SESSION_ARCHIVED`/`COPILOT_CONTEXT_CHANGED` аудитов нет. На **OPEN**-сессии `PATCH title` по-прежнему **200** и меняет title. |
| **Регресс прежних 447 проверок** | `verify_probes.py` без изменений на новом HEAD: 447/447 PASS, включая все прежние HTTP/DB/egress-проверки (agents/sessions/contexts/explain/recommend/simplify/generate/object_status/surface/draft_field_mapping/draft_note/UNKNOWN, availableActions, screen_content, CLIENT digest, identity.user_id, append-only, 0 сети/model calls). Единственное отличие — ожидаемое наблюдение `PATCH title on archived -> 409` вместо прежнего `200`. |

Дополнительно проверено, что фикс не изменил прежние контракты: `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts` в дельте `c83e846..956902c` отсутствуют; `0047` и `0043–0046` не изменены; `generate:api` и `export_openapi.py` дают byte-stable diff 0; OpenAPI additive остался `5 путей / 15 схем`, removed/changed = 0.

## 4. Разбор исправлений (код)

- **`_existing_turn`** (`service.py:848-910`): ищет user-строку через `copilot.authorized_messages(...)` по `role='user' AND client_message_id=... ORDER BY seq LIMIT 1` (без окна 500), assistant — по `role='assistant' AND seq=user_seq+1 LIMIT 1`; turn собирает из этих двух строк. В replay не вызывается `screen_content`; `created=False`. Подтверждено на сессии 500+ и на конкурентных повторах.
- **Single-flight lock** (`_lock_message_client_id`, `service.py:914-922`; вызов в `post_message`, `service.py:2633-2645`): при наличии `clientMessageId` берётся транзакционный `pg_advisory_xact_lock(hashtextextended('copilot:message:{session_id}:{cid}', 0))`, затем сессия перечитывается и `ARCHIVED` проверяется повторно, затем `_existing_turn`. Ключ включает `session_id` и `cid`, поэтому разные сессии/разные cid не блокируются взаимно (подтверждено 3/3 прогонами); конкурирующие запросы с одним cid сериализуются, ожидающие после освобождения lock видят закоммиченный turn и возвращают 200 без новых записей/аудита/`screen_content`.
- **Архив** (`patch_session`, `service.py:572-573`): при `previous_status != "OPEN"` и наличии `context` или `title` сразу `CopilotSessionArchived` до вызова definer'а; повторный archive (`status="ARCHIVED"`) остаётся идемпотентным 200 без нового аудита.
- Новые тесты Engineer проверены на тавтологии: 335 добавленных строк, 0 удалённых; конкурентный тест реально создаёт отдельный `create_app`/`TestClient` в каждом воркере и использует `Barrier`, проверяет статусы/created/идентичность/счётчики/аудит; новых skip/xfail нет.

## 5. Issues

- **P0:** нет.
- **P1:** нет.
- **P2:** нет. **P2-1 прошлого раунда закрыт** (см. §3: replay >500 → 200/без дублей; 6-воркерная гонка → один 201 + пять 200, один assistant, одна NOTE/QUERY_DRAFT suggestion; разные сессии/cid корректны).
- **P3:** нет. **P3-1 прошлого раунда закрыт**: `PATCH title`/`context` архивной сессии → 409, БД/аудит не меняются; повторный archive → 200; OPEN title patch → 200.

## 6. Что не проверялось / вне scope H-04

- H-05 (`POST /suggestions/{id}/apply|discard`, Apply-матрица, CAS, self-review 403 + `COPILOT_APPLY_DENIED`, target-адаптеры) — эндпоинтов в H-04 нет; self-review относится к H-05.
- H-06 UI/Vitest/Playwright E2E, H-07 purge CLI, H-08 полный runtime gate (`scripts/test.ps1 -DbTests -E2E`) — не запускались.
- Живые внешние контуры QRadar/SIEM-execute, Threadlinqs, LLM/Vault, реальные PII-правила — **P-4 BLOCKED** (вне H-04; egress-spy 0, LLM-вызовов из чата 0 подтверждено прежним набором).
- Remote CI, merge/push в `main`/`m12-integration`, deploy — не выполнялись; push только `origin m12-04-api` с этим evidence.
- Не проверялись отдельно: legacy-ветка `draft_field_mapping` для обычного (не hunt-log) onboarding upload и production-конфигурация с иным DB timezone/SSL.

## 7. Артефакты проверки (вне репозитория)

`C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-04-verify\`:

- `verify_probes.py` (прежний набор, не изменялся) — SHA-256 `D73CF66A11BE1F69F8569FF657D59E6C7523163824D7400187BAB00AF91B6119`
- `round2_probes.py` (новый независимый набор) — SHA-256 `C49E42274ADE5E999BA2926626A30F9CD6671790819A8FD777CA7A5EE5F596C8`
- `r2-probes-old.log` — SHA-256 `1CB06DB5194C7D46EFC390856122823C01D6013E3E6B2B40997F01415077FA15` (exit 0, 447 checks)
- `r2-round2-probes.log` — SHA-256 `52040A06D8A13502BF0136D90243860B22830D010A8B8F491747F5DB1983FF33` (exit 0, 341 checks)
- `r2-pytest-g1.log` — SHA-256 `0625AEE41D8F8440AD8E12ED7DACBCB414F410A40E31EDF12559082695D258E4` (`454 passed`)
- `r2-pytest-g2.log` — SHA-256 `4757D6344C98678DC164F59438832CE3D36D41374D504729179D24FF8C8489AF` (`23 passed`)
- прочие логи: `r2-prepare.log`, `r2-ruff.log`, `r2-mypy.log`, `r2-lint-imports.log`, `r2-network-tokens-rg.log`, `r2-export-openapi.log`, `r2-generate-api.log`, `r2-openapi-additive.json`, `r2-web-lint.log`, `r2-web-build.log`

## 8. Итог

**READY.** H-04 rework `956902c` (HEAD `532c8c1`) закрывает P2-1 и P3-1: single-flight по `(session_id, clientMessageId)` + поиск повтора вне окна 500, архивные title/context → 409. Все гейты, OpenAPI/`generated.ts`, регресс (454 pytest, 23 контрактных, 447 прежних + 341 новая независимая проверка) — exit 0. Blocker-замечаний нет; evidence-коммит только добавляет этот файл и пушится в `origin/m12-04-api`.
