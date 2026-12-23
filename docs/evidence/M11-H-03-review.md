# M11 H-03 — независимый REVIEW (two-axis + interrogate): ядро harness

- **Вердикт:** **BLOCK** — P0 = 0, **P1 = 4**, P2 = 5 (детали ниже).
- **Ветка:** `m11-03-core`; проверяемый tip: `640a7fc87bf2a92aefc6aa29925bd3abd140ef1d` (`f06aa88` feat → `90b43dc` evidence → `faa4fa5` CLEAN → `640a7fc` docs verify).
- **База:** `m11-integration @ 1074973cc928bbc7801299a1ce9185fcd46dbf3c`; `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронуты; `m11-integration` не тронут; push/merge/deploy не выполнялись.
- **Дата:** 2026-12-23.
- **Проверено против:** `M11-tickets.md` §0, §1, §H-03; `M11-H-01-harness-schema-design.md` §3–§6, §8; `M11-threat-intel-harness-grill-spec.md` §3.2–§3.8; `docs/evidence/M11-core.md`, `M11-core-clean.md`, `M11-H-03-verify.md`.
- **Метод:** чтение всего диффа `1074973..640a7fc` (9 harness/routes-файлов + тест + OpenAPI/generated + evidence); целевой pytest; ruff/mypy/lint-imports; структурный diff OpenAPI; регенерация контрактов; собственный HTTP/DB-пробник на disposable `cyberjab_test @ 0045` (временный скрипт вне репозитория, в ветку не коммитился; БД после пробника очищена: `harness.runs/run_events/artifacts/gate_results = 0/0/0/0`, `alembic_version = 0045`).

---

## 1. Блокирующие находки (P0/P1)

### P1-1 — `PolicyGate.authorize` fail-open: терминальный run и исчерпанный бюджет обходятся, если необязательные аргументы не переданы

- **Где:** `backend/app/modules/harness/policy_gate.py:258-267` (все параметры состояния — необязательные), `:194-202` (`run_status`/`run_customer_id` проверяются только если переданы), `:221-228` (бюджет проверяется только если переданы и `budget`, и `spent`), `:284-285` (`session=None` — решение возвращается без события/аудита), `:327-330` (любая `DBAPIError` при записи `TOOL_DECISION` проглатывается).
- **Сценарий отказа:** run отменён (`CANCELLED`) или исчерпал `maxToolCalls`; будущая стадия вызывает `PolicyGate(session).authorize(request, allowed_customer_ids=[...])`, не передав `run_status`/`budget`/`spent` (значения по умолчанию — `None`). Гейт не читает состояние run из БД, возвращает `ALLOW/ALLOWED`; событие `TOOL_DECISION` не пишется (БД его отклонила на терминальном run, ошибка проглочена), но в `governance.audit_events` остаётся запись `HARNESS_TOOL_DECISION` с `verdict=ALLOW`. Для `PolicyGate(session=None).authorize(...)` ALLOW возвращается вообще без аудита.
- **Доказательство (runtime):** после `POST .../cancel` (200, run `CANCELLED`) вызов `PolicyGate(session).authorize(ToolRequest(... role="HYPOTHESIS", tool="read_relevance"), allowed_customer_ids=(CUSTOMER_A,))` без опциональных аргументов вернул `verdict=ALLOW`, `reason=ALLOWED`, `event_id=None`, `audit_id=...`; в `governance.audit_events` записано `ALLOW/ALLOWED`, в `harness.run_events` — 0 `TOOL_DECISION`.
- **Конкретный фикс:** сделать `authorize` fail-closed: обязательный `session`; внутри загрузить run через `harness.authorized_run(customer_id)` под tenant-scope, отказ при отсутствии строки, `status` не `RUNNING`/`WAITING_HUMAN` → `DENY/RUN_TERMINAL`, `budget`/`spent` вычислять из `runs.budget` и `compute_budget_spent` (не принимать от вызывающего кода как trusted input); `session is None` запретить для `authorize` (оставить только чистый `evaluate`). Не проглатывать произвольные `DBAPIError` при записи `TOOL_DECISION` — кроме явно распознанного терминального/чужого run.

### P1-2 — G0 принимает поддельные digest профиля и инвентаря: pin-целостность `RunContext` не проверяется

- **Где:** `backend/app/modules/harness/contracts.py:255-261` (`profileRevisionId/profileDigest/inventoryRevisionId/inventoryDigest`), `backend/app/modules/harness/artifact_store.py:80-85` (пины берутся из тела без сверки с БД), `backend/app/modules/harness/gates.py:103-112` (сравниваются только колонки строки артефакта с тем же телом), `gates.py:78-123` (нет проверки approved/`content_digest` ревизий). В `0045_harness_schema.py:704-723` definer проверяет только report-пины, а profile/inventory — лишь композитным FK `(customer_id, id)` (`0045:1453-1462`).
- **Сценарий отказа:** ANALYST создаёт run и передаёт в `advance` `RunContext` с существующими `profileRevisionId`/`inventoryRevisionId` своего тенанта, но произвольными `profileDigest="f"*64` / `inventoryDigest="e"*64` (или неapproved-ревизиями). Артефакт сохраняется, G0 возвращает `PASS`, run уходит на `S1`. Последующие стадии, читающие `artifact_id + digest` как источник истины, получают ложную привязку к содержимому профиля/инвентаря.
- **Доказательство (runtime):** `POST .../advance` с `profileDigest="f"*64`, `inventoryDigest="e"*64` → HTTP **200**, `gateResult.outcome = PASS`, `currentStage = S1`; в `artifact.body` сохранены поддельные digest'и при валидных `profileRevisionId=PROFILE_A`, `inventoryRevisionId=INVENTORY_A`.
- **Конкретный фикс:** до `append_artifact`/G0 проверять каждый пин через tenant-scoped проекцию: `(customer_id, revision_id, content_digest)` совпадает с `profile_revisions`/`inventory_revisions`, ревизия approved/текущая для G0; при несовпадении — `409/403` + аудит (и откат транзакции). Для report-пинов сохранить проверку `authorized_latest_report`; для profile/inventory добавить эквивалентную проверку digest+approved (при необходимости — отдельным definer/аддитивной миграцией).

### P1-3 — G0 доверяет `relevance.outcome` от клиента, а не детерминированному relevance-коду

- **Где:** `backend/app/modules/harness/contracts.py:204-217` (`RelevanceAssessment.outcome` — обычное поле Literal), `gates.py:114` (`_RELEVANCE_TO_GATE[context.relevance.outcome]`), `orchestrator.py:209-214` (inline `request.artifact` принимается от ANALYST), `artifact_store.py:67-71` (валидируется только Pydantic-контракт, без вызова `modules/relevance`).
- **Сценарий отказа:** ANALYST передаёт `relevance={"outcome":"MATCH","ruleVersion":"relevance-v1","factors":[]}` для отчёта/профиля, который по правилам даёт `UNKNOWN` или `NO_MATCH`; G0 возвращает `PASS/RELEVANCE_MATCH` и переводит run в `S1`. Аналогично можно принудительно получить `NEEDS_CONTEXT` или `SKIP`. Это обход единственного реализованного quality gate и противоречит §0.1/§3.5/§3.7 спеки («relevance — код», G0 проверяет авторизацию/approved/relevance).
- **Доказательство (runtime):** `advance` с телом, где `relevance.outcome="MATCH"` и нет никакого вычисления relevance, → HTTP **200**, `G0 PASS/RELEVANCE_MATCH`, run `S1`.
- **Конкретный фикс:** вычислять relevance детерминированно на сервере из запиненного отчёта/профиля/инвентаря (`relevance` engine / `relevance_gate`) и не принимать `relevance.outcome` из тела запроса; в H-03 до появления intake-стадии — отклонять inline-артефакт без серверного расчёта либо принимать только доверенный результат. Если это осознанно отложено в H-04, inline-путь `AdvanceArtifact` с клиентским `relevance` не должен мержиться как рабочий G0.

### P1-4 — `arg_digest` не валидируется как digest: сырые аргументы/секреты навсегда попадают в `run_events` и `audit_events`

- **Где:** `backend/app/modules/harness/policy_gate.py:146-155` (`ToolRequest.arg_digest: str | None` без паттерна/длины), `:295-297` (значение копируется в payload как `argDigest`), `:310-325` и `:333-350` (payload пишется в `harness.run_events` и `governance.audit_events`). `assert_safe_value` (`contracts.py:128-148`) проверяет только имена ключей и подстроку `vault://`, но не содержимое значения.
- **Сценарий отказа:** агент/стадия ошибочно передаёт в `arg_digest` сериализованные сырые аргументы вызова (или секрет) вместо SHA-256; гейт возвращает `ALLOW` и сохраняет строку дословно в две append-only таблицы (удаление/исправление запрещено триггерами). Это нарушает контракт «payload — только id/дайджесты/коды; сырые аргументы/секреты не пишем».
- **Доказательство (runtime):** `authorize(... arg_digest="api_key=SYNTHETIC_PROBE_RAW_SECRET")` на `RUNNING` run → `ALLOW`; точная строка найдена и в `harness.run_events.payload->>'argDigest'`, и в `governance.audit_events.payload->>'argDigest'`.
- **Конкретный фикс:** типизировать `arg_digest` как `DigestStr` (64 lowercase hex, `^[0-9a-f]{64}$`) или валидировать в `ToolRequest`/`authorize` до записи и отклонять иное (`422`/`DENY` без записи значения); никогда не принимать свободную строку как «дайджест». Добавить тест на отказ для `arg_digest="api_key=..."`.

---

## 2. P2 (advisory; не блокируют сами по себе, но должны быть закрыты до соответствующих стадий)

### P2-1 — FK-нарушение по чужой/несуществующей profile/inventory ревизии даёт HTTP 500 без аудита

- **Где:** `backend/app/modules/harness/artifact_store.py:131-143` — обрабатываются только SQLSTATE `42501`, `23505`, `40001`, `23514`; `23503` (`foreign_key_violation`) не перехватывается. Источник: композитные FK `0045_harness_schema.py:1453-1462`.
- **Сценарий:** ANALYST A передаёт в `RunContext` `profileRevisionId=PROFILE_B` (чужой тенант) или случайный UUID. `harness.append_artifact` бросает `IntegrityError` (23503), роут не ловит, глобальный обработчик отдаёт `500 INTERNAL`; denial-аудит не пишется, в лог идёт traceback. Внешний контракт обещает 4xx, а не 500, на невалидный ввод.
- **Доказательство (runtime):** `POST .../advance` с `profileRevisionId=PROFILE_B` → HTTP **500** `{"code":"INTERNAL","message":"Internal server error"}`; в логе `ForeignKeyViolation ... fk_harness_artifacts_profile`.
- **Фикс:** мапить `23503` в `HarnessArtifactForbidden`/`ValidationError` (403/409/422) с записью denial-аудита; предварительно валидировать pin-ы до вызова definer (см. P1-2).

### P2-2 — Kill-switch обходит CAS по `expectedRevisionId`

- **Где:** `backend/app/modules/harness/orchestrator.py:271-282` (kill-switch вызывается до проверки `expectedRevisionId` на `:284-287`), `:409-415` (`_fail_run` использует `run_row["revision_id"]`, а не revision из запроса).
- **Сценарий:** run в `RUNNING/S0` имеет revision `R`. При включённом `HARNESS_KILL_SWITCH=true` клиент присылает `advance` со stale/случайным `expectedRevisionId` (не `R`). Вместо `409 STALE_RUN_REVISION` и отсутствия записи run переводится в `FAILED`, событие `KILLED` и аудит записываются; HTTP 200. Это нарушает инвариант «stale CAS → 409 без записи».
- **Доказательство (runtime):** `POST .../advance` с `expectedRevisionId=<random UUID>` и `HARNESS_KILL_SWITCH=true` → HTTP **200**, `run.status=FAILED`.
- **Фикс:** проверять `expectedRevisionId` до kill-switch/budget-веток (или требовать совпадения revision в `_fail_run` и возвращать `409 STALE_RUN_REVISION`); для глобального kill-switch — отдельный явный механизм остановки, не принимающий stale-запрос как успешный CAS.

### P2-3 — `StageRegistry` и `harness.cas_run_state` расходятся на `H3 REQUEST_CHANGES → S7`

- **Где:** `backend/app/modules/harness/registry.py:115-121` разрешает `WAITING_HUMAN/H3` + `REQUEST_CHANGES` → `RUNNING/S7`; `backend/alembic/versions/0045_harness_schema.py:947-958` допускает обратный шаг только `H1 → S2/S3/S4` и `H2 → S6`, для `H3 → S7` (`S7` раньше `H3` в массиве) `v_stage_allowed=false` → `check_violation` → `HarnessAdvanceBlocked 409 INVALID_TRANSITION`.
- **Сценарий:** при реализации H-07/H3 `REQUEST_CHANGES` реестр разрешит переход, но БД отклонит CAS; ветка ревизии отчёта не сможет вернуться на S7.
- **Фикс:** согласовать таблицу переходов и `cas_run_state` до H-07: либо добавить `v_stage = 'H3' AND p_current_stage = 'S7'` в отдельной аддитивной миграции, либо изменить переход в `StageRegistry` (с обновлением тестов/таблицы).

### P2-4 — Бюджет и PolicyGate не связаны с `Orchestrator.advance`; token/cost-бюджеты не учитываются, denied-решения списывают tool-лимит

- **Где:** `orchestrator.py:289-302` проверяет только `spent.maxStages`; `policy_gate.py` нигде не вызывается из `orchestrator.py`/`run_service.py`; `run_service.py:177-194` считает `maxTokens/maxCost` только из `stored.budget_spent`, который в H-03 никто не пишет, а `maxToolCalls` инкрементирует по любому `TOOL_DECISION` (включая `DENY`/`STOP`, см. `policy_gate.py:300-330`).
- **Сценарий:** после подключения стадий в H-04+ `GENERATE` с `maxTokens/maxCost` никогда не упрётся в токеновый/стоимостной лимит (счётчик остаётся из `stored`); отказные/запрещённые вызовы могут исчерпать `maxToolCalls` (DoS легитимной работы); `STOP budget_stopped` от PolicyGate не переводит run в `FAILED` без отдельной логики оркестратора.
- **Фикс:** в H-04 явно связать оркестратор с PolicyGate перед чтением/генерацией/записью; считать `maxTokens/maxCost/maxToolCalls` из append-only событий с атомарным резервированием/инкрементом; считать tool-лимит только по фактическим вызовам (ALLOW), а не по DENY/STOP; `STOP` → `budget_stopped` + `FAILED` + аудит; тесты на исчерпание каждого измерения.

### P2-5 — `list_runs` делает N+1 запрос событий на каждый run; timeline не ограничен по размеру

- **Где:** `backend/app/modules/harness/run_service.py:351-355` — для каждого из до 50 runs отдельный `fetch_events`; `fetch_events`/`timeline_for_run` (`:138-148`, `:427-435`) читают все события без пагинации/лимита.
- **Сценарий:** при 50 runs с длинными таймлайнами (PolicyGate может писать `TOOL_DECISION` без ограничения на DENY/STOP) список делает 51 запрос и тянет все payload в память; при 10x нагрузке / длинной ленте — latency и memory amplification.
- **Фикс:** одним агрегирующим запросом (`GROUP BY run_id` или `authorized_run_events` по списку `run_id`) считать `budgetSpent`/события для списка; ввести bounded pagination/limit для timeline или хранимый счётчик бюджета (с CAS/счётчиками), покрыть нагрузочным тестом.

---

## 3. Что проверено и подтверждено (не только чтением)

| Проверка | Результат |
| --- | --- |
| `git diff --check 1074973..640a7fc`; `git status` до/после | чисто; только ожидаемые 16 файлов |
| Замороженные файлы (`0043`, `0044`, `0045`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/{definitions,runs,sessions}.py`) `git diff --exit-code 1074973..640a7fc` | exit **0**, diff пуст |
| `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` (disposable `cyberjab_test @ 0045`) | exit **0**, **30 passed** (17 H-03 + 13 H-02) |
| `uv run --directory backend ruff check .` | exit **0**, `All checks passed!` |
| `uv run --directory backend mypy app` | exit **0**, `Success: no issues found in 181 source files` |
| `uv run --directory backend lint-imports` | exit **0**, `Contracts: 2 kept, 0 broken` |
| Структурный diff OpenAPI base `1074973` → `640a7fc` | `removed 0 added 18 changed 0`; paths `+5`, schemas `+13`; существующие paths/schemas не изменены |
| `uv run --project backend python backend/export_openapi.py` + `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | exit **0** (byte-stable после регенерации) |
| AST-скан импортов `backend/app/modules/harness/*.py` + `harness_routes.py` | 9 файлов, 89 импортов; `socket/requests/httpx/urllib/aiohttp/openai/anthropic/http/ssl/subprocess` — **0**; LLM/сетевых вызовов в harness-коде нет |
| Ручная проверка существующих тестов/кода по tenant/role/404/403/409, replay, cancel, kill-switch, budget=maxStages=0, artifacts projections | соответствует `docs/evidence/M11-H-03-verify.md`; полный `scripts/test.ps1 -DbTests -E2E` Verifier (1166 pytest / 85 vitest / 15 Playwright, exit 0) **не перезапускался Reviewer**; здесь подтверждён только целевой прогон 30 тестов и собственные пробы |
| Состояние БД после собственных проб | `harness.runs/run_events/artifacts/gate_results = 0/0/0/0`; `alembic_version = 0045`; `main=b52a1cc`, `m11-integration=1074973` |

## 4. Adversarial interrogation — что осталось непроверенным / границы

- **Параллельный `advance`:** в коде нет раннего `SELECT ... FOR UPDATE` как отдельного шага; сериализация фактически опирается на блокировки внутри `append_artifact`/`next_run_event_seq` и CAS в конце. Тесты не запускают два параллельных advance; конкурентный stress не выполнялся — это остаётся непроверенным (и потенциально даёт 422 вместо 409 при гонке `cancel` vs `advance` из-за отображения `23514` в `ValidationError` в `ArtifactStore.append`).
- **`PolicyGate` и стадии H-04+:** в H-03 `PolicyGate` не вызывается оркестратором; проверка его решений ограничена прямыми вызовами в тестах/пробнике. Проверить сквозной tool-decision на реальном stage-path сейчас нельзя — стадий S1–S7/H1–H3 нет (ожидаемо по scope H-03).
- **Живые LLM/Threadlinqs/QRadar/Vault и P-4:** не вызывались (вне scope H-03/P-4); сетевых/LLM-импортов в harness-коде нет.
- **QRadar execute / SIEM:** `qradar.*(post|execute|fetch)` в коде не найдено; `EXTERNAL_EXECUTE` в `PolicyGate` всегда `DENY`; `execution_approvals` не создаётся.
- **P2-2/P1-3/P1-4** воспроизведены на синтетической семье UUID в `cyberjab_test`; после пробника строки удалены.

## 5. Итог

**BLOCK**: до исправления P1-1…P1-4 (и желательно P2-1/P2-2 до передачи в H-04) ветку `m11-03-core` нельзя принимать как готовое ядро. Merge в `main`/`m11-integration`, push и deploy не выполнялись.
