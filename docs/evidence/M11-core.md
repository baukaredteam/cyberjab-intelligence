# M11 H-03 — ядро harness: Orchestrator, PolicyGate, ArtifactStore, QualityGates, RunService, routes

- **База:** `m11-integration @ 1074973cc928bbc7801299a1ce9185fcd46dbf3c` (merge H-02; `main` = `b52a1cc` не тронут).
- **Ветка / worktree:** `m11-03-core` / `cyberjab-m11-03` (локальная; push/merge не выполнялись).
- **Коммит реализации:** `f06aa88ac44d35b8f275b0d657e38cd7ef599761` — `feat(M11-H-03): harness core orchestrator, policy gate, store, gates, routes`.
- **Документы-входы:** `M11-tickets.md` (§0, §1, H-03), `M11-H-01-harness-schema-design.md` (§2–§7), `M11-threat-intel-harness-grill-spec.md` (§3.2–§3.8, §5.1).

## Что вошло

### `backend/app/modules/harness/` (new)

- `contracts.py` — frozen Pydantic (`extra="forbid"`) контракты и API DTO; `canonical_body` (sorted keys, compact separators, UTF-8) + `digest_body` (`sha256`); `TriggerRef`/`RunContext` S0-контракт с `schemaVersion=1`, `STAGE_SET_VERSION="harness-v1"`, `trigger.kind/ref/triggerDigest`, report/profile/inventory пинами, `relevance{outcome, ruleVersion, factors[]}`, `scope{assets,segments,exclusions}`, `budget`; рекурсивный `assert_safe_value` (FORBIDDEN_KEYS + запрет `vault://`), дедуп/сортировка списков; доменные ошибки с `reason_code`/`audit_action`; `sqlstate()`.
- `registry.py` — чистая функция `StageRegistry.next(state, gate_result)` без LLM/I/O: G0 `PASS → (RUNNING,S1)`, `NEEDS_CONTEXT → (WAITING_HUMAN,S0)`, `SKIP → (COMPLETED,DONE)`; полная детерминированная таблица G1–G5/H1–H3; терминальные статусы и недопустимые пары → `InvalidTransition`.
- `gates.py` — G0 реально: проверяет `RUN_CONTEXT`/`S0`, digest = `sha256(canonical body)`, `customerId`/`runId`/`trigger`/`budget`/`stageSetVersion` и пины строки артефакта, маппит relevance `MATCH → PASS (RELEVANCE_MATCH)`, `UNKNOWN → NEEDS_CONTEXT (RELEVANCE_UNKNOWN)`, `NO_MATCH → SKIP (RELEVANCE_NO_MATCH)`; `GATE_OUTCOMES`, `GATE_ARTIFACT_TYPE` (gate→artifact_type), каркас G1–G5 (`evaluate_gate` → `GateNotImplementedError`).
- `artifact_store.py` — `validate_artifact_input` (только `RUN_CONTEXT` в H-03; stage↔contract; canonical dump + digest; `assert_safe_value`) и `ArtifactStore`: запись только через `harness.append_artifact`, идемпотентность `(run_id, artifact_type, digest)` возвращает `(artifact_id, created)`, 42501→`HarnessArtifactForbidden`, 23505→`ConflictError`, 23514→`ValidationError`; чтение только через `authorized_artifact`/`authorized_artifacts`.
- `policy_gate.py` — `ROLE_TOOLS_V1` (7 ролей harness-агентов), `TOOL_CLASSES_V1`, `HUMAN_ONLY_TOOLS_V1`, `EXTERNAL_EXECUTE_TOOLS_V1={"siem.execute_query"}`, `ALLOWED_CLIENTS_V1`; `PolicyGate.evaluate` (чистая) и `authorize` (запись): kill-switch (`HARNESS_KILL_SWITCH` или `MODEL_EGRESS_KILL_SWITCH`, читается свежим на каждом вызове), default-deny по неизвестному инструменту/роли/клиенту/actor_kind, tenant-scope, `HUMAN_ONLY` → `DENY`, `EXTERNAL_EXECUTE` → `DENY` всегда (поверх `guardrails.require_tool` и без расширения `guardrails.ALLOWED_TOOLS`), исчерпанный бюджет → `STOP (budget_stopped)`; решение → `run_events TOOL_DECISION` (stage `POLICY`, payload только коды/дайджесты) + `governance.audit_events` (`HARNESS_TOOL_DECISION`, `correlation_id=run_id`); для чужого tenant — только audit с `attempted_customer_id` и `customer_id=NULL`.
- `run_service.py` — `derive_idempotency_key = sha256(trigger_kind|trigger_digest|customer_id|stage_set_version)`; `create_run` (идемпотентен по `(customer_id, idempotency_key)` через `harness.create_run`, 201/200), `get_run`, `list_runs` (bounded 1..50), `cancel_run` (`harness.cancel_run`, терминальный повтор → 409), `timeline_for_run` (события/артефакты/гейты только из `authorized_*` проекций); `ANALYST` создаёт/отменяет/двигает, `ANALYST|REVIEWER` читают; чужой tenant → 404 + `attempted_customer_id`. Счётчики бюджета (`BudgetSpent`) выводятся из append-only таймлайна (`GATE_RESULT`→maxStages, `TOOL_DECISION`→maxToolCalls; `maxTokens/maxCost=0` в H-03) — в `0045` нет definer-писателя `runs.budget_spent`, миграция не добавлялась.
- `orchestrator.py` — `Orchestrator.advance`: tenant/role → валидация артефакта до чтения → run из `authorized_run` → replay по `advanceKey` в payload событий (тот же `idempotencyKey`/повтор возвращает `replayed=true`, не плодит артефакты/события/гейты; тот же ключ с другим digest → 409 `IDEMPOTENCY_KEY_REUSED`) → терминальный/`WAITING_HUMAN` → 409 + аудит → kill-switch (`KILLED` + `HARNESS_RUN_KILLED` + `FAILED`) → CAS `expectedRevisionId` → бюджет стадий (`STAGE_FAILED` `budget_stopped` + `HARNESS_RUN_BUDGET_STOPPED` + `FAILED`) → S0: `ARTIFACT_APPENDED` (идемпотентно), G0, `append_gate_result` (definer сам зеркалит `HARNESS_GATE_RESULT` в audit), `GATE_RESULT` (seq через `next_run_event_seq`), `StageRegistry.next`, при терминальном `RUN_FINISHED` до CAS, `cas_run_state`; переход без артефакта → 409 `STAGE_ARTIFACT_MISSING` + аудит. S1–S7/H1–H3 в H-03 не исполняются (`STAGE_NOT_IMPLEMENTED`).

### Роуты и контракт (аддитивно)

- `backend/app/interfaces/analyst_api/harness_routes.py` — `POST/GET /customers/{customer_id}/harness/runs`, `GET /…/runs/{run_id}`, `POST /…/runs/{run_id}/cancel`, `POST /…/runs/{run_id}/advance` (опциональный inline `artifact` S0), `GET /…/runs/{run_id}/timeline`; отказы 403/404/409 пишутся в `governance.audit_events` через `denial_engine` (отдельное соединение, переживает rollback): `HARNESS_ACCESS_DENIED` (`ROLE_DENIED`, `TENANT_SCOPE`, `RUN_NOT_FOUND`) / `HARNESS_ADVANCE_BLOCKED` / `HARNESS_CANCEL_BLOCKED`.
- `backend/app/interfaces/analyst_api/router.py` — `include_router(harness_router)` (4 строки).
- `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts` перегенерированы; существующие paths/schemas не изменены. **Примечание:** в API-схемах поле лимитов названо `budgetLimits` (и `budgetSpent`), т.к. замороженный контракт-тест `test_openapi_contract.py` запрещает property `budget` в analyst OpenAPI (operator-only); в `RunContext` (артефакт) и БД колонка остаётся `budget`.

### Тесты

`backend/tests/test_m11_core.py` — 17 тестов: 4 pure (контракты/канонический digest/forbidden keys, registry, policy gate default-deny/kill-switch, gates G0+каркас) и 13 DB/HTTP на `cyberjab_test @ 0045` (вертикальный срез + replay, NEEDS_CONTEXT, SKIP/COMPLETED, обход гейта, forbidden keys, чужой tenant 404 + аудит, чужой report pin 403 + аудит, роли, cancel, kill-switch, бюджет, policy gate + аудит-зеркало, ArtifactStore идемпотентность/проекции).

## TDD RED → GREEN

- **RED:** на базе `m11-integration @ 1074973` (до создания `app/modules/harness`) `uv run --directory backend pytest -q tests/test_m11_core.py` → exit **2**: `ModuleNotFoundError: No module named 'app.modules.harness'` (collection error, 0.63s).
- **GREEN:** после реализации `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` → exit **0**, `30 passed, 1 warning in 17.96s` (17 новых + 13 H-02).

## Гейты (exit codes и вывод)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` (DB URL `cyberjab_test @ 0045`) | **0** | `30 passed, 1 warning in 17.96s` |
| G2 | `uv run --project backend python backend/export_openapi.py` | **0** | `wrote contracts/analyst/openapi.json` |
| G3 | `pnpm --dir apps/analyst-web generate:api` (дважды) | **0** | SHA-256 `generated.ts`: `7AD124EDB75E2F01513B4AAADACDEC4E14604FCA22C9869EF7A206DA4D02F6FB` до и после второго прогона → byte-stable |
| G4 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` (после перегенерации) | **0** | diff пуст |
| G5 | Структурное сравнение `openapi.json` (base `1074973` ↔ new): все ключи/значения | **0** | `removed 0 added 18 changed 0`; 5 новых paths (`/harness/runs`, `/…/{run_id}`, `/…/advance`, `/…/cancel`, `/…/timeline`) + 13 новых schemas (`AdvanceArtifact`, `AdvanceOut`, `AdvanceRequest`, `ArtifactView`, `BudgetSpec`, `BudgetSpent`, `CancelRunRequest`, `GateResultView`, `RunCreateRequest`, `RunEventView`, `RunTimelineView`, `RunView`, `TriggerRef`) |
| G6 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G7 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 181 source files` |
| G8 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G9 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m10_ui_contract.py tests/test_m6r4d_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_m9_06_wiring.py` | **0** | `41 passed, 1 warning in 12.27s` (frozen OpenAPI + no operator surface, в т.ч. запрет property `budget`) |
| G10 | `git diff --exit-code 1074973 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py` | **0** | замороженные файлы без diff |
| G11 | `git rev-parse main m11-integration HEAD` | — | `b52a1cc…` / `1074973…` / `f06aa88…`; `main` и `m11-integration` не тронуты, push/merge не выполнялись |
| G12 | `git status --short` после коммита реализации | **0 строк** | рабочее дерево чистое (до коммита evidence) |

## Rollback

- `git revert f06aa88` (+ коммита evidence) на ветке `m11-03-core`; миграций новых нет, `0045` остаётся; OpenAPI/`generated.ts` возвращаются к базе.

## Что не проверялось

- CLEAN / Verifier / Reviewer не запускались (по указанию CoS).
- Полный гейт `scripts/test.ps1 -DbTests -E2E`, vitest, Playwright и remote CI не запускались.
- Живые LLM / Threadlinqs / QRadar / Vault не вызывались; сетевых вызовов и LLM-вызовов в H-03 нет (pure policy gate проверен под `socket_guard`).
- Стадии S1–S7, H1–H3, UI и запись в `memory.*`/`products.*`/`hunting.*` — вне scope H-03 (каркас G1–G5 и таблица registry готовы).
