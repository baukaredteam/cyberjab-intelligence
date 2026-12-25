# M12 H-02 — двухосевое ревью (Axis 1: Correctness & Architecture + Axis 2: Security & Performance) и /interrogate

- **Вердикт: PASS** — **P0 = 0, P1 = 0**; **P2 = 2** (advisory, не блокируют), **P3 = 5** (advisory).
- **Ветка / HEAD:** `m12-02-0047` @ `9f339fd445076d7f8ece4a43cda985469ae6021f` (`9dbe483` RED → `c01baec` migration/pins → `d2c1b12` evidence → `c3e81fb` CLEAN → `9f339fd` verify).
- **База:** `f0d87f3df21ad7b9926101d1c778780e7b66cc67` (`main` = `origin/main` = `m12-integration`). `main`/`m12-integration` не тронуты; код H-02 не правился; merge/deploy не выполнялись.
- **Дифф к ревью:** `git diff f0d87f3..9f339fd` — 56 файлов, +3521/−87: `0047_copilot_schema.py`, `core/db.py`, SQL seed/probe/cleanup, `test_0047_copilot_schema.py`, head-pins/waivers, 3 evidence-дока.
- **БД:** disposable `cyberjab_test` @ `0047 (head)`, локальный PostgreSQL; после всех проб Reviewer — `copilot.sessions/messages/suggestions = 0/0/0`, `alembic_version = 0047`, все 3 триггера `tgenabled='O'`, синтетические фикстуры удалены.
- **Дата:** 2026-12-25 (UTC) / 2026-12-24 (Pacific).

## 1. Итог по осям

| Ось | Область | Итог |
| --- | --- | --- |
| Axis 1 — Correctness & Architecture | 3 таблицы `copilot.*` (17/15/24 колонки), CHECK-и контекста/длин/digest/author/decision/target-cols, composite FK (report через `relevance.matches` + `report_revisions(id,digest)`, hypothesis/run/artifact/thread/inventory), UNIQUE/индексы, 3 проекции, 5 писателей, 2 CAS, `purge_expired`, 3 guard-триггера, downgrade guard `app.allow_m12_drop`, повторный upgrade, `APPLICATION_SCHEMAS` 19→20, head-pins `0046→0047`, `0043`–`0046` без изменений | Соответствует H-01 §1/§8 и тикету H-02; блокеров нет. P2-1 (pre-existing флейк), P2-2 (индекс purge), P3-1…P3-5 — ниже |
| Axis 2 — Security & Performance | RLS `ENABLE+FORCE` на 3 таблицах, 6 политик, 0 table-привилегий `PUBLIC`/`cyberjab_app`, `USAGE` на схему; 11 definer-функций (`search_path=pg_catalog`, schema-qualified, owner `cyberjab_migrator`), 3 guard `SECURITY INVOKER`; `EXECUTE` у `app` ровно на 10, `purge_expired`/guard — только owner; tenant/owner guard, CAS 40001, append-only/immutable, purge-порядок `suggestions→messages→sessions`, блокировки строк; инъекций/динамического SQL нет | Обходов tenant/append-only/CAS не найдено. P3-1 (проекции доверяют `p_user_id`), P3-2 (report pin без связи revision↔report), P3-3 (CHECK decision), P3-4 (размер jsonb), P2-2 (нагрузка purge) — ниже |

## 2. Findings

Формат: `file:line` — сценарий — конкретный фикс. Все P2/P3 — **не блокеры** (блокируют только P0/P1).

### P2-1. Pre-existing флейк Playwright M11-H-09 (вне дельты H-02; не блокирует PASS H-02)
- **Где:** `apps/analyst-web/e2e/m11-runtime.probe.spec.ts:77-92` (`watchPage`: любой `requestfailed` с `/api/` пишется в `issues`), `:442` (падающий тест), `:448,473` (`page.goto`); источник in-flight GET — `apps/analyst-web/src/features/harness/hooks.ts:117-150` (`useHarnessTimelines`), `apps/analyst-web/src/pages/HuntReviewQueuePage.tsx:58-68`.
- **Сценарий (подтверждён логом Verifier):** при `page.goto("/hunt-reviews")` / переходе на Run ещё летят `GET …/harness/runs/{id}/timeline`; навигация их обрывает, Chromium отдаёт `net::ERR_ABORTED`, `watchPage` считает это ошибкой API, тест падает на `:438`. Первый полный гейт — exit 1 (`1342 passed`, vitest `97 passed`, Playwright `18 passed + 1 failed`); повторы: spec — `2 passed` (22.4s, exit 0), полный Playwright — `19 passed` (2.8m, exit 0). `git diff f0d87f3..HEAD -- apps/analyst-web backend/app/modules/harness backend/app/interfaces/analyst_api/harness_routes.py` — пусто (exit 0), флейк уже зафиксирован в M11-H-08/H-09.
- **Фикс (H-08 / отдельный M11-фикс):** в `watchPage` не считать `requestfailed` c `errorText === "net::ERR_ABORTED"` ошибкой при навигации (или игнорировать только запросы, оборванные после `framenavigated`), либо в спеке дожидаться завершения queries/`networkidle` перед `page.goto`; добавить регрессионный повтор. До фикса полный гейт H-08 обязан быть зелёным на повторе или с явным waiver владельца.
- **Решение по флейку:** **не блокирует H-02 PASS** — он pre-existing, H-02 не меняет `apps/analyst-web`/harness, а rerun Playwright чистый. Это P2 advisory для H-08, не дефект 0047.

### P2-2. `purge_expired` удаляет suggestions по `session_id` без ведущего `customer_id` — полный скан на росте
- **Где:** `backend/alembic/versions/0047_copilot_schema.py:1149` (`DELETE FROM copilot.suggestions g WHERE g.session_id = ANY (v_ids)`); индексы suggestions — только `(customer_id, message_id, created_at)` и `(customer_id, session_id, status)` (`:398-405`).
- **Сценарий:** оба индекса `copilot.suggestions` начинаются с `customer_id`, а DELETE фильтрует только по `session_id`; на большой таблице каждый батч ≤100 сессий сканирует весь `suggestions` (seq scan/дорогой skip scan). При 10x объёме внешний cron-purge будет всё дольше держать транзакцию и отставать от retention.
- **Фикс:** выбирать пары `(customer_id, session_id)` в CTE и удалять с `g.customer_id = p.customer_id AND g.session_id = p.session_id` (тогда работает `ix_copilot_suggestions_session_status`), либо добавить индекс `copilot.suggestions (session_id)` отдельной миграцией. Не блокер H-02; закрыть до H-07/эксплуатации purge.

### P3-1. Проекции доверяют `p_user_id`, а не `app.current_user_id()` (подтверждено; принято как P3)
- **Где:** `0047_copilot_schema.py:484-488` (`authorized_sessions`), `:513-520` (`authorized_messages`), `:553-560` (`authorized_suggestions`).
- **Сценарий (воспроизведён Reviewer):** под GUC `app.user_id = ANALYST_A`, `app.customer_ids = [A]` вызов `authorized_sessions(REVIEWER_A, [A])` вернул сессию reviewer A (1 строка): owner-фильтр держится на переданном `p_user_id`. Tenant-граница (`ANY(p_customer_ids)` ∩ `ANY(app.current_customer_ids())`) не ломается, а `app`-роль уже доверенная и сама выставляет GUC; но при ошибке H-04, передавшей чужой `p_user_id`, owner-isolation OQ-03 ослабляется.
- **Фикс:** в трёх проекциях добавить `AND s.user_id = app.current_user_id()` (сигнатуру сохранить); H-04 обязан передавать `identity.user_id`. Не блокер: H-01 §1.4 сам определяет фильтр через `p_user_id`, а H-04 ещё не написан.

### P3-2. DB не связывает `report_id` с `report_revision_id`/`report_digest` (подтверждено; принято как P3)
- **Где:** `0047_copilot_schema.py:181-187` (`fk_copilot_sessions_match`, `fk_copilot_sessions_report`), `:362-368` (те же FK у suggestions).
- **Сценарий:** можно создать REPORT-сессию/suggestion с `report_id` отчёта A (match тенанта A) и `report_revision_id`/`report_digest` ревизии отчёта B (другой отчёт/тенант), если известны UUID и digest: `(report_revision_id, report_digest)` валидируется только по `report_revisions`, без `report_id`. Утечки контента нет, но пин контекста может быть противоречивым.
- **Фикс/решение:** H-04/H-05 обязаны до вызова definer проверять, что ревизия принадлежит `report_id` и тенанту, а digest соответствует каноническому телу; в будущей миграции — composite FK/денормализация `report_id` в `report_revisions`. Следует из H-01 §1.1; P3.

### P3-3. `ck_copilot_suggestions_decision` пропускает «осиротевшие» `applied_at`/`discarded_at`/`result_ref`
- **Где:** `0047_copilot_schema.py:306-313`.
- **Сценарий (воспроизведён Reviewer, `ROLLBACK`):** из-за сравнения `status = 'APPLIED'` с конъюнкцией `IS NOT NULL` CHECK не запрещает лишние поля: `PROPOSED` + `applied_at` + `result_ref` принят; `DISCARDED` + `applied_at`/`result_ref` принят; `APPLIED` + `discarded_at` при NULL `discarded_by` принят. Обычные definer-функции таких строк не создают (только owner/CAS-GUC или будущий `SUPERSEDED`-путь), поэтому P3.
- **Фикс:** переписать CHECK как явные взаимоисключающие ветви по статусу: `APPLIED` → все `applied_*` NOT NULL, `result_ref` NOT NULL, `discarded_*` NULL; `DISCARDED` → все `discarded_*` NOT NULL, `applied_*`/`result_ref` NULL; `PROPOSED|SUPERSEDED` → все поля решения NULL. H-01 задал ту же формулу, поэтому это advisory на будущую миграцию, не отклонение H-02.

### P3-4. JSONB-поля без верхней границы размера на уровне БД
- **Где:** `0047_copilot_schema.py:231-236` (`context_ref`, `tool_calls`), `:288-299` (`target_ref`, `body`, `result_ref`).
- **Сценарий:** `content` ограничен 8000, но `context_ref`/`tool_calls`/`target_ref`/`body`/`result_ref` проверяются только на `jsonb_typeof`; вызов definer с многомегабайтным JSON сохранится, раздувая WAL/память и ответы проекций при 10x/мусорном входе.
- **Фикс:** H-03/H-04 Pydantic-валидаторы с `extra="forbid"` и лимитами (как минимум `pg_column_size(...) <= N` в приложении; предпочтительно CHECK на размер в следующей миграции). Не блокер H-02: H-01 ограничил только типы JSONB, app-слой ещё не существует.

### P3-5. Покрытие 7 `target_kind`/5 контекстов в repo-тестах неполное — проверялось одноразовым скриптом Verifier
- **Где:** `backend/tests/test_0047_copilot_schema.py:1047-1275` (валидные пути — в основном `NOTE`/`CLIENT`/`REPORT`), `backend/tests/sql/0047_copilot_probe.sql:263-267` (создаётся только `NOTE`).
- **Сценарий:** позитивные и негативные кейсы для `HUNT_HYPOTHESIS`, `HUNT_PLAN`, `QUERY_DRAFT`, `FIELD_MAPPING`, `REPORT_DRAFT`, `MEMORY_CANDIDATE` и контекстов `HUNT_HYPOTHESIS`/`HARNESS_RUN`/`FIELD_ONBOARDING` есть в `m12-02-verify/verify_probes.py` (27/27 PASS), но этот файл не в репозитории; регрессия в `ck_copilot_suggestions_target_cols` для этих видов не будет поймана CI.
- **Фикс:** перенести/добавить в `test_0047_copilot_schema.py` (или `0047_copilot_probe.sql`) по одному позитивному и негативному кейсу на каждый `target_kind`/`context_kind`; это не блокер, ключевые негативы tenant/CAS/append-only/grants/downgrade уже покрыты.

## 3. Что проверено Reviewer (собственные прогоны и exit codes)

### 3.1. Статические проверки и head-pins
| Проверка | Результат |
| --- | --- |
| `git diff --check f0d87f3..9f339fd` | exit **0** |
| `git diff --exit-code f0d87f3 -- 0043_agent_control.py 0044_m10_hunt_hypotheses.py 0045_harness_schema.py 0046_hunt_report_product.py` | exit **0** (пусто) |
| `git grep -n '0046' -- backend scripts .github` + `test_no_active_head_pin_still_says_0046` | активных head-pin `0046` нет; остались `down_revision="0046"` у 0047, исторические seed/cleanup-имена, комментарии и `'0046'` в acceptance-списках |
| `uv run --directory backend ruff check .` | exit **0**, `All checks passed!` |
| `uv run --directory backend mypy app` | exit **0**, `Success: no issues found in 193 source files` |
| `uv run --directory backend lint-imports` | exit **0**, `Contracts: 2 kept, 0 broken.` |
| `node scripts/denylist-scan.mjs --require-all` (синтетический `DENYLIST_FILE` из 5 терминов, 9 файлов 0047/контрактов/evidence) | exit **0**, `DENYLIST PASS: 0 hits; 5 term(s) across 9 text file(s)`; `apps/analyst-web/dist` в worktree отсутствует |
| `git diff f0d87f3..HEAD -- apps/analyst-web backend/app/modules/harness backend/app/interfaces/analyst_api/harness_routes.py` | exit **0** (пусто) |

### 3.2. Подготовка БД и targeted pytest
- `TEST_DATABASE_URL=…cyberjab_app@localhost/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=…cyberjab_migrator@…`, `EXPECTED_HEAD=0047 node scripts/m3-e2e-prepare.mjs` → exit **0**, `Running upgrade 0046 -> 0047`, `0047 (head)`, `M3 test database prepared at head 0047.`
- `uv run --directory backend pytest -q tests/test_0047_copilot_schema.py tests/test_0045_harness_schema.py tests/test_0046_hunt_report_product.py tests/test_0044_m10_schema.py` → exit **0**, **43 passed, 1 warning in 26.42s** (включает downgrade-guard отказ/waiver/восстановление 0047, stale-pin guard, `APPLICATION_SCHEMAS == 20`, metadata/RLS/ACL, tenant/owner, CAS, append-only, purge, downgrade/upgrade).

### 3.3. SQL-пробы
- `psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0047_copilot_seed.sql` → exit **0**, `0047 seed: rows and head are in place`.
- `psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0047_copilot_probe.sql` → exit **0**, `ROLLBACK`; `ALL 0047 COPILOT CHECKS PASSED`.
- `psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0047_copilot_cleanup.sql` → exit **0**, `0047 cleanup: synthetic fixtures removed`.
- Дополнительно к пересечению с чужими пробами: `0043_agent_control_{seed,probe,cleanup}.sql` → **0/0/0** (`ALL 0043 AGENT CONTROL CHECKS PASSED`), `0046_hunt_report_{seed,probe,cleanup}.sql` → **0/0/0** (`ALL 0046 HUNT_REPORT CHECKS PASSED`).

### 3.4. Независимый аудит метаданных (`cyberjab_migrator`, `cyberjab_test @ 0047`)
- 3 таблицы: owner `cyberjab_migrator`, `relrowsecurity=t`, `relforcerowsecurity=t`; 6 политик: `sessions_migrator/messages_migrator/suggestions_migrator` ALL → migrator, `sessions_owner` ALL → app, `messages_owner`/`suggestions_owner` SELECT → app.
- 14 функций в `copilot`: owner `cyberjab_migrator`, `proconfig={search_path=pg_catalog}` у всех; 11 `prosecdef=t` (3 проекции + 5 писателей + 2 CAS + `purge_expired`), 3 guard `prosecdef=f`; `has_function_privilege('cyberjab_app', …, 'EXECUTE')` = **true ровно у 10** (проекции/писатели/CAS), **false** у `purge_expired` и 3 guard; у `PUBLIC`/`cyberjab_app` table-привилегий на 3 таблицах нет (тест/probe проверяют SELECT/INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER у app и пустой ACL).
- 3 триггера `trg_copilot_*` `tgenabled='O'`; все FK с `confdeltype='r'` (RESTRICT); индексы/UNIQUE и composite FK соответствуют H-01 §1/§7.1; после уборки `sessions/messages/suggestions = 0/0/0`, head `0047`.
- Адверсариальные пробы Reviewer (временные SQL в `%TEMP%`, не в репозитории; всё в `ROLLBACK`/cleanup): P3-1 (вызов проекции с чужим `p_user_id` вернул 1 строку), P3-3 (3 варианта «лишних» полей решения приняты) — воспроизведены; после проб БД чистая.

## 4. Оценка отклонений от H-01 (все приняты, модель угроз не ослабляют)

1. **Порядок DROP в `downgrade()`: triggers → functions → tables → schema** (`0047_copilot_schema.py:1211-1220`) — обязателен: функции возвращают `SETOF copilot.*`, триггеры зависят от guard-функций; иначе PostgreSQL `dependent objects still exist`. Guard остаётся первой инструкцией (`:1191-1209`); downgrade/upgrade проверены. **Принято.**
2. **Guard-функции `SECURITY INVOKER`** (`:569-655`) — least privilege, соответствует H-01 X-10; owner-модификации проверяются через `current_user='cyberjab_migrator'` и GUC, app не имеет EXECUTE. **Принято.**
3. **Namespace-фильтр `agents` в `0043_agent_control_probe.sql`** — обязателен после появления `copilot.authorized_sessions` (иначе счётчик `pg_proc.proname` даёт 8 вместо 6); фильтр `n.nspname='agents'` сохраняет смысл проверки шести definer-функций 0043. Проба 0043 PASS. **Принято.**
4. **`test_0046_hunt_report_product.py` downgrade target `"0045"` вместо `"-1"`** — при head 0047 `-1` затронул бы 0047→0046, а не guard 0046; явный target 0045 по-прежнему проверяет отказ guard 0046 (с откатом к 0047), waiver и восстановление. Тест PASS. **Принято.**
5. **Доп. CHECK-имена (`report_digest`, `target_digest`, `target_ref`, `report_triple`) и `NOTE`-ограничения (`target_artifact_id`/`target_onboarding_thread_id` NULL)** — только усиливают H-01 §1.1–1.3; `target_report_*` разрешены только `REPORT_DRAFT`/`MEMORY_CANDIDATE` (NOT NULL) и `NOTE` (тройка), `target_inventory_revision_id` только `FIELD_MAPPING`/`NOTE`. **Принято.**
6. **Owner/tenant-проверки в `apply_suggestion`/`discard_suggestion`** (`:1045-1051`, `:1088-1094`) — добавочная защита (H-01 §1.4 её не требовал): чужая сессия/тенант → 0 строк → `40001`, без утечки статуса; CAS/guard не ослаблены. **Принято.**
7. **Verifier P3: проекции доверяют `p_user_id`; report pin не связан с `report_id`** — см. P3-1/P3-2; это остаточные риски app-слоя H-04/H-05, не блокеры; tenant-граница и 0 table-грантов сохранены. **Принято.**
8. **Denylist Engineer exit 2** — у Engineer не было реальных терминов; независимая проверка Verifier/Reviewer с синтетическим `DENYLIST_FILE` даёт 0 hits; реальные термины в задаче не предоставлены (см. ограничения). **Принято с ограничением.**

## 5. /interrogate — что сломается при мусоре/10x/откате

- **Пустой/NULL `p_customer_ids`, чужой тенант, NULL `p_customer_id`/`p_user_id`:** definer-проверки `p_customer_id IS NULL OR NOT (… ANY(app.current_customer_ids()))` и `p_user_id IS DISTINCT FROM app.current_user_id()` дают `42501`/0 строк; проекции пересекают `p_customer_ids` с GUC; SQL-пробы и pytest покрывают.
- **Гонки CAS/append/purge:** `apply/discard` — один `UPDATE … WHERE status='PROPOSED'`, конкурирующий получает 0 строк → `40001`; `append_message` сериализует `seq` блокировкой строки сессии (`FOR UPDATE`) и UNIQUE `(session_id, seq)`; `lock_suggestion … FOR UPDATE OF g`; `purge_expired` — `FOR UPDATE SKIP LOCKED`, порядок удаления `suggestions→messages→sessions` соблюдает RESTRICT-FK. Дедлок-циклов по коду не видно; конкурентные пробы Verifier (S/A/T) PASS.
- **Мусорные значения:** не-hex/короткий digest → `23514`; `jsonb` не object/array или отсутствие `kind` → `23514`; `tool_calls` у user → `23514`; длина user >4000/assistant >8000 → `23514`; `agent_key`/`author_kind`/`role`/`target_kind` вне enum → `23514`; чужой FK/тенант → `23503`/`42501`; кривой `p_limit`/NULL `p_before`/`p_limit=NULL` → default 100/`23514`. P3-4 — единственный незакрытый «размерный» вход.
- **10x нагрузка:** `purge_expired` — P2-2 (полный скан suggestions по `session_id`); проекции `authorized_sessions` используют `ix_copilot_sessions_owner`, сообщения — `ix_copilot_messages_session`/`uq_copilot_messages_session_seq`, `client_message_id` — partial unique. Остальные выборки ограничены сессией/тенантом.
- **Откат:** `0047` guard — первая инструкция downgrade; без waiver при непустых `copilot.*` падает до DDL (`alembic current` остаётся `0047`); с `PGOPTIONS=-c app.allow_m12_drop=true` снимает только объекты 0047 и возвращает 0046; повторный `upgrade head` → 0047 (проверено pytest + SQL/логами). `0043`–`0046` не изменены.

## 6. Что не проверялось / ограничения

- **Полный `scripts/test.ps1 -DbTests -E2E` Reviewer не перезапускал** (зафиксирован в `docs/evidence/M12-0047-verify.md`: первый прогон exit 1 из-за pre-existing флейка P2-1; pytest `1342 passed`, vitest `97 passed`, Playwright `18 passed + 1 failed`; повторы spec `2 passed` и полный Playwright `19 passed`, exit 0). Reviewer независимо подтвердил ключевую часть: 43 pytest, SQL-пробы 0043/0046/0047, prepare 0047, статику и метаданные; Playwright самостоятельно не перезапускал.
- **Живые QRadar/SIEM/Threadlinqs/LLM/Vault/PII (P-4) — BLOCKED**, вне scope H-02 (схема/DDL). Живой e2e/LLM/egress не проверялись.
- **`apps/analyst-web/dist` в worktree отсутствует** — denylist по dist не выполнялся; проверены контракты `openapi.json` и новые файлы 0047 с синтетическими терминами. Реальные приватные `DENYLIST_TERMS`/`.denylist-terms` не предоставлены.
- **Remote CI, push/merge в `main`/`m12-integration`, deploy** — не выполнялись; merge H-02 в `m12-integration`/`main` требует отдельного решения CoS/GO владельца. `0047` не применён к `m12-integration`/`main`.
- **H-03…H-08 не существуют:** app-слой (contracts/H-04 owner/id, report-pair validation, JSONB limits), `purge_copilot.py` (H-07), UI/M12 runtime probes (H-06/H-08) вне H-02; их проверки — обязательные follow-up.
