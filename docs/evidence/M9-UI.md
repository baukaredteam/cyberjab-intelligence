# M9-06 — UI Agents + Sessions, аддитивный OpenAPI, E2E и живая проводка

- **Статус:** РЕАЛИЗОВАНО в изолированной ветке. `main @ c16fe47` не тронут; merge, push и deploy не выполнялись.
- **База:** `a046f7b` (`m9-rework`).
- **Ветка:** `m9-06-ui`.
- **Worktree:** `C:\Users\b.tole\.openmausbot\task-workspaces\bfb7074c-20cb-4619-ae4a-3680e5518017\079b208e-4308-43aa-b915-4b83ccdfd842\cyberjab-m9-06`.
- **Коммит кода и тестов:** `06f86eb9e5916dd98e1f3fd41f1bd50242cbf56d`; HEAD ветки — коммит с этим файлом.

## 1. Что сделано

| Компонент | Файл | Инвариант |
| --- | --- | --- |
| Лист Agents: роль, enabled, модель, toolAllowlist, статус одобрения, create/new-version/enable/disable | `apps/analyst-web/src/pages/AgentsPage.tsx` (new) | Версии неизменяемы; переключатель доступен только `REVIEWER`, как и серверный `require_role` |
| Лист Sessions: агент, пользователь, токены, наличие ref, статус, outputDigest, Created at | `apps/analyst-web/src/pages/SessionsPage.tsx` (new) | Значение ключа не входит в DTO сессии; показывается только наличие ref и маска из `/analyst-keys/me` |
| Общий API-слой агентов (без дублирования путей) | `apps/analyst-web/src/features/agent-studio/agents-api.ts` (new) | Один `AGENTS_BASE`; все вызовы типизированы из `generated.ts` |
| Secure card: скрытый ввод → `POST /analyst-keys` | `apps/analyst-web/src/features/agent-studio/AnalystKeyCard.tsx` (new) | `type="password"`, `autoComplete="off"`; состояние очищается до ответа; рендерятся только `apiKeyRef`/`keyMask` |
| Навигация и маршруты | `apps/analyst-web/src/App.tsx` | Добавлены `/agents-registry` и `/sessions`; `AgentStudioPage` не изменён |
| Публикация скрытых endpoint'ов | `backend/app/interfaces/analyst_api/agent_routes.py` | Снят `include_in_schema=False` с enabled (GET/POST), analyst-keys (POST/rotate/me), sessions (POST/GET/GET by id) |
| AgentPool на HTTP-роуте | `agent_routes.py`, `POST /agents/runs/pooled` (new, additive) | Собственная `Session` создаётся в воркере пула; синхронный контракт `POST /agents/runs` и бюджеты M7-C/M9-04 не тронуты |
| HypothesisBridge + `build_analyst_hypothesis_model` на analyst-роуте | `agent_routes.py`, `POST /agents/hypotheses/from-feed` (new, additive) | Per-call `vault://` ref из `analyst_keys.key_ref_for_run`; отчёт читается только `SqlTenantReportReader`; нет ключа → 403 до чтения |
| `generated.ts` и контракт | `apps/analyst-web/src/api/generated.ts`, `contracts/analyst/openapi.json` | Регенерация детерминирована; OpenAPI строго аддитивен |
| Тесты | `backend/tests/test_m9_06_wiring.py`, `AnalystKeyCard.test.tsx`, `SessionsPage.test.tsx`, `e2e/m9-06-ui.spec.ts` (new) | 5 backend + 3 frontend unit + 1 E2E |

`AgentStudioPanel.tsx` затронут только картой подписей: `generated.ts` теперь содержит шесть ролей БД (`+log_parser`, `+field_mapper`), поэтому `Record<role, string>` обязан их покрывать. Логика и разметка Studio не менялись.

## 2. RED → GREEN

| RED (наблюдаемое падение) | GREEN (что закрывает) |
| --- | --- |
| `POST /agents/runs/pooled` отсутствует → 404; `AgentPool` не вызывается | Аддитивный async-роут отдаёт вызов в `app.state.agent_pool.submit`, своя сессия в воркере; тест `test_pooled_route_runs_on_its_own_session_through_the_pool` |
| `POST /agents/hypotheses/from-feed` отсутствует; мост остаётся мёртвым кодом | Роут строит `HypothesisBridge` с `build_analyst_hypothesis_model`; тесты `test_hypothesis_route_passes_the_caller_key_and_budget`, `test_bridge_factory_uses_the_per_call_analyst_model` |
| Скрытые enabled/keys/sessions не попадают в `openapi.json` | 8 новых путей / 10 новых операций в снимке; `test_the_new_routes_are_in_the_frozen_openapi_contract` |
| Страницы Agents/Sessions не существуют; неизвестный маршрут | `/agents-registry` и `/sessions` смонтированы; `App.test.tsx` проверяет оба |
| Сырой ключ мог бы остаться в DOM после отправки | `AnalystKeyCard` очищает состояние до запроса; E2E: `toHaveValue("")` и `body` не содержит значение |
| Переключатель enabled доступен аналитику, сервер отвечает 403 | Кнопка disabled без роли `REVIEWER`; E2E переключает identity на reviewer |

## 3. Гейты (точные команды и коды)

БД пересобрана санкционированным скриптом: `node scripts/m3-e2e-prepare.mjs` → `0043 (head)`, **PREPARE_EXIT=0**.

```powershell
uv run pytest -q                                      # 964 passed, 1 warning in 497.08s; EXIT=0
pnpm --dir apps/analyst-web test                      # 15 files, 69 tests; EXIT=0
pnpm --dir apps/analyst-web test:e2e                   # 7 passed (1.2m); EXIT=0
uv run ruff check app tests                            # All checks passed!; EXIT=0
uv run mypy app                                        # Success: no issues found in 160 source files; EXIT=0
uv run lint-imports                                    # Contracts: 2 kept, 0 broken; EXIT=0
pnpm --dir apps/analyst-web build                      # tsc --noEmit + vite build; EXIT=0
```

OpenAPI (структурное сравнение `a046f7b` → рабочее дерево):

```text
OLD_PATHS=85 NEW_PATHS=93
OLD_SCHEMAS=134 NEW_SCHEMAS=141
REMOVED_OPS=0
CHANGED_OPS=0
REMOVED_SCHEMAS=0
CHANGED_SCHEMAS=0
ADDITIVE_OK                                      # EXIT=0
```

Детерминизм после коммита `06f86eb`:

```powershell
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts   # EXIT=0
uv run python export_openapi.py
git diff --exit-code -- contracts/analyst/openapi.json          # EXIT=0
```

Denylist (термины из локального проекта, в вывод не печатаются):

```text
DENYLIST PASS: 0 hits; 5 term(s) across 107 text file(s).   # EXIT=0
```

Не тронуты: `git diff` пуст для `apps/analyst-web/src/pages/AgentStudioPage.tsx`, `backend/app/main.py`, `backend/alembic/versions/0043_m9_agent_control.py`, `contracts/operator/openapi.json`.

## 4. E2E и скриншоты

Полный прогон: `test-results/m9-06-full` (7 тестов, все зелёные).

- `m9-06-agents.png` — лист Agents: роль, статус, модель, tools, enabled.
- `m9-06-agents-enabled.png` — переключение enabled через reviewer.
- `m9-06-sessions.png` — лист Sessions и состояние ключа.
- `m9-06-secure-card.png` — secure card после отправки: поле пустое, значения нет на странице.

Сырой ключ в E2E: `sk-m9-UI-CANARY-123456` отправлен один раз в теле `POST .../analyst-keys`, после ответа `input.toHaveValue("")`, `page.locator("body")` не содержит значение; ответ сервера не содержит value.

## 5. Что не проверено / известные ограничения

- **Живой Vault/провайдер/Threadlinqs не вызывались.** В dev/E2E `vault_writer = None`, поэтому secure card в E2E перехватывает POST на уровне браузера и проверяет UI-инварианты; запись в реальный Vault остаётся за инфраструктурой владельца.
- **`scripts/test.ps1 -DbTests -E2E` падает на `0042_tenant_report_seed.sql`:** проба требует `alembic_version = '0042'`, а head ветки — `0043`. Падение воспроизводится вне этого дифа; гейты выше запускались раздельно (prepare → pytest → prepare → full Playwright), как в evidence M9-04.
- **SQL-пробы 0027–0043** отдельным скриптом не прогонялись из-за той же устаревшей проверки head в 0042; код 0042/0043 не менялся.
- **Merge/push/deploy не выполнялись.** Нужен отдельный письменный GO.
- E2E создаёт одно определение агента в одноразовой тестовой БД; на `main` это не влияет.

## 6. Rollback

`git revert 06f86eb` (и коммита evidence). Аддитивные роуты и UI-листы исчезают; существующие `POST /agents/runs`, `AgentStudioPage`, DDL 0043 и транзакционный контракт M7-C/M9-04 остаются без изменений.
