# M11 H-03 — REWORK по вердикту Reviewer (P1-1…P1-4 + P2)

- **База rework:** `m11-03-core @ 458cb61` (review verdict BLOCK; история `f06aa88 → 90b43dc → faa4fa5 → 640a7fc → 458cb61`).
- **Коммит исправлений:** `e9b5eb379c250cab103d762fa5a8fba700b7c015` — `fix(M11-H-03): fail-closed policy gate, pinned G0 digests/relevance, digested audit args`.
- **Ветка / worktree:** `m11-03-core` / `cyberjab-m11-03`; `main = b52a1cc`, `m11-integration = 1074973` не тронуты, push/merge не выполнялись.
- **Документы-входы:** `docs/evidence/M11-H-03-review.md` (P1/P2), `M11-tickets.md` §0/H-03, `M11-H-01-harness-schema-design.md` §5–§6.

## P1 — закрыто

### P1-1 — `PolicyGate.authorize` fail-closed

- `policy_gate.py`: `authorize` больше не принимает доверенные `run_status/budget/spent/run_customer_id`; обязателен `session` (`session=None` → `RuntimeError`), состояние run читается через `harness.authorized_run`, события — через `authorized_run_events`, бюджет/расход считаются из строки run и таймлайна. Tenant проверяется и по `allowed_customer_ids`, и по фактическому `app.current_customer_ids()`.
- Нет/неполный контекст в `evaluate` (`budget/spent/run_customer_id/run_status/allowed_customer_ids`) → `DENY/INCOMPLETE_CONTEXT`; `CANCELLED`/терминальный статус → `DENY/RUN_TERMINAL` всегда; неизвестный статус → `DENY/RUN_STATE_INVALID`; run не найден → `DENY/RUN_NOT_FOUND`. `ALLOW` невозможен при неполном контексте.
- Запись `TOOL_DECISION` не глотает произвольные `DBAPIError`: только распознанные `23514` (гонка с терминальностью → `DENY/RUN_TERMINAL`) и `42501` (tenant → `DENY/TENANT_SCOPE`) переводят решение в отказ; остальные ошибки пробрасываются. Аудит пишется всегда.
- Тесты: `test_p1_1_policy_gate_authorize_fails_closed_for_cancelled_and_missing_context`, расширенный pure `test_policy_gate_default_deny_never_allows_external_execute_or_human_tools` (None-контекст, CANCELLED, `session=None`).

### P1-2 — G0 проверяет пины profile/inventory по БД

- `orchestrator.py` (`_verify_g0_authority`, `_approved_revision_pin`): до `append_artifact` (и повторно для уже сохранённого артефакта до G0) report-пин сверяется с `intelligence.authorized_latest_report` (reportId/revisionId/content_digest), profile/inventory — через `approval_service.revision_state` (tenant-scoped RLS + `customer_id`): фактический `content_digest` ревизии сверяется с `profileDigest`/`inventoryDigest` из тела, ревизия обязана быть `active` (APPROVED + последняя). Несовпадение digest → 409 `PROFILE_DIGEST_MISMATCH` / `INVENTORY_DIGEST_MISMATCH`; не approved → 409 `PROFILE_NOT_APPROVED` / `INVENTORY_NOT_APPROVED`; чужая/несуществующая ревизия → 403 `ARTIFACT_PIN_FORBIDDEN`; report digest mismatch → 409 `REPORT_PIN_MISMATCH`; всё до записи артефакта с аудитом `HARNESS_ADVANCE_BLOCKED`.
- Тесты: `test_p1_2_g0_rejects_forged_profile_and_inventory_pins` (поддельные digest → 409, чужие/случайные ревизии → 403, 0 артефактов/гейтов, run остаётся `RUNNING/S0`); сид добавил APPROVED-ревизии в `customers.revision_approvals`.

### P1-3 — G0 считает relevance на сервере

- `orchestrator.py`: relevance вычисляется детерминированно (`relevance_input_for_profile` + `hunting.relevance_gate.gate_relevance`, `relevance-v1`) по авторитетной строке отчёта из `authorized_latest_report` и содержимому approved-профиля; `inventory_approved=True`, `context_complete=True` после проверки approved-пинов. `relevance.outcome/ruleVersion` из тела — только утверждение клиента: несовпадение с вычисленным → 409 `RELEVANCE_MISMATCH` до G0.
- `gates.py`: `evaluate_g0(..., authoritative_outcome, authoritative_rule_version)` больше не маппит клиентское поле; при расхождении с authoritative — `StageArtifactInvalid`.
- Тесты: `test_p1_3_g0_uses_server_computed_relevance_not_client_claim` — реальный `UNKNOWN`/`NO_MATCH` с клиентским `MATCH` → 409 + аудит; честные `UNKNOWN`/`NO_MATCH` → `NEEDS_CONTEXT`/`SKIP`; неверный `ruleVersion` → 409. Сид добавлены отчёты/матчи A для MATCH/UNKNOWN/NO_MATCH.

### P1-4 — `arg_digest` только 64-hex SHA-256, без сырых аргументов/секретов

- `policy_gate.py`: `INVALID_ARG_DIGEST` при любом значении не `^[0-9a-f]{64}$`; `digest_tool_arguments(arguments)` считает SHA-256 канонического JSON на сервере; payload событий/аудита собирается только из allowlisted метаданных (`tool/role/client` — лишь если в allowlist; `argDigest` — только валидный digest; неизвестные значения не эхо-пишутся).
- Тест: `test_p1_4_arg_digest_canary_never_reaches_events_or_audit` — canary `SYNTHETIC_PROBE_RAW_SECRET` в `arg_digest` → `DENY/INVALID_ARG_DIGEST`, строка отсутствует в `run_events.payload` и `audit_events.payload`; валидный digest 64-hex → `ALLOW` с `argDigest`.

## P2 — статус

- **P2-1 (FK 23503):** `artifact_store.py` мапит `23503` → `HarnessAdvanceBlocked("ARTIFACT_PIN_NOT_FOUND")` (409 + аудит через роут), плюс pre-check пинов из P1-2 (403/409 до вызова definer); тест в `test_artifact_store_append_is_idempotent_and_reads_only_projections` и `test_p1_2…`.
- **P2-2 (kill-switch vs stale CAS):** по указанию rework brief kill-switch — независимый emergency stop: проверяется до CAS и срабатывает даже при stale `expectedRevisionId`, используя авторитетную `revision_id` строки run; тест `test_kill_switch_fails_run_before_any_stage_write_and_is_audited` переведён на stale UUID и доказывает `FAILED` + `KILLED` + аудит; обычный stale без kill-switch по-прежнему 409 `STALE_RUN_REVISION` без записи (существующий тест).
- **P2-3 (H3→S7):** `registry.py` больше не рекламирует запрещённый `0045 cas_run_state` переход `H3 REQUEST_CHANGES → S7` (теперь `InvalidTransition`); полноценный H3 `REQUEST_CHANGES` с возвратом на S7 — **отложено до H-07** (нужна аддитивная миграция для `cas_run_state`, отдельный тикет; `0045` в H-03 не меняется).
- **P2-4 (бюджет/PolicyGate и advance):** `compute_budget_spent` считает `maxToolCalls` только по `TOOL_DECISION` с `verdict=ALLOW` (DENY/STOP не списывают лимит); `PolicyGate` читает бюджет/расход из БД; добавлен `Orchestrator.stop_for_budget(...)` — STOP от PolicyGate → `FAILED/budget_stopped` + `STAGE_FAILED` + аудит `HARNESS_RUN_BUDGET_STOPPED` (тест `test_p2_4_stop_for_budget_marks_run_failed_after_policy_stop`); `advance` проверяет `maxStages` и перерасход `maxToolCalls`. **Отложено до H-04:** атомарное резервирование `maxTokens/maxCost` и фактический учёт токенов/стоимости моделью (в H-03 LLM-вызовов и писателя `budget_spent` нет); `PolicyGate` будет вызываться стадиями H-04 перед tool-вызовами (сейчас он не вызывается из `advance`, т.к. стадий S1–S7 нет).
- **P2-5 (N+1/timeline):** `list_runs` теперь одним SQL с `LEFT JOIN LATERAL` по `authorized_run_events` считает `counted_stages`/`counted_tool_calls` (тест с перехватом SQL: ≤3 SELECT, присутствует `authorized_run_events(r.id`). **Отложено:** bounded pagination/limit для `timeline` (в H-03 таймлайн ограничен бюджетом стадий; пагинация меняет контракт и вынесена в H-04/H-08).

## TDD RED → GREEN

- **RED (на `458cb61`, detached worktree, новые тесты без реализации):**
  - `test_p1_1…` → exit **1** (старый `authorize` вернул `ALLOW` для `CANCELLED`/не бросил `RuntimeError` при `session=None`);
  - `test_p1_2…` → exit **1** (поддельные digest приняты, ожидался 409);
  - `test_p1_3…` → exit **1** (клиентский `MATCH` принят, ожидался 409);
  - `test_p1_4…` → exit **1** (нет `digest_tool_arguments`/сырой digest не отклоняется).
- **GREEN:** `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` → exit **0**, `35 passed, 1 warning in 19.39s` (22 H-03 + 13 H-02).

## Гейты (exit codes и вывод)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` (disposable `cyberjab_test @ 0045`) | **0** | `35 passed, 1 warning in 19.39s` |
| G2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m10_ui_contract.py tests/test_m6r4d_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_m9_06_wiring.py` | **0** | `41 passed, 1 warning in 12.35s` |
| G3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 181 source files` |
| G5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G6 | `export_openapi.py` → **0**; `pnpm --dir apps/analyst-web generate:api` → **0**; `git diff --exit-code 458cb61 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | схема rework не менялась (diff **0**); аддитивность к базе `1074973` ранее подтверждена: `removed 0 added 18 changed 0`; `generated.ts` byte-stable |
| G7 | `git diff --exit-code 1074973 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/alembic/versions/0045_harness_schema.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py` | **0** | замороженные файлы без diff |
| G8 | `git rev-parse main m11-integration HEAD` | — | `b52a1cc…` / `1074973…` / `e9b5eb3…`; рабочее дерево чистое; `harness.runs/run_events/artifacts/gate_results = 0/0/0/0`, `alembic_version = 0045` |

## Rollback

- `git revert e9b5eb3` (+ коммита evidence) в `m11-03-core`; миграций и изменений контракта нет; `main`/`m11-integration` не тронуты.

## Что не проверялось / отложено

- CLEAN / Verifier / Reviewer, полный `scripts/test.ps1 -DbTests -E2E`, vitest/Playwright и remote CI не запускались (по указанию CoS).
- Живые LLM/Threadlinqs/QRadar/Vault не вызывались; сетевых/LLM-вызовов в harness-коде нет.
- Отложенные хвосты P2: H3 `REQUEST_CHANGES → S7` (H-07 + аддитивная миграция `cas_run_state`), полный token/cost-бюджет и вызов `PolicyGate` стадиями (H-04), bounded-пагинация `timeline` (H-04/H-08).
