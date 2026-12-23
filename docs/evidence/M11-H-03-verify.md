# M11 H-03 — независимая VERIFY (ядро harness: Orchestrator, PolicyGate, ArtifactStore, QualityGates, RunService, routes)

- **Вердикт:** **READY** — код не правился; все гейты и независимые HTTP/DB-пробы пройдены.
- **Ветка:** `m11-03-core`; проверяемый tip: `faa4fa5fc8d7ef4c20e4ca3e90676c9b84953236` (`f06aa88` feat → `90b43dc` evidence → `faa4fa5` CLEAN).
- **База:** `m11-integration @ 1074973cc928bbc7801299a1ce9185fcd46dbf3c` (+ H-02); `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронут; `m11-integration` не тронут; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0045`; `cyberjab_m5b_test` не использовался.
- **Дата:** 2026-12-23.
- **Проверено против:** `M11-tickets.md` §0, §H-03; `M11-H-01-harness-schema-design.md` §3–§6, §8; бриф Chief of Staff.

## 1. Статические инварианты и контракты

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `git diff --exit-code 1074973..HEAD -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/alembic/versions/0045_harness_schema.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py` | **0** | пусто: `0043`, `0044`, `0045`, `cloud_model_adapter.py`, `vault_writer.py` без diff |
| S2 | Python-сравнение `1074973:contracts/analyst/openapi.json` → HEAD | **0** | `removed 0 added 18 changed 0`: paths `removed 0 added 5 changed 0`, schemas `removed 0 added 13 changed 0`; версия OpenAPI `3.1.0`; top-level/components-секции без изменений |
| S3 | `uv run --project backend python backend/export_openapi.py` | **0** | `wrote contracts/analyst/openapi.json` |
| S4 | `pnpm --dir apps/analyst-web generate:api` | **0** | `openapi-typescript 7.13.0` → `generated.ts` |
| S5 | `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` (после S3+S4) | **0** | содержимое byte-stable; SHA-256 `generated.ts` = `7AD124EDB75E2F01513B4AAADACDEC4E14604FCA22C9869EF7A206DA4D02F6FB` (рабочий файл восстановлен из индекса, дерево чистое) |
| S6 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S7 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 181 source files` |
| S8 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| S9 | `rg` активных head-pin `0044` (`HEAD_REVISION="0044"`, `EXPECTED_HEAD`/`??` = `"0044"`, `_version(...) == "0044"` по `backend/tests scripts .github/workflows`) | **1** (0 совпадений) | активных head-pin `0044` = 0; `EXPECTED_HEAD`/`test.ps1`/`ci.yml`/`m3-e2e-prepare.mjs` = `0045` |
| S10 | `rg -i 'qradar.*(post\|execute\|fetch)\|(post\|execute\|fetch).*qradar' backend/app apps/analyst-web/src` | **1** (0 совпадений) | QRadar post/execute/fetch в продовом коде = 0 |
| S11 | AST-скан импортов `backend/app/modules/harness/*.py` + `harness_routes.py` | **0** | 9 файлов, 89 импортов; сетевых/LLM-библиотек (`socket`, `requests`, `httpx`, `urllib`, `aiohttp`, `openai`, `anthropic`, `http`, `ssl`, `subprocess`) = 0. Единственный integration-импорт: `policy_gate.py → cloud_model_config.kill_switch_enabled` (чистое чтение env, `cloud_model_config.py:95-97`). Упоминания «LLM» — только в docstring (`orchestrator.py:7`, `registry.py:127`) |
| S12 | `git diff --check 1074973..HEAD` | **0** | whitespace-ошибок нет; `git status --short` до/после прогонов — чисто |
| S13 | Диапазон изменений `git diff --name-only 1074973..HEAD` | — | ровно 15 ожидаемых файлов: 9 harness/routes/router, `test_m11_core.py`, `openapi.json`, `generated.ts`, `M11-core.md`, `M11-core-clean.md` (+ этот docs-коммит) |
| S14 | Точечный прогон `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` | **0** | `30 passed, 1 warning in 17.04s` (17 новых H-03 + 13 H-02) |
| S15 | Регрессия контрактов: `pytest -q tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m10_ui_contract.py tests/test_m6r4d_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_m9_06_wiring.py` | **0** | `41 passed, 1 warning in 12.51s` |

## 2. Полный гейт (реальный прогон)

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 `
  -RepoRoot <worktree cyberjab-m11-03> -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`, `GATE_EXIT=0`).
- Prepare: миграции `0001 → … → 0045`, `M3 test database prepared at head 0045.`; повторно перед Playwright — тоже `head 0045`.
- SQL-пробы `0027–0045`: **PASS** (26 маркеров PASS в логе, включая `ALL 0044 HUNT HYPOTHESIS CHECKS PASSED` и `ALL 0045 HARNESS CHECKS PASSED`).
- pytest: **`1166 passed, 1 warning in 585.24s (0:09:45)`** — 1149 предыдущих + 17 новых `tests/test_m11_core.py` (H-02-кейсы входят).
- vitest: `Test Files 18 passed (18)`, `Tests 85 passed (85)`.
- Playwright: `15 passed (2.0m)`.
- Полный лог: `C:\Users\b.tole\.openmausbot\task-workspaces\38a7b193-a3da-483d-a5eb-98fa7bfe5a2e\7f7800a9-a6d8-4e0b-b70a-6fa1ea284333\gate-h03.log`.

## 3. Независимые HTTP/DB-пробы H-03 (скрипт Verifier)

Собственный пробник `probe_h03.py` (рабочая папка Verifier, не коммитился в репозиторий; лог `probe_h03.log`, результаты `probe_h03_results.json`) — живое FastAPI-приложение через `TestClient` (dev identity `X-Dev-User`) + PostgreSQL `cyberjab_test @ 0045`. Собственная синтетическая семья UUID `00000000-0000-4000-8000-000000114a*` / `…114b*` (тенант A: analyst, reviewer, steward; тенант B: analyst, reviewer; отдельные report/profile/inventory), не совпадает с фикстурами Engineer. Прогон: **exit 0, `SUMMARY {"total": 13, "passed": 13, "failed": 0, "cleanup_counts": [0, 0]}`** — после прогона синтетические строки удалены (0 runs, 0 users).

| Проба | Что проверено | Результат |
| --- | --- | --- |
| P01 create / роли / идемпотентность | create без identity → **401**; `REVIEWER` и `STEWARD` → **403**, аудит `HARNESS_ACCESS_DENIED` `ROLE_DENIED` (2); `ANALYST` → **201**, `RUNNING/S0`, `requestedBy=ANALYST_A`, `budgetSpent=0`, `idempotencyKey=f12c73a5…194d` = `sha256(REPORT_REVISION\|triggerDigest\|customerA\|harness-v1)`; повтор того же запроса → **200**, тот же `run_id` (`db_runs=1`, `run_events=1`, дубля нет); `REVIEWER` читает list/get/timeline → 200; `STEWARD` list → 403 | PASS |
| P02 tenant isolation | Чужой analyst B: get/list/timeline/create/advance по тенанту A → все **404**; свой list тенанта B → 200 `[]`; чтение run A через свой путь → 404; 5 аудитов `HARNESS_ACCESS_DENIED` `TENANT_SCOPE` с `attempted_customer_id=A`, `customer_id=NULL`; счётчики run A не изменились `(1,0,0,1)` | PASS |
| P03 advance happy path / timeline / replay | `ANALYST` advance с `RunContext` (`MATCH`) → **200**, `replayed=false`, `RUNNING/S1`, `revisionId` изменён, `budgetSpent.maxStages=1`; артефакт `RUN_CONTEXT/S0`, `status=PROPOSED`, `digest=9983af993ce04e5f643431ce9134bb688508f623d0e29bb21ae1acbc6ff6932c` = `sha256(canonical body)` = precomputed; G0 `PASS/RELEVANCE_MATCH`, `details.artifactDigest` совпадает; повтор с тем же `idempotencyKey` и телом → **200**, `replayed=true`, те же `artifact.id`/`gateResult.id`, счётчики `(1,1,1,3)`; тот же ключ с другим digest → **409**; advance из S1 → **409** `STAGE_NOT_IMPLEMENTED` + аудит; timeline: `seq=[1,2,3]` без пропусков, события `RUN_CREATED, ARTIFACT_APPENDED, GATE_RESULT`, payloads с artifactId/digest/gateResultId; аудит `HARNESS_GATE_RESULT` (`correlation_id=run_id`, `object_type=harness_gate_result`, `customer_id=A`, payload `G0/PASS`) | PASS |
| P04 guards: нет гейта / невалидный артефакт / чужие пины | advance без артефакта → **409** `STAGE_ARTIFACT_MISSING` + аудит, счётчики `(1,0,0,1)`; stale `expectedRevisionId` → **409** `STALE_RUN_REVISION` + аудит, без записи; артефакт с несоответствующим бюджетом (G0-контракт нарушен) → **409** `INVALID_STAGE_ARTIFACT` + аудит, транзакция откатилась → счётчики `(1,0,0,1)`; `REPORT_B`-пины от тенанта A → **403** `ARTIFACT_PIN_FORBIDDEN` + аудит, 0 артефактов; запрещённые payloads (`apiKey` в triggerRef, `token` сверху, `password` в relevance, `vault://` в scope.assets) → все **422**, записей нет | PASS |
| P05 G0 `UNKNOWN` | advance с `relevance.outcome=UNKNOWN` → **200**, run `WAITING_HUMAN/S0`, gate `NEEDS_CONTEXT/RELEVANCE_UNKNOWN`, артефакт `PROPOSED`; повторный advance → **409** `RUN_AWAITING_HUMAN` + аудит; счётчики `(1,1,1,3)`; аудит `HARNESS_GATE_RESULT` `NEEDS_CONTEXT`; события `[RUN_CREATED, ARTIFACT_APPENDED, GATE_RESULT]` | PASS |
| P06 G0 `NO_MATCH` | `NO_MATCH` → **200**, run `COMPLETED/DONE`, gate `SKIP/RELEVANCE_NO_MATCH`, события `[RUN_CREATED, ARTIFACT_APPENDED, GATE_RESULT, RUN_FINISHED]`, `seq=[1,2,3,4]`, `RUN_FINISHED.payload.status=COMPLETED`; аудит `HARNESS_GATE_RESULT` `SKIP`; advance после терминала → **409** `RUN_TERMINAL` + аудит; счётчики `(1,1,1,4)` | PASS |
| P07 policy gate + audit mirror | DB-backed `PolicyGate.authorize`: `read_relevance` → `ALLOW/ALLOWED`; `execute_shell` → `DENY/UNKNOWN_TOOL`; `siem.execute_query` (QUERY_BUILDER) → `DENY/EXTERNAL_EXECUTE_DENIED`; `memory.accept` (REPORTER) → `DENY/HUMAN_ONLY_TOOL`; неизвестные role/client → `DENY/UNKNOWN_ROLE`, `DENY/UNKNOWN_CLIENT`; `actor_kind=ROOT` → `DENY/UNKNOWN_ACTOR_KIND` (аудит есть, run-event нет — CHECK `actor_kind` не пропускает `ROOT` в `run_events`, fail-closed); tool вне роли → `DENY/TOOL_OUTSIDE_ROLE`; исчерпан `maxToolCalls` → `STOP/budget_stopped`; `HARNESS_KILL_SWITCH=1` и `MODEL_EGRESS_KILL_SWITCH=1` → `DENY/KILL_SWITCH`; чужой тенант → `DENY/TENANT_SCOPE` (аудит `customer_id=NULL`, `attempted_customer_id=B`, события нет); терминальный run → `DENY/RUN_TERMINAL` (только аудит). В `run_events`: **10 `TOOL_DECISION`** со `stage=POLICY`, `seq=[1..11]` без пропусков, `payload.argDigest` есть, сырых аргументов нет. В `governance.audit_events`: **13 `HARNESS_TOOL_DECISION`** с `correlation_id=run_id`; аудит `siem.execute_query` = `EXTERNAL_EXECUTE_DENIED` | PASS |
| P08 kill-switch на advance | `HARNESS_KILL_SWITCH=true`: advance с валидным артефактом → **200**, run `FAILED/S0`, `artifact=null`, `gateResult=null`, события `[RUN_CREATED, KILLED]` (`reasonCode=KILL_SWITCH`), счётчики `(1,0,0,2)`, аудит `HARNESS_RUN_KILLED` (`correlation_id=run_id`); последующий advance → **409** `RUN_TERMINAL` + аудит, без записи. `MODEL_EGRESS_KILL_SWITCH=1` также останавливает advance → `FAILED` | PASS |
| P09 бюджет исчерпан | create с `maxStages=0` → advance → **200**, run `FAILED/S0`, событие `STAGE_FAILED` `reasonCode=budget_stopped`, аудит `HARNESS_RUN_BUDGET_STOPPED`, артефакт/гейт не созданы, счётчики `(1,0,0,2)`; повторный advance → **409** | PASS |
| P10 cancel + терминальный guard | `REVIEWER` cancel → **403** `ROLE_DENIED` + аудит; `ANALYST` cancel (`reasonCode=VERIFY_CANCEL`) → **200**, run `CANCELLED/DONE`, `revisionId` изменён, события `[RUN_CREATED, CANCELLED]`, `seq=[1,2]`, payload `reasonCode=VERIFY_CANCEL`, аудит `HARNESS_RUN_CANCELLED`; advance после отмены → **409** + аудит `HARNESS_ADVANCE_BLOCKED` `RUN_TERMINAL`; повторный cancel → **409** + аудит `HARNESS_CANCEL_BLOCKED` `RUN_TERMINAL`; счётчики `(1,0,0,2)`, статус/события не изменились | PASS |
| P11 секреты / сырой контент / egress | Скан `42` audit-payload, `31` run_event-payload, `3` artifact-body/digest, `3` gate-details на маркеры `SYNTHETIC-PROBE-SECRET-XYZ`, `vault://`, текст тела отчёта `Synthetic report A body.`, `password`, `api_key` → **leaks=[]**. Python-socket spy за весь прогон: 1 попытка — внутренний loopback self-pipe asyncio (`127.0.0.1`, in-process `TestClient`), **0 non-loopback**, 0 заблокированных; libpq (psycopg binary) открывает DB-сокеты в C вне Python-spy — отдельно подтверждено AST-сканом S11 (0 сетевых импортов) и `socket_guard()` на чистом `PolicyGate` (0 сокетов). Матрица P13: 105 проверок (7 ролей × EXTERNAL_EXECUTE × 7 клиентов + 7 ролей × 8 HUMAN_ONLY) — все `DENY`; `ROLE_TOOLS_V1 ∩ HUMAN_ONLY = ∅`, `∩ EXTERNAL_EXECUTE = ∅` | PASS |
| P12 definer-проекции / прямой доступ | Под `cyberjab_app` прямой `SELECT FROM harness.runs` → SQLSTATE **42501**; timeline из API совпадает с `harness.authorized_run/authorized_run_events/authorized_artifacts/authorized_gate_results` для тенанта A (события `(seq,event_type)`, digest артефакта, `(gate,outcome)`); проекция для чужого тенанта B → **0 строк** | PASS |

## 4. Состояние после прогонов

- `alembic_version=0045`; `harness.runs/artifacts/run_events/gate_results = 0/0/0/0`; синтетических пользователей/организаций `h03v-%` = 0; отключённых триггеров (`governance.audit_events`, `intelligence.report_revisions`) = 0.
- `git status --short` — чисто до добавления этого evidence-файла; `main = b52a1cc`, `m11-integration = 1074973` без изменений.

## 5. Ограничения (вне scope H-03 / незакрытое)

- S1–S7, H1–H3, G1–G5 и UI не реализованы по плану H-03: advance из S1 → 409 `STAGE_NOT_IMPLEMENTED` (каркас `evaluate_gate` для G1–G5 → `GateNotImplementedError`).
- Живой P-4 (реальные QRadar-логи, Threadlinqs, LLM, PII-правила) не проверялся — вне scope H-03.
- Remote CI, push, merge, deploy не выполнялись; `cyberjab_m5b_test` не использовался (там шёл P-3 re-verify).
- Код не правился; поверх `faa4fa5` добавлен только этот evidence-файл (docs-коммит). Пробник и его результаты лежат в рабочей папке Verifier и в репозиторий не добавлялись.
