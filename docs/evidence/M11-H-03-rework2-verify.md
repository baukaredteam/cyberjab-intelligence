# M11 H-03 — независимая re-VERIFY (round 3) после rework-2: транзакционная сериализация бюджета PolicyGate + P2

- **Вердикт:** **READY** — rework-2 `3acf657` подтверждён независимыми конкурентными и регрессионными пробами; код не правился.
- **Ветка:** `m11-03-core`; проверяемый tip: `3acf657dd3554516d044a68d90f8838928c3f27d` (`3b5b18c` fix + `3acf657` evidence) поверх `a7aabab` (re-review verdict BLOCK: P1=1 race + P2=4) / `3cf28fd`.
- **Delta `3cf28fd..3acf657`:** 6 файлов, `+755/−34`: `policy_gate.py` (+9: `pg_advisory_xact_lock(hashtextextended('harness.policy:<customer>:<run>',0))` до чтения `authorized_run`/событий и расчёта бюджета; блокировка держится до commit/rollback; без DDL), `orchestrator.py` (+104: серверные `relevance.factors`, `ANALYST_QUESTION`/`PRIOR_OUTCOME` без report-пина, ранний `_lock_run` через `next_run_event_seq`), `gates.py` (+12: `authoritative_factors`), `tests/test_m11_core.py` (+530, +7 тестов: 22→29), `docs/evidence/M11-H-03-rework-review.md`, `docs/evidence/M11-H-03-rework2.md`. Контракты и `0045` не менялись.
- **База:** `m11-integration` на момент проверки `57b8445240c6181d5532ab30c1eca2dba4b1f910` (merge P-3 другим процессом; не трогался, ветка не мержилась/не ребейзилась); `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронут; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0045`, на старте `harness.*` пуст, порты 8000/5173/3000/4173/8080 свободны; `cyberjab_m5b_test` не использовался.
- **Дата:** 2026-12-23.
- **Проверено против:** `docs/evidence/M11-H-03-rework-review.md` (P1 race + P2-1…P2-4), `docs/evidence/M11-H-03-rework2.md`, `M11-tickets.md` §0/§H-03, `M11-H-01-harness-schema-design.md` §3–§6/§8.

## 1. Статические инварианты и контракты

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `git diff --exit-code 1074973..HEAD -- 0043 0044 0045 cloud_model_adapter.py vault_writer.py agents/{definitions,runs,sessions}.py` | **0** | пусто: замороженные файлы и `0045` без diff |
| S2 | Структурный diff OpenAPI base `1074973` → HEAD | **0** | `paths: removed 0 added 5 changed 0`; `schemas: removed 0 added 13 changed 0`; итого `removed 0 added 18 changed 0`; OpenAPI byte-идентичен `3cf28fd` |
| S3 | `uv run --project backend python backend/export_openapi.py` | **0** | `wrote contracts/analyst/openapi.json` |
| S4 | `pnpm --dir apps/analyst-web generate:api` | **0** | `openapi-typescript 7.13.0` → `generated.ts` |
| S5 | `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` (после S3+S4) | **0** | содержимое byte-stable; SHA-256 `generated.ts` = `7AD124EDB75E2F01513B4AAADACDEC4E14604FCA22C9869EF7A206DA4D02F6FB`; рабочая копия OpenAPI восстановлена из индекса, дерево чистое |
| S6 | `git diff --exit-code 3cf28fd -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | rework-2 контракты не менял |
| S7 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S8 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 181 source files` |
| S9 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (181 files, 634 dependencies) |
| S10 | `rg` активных head-pin `0044` по `backend/tests scripts .github/workflows` | **1** (0 совпадений) | активных head-pin `0044` нет |
| S11 | `rg -i 'qradar.*(post\|execute\|fetch)\|(post\|execute\|fetch).*qradar' backend/app apps/analyst-web/src` | **1** (0 совпадений) | QRadar post/execute/fetch = 0 |
| S12 | AST-скан импортов `backend/app/modules/harness/*.py` + `harness_routes.py` | **0** | 9 файлов, 98 импортов; `socket/requests/httpx/urllib/aiohttp/openai/anthropic/http/ssl/subprocess` = **0** (единственный integration-импорт — `cloud_model_config.kill_switch_enabled`, чистое чтение env) |
| S13 | `git diff --check 1074973..HEAD`; `git status --short` до/после прогонов | **0** | whitespace чисто; дерево чистое (до этого docs-коммита) |
| S14 | `git diff --name-only 1074973..HEAD` | — | 21 ожидаемый файл: 9 harness/routes/router, `test_m11_core.py`, `openapi.json`, `generated.ts`, evidence `M11-core*.md`, `M11-H-03-{verify,review,rework,rework-verify,rework-review,rework2}.md` (+ этот docs-коммит) |
| S15 | Точечный прогон `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` (disposable `cyberjab_test @ 0045`) | **0** | `42 passed, 1 warning in 23.23s` (29 H-03: 22 прежних + 7 новых + 13 H-02) |
| S16 | Регрессия контрактов: `pytest -q tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m10_ui_contract.py tests/test_m6r4d_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_m9_06_wiring.py` | **0** | `41 passed, 1 warning in 12.06s` |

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
- pytest: **`1178 passed, 1 warning in 547.69s (0:09:07)`** — 1171 прежних + 7 новых тестов (`test_p1_budget_race_is_serialized_by_transaction_lock`, `test_p1_denies_do_not_consume_budget_and_rollback_releases_lock`, `test_p2_1_relevance_factors_are_server_authoritative`, `test_p2_2_analyst_question_without_report_pin_is_allowed`, `test_p2_3_invalid_actor_kind_keeps_unknown_actor_kind_reason`, `test_p2_4_parallel_advance_serializes_and_creates_single_gate`, `test_p2_4_advance_takes_run_lock_before_reading_events`).
- vitest: `Test Files 18 passed (18)`, `Tests 85 passed (85)`.
- Playwright: `15 passed (1.9m)`.
- Полный лог: `C:\Users\b.tole\.openmausbot\task-workspaces\38a7b193-a3da-483d-a5eb-98fa7bfe5a2e\7f7800a9-a6d8-4e0b-b70a-6fa1ea284333\gate-h03-rework2.log`.

## 3. Независимые конкурентные и P2-пробы (25 проб, 25/25 PASS)

Собственный пробник `probe_h03_v3.py` (рабочая папка Verifier, в репозиторий не коммитился; лог `probe_h03_v3.log`, результаты `probe_h03_v3_results.json`) — живое FastAPI-приложение через `TestClient` + PostgreSQL `cyberjab_test @ 0045`, собственные синтетические UUID/отчёты/approvals (`…114a*`/`…114b*`, `1e00/1f00/2000nnnn`, профиль `probe-edge`), независимые `Session`/потоки/`threading.Barrier` (не тесты Engineer). Прогон: **exit 0, `SUMMARY {"total": 25, "passed": 25, "failed": 0, "cleanup_counts": [0, 0, 0]}`** — после прогона синтетические строки удалены, advisory-локов 0.

### 3.1. Новые пробы rework-2

| Проба | Что проверено | Результат |
| --- | --- | --- |
| P18 — **P1 race `maxToolCalls=1`** | Run `maxToolCalls=1`; **8 потоков**, каждый со своей `Session` (scope тенанта A), синхронизированы `Barrier(8)` перед `PolicyGate(session).authorize(...)`: ровно **1 `ALLOW/ALLOWED` + 7 `STOP/budget_stopped`**; у всех есть `event_id` и `audit_id`. В БД: **8 `TOOL_DECISION`** (1 ALLOW + 7 STOP), `seq=[1..9]` без пропусков, **8 аудитов** `HARNESS_TOOL_DECISION` (1 ALLOW), `budgetSpent.maxToolCalls == 1`, run остаётся `RUNNING/S0`; advisory-локов после commit — **0** | PASS |
| P19 — **P1 race `maxToolCalls=2`** | Run `maxToolCalls=2`; те же 8 потоков/`Barrier(8)`: ровно **2 `ALLOW/ALLOWED` + 6 `STOP/budget_stopped`**; в БД 8 `TOOL_DECISION` (2 ALLOW + 6 STOP), 8 аудитов (2 ALLOW), `budgetSpent.maxToolCalls == 2`; advisory-локов после — **0** | PASS |
| P20 — **P1 DENY/терминальный не списывают и не держат lock** | Run `maxToolCalls=1`, 4 параллельных `authorize`: `actor_kind='ROOT'` → `DENY/UNKNOWN_ACTOR_KIND` **audit-only** (события нет); `execute_shell` → `DENY/UNKNOWN_TOOL`; raw canary digest → `DENY/INVALID_ARG_DIGEST`; `memory.accept` → `DENY/HUMAN_ONLY_TOOL` (три последних с событиями). Итого 3 `TOOL_DECISION` (все DENY) + 4 аудита, `budgetSpent.maxToolCalls == 0`; затем последовательно `ALLOW/ALLOWED` и `STOP/budget_stopped` (бюджет не тронут отказами). **CANCELLED-run**: 3 параллельных `authorize` → все `DENY/RUN_TERMINAL`, `event_id=None`, аудит есть; события run — только `[RUN_CREATED, CANCELLED]`, 3 аудита `RUN_TERMINAL`; advisory-локов после — **0** | PASS |
| P21 — **P1 rollback освобождает lock** | Run `maxToolCalls=1`: поток A в незакоммиченной транзакции получает `ALLOW` (событие+аудит не закоммичены) и удерживает advisory-lock; поток B стартует `authorize` и **блокируется** (не завершается за 1.0s); после `ROLLBACK` потока A поток B проходит → `ALLOW/ALLOWED` и коммитит. В БД: ровно **1** `TOOL_DECISION` (ALLOW от B), **1** аудит, `budgetSpent.maxToolCalls == 1` (откатившийся ALLOW не сохранился и бюджет не списал); advisory-локов после — **0** | PASS |
| P22 — **P2-4 параллельный `advance` + порядок lock** | Run `RUNNING/S0`; 2 потока с собственными `Session`, `Barrier(2)`, одинаковым `expectedRevisionId=R0` и разными `idempotencyKey`, вызывают `Orchestrator.advance`: один → `ok RUNNING/S1 replayed=false`, второй → `HarnessAdvanceBlocked STALE_RUN_REVISION`; в БД `(runs,artifacts,gates,events) = (1,1,1,3)`, события `[RUN_CREATED, ARTIFACT_APPENDED, GATE_RESULT]`, `seq=[1,2,3]`, `budgetSpent.maxStages=1`. HTTP stale-advance после гонки → **409** + **1** аудит `HARNESS_ADVANCE_BLOCKED` `STALE_RUN_REVISION`, счётчики не изменились. Порядок SQL одиночного `advance` (перехват `before_cursor_execute`): первый `harness.next_run_event_seq` — индекс **4**, первый `harness.authorized_run_events` — индекс **7** (lock раньше чтения событий) | PASS |
| P23 — **P2-1 серверные `relevance.factors`** | `UNKNOWN`-отчёт, честные `outcome/ruleVersion`, 4 поддельных варианта factors (`["totally-fake-factor"]`, подмножество, надмножество `+platform:MATCH`, `["sector:aviation"]`) → все **409** `RELEVANCE_MISMATCH` + 4 аудита, run остаётся `RUNNING/S0`, счётчики `(1,0,0,1)`; честный `UNKNOWN` → **200** `NEEDS_CONTEXT`, `artifact.body.relevance.factors == details.factors == ["geography:MATCH","platform:UNKNOWN","sector:MATCH","siem_inventory:UNKNOWN"]`. `NO_MATCH` с factors от UNKNOWN → **409**; честный → **200** `SKIP`, factors `["geography:MATCH","platform:NO_MATCH","sector:MATCH","siem_inventory:UNKNOWN"]`. `MATCH` с factors от UNKNOWN → **409**; честный → **200** `PASS`, factors `["geography:MATCH","platform:MATCH","sector:MATCH","siem_inventory:UNKNOWN"]`. В `harness.gate_results.details` поддельные factors отсутствуют (3 строки проверены) | PASS |
| P24 — **P2-2 `ANALYST_QUESTION`/`PRIOR_OUTCOME` без report-пина** | `ANALYST_QUESTION` без report-пина, честный `UNKNOWN` → **200** `WAITING_HUMAN/S0`, gate `NEEDS_CONTEXT/RELEVANCE_UNKNOWN`, `artifact.reportId/reportRevisionId/reportDigest = null`, factors `["geography:UNKNOWN","platform:UNKNOWN","sector:UNKNOWN","siem_inventory:UNKNOWN"]` в артефакте и `details`, события `[RUN_CREATED, ARTIFACT_APPENDED, GATE_RESULT]` `seq=[1,2,3]`, счётчики `(1,1,1,3)`, аудит `HARNESS_GATE_RESULT` `NEEDS_CONTEXT`; повторный advance → **409**. Клиентский `MATCH` на втором `ANALYST_QUESTION`-run → **409** `RELEVANCE_MISMATCH`, без записи. `PRIOR_OUTCOME` без report-пина → **200** `WAITING_HUMAN/S0`, `NEEDS_CONTEXT`, пины `null`, factors все-UNKNOWN, счётчики `(1,1,1,3)`. `REPORT_REVISION` с null-пинами → **422** (контракт, P06) | PASS |
| P25 — **P2-3 `actor_kind='ROOT'` DB** | `PolicyGate(session).authorize(req(actor_kind="ROOT"), allowed=(A,))` → **`DENY/UNKNOWN_ACTOR_KIND`**, `event_id=None`, `audit_id` есть; в `run_events` только `[RUN_CREATED]` (событие не пишется и не подменяется на `RUN_TERMINAL`); 1 аудит `HARNESS_TOOL_DECISION` `verdict=DENY`, `reasonCode=UNKNOWN_ACTOR_KIND`; счётчики `(1,0,0,1)`; advisory-локов 0 | PASS |

### 3.2. Регресс прошлых 17 проб (`probe_h03_v2`, обновлён под P2-1/P2-2)

| Проба | Результат |
| --- | --- |
| P01–P02 create/роли/идемпотентность, tenant 404 | 201 → повтор 200 тот же run `(1,0,0,1)`, 2 аудита `ROLE_DENIED`, 401/403; чужие get/list/timeline/create/advance → 404 ×5, 5 аудитов `TENANT_SCOPE`, счётчики не изменились |
| P03 happy advance / timeline / replay | 200 `RUNNING/S1`, `replayed=false`, артефакт `RUN_CONTEXT/S0 PROPOSED`, digest `b97c3bb47c1b79b5a87417651d1736d96fd1ba478e2c46852f4819626ec2d4b3` = `sha256(canonical body)`, factors MATCH в артефакте и `details`; G0 `PASS/RELEVANCE_MATCH`; replay 200 `replayed=true` те же id `(1,1,1,3)`; тот же ключ с другим digest → 409; advance из S1 → 409 `STAGE_NOT_IMPLEMENTED` + аудит; `seq=[1,2,3]`, аудит `HARNESS_GATE_RESULT` |
| P04 guards | Нет артефакта 409, stale 409, невалидный артефакт 409 с откатом, чужой report-пин (через `ANALYST_QUESTION`) 403 `ARTIFACT_PIN_FORBIDDEN` + аудит, `REPORT_REVISION` пины ≠ trigger 422, запрещённые payloads 422 ×4; честный advance после → 200 `S1` |
| P05 **P1-2** пины | Поддельные profile/inventory digest → 409 `PROFILE/INVENTORY_DIGEST_MISMATCH`; чужие/неизвестные ревизии → 403 ×3; report digest mismatch → 409 `REPORT_PIN_MISMATCH`; unapproved/устаревшие → 409 `PROFILE_NOT_APPROVED` ×2, `INVENTORY_NOT_APPROVED` ×1; run `RUNNING/S0` `(1,0,0,1)`; честный → 200 `S1` |
| P06 **P1-3** relevance | UNKNOWN + клиентский MATCH / неверный ruleVersion → 409 `RELEVANCE_MISMATCH`; честный → 200 `NEEDS_CONTEXT` `WAITING_HUMAN/S0` + аудит, после парка 409; NO_MATCH + MATCH/UNKNOWN → 409 ×2; честный → 200 `SKIP` `COMPLETED/DONE`, `seq=[1..4]`, аудит `SKIP`; `REPORT_REVISION` с null-пинами → 422 |
| P07 **P1-1** pure | 28 проверок + матрица 105 (`socket_guard()` 0 сокетов): неполный контекст → `DENY/INCOMPLETE_CONTEXT`; терминальные → `RUN_TERMINAL`; неизвестный статус → `RUN_STATE_INVALID`; EXTERNAL/HUMAN_ONLY/неизвестные/вне роли/невалидные digest → `DENY`; STOP по бюджету; GENERATE token/cost STOP; READ ALLOW |
| P08 **P1-1** DB `authorize` | `session=None` → `RuntimeError`; 12 решений (`ALLOW`, `UNKNOWN_TOOL`, `EXTERNAL_EXECUTE_DENIED`, `HUMAN_ONLY_TOOL`, `UNKNOWN_ROLE`, `UNKNOWN_CLIENT`, `TOOL_OUTSIDE_ROLE`, `INVALID_ARG_DIGEST`, `KILL_SWITCH` ×2, `RUN_NOT_FOUND`, `TENANT_SCOPE`); 10 `TOOL_DECISION` `seq=[1..11]`, 11 аудитов с `correlation_id=run_id` + 1 `RUN_NOT_FOUND`; неизвестные значения не эхо-пишутся; CANCELLED → `DENY/RUN_TERMINAL` audit-only; бюджет `maxToolCalls=1`: `ALLOW` затем `STOP` |
| P09 **P1-4** digest/canary | `digest_tool_arguments` = независимый SHA-256 `d0a07eb9…d01d`, order-invariant, NaN → `ValueError`; raw canary → `DENY/INVALID_ARG_DIGEST`; валидный → `ALLOW`; canary в tool/role/client/digest → `DENY/UNKNOWN_TOOL`, payload только allowlisted; canary в `run_events`/`audit_events` отсутствует; сохранённые `argDigest` — только 64-hex |
| P10 **P2-2** kill-switch stale | `HARNESS_KILL_SWITCH=true` + случайный `expectedRevisionId` → 200 `FAILED/S0`, `KILLED`/`KILL_SWITCH` + аудит, `(1,0,0,2)`; `MODEL_EGRESS_KILL_SWITCH=1` + stale → `FAILED`; без kill-switch stale → 409 `STALE_RUN_REVISION`, без записи |
| P11 **P2-4** бюджет-семантика | 4 DENY не списывают, 2 ALLOW → spent 2, 3-й ALLOW → `STOP/budget_stopped`; verdicts `[DENY×4, ALLOW, ALLOW, STOP]`; `stop_for_budget` → `FAILED/S0` + `STAGE_FAILED budget_stopped` + аудит; stale `stop_for_budget` → `STALE_RUN_REVISION` без записи |
| P12 **P2-5** N+1 | `list_runs`: 3 SELECT при 2 и при 5 runs (delta 0), SQL с `LEFT JOIN LATERAL` + `authorized_run_events(r.id`, поштучных запросов 0; HTTP list `budgetSpent` = get для 3 runs |
| P13–P14 **P2-3/P2-1** | `H3 REQUEST_CHANGES` → `InvalidTransition`, `H3 ACCEPT/REJECT` → `COMPLETED/DONE`; `23503` → `HarnessAdvanceBlocked("ARTIFACT_PIN_NOT_FOUND")`, HTTP неизвестный пин → 403 + аудит |
| P15–P16 cancel / бюджет 0 | REVIEWER cancel 403; ANALYST cancel 200 `CANCELLED/DONE`, `[RUN_CREATED, CANCELLED]`, `seq=[1,2]`, аудит; advance/повторный cancel → 409 + аудиты, `(1,0,0,2)`; `maxStages=0` → 200 `FAILED/S0`, `STAGE_FAILED budget_stopped` + аудит, `(1,0,0,2)`, после 409 |
| P17 секреты / egress / проекции | Скан **118** audit-payload, **115** run_events, **12** artifacts, **12** gate_results на canary-маркеры, `vault://`, текст тела отчёта, `password`, `api_key` → **leaks=[]**. Python-socket spy: 1 loopback internal self-pipe, **0 non-loopback**, 0 blocked (libpq — в C, отдельно AST-скан S12 и `socket_guard` в P07). Прямой `SELECT FROM harness.runs` под `cyberjab_app` → **42501**; timeline = definer-проекции тенанта A (события `[[1,RUN_CREATED],[2,ARTIFACT_APPENDED],[3,GATE_RESULT]]`, digest `b97c…d4b3`, gate `G0 PASS`); чужая проекция → 0 строк |

## 4. Наблюдения и отложенное (не блокируют READY)

- **P1-1 race закрыт:** 8 потоков × `authorize` при `maxToolCalls=1` → 1 ALLOW / 7 STOP; при `maxToolCalls=2` → 2 ALLOW / 6 STOP; advisory-lock освобождается на commit и rollback (P18–P21, 0 локов после).
- **P2-1…P2-4 закрыты в объёме rework-2** (P23–P25, P20, P22): factors серверные, `ANALYST_QUESTION`/`PRIOR_OUTCOME` без отчёта → `NEEDS_CONTEXT`, `actor_kind='ROOT'` → `UNKNOWN_ACTOR_KIND` audit-only (прежнее наблюдение закрыто), ранний run-lock в `advance`.
- **Отложенные хвосты без изменений:** атомарный token/cost-бюджет и вызов `PolicyGate` стадиями S1–S7 (H-04), H3 `REQUEST_CHANGES → S7` (H-07 + аддитивная миграция `cas_run_state`), bounded-пагинация `timeline` (H-04/H-08).

## 5. Состояние после прогонов

- `alembic_version=0045`; `harness.runs/artifacts/run_events/gate_results = 0/0/0/0`; синтетических пользователей/отчётов `h03v2-*` = 0; advisory-локов = 0; отключённых триггеров (`governance.audit_events`, `intelligence.report_revisions`) = 0.
- `git status --short` — чисто до добавления этого evidence-файла; `main = b52a1cc`, `m11-integration = 57b8445` без изменений.

## 6. Ограничения

- Живой P-4 (реальные QRadar-логи, Threadlinqs, LLM, PII-правила) не проверялся — вне scope H-03.
- Remote CI, push, merge, deploy не выполнялись; `cyberjab_m5b_test` не использовался; ветка не мержилась/не ребейзилась на `m11-integration`.
- Код не правился; поверх `3acf657` добавлен только этот evidence-файл (docs-коммит). Пробник `probe_h03_v3.py` и результаты лежат в рабочей папке Verifier и в репозиторий не добавлялись.
