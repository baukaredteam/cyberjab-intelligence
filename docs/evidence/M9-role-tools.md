# M9-03 — Registry/Roles: шесть ролей, role-scoped tools, `enabled`

- **Статус:** реализовано в изолированном worktree. `main` не изменён, merge/push не делались,
  deployment не запускался; вызовов Vault, LLM-провайдера и Threadlinqs не было.
- **Worktree:** `C:\Users\b.tole\.openmausbot\task-workspaces\bfb7074c-20cb-4619-ae4a-3680e5518017\53907328-c30f-4382-8c26-e9cf7ee71b21\cyberjab-m9-03`
- **Ветка:** `m9-03-roles`, база `d1af1defe10e4fe7df8f23fd6744cf9d0465c571` (`m9-02-agent-control`).
- **Head миграций:** 0043 (DDL не менялся; M9-02 уже принят).
- **Спецификация:** M9-tickets §M9-03; `M9-agent-control-layer-spec.md` §2.3 (definitional /
  structured / runtime) и OQ-3, OQ-4, OQ-6.
- **Коммиты:** `4c490f9` — код и тесты; SHA evidence-коммита — в отчёте о сдаче.

## 1. Изменённые файлы

| Файл | Что |
| --- | --- |
| `backend/app/modules/agents/guardrails.py` | `ALLOWED_TOOLS` +3, `ROLE_TOOLS` (6 ролей), `validate_tool_allowlist(values, role)` |
| `backend/app/modules/agents/definitions.py` | `AgentRole` (6), `AGENT_ROLE_NAMES`, role-aware `.validated()`, re-check сохранённой строки, `AgentEnabledIn/Out`, `definition_enabled`, `set_definition_enabled` |
| `backend/app/interfaces/analyst_api/agent_routes.py` | hidden (до M9-06) `GET/POST …/definitions/{id}/enabled`; hidden `PUT/PATCH/DELETE` → 403 |
| `backend/tests/test_agents_roles.py` | new — 14 тестов: pure + DB (6 ролей, три слоя 403, toggle) |
| `contracts/analyst/openapi.json` | только расширение enum `AgentDefinitionIn.role`/`AgentDefinitionOut.role` на 2 значения |
| `docs/evidence/M9-role-tools.md` | new — этот файл |

`backend/tests/test_m7c_agents.py` и `test_m8*.py` **не изменены**. `require_tool` не изменён.

## 2. Контракт

- Роли: `intel_ingest_triager`, `field_onboarding`, `hypothesis_generator`, `hunt_planner`,
  `log_parser`, `field_mapper`. DB CHECK 0043 уже принимает все шесть; Python `AgentRole` и
  `AGENT_ROLE_NAMES` приведены к нему.
- `AGENT_ROLES` намеренно оставлен четырёхэлементным: на него завязаны frozen M7-C тест и YAML
  fixture (`test_role_is_a_closed_set`, `test_fixture_covers_the_four_fixed_roles`). Полный набор
  шести ролей — `AGENT_ROLE_NAMES`; это единственная совместимая с «старые тесты не изменены» форма.
- `ROLE_TOOLS` — явная карта роль → допустимые инструменты. Четыре старые роли сохраняют все
  инструменты, которые уже связывает frozen fixture; новые инструменты эксклюзивны:
  `authorized_latest_report` только `hypothesis_generator`, `read_raw_log` только `log_parser`,
  `propose_field_mapping` только `field_mapper`. Это сохраняет старые комбинации (например
  triager + `read_feed_item` + `propose_hypothesis`) и одновременно закрывает OQ-3/OQ-4.
- `validate_tool_allowlist(values, role)` — если роль передана, tools вне `ROLE_TOOLS[role]` → 403;
  без роли сигнатура и поведение прежние (frozen M7-C/M8-D вызовы).
- Три слоя:
  1. **definitional** — `AgentDefinitionIn.validated()` передаёт роль; create/version → 403 до INSERT.
  2. **structured** — `_out()` повторно проверяет сохранённую строку (`role`, `tool_allowlist`) на
     каждом read; строка с чужим tool отдаёт 403, а не тихо проходит.
  3. **runtime** — `require_tool(plan.tool_allowlist, tool)` без изменений; executor по-прежнему
     отказывает до вызова модели.
- `enabled` — отдельная таблица `agents.agent_enabled` через SECURITY DEFINER-функции 0043:
  чтение `agents.authorized_agent_enabled`, запись `agents.set_agent_enabled`. `AgentDefinitionOut`
  не расширялся, поэтому frozen OpenAPI не получил нового поля. Endpoint'ы `enabled` скрыты из
  схемы (`include_in_schema=False`); их публикацию и UI делает M9-06.
- `PUT/PATCH/DELETE /agents/definitions/{id}` → 403 (`Agent definitions are immutable`); альтернатива —
  новая версия + `enabled`, CAS и self-review не тронуты.
- `enabled` пишет только `REVIEWER` (как в 0043: «role check stays in the application»), чтение —
  любой пользователь с доступом к тенанту; отсутствие строки = `enabled=true`; чужой тенант → 404.

## 3. RED → GREEN → REFACTOR

- **RED:** `uv run pytest -q tests/test_agents_roles.py` → **exit 2**,
  `ImportError: cannot import name 'AGENT_ROLE_NAMES' ...`.
- **GREEN:** реализация выше; `uv run pytest -q tests/test_agents_roles.py` → **14 passed**, exit 0.
- **REFACTOR:** `require_tool` и executor не менялись; DDL, `runs.py`, `sessions`/keys (M9-04) не
  тронуты.

## 4. Команды и exit codes (свежий вывод)

Окружение: `TEST_DATABASE_URL=postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test`,
`TEST_DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test`,
`backend/`, head 0043.

| # | Команда | Exit | Ключевой вывод |
| --- | --- | --- | --- |
| C1 | RED: `uv run pytest -q tests/test_agents_roles.py` | **2** | `ImportError: cannot import name 'AGENT_ROLE_NAMES'` |
| C2 | `uv run pytest -q tests/test_agents_roles.py` | **0** | `14 passed, 1 warning in 2.13s` |
| C3 | `uv run pytest -q tests/test_m7c_agents.py tests/test_openapi_contract.py tests/test_m6r4d_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_0043_m9_schema.py` | **0** | `65 passed, 1 warning in 15.98s` |
| C4 | `node scripts/m3-e2e-prepare.mjs` (sanctioned rebuild of the disposable DB) | **0** | `0043 (head)`, `M3 test database prepared at head 0043` |
| C5 | `uv run pytest -q` (весь backend, после C4) | **0** | `912 passed, 1 warning in 510.46s (0:08:30)` |
| C6 | `uv run ruff check .` | **0** | `All checks passed!` |
| C7 | `uv run mypy app/modules/agents/definitions.py app/modules/agents/guardrails.py app/interfaces/analyst_api/agent_routes.py` | **0** | `Success: no issues found in 3 source files` |

C5: 912 = 898 (baseline d1af1de) + 14 новых, падений нет. Промежуточный прогон до C4 на
загрязнённой базе дал `1 failed, 911 passed` (`test_needs_context_queue_holds_unknown`, лишние
строки `needs-context` от прошлых прогонов); тот же тест падал и на базе `d1af1de`, то есть
падение было не новым. После штатного C4 весь backend зелёный.

## 5. Проверяемая матрица 403

| Слой | Проба | Результат |
| --- | --- | --- |
| definitional | `log_parser` + `authorized_latest_report` → `AgentDefinitionIn.validated()` | `ForbiddenError` / HTTP 403 |
| definitional | `hypothesis_generator` + `read_raw_log` | `ForbiddenError` / HTTP 403 |
| definitional | `field_mapper` + `read_raw_log` | `ForbiddenError` |
| structured | сохранённая строка `hunt_planner` + `read_raw_log` (INSERT мимо API, затем GET) | HTTP 403 |
| runtime | `require_tool(ROLE_TOOLS["log_parser"], "authorized_latest_report")` и `hypothesis_generator` + `read_raw_log` | `ForbiddenError` |
| API | `PUT`/`PATCH`/`DELETE` definition | HTTP 403, строк в `agent_definitions` не прибавилось |
| enabled | ANALYST пишет toggle | HTTP 403 |
| enabled | чужой тенант / несуществующий definition | HTTP 404 |
| enabled | REVIEWER ставит `false`, затем read | `enabled=false`, 1 audit `AGENT_DEFINITION_ENABLED` |

## 6. Границы и rollback

- Не тронуты: `main`, PR, push, deploy, DDL/0043, `runs.py`, `sessions`/keys (M9-04), Vault/
  провайдер/Threadlinqs, `require_tool`, immutable-триггеры, CAS и self-review (подтверждены C3).
- Rollback: `git revert 4c490f9` (и evidence-коммита). 0043 остаётся — изменения аддитивны.
- Контракт: `contracts/analyst/openapi.json` изменён только расширением enum двух схем (diff 8
  строк, удалений значений нет). Это неизбежно для six-role `AgentRole`; hidden endpoint'ы в схему
  не попали. Публикацию `enabled`/UI и финальную аддитивную сверку контракта делает M9-06.
