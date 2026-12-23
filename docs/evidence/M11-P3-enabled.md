# M11 P3-06 (P2) — fail-closed гейт `enabled` / `APPROVED` определения

- **Тикет:** P3-06 — P2 re-review `b7db2e2`: `_require_definition_enabled` проверял только `agents.agent_enabled` и расходился с UI toggle (`definition_enabled`: untoggled = on, генерация 403), а статус `APPROVED` не проверялся вовсе.
- **База / ветка:** `m11-base-prep @ 0c60003e724ea3727eeeb31731e2eaa63b28e298`, ветка `m11-p3-m10-mediums`.
- **Коммит:** P3-06 = HEAD ветки (SHA — в финальном отчёте Engineer; этот файл входит в тот же коммит).

## Контракт гейта (fail-closed, до чтения отчёта/профиля и вызова модели)

`backend/app/modules/hunting/generation_service.py :: _require_definition_enabled(session, identity, *, customer_id, definition_id)` теперь переиспользует **существующие** функции `app.modules.agents.definitions` (без изменений в `agents/*` и `0043`):

1. `definitions.get_definition(session, identity, customer_id=..., definition_id=...)` — tenant-scoped чтение через `agents.authorized_definitions(CAST(:ids AS uuid[]))` (проекция `0037`, RLS + `app.current_customer_ids()`), последняя версия определения; эффективный статус версии выводится из append-only `governance.audit_events` (`AGENT_DEFINITION_APPROVED` / `AGENT_DEFINITION_REJECTED`, `object_type='agent_definition'`, `payload->>'version'`).
   - нет строки → `NotFoundError` → **404** (неизвестное определение или определение чужого tenant/без tenant-scope);
2. `definition.status != "APPROVED"` → `ForbiddenError` → **403** (в т.ч. `PROPOSED`, `REJECTED`, отсутствие решения);
3. `definition.role != "hypothesis_generator"` или `"authorized_latest_report" not in definition.toolAllowlist` → `ForbiddenError` → **403** (роль/инструмент не те хант-гипотетические; несовместимый allowlist ловится и `validate_tool_allowlist` в `_out`);
4. `definitions.definition_enabled(...)` — tenant-scoped чтение `agents.authorized_agent_enabled(CAST(:ids AS uuid[]))`; **отсутствие строки toggle = `enabled=True`** (та же семантика `_enabled_out`, что отдаёт UI/`GET .../agents/definitions/{id}/enabled`); `enabled=false` → `ForbiddenError` → **403**.

Порядок в `generate_hunt_hypothesis`: статические слои `authorize_hunt_card_generation` (доступ к customer, роль ANALYST/REVIEWER/…, allowlist инструментов) → `_require_definition_enabled` → и только затем чтение сектора/профиля/отчёта/логов, relevance-gate, few-shot, рейтингов и вызов модели. При любом отказе: `spy.attempts == 0`, `spy.resolves == 0`, 0 новых строк в `hunting.hunt_hypotheses`.

`HuntGenerateRequest.agentDefinitionId: uuid.UUID` остаётся обязательным (схема M10-rework H-2; OpenAPI/generated.ts не менялись).

## Согласование с UI toggle

- UI `AgentsPage` / `features` читает `GET .../agents/definitions/{id}/enabled` → `definitions.definition_enabled` → `_enabled_out`: **нет строки toggle → enabled=true**. Теперь backend-гейт генерации использует ту же функцию, поэтому расхождение «UI показывает on, генерация 403» устранено.
- UI показывает/переключает только `enabled`; статус `APPROVED` уже отображается очередью ревью определений (`AgentDefinitionOut.status`); генерация теперь требует `APPROVED` + `enabled` (untoggled = on). Изменения в `apps/analyst-web/src` **не требовались**; E2E `m10-demo.spec.ts` уже создаёт определение, утверждает его (`ACCEPT`) и явно включает `enabled: true`.
- `agents/*` и `backend/alembic/versions/0043_m9_agent_control.py` в коммите P3-06 **не изменялись**: `git diff --exit-code 966667f -- backend/alembic/versions/0043_m9_agent_control.py backend/app/modules/agents` → exit **0** (966667f — родитель P3-06).

## Тесты (`backend/tests/test_m10_demo.py`)

- `_seed` обновлён: `DEF_A`, `DEF_A_DISABLED`, `DEF_A_UNTOGGLED`, `DEF_A_WRONG_ROLE` (`role=log_parser`, `read_raw_log`, toggle=true) имеют synthetic `AGENT_DEFINITION_APPROVED` (v1, REVIEWER_A); `DEF_A_UNAPPROVED` — без approval, но с toggle=true; `DEF_A_DISABLED` — approved + `enabled=false`; `DEF_A_UNTOGGLED` — approved без строки toggle; `DEF_B` — чужой tenant.
- `test_http_demo_flow_generates_reviews_and_reuses_few_shot`: 404 для `uuid4()`/`DEF_B`; 403 для `DEF_A_DISABLED`, `DEF_A_UNAPPROVED`, `DEF_A_WRONG_ROLE`; 0 карточек; 201 только для approved+enabled `DEF_A`.
- Новый `test_http_definition_gate_is_fail_closed_and_matches_ui_toggle` (HTTP + DB, cloud spy):
  - `GET .../agents/definitions/{DEF_A_UNTOGGLED}/enabled` → 200, `enabled=true` (UI semantics);
  - 404: `uuid4()`, `DEF_B`; 403: `DEF_A_UNAPPROVED`, `DEF_A_WRONG_ROLE`, `DEF_A_DISABLED`; после всех отказов `spy.attempts == 0`, `spy.resolves == 0`, 0 карточек;
  - `POST .../hunting/hypotheses/generate` с `DEF_A_UNTOGGLED` (approved, untoggled) → **201**, `spy.attempts == 1`;
  - REVIEWER переключает `enabled=false` (200) → тот же запрос для `REPORT_B` → **403**, `spy.attempts` остаётся 1, для `REPORT_B` 0 карточек.
- `test_generation_service_refuses_before_any_database_read` (без изменений) по-прежнему доказывает, что статические отказы не доходят до сессии.

## TDD RED → GREEN, exit codes

- **TDD RED:** `uv run --directory backend pytest -q tests/test_m10_demo.py -k "definition_gate or http_demo_flow"` → exit **1**, `2 failed, 12 deselected`: `DEF_A_UNAPPROVED` (toggle=true, без approval) получил **201** вместо 403 (строка `assert refused.status_code == expected`), `test_http_demo_flow...` также упал на этом же отказе; untoggled approved `DEF_A_UNTOGGLED` получал 403 вместо 201.
- **TDD GREEN (targeted):** `uv run --directory backend pytest -q tests/test_m10_demo.py tests/test_agents_roles.py` → exit **0**, `28 passed, 1 warning in 9.03s`.
- **Расширенный targeted (12 файлов, итоговое дерево P3-06):** `tests/test_m10_hunt_card.py tests/test_0044_m10_schema.py tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_sigma_aql.py tests/test_m10_demo.py tests/test_m10_review.py tests/test_agents_roles.py tests/test_m10_relevance_gate.py tests/test_m10_ui_contract.py tests/test_m8d_cloud_model_adapter.py tests/test_m9_egress.py` → exit **0**, `312 passed, 1 warning in 25.29s`.
- `git diff --exit-code 966667f -- backend/alembic/versions/0043_m9_agent_control.py backend/app/modules/agents` → exit **0**.
- `git diff --exit-code 0c60003 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py` → exit **0**.
- Примечание по коллизии тикетов: `git diff --exit-code 0c60003 -- backend/app/modules/agents` **не** равен 0, потому что P3-01 по своему тикету изменил только `SqlHuntCardStore.save` в `backend/app/modules/agents/hypothesis_bridge.py` (+19 строк: guard цитат + импорт `verify_quote`). Коммит P3-06 этот каталог не трогает (`diff` против родителя `966667f` = 0); `0043` не тронут.

## Rollback

`git revert` коммита P3-06; `agents/*`, `0043`, схема и `hunt_generation_routes.py` не затрагиваются (route-файл не менялся вовсе).
