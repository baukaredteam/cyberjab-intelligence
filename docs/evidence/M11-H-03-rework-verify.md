# M11 H-03 — независимая re-VERIFY после rework (P1-1…P1-4, P2)

- **Вердикт:** **READY** — rework `7272d95` подтверждён независимыми пробами; код не правился.
- **Ветка:** `m11-03-core`; проверяемый tip: `7272d95a555f0f10a806b0477a108a1f974f5e3d` (`e9b5eb3` fix + `7272d95` evidence) поверх `458cb61` (review verdict BLOCK: P1=4).
- **Delta `458cb61..7272d95`:** 8 файлов, `+1342/−279`: `artifact_store.py`, `gates.py`, `orchestrator.py`, `policy_gate.py`, `registry.py`, `run_service.py`, `tests/test_m11_core.py`, `docs/evidence/M11-H-03-rework.md`. Контракты (`openapi.json`/`generated.ts`), DDL/миграции и SQL-пробы rework не менял.
- **База:** `m11-integration @ 1074973cc928bbc7801299a1ce9185fcd46dbf3c`; `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронут; `m11-integration` не тронут; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0045`; `cyberjab_m5b_test` не использовался.
- **Дата:** 2026-12-23.
- **Проверено против:** `docs/evidence/M11-H-03-review.md` (P1-1…P1-4, P2-1…P2-5), `M11-tickets.md` §0/§H-03, `M11-H-01-harness-schema-design.md` §3–§6/§8, `docs/evidence/M11-H-03-rework.md`, `docs/evidence/M11-H-03-verify.md`.

## 1. Статические инварианты и контракты

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `git diff --exit-code 1074973..HEAD -- 0043 0044 0045 cloud_model_adapter.py vault_writer.py agents/{definitions,runs,sessions}.py` | **0** | пусто: замороженные файлы без diff; `0045` не менялся |
| S2 | Структурный diff OpenAPI base `1074973` → HEAD | **0** | `paths: removed 0 added 5 changed 0`; `schemas: removed 0 added 13 changed 0`; итого `removed 0 added 18 changed 0`; OpenAPI byte-идентичен `458cb61` |
| S3 | `uv run --project backend python backend/export_openapi.py` | **0** | `wrote contracts/analyst/openapi.json` |
| S4 | `pnpm --dir apps/analyst-web generate:api` | **0** | `openapi-typescript 7.13.0` → `generated.ts` |
| S5 | `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` (после S3+S4) | **0** | содержимое byte-stable; SHA-256 `generated.ts` = `7AD124EDB75E2F01513B4AAADACDEC4E14604FCA22C9869EF7A206DA4D02F6FB`; рабочая копия OpenAPI восстановлена из индекса, дерево чистое |
| S6 | `git diff --exit-code 458cb61 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | rework не менял контракты |
| S7 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S8 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 181 source files` |
| S9 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (181 files, 634 dependencies) |
| S10 | `rg` активных head-pin `0044` по `backend/tests scripts .github/workflows` | **1** (0 совпадений) | активных head-pin `0044` нет |
| S11 | `rg -i 'qradar.*(post\|execute\|fetch)\|(post\|execute\|fetch).*qradar' backend/app apps/analyst-web/src` | **1** (0 совпадений) | QRadar post/execute/fetch = 0 |
| S12 | AST-скан импортов `backend/app/modules/harness/*.py` + `harness_routes.py` | **0** | 9 файлов, 98 импортов; сетевых/LLM-библиотек (`socket`, `requests`, `httpx`, `urllib`, `aiohttp`, `openai`, `anthropic`, `http`, `ssl`, `subprocess`) = 0; единственный integration-импорт — `cloud_model_config.kill_switch_enabled` (чистое чтение env) |
| S13 | `git diff --check 1074973..HEAD`; `git status --short` до/после прогонов | **0** | whitespace чисто; дерево чистое (до этого docs-коммита) |
| S14 | `git diff --name-only 1074973..HEAD` | — | ровно 18 ожидаемых файлов: 9 harness/routes/router, `test_m11_core.py`, `openapi.json`, `generated.ts`, evidence `M11-core*.md`, `M11-H-03-{verify,review,rework}.md` (+ этот docs-коммит) |
| S15 | Точечный прогон `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` (disposable `cyberjab_test @ 0045`) | **0** | `35 passed, 1 warning in 20.45s` (22 H-03: 17 прежних + 5 новых P1/P2 + 13 H-02) |
| S16 | Регрессия контрактов: `pytest -q tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m10_ui_contract.py tests/test_m6r4d_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_m9_06_wiring.py` | **0** | `41 passed, 1 warning in 12.14s` |

## 2. Полный гейт (реальный прогон)

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 `
  -RepoRoot <worktree cyberjab-m11-03> -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`, `GATE_EXIT=0`).
- Prepare: `Running upgrade 0044 -> 0045`; `M3 test database prepared at head 0045.` (повторно перед Playwright — тоже `head 0045`).
- SQL-пробы `0027–0045`: **PASS** — все `ALL 00xx ... CHECKS PASSED` (0027 assessment + review policy, 0028…0044, `ALL 0045 HARNESS CHECKS PASSED`), 26 PASS-маркеров в логе.
- pytest: **`1171 passed, 1 warning in 567.21s (0:09:27)`** — 1166 прежних + 5 новых тестов (`test_p1_1…`, `test_p1_2…`, `test_p1_3…`, `test_p1_4…`, `test_p2_4…`; в `test_m11_core.py` всего 22 теста).
- vitest: `Test Files 18 passed (18)`, `Tests 85 passed (85)`.
- Playwright: `15 passed (1.9m)`.
- Полный лог: `C:\Users\b.tole\.openmausbot\task-workspaces\38a7b193-a3da-483d-a5eb-98fa7bfe5a2e\7f7800a9-a6d8-4e0b-b70a-6fa1ea284333\gate-h03-rework.log`.

## 3. Независимые HTTP/DB-пробы re-VERIFY (17 проб, 17/17 PASS)

Собственный пробник `probe_h03_v2.py` (рабочая папка Verifier, в репозиторий не коммитился; лог `probe_h03_v2.log`, результаты `probe_h03_v2_results.json`) — живое FastAPI-приложение через `TestClient` (dev identity) + PostgreSQL `cyberjab_test @ 0045`. Своя синтетическая семья: тенант A/B `…114a*`/`…114b*`, пользователи analyst/reviewer/steward, профиль с `platforms=["probe-edge"]`, approved-ревизии profile/inventory (`customers.revision_approvals`), собственные отчёты `1e00nnnn`/`1f00nnnn`/`2000nnnn` трёх видов: **MATCH** (`probe-edge`, partial), **UNKNOWN** (`probe-macos`, partial), **NO_MATCH** (`probe-macos`, exhaustive). Прогон: **exit 0, `SUMMARY {"total": 17, "passed": 17, "failed": 0, "cleanup_counts": [0, 0, 0]}`**.

### 3.1. Новые P1/P2-пробы

| Проба | Что проверено | Результат |
| --- | --- | --- |
| P05 — **P1-2** поддельные/чужие пины profile/inventory/report | `profileDigest="f"*64` → **409** `PROFILE_DIGEST_MISMATCH`; `inventoryDigest="e"*64` → **409** `INVENTORY_DIGEST_MISMATCH`; чужой `PROFILE_B` → **403**; случайный profile UUID → **403**; случайный inventory UUID → **403**; report digest mismatch на `ANALYST_QUESTION`-run с пинами отчёта A → **409** `REPORT_PIN_MISMATCH`; непроверенная новая inventory-ревизия → **409** `INVENTORY_NOT_APPROVED`; непроверенная profile-ревизия №2 → **409** `PROFILE_NOT_APPROVED`; устаревшая (не последняя) approved profile-ревизия → **409** `PROFILE_NOT_APPROVED`. Аудит `HARNESS_ADVANCE_BLOCKED`: `PROFILE_DIGEST_MISMATCH=1, INVENTORY_DIGEST_MISMATCH=1, ARTIFACT_PIN_FORBIDDEN=3, PROFILE_NOT_APPROVED=2, INVENTORY_NOT_APPROVED=1`. Run остаётся `RUNNING/S0`, счётчики `(1,0,0,1)`; затем честный `RunContext` → **200**, `S1` `(1,1,1,3)` | PASS |
| P06 — **P1-3** relevance считается сервером | Отчёт **UNKNOWN**: клиентский `MATCH` → **409** `RELEVANCE_MISMATCH`, `ruleVersion="relevance-v2"` → **409** `RELEVANCE_MISMATCH`, артефактов 0, run `RUNNING/S0`; честный `UNKNOWN` → **200**, gate `NEEDS_CONTEXT/RELEVANCE_UNKNOWN`, `details.relevanceOutcome=UNKNOWN`, run `WAITING_HUMAN/S0`, повторный advance → **409** `RUN_AWAITING_HUMAN`. Отчёт **NO_MATCH**: клиентские `MATCH` и `UNKNOWN` → **409** ×2; честный `NO_MATCH` → **200**, gate `SKIP/RELEVANCE_NO_MATCH`, run `COMPLETED/DONE`, события `[RUN_CREATED, ARTIFACT_APPENDED, GATE_RESULT, RUN_FINISHED]`, `seq=[1,2,3,4]`, аудит `HARNESS_GATE_RESULT` `SKIP`, advance после → **409** `RUN_TERMINAL`. `ANALYST_QUESTION`-run без report-пина → **409** `REPORT_PIN_REQUIRED` + аудит, без записи | PASS |
| P07 — **P1-1** pure `evaluate` fail-closed | Под `socket_guard()` (0 сокетов): **28 проверок**; неполный контекст (`allowed=()`, `budget=None`, `spent=None`, `run_customer_id=None`, `run_status=None`) → все `DENY/INCOMPLETE_CONTEXT`; `COMPLETED/CANCELLED/FAILED/NO_GO` → `DENY/RUN_TERMINAL`; неизвестный статус → `DENY/RUN_STATE_INVALID`; `EXTERNAL_EXECUTE`/`HUMAN_ONLY`/неизвестные tool/role/client/actor/вне роли/невалидные digest (raw canary, upper, 63, 65, `vault://`) → `DENY` с точными reason; `maxToolCalls` исчерпан → `STOP/budget_stopped`; `GENERATE` при исчерпанных `maxTokens`/`maxCost` → `STOP/budget_stopped`; `READ` при исчерпанных токенах → `ALLOW`. Матрица **105** проверок (7 ролей × EXTERNAL_EXECUTE × 7 клиентов + 7 ролей × 8 HUMAN_ONLY) — все `DENY`; `ROLE_TOOLS_V1 ∩ HUMAN_ONLY = ∅`, `∩ EXTERNAL_EXECUTE = ∅` | PASS |
| P08 — **P1-1** DB-backed `PolicyGate.authorize` | `PolicyGate(session=None).authorize(...)` → **RuntimeError**. С `session` (scope тенанта A), без доверенных аргументов состояния: `read_relevance` → `ALLOW/ALLOWED`; `execute_shell` → `DENY/UNKNOWN_TOOL`; `siem.execute_query` → `DENY/EXTERNAL_EXECUTE_DENIED`; `memory.accept` → `DENY/HUMAN_ONLY_TOOL`; `EVIL`-роль → `DENY/UNKNOWN_ROLE`; `rogue-client` → `DENY/UNKNOWN_CLIENT`; tool вне роли → `DENY/TOOL_OUTSIDE_ROLE`; `arg_digest="api_key=…"` → `DENY/INVALID_ARG_DIGEST`; `HARNESS_KILL_SWITCH=1` и `MODEL_EGRESS_KILL_SWITCH=1` → `DENY/KILL_SWITCH`; несуществующий run → `DENY/RUN_NOT_FOUND` (audit-only); чужой тенант → `DENY/TENANT_SCOPE` (audit `customer_id=NULL`, `attempted_customer_id=B`, события нет). В `run_events`: **10 `TOOL_DECISION`**, `stage=POLICY`, `seq=[1..11]` без пропусков; неизвестные tool/role/client и невалидный digest **не эхо-пишутся** в payload (`tool`/`role`/`client`/`argDigest` отсутствуют). В аудите: 11 `HARNESS_TOOL_DECISION` с `correlation_id=run_id` + 1 `RUN_NOT_FOUND` с `correlation_id=<random run>`; `customer_id/attempted_customer_id` чужих — как положено. **CANCELLED-run**: `authorize` без опциональных аргументов → `DENY/RUN_TERMINAL`, `event_id=None`, аудит записан, `TOOL_DECISION`-событий 0, счётчики `(1,0,0,2)`. **Бюджет run `maxToolCalls=1`**: первый вызов → `ALLOW`, второй → `STOP/budget_stopped`; `budgetSpent.maxToolCalls=1` (STOP/DENY не списываются) | PASS |
| P09 — **P1-4** digest аргументов и canary | `digest_tool_arguments({"api_key": CANARY, "query": "x", "nested":[...]})` = `d0a07eb9fc82dd108411e8626c7f745441b44f49ea1da4f996dda205307ed01d` = независимый SHA-256 канонического JSON; порядок ключей не влияет; `NaN` → `ValueError`. DB-backed: `arg_digest="api_key=SYNTHETIC_PROBE_RAW_SECRET"` → `DENY/INVALID_ARG_DIGEST`; валидный 64-hex → `ALLOW/ALLOWED`; запрос с canary в `role`/`client`/`tool`/`arg_digest` → `DENY/UNKNOWN_TOOL`, payload = только `{verdict, reasonCode, toolClass, actorKind}`. 3 события + 3 аудита; **canary отсутствует** в payload обоих; невалидный digest не сохранён, валидный сохранён как `argDigest`; все сохранённые `argDigest` соответствуют `^[0-9a-f]{64}$` | PASS |
| P10 — **P2-2** kill-switch при stale CAS | `HARNESS_KILL_SWITCH=true` + случайный `expectedRevisionId` + валидный артефакт → **200**, run `FAILED/S0`, `artifact=null`, `gateResult=null`, события `[RUN_CREATED, KILLED]` (`reasonCode=KILL_SWITCH`), счётчики `(1,0,0,2)`, аудит `HARNESS_RUN_KILLED`; следующий advance → **409**. `MODEL_EGRESS_KILL_SWITCH=1` + stale → `FAILED`. Без kill-switch stale → **409** `STALE_RUN_REVISION`, run остаётся `RUNNING/S0`, счётчики `(1,0,0,1)`, аудит записан | PASS |
| P11 — **P2-4** бюджет: DENY/STOP не списывают, `stop_for_budget` | Run `maxToolCalls=2`: 4 `DENY` (unknown_tool, external, human_only, invalid_digest) → расход 0; 2 `ALLOW` → расход 2; 3-й `ALLOW` → `STOP/budget_stopped`; последовательность verdicts `[DENY, DENY, DENY, DENY, ALLOW, ALLOW, STOP]`; `GET run.budgetSpent.maxToolCalls=2`. `Orchestrator.stop_for_budget(...)` с актуальной ревизией → run `FAILED/S0`, событие `STAGE_FAILED` `reasonCode=budget_stopped`, аудит `HARNESS_RUN_BUDGET_STOPPED`; advance после → **409**. `stop_for_budget` со stale-ревизией → `STALE_RUN_REVISION`, run не изменён `(1,0,0,1)` | PASS |
| P12 — **P2-5** N+1 в `list_runs` | Счётчик SQLAlchemy `before_cursor_execute` на `list_runs`: при 2 runs — **3 SELECT** (2 `set_config` + 1 список), при 5 runs — **3 SELECT**, delta **0**; SQL списка содержит `LEFT JOIN LATERAL` и `authorized_run_events(r.id`; поштучных запросов `authorized_run_events(:run_id)` — **0**. HTTP `GET .../runs?limit=50` совпадает с `GET run` по `budgetSpent` для 3 runs с событиями: `{maxStages:1}` и `{maxToolCalls:1}` ×2 | PASS |
| P13 — **P2-3** registry H3→S7 | `StageRegistry.next(WAITING_HUMAN/H3, H3:REQUEST_CHANGES)` → `InvalidTransition`; `H3 ACCEPT` и `H3 REJECT` → `COMPLETED/DONE` (не сломаны) | PASS |
| P14 — **P2-1** FK `23503` → 409 + аудит | Прямой `ArtifactStore.append` с несуществующей `profileRevisionId` (валидный `RunContext`, digest совпадает с телом) → SQLSTATE `23503` смаплен в `HarnessAdvanceBlocked("ARTIFACT_PIN_NOT_FOUND")` (409-класс), строка не создана `(1,0,0,1)`. HTTP-путь с неизвестным/чужим пином → **403** `ARTIFACT_PIN_FORBIDDEN` + аудит `HARNESS_ADVANCE_BLOCKED` (никакого 500) | PASS |

### 3.2. Регресс прежних проб H-03 (в том же пробнике)

| Проба | Результат |
| --- | --- |
| P01 create / роли / идемпотентность | Без identity → 401; REVIEWER/STEWARD create → 403, 2 аудита `ROLE_DENIED`; ANALYST → **201** `RUNNING/S0`, `idempotencyKey=sha256(REPORT_REVISION\|triggerDigest\|customerA\|harness-v1)`, `budgetSpent=0`; повтор → **200**, тот же `run_id`, счётчики `(1,0,0,1)`; REVIEWER читает list/get/timeline 200; STEWARD list 403 |
| P02 tenant isolation | Чужие get/list/timeline/create/advance → **404** ×5; свой list тенанта B → 200 `[]`; чтение run A через путь B → 404; 5 аудитов `TENANT_SCOPE` (`attempted=A`, `customer_id=NULL`); счётчики run A `(1,0,0,1)` |
| P03 advance happy / timeline / replay | `RunContext` MATCH → **200** `RUNNING/S1`, `replayed=false`, артефакт `RUN_CONTEXT/S0 PROPOSED`, `digest=6654fecd0a448b7d08fd5c6fab7b54121999ad5d1b7b83db1d4788c3a090810f` = `sha256(canonical body)` = precomputed; G0 `PASS/RELEVANCE_MATCH`, `details.relevanceOutcome=MATCH`, `artifactDigest` совпадает; replay тем же `idempotencyKey` → **200** `replayed=true`, те же id, счётчики `(1,1,1,3)`; тот же ключ с другим digest → 409; advance из S1 → **409** `STAGE_NOT_IMPLEMENTED` + аудит; timeline `seq=[1,2,3]` `[RUN_CREATED, ARTIFACT_APPENDED, GATE_RESULT]`; аудит `HARNESS_GATE_RESULT` (`object_type=harness_gate_result`, `correlation_id=run_id`, `PASS`) |
| P04 guards | Нет артефакта → **409** `STAGE_ARTIFACT_MISSING`; stale → **409** `STALE_RUN_REVISION`; артефакт с несоответствующим бюджетом (G0-контракт) → **409** `INVALID_STAGE_ARTIFACT` с откатом; чужой report-пин через `ANALYST_QUESTION`-run → **403** `ARTIFACT_PIN_FORBIDDEN` + аудит; `REPORT_REVISION` с пинами ≠ trigger ref → **422**; запрещённые payloads (`apiKey`, `token`, `password`, `vault://`) → **422** ×4; после всех отказов счётчики `(1,0,0,1)`, честный advance → **200** `S1` |
| P15 cancel / терминальный guard | REVIEWER cancel → **403**; ANALYST cancel → **200** `CANCELLED/DONE`, события `[RUN_CREATED, CANCELLED]`, `seq=[1,2]`, аудит `HARNESS_RUN_CANCELLED`; advance после → **409**; повторный cancel → **409**; аудиты `RUN_TERMINAL` в `HARNESS_ADVANCE_BLOCKED` и `HARNESS_CANCEL_BLOCKED` по 1; счётчики `(1,0,0,2)`, состояние не изменилось |
| P16 бюджет `maxStages=0` | **200** `FAILED/S0`, `artifact/gateResult=null`, события `[RUN_CREATED, STAGE_FAILED]` `reasonCode=budget_stopped`, аудит `HARNESS_RUN_BUDGET_STOPPED`, счётчики `(1,0,0,2)`, advance после → **409** |
| P17 секреты / egress / проекции | Скан **75** audit-payload, **63** run_events, **5** artifacts, **5** gate_results на `SYNTHETIC_PROBE_RAW_SECRET`, `SYNTHETIC_H03V2_LEAK_CANARY`, `vault://`, текст тела отчёта, `password`, `api_key` → **leaks=[]**. Python-socket spy: 1 попытка — внутренний loopback self-pipe asyncio (`TestClient`), **0 non-loopback**, 0 заблокированных (libpq открывает DB-сокеты в C; отдельно — AST-скан S12 и `socket_guard()` в P07). Под `cyberjab_app` прямой `SELECT FROM harness.runs` → **42501**; timeline = `authorized_run/…run_events/…artifacts/…gate_results` тенанта A (события `[[1,RUN_CREATED],[2,ARTIFACT_APPENDED],[3,GATE_RESULT]]`, digest `6654…810f`, gate `G0 PASS`); проекция для чужого тенанта B → **0 строк** |

## 4. Наблюдения (не блокируют READY)

- **P1-1 DB-путь с неизвестным `actor_kind`:** `PolicyGate.evaluate` возвращает `DENY/UNKNOWN_ACTOR_KIND`, а `authorize` при попытке записи `TOOL_DECISION` с `actor_kind='ROOT'` получает `23514` от CHECK `harness.run_events.actor_kind` (0045:1521) и `_record` (`policy_gate.py:359-366`) трактует любой `23514` как гонку с терминальностью → финальный `verdict/reasonCode = DENY/RUN_TERMINAL`, событие не пишется, аудит пишется. Поведение fail-closed и аудируемое; reason code на DB-пути менее точный. Вне P1-списка, на вердикт не влияет.
- **P2-2:** kill-switch при stale `expectedRevisionId` намеренно останавливает run (`FAILED/KILLED` + аудит) как независимый emergency stop — соответствует rework brief/evidence.
- **P2-4 (отложено в H-04 по evidence):** атомарное резервирование `maxTokens/maxCost` и вызов `PolicyGate` стадиями; в H-03 `STOP` обрабатывается через `Orchestrator.stop_for_budget`, а `advance` ловит перерасход `maxToolCalls` (`>` при `STOP` на `>=` в гейте).
- **P2-3/P2-5 (отложено):** H3 `REQUEST_CHANGES → S7` — до H-07 с аддитивной миграцией `cas_run_state`; bounded-пагинация `timeline` — H-04/H-08 (контракт не менялся).

## 5. Состояние после прогонов

- `alembic_version=0045`; `harness.runs/artifacts/run_events/gate_results = 0/0/0/0`; синтетических пользователей/организаций/отчётов `h03v2-*` = 0; отключённых триггеров (`governance.audit_events`, `intelligence.report_revisions`) = 0.
- `git status --short` — чисто до добавления этого evidence-файла; `main = b52a1cc`, `m11-integration = 1074973` без изменений.

## 6. Ограничения

- Живой P-4 (реальные QRadar-логи, Threadlinqs, LLM, PII-правила) не проверялся — вне scope H-03.
- Remote CI, push, merge, deploy не выполнялись; `cyberjab_m5b_test` не использовался.
- Код не правился; поверх `7272d95` добавлен только этот evidence-файл (docs-коммит). Пробник `probe_h03_v2.py` и его результаты лежат в рабочей папке Verifier и в репозиторий не добавлялись.
