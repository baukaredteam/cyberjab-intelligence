# M9-06 pooled-fix — P1 B4: scope сессии пула и DB-тест

- **Статус:** РЕАЛИЗОВАНО в изолированной ветке. `main @ c16fe477044c9fb777f4630e84876658399d3947` не тронут; merge, push и deploy не выполнялись.
- **База:** `faebae09aaeeb53073fc919bc8f923bde64c480a` (`m9-06-clean`).
- **Ветка:** `m9-06-pooled-fix`.
- **Коммит кода:** `4f3dc64` (этот evidence — отдельный коммит поверх).
- **Worktree:** `C:\Users\b.tole\.openmausbot\task-workspaces\bfb7074c-20cb-4619-ae4a-3680e5518017\1f94e156-fd2f-4358-964a-d58dfa2a853c\cyberjab-pooled-fix`.

## 1. Дефект и RED

`POST /customers/{id}/agents/runs/pooled` на валидном worker из БД возвращал `404 NOT_FOUND "Worker not found"`. Воспроизведено на реальной БД до правки (`tests/test_m9_06_pooled.py::test_a_pooled_run_is_created_on_a_valid_worker`):

```text
>       assert response.status_code == 201, response.text
E       AssertionError: {"code":"NOT_FOUND","message":"Not found","correlation_id":"7663c73e-..."}
E       assert 404 == 201
...
INFO app.core.errors [7663c73e-...] App error detail (NOT_FOUND): Worker not found
POST .../agents/runs/pooled "HTTP/1.1 404 Not Found"
EXIT=1
```

Причина подтверждена: `_execute` открывал сессию пула без `app.user_id` / `app.customer_ids`; `agents.authorized_workers(uuid[])` пересекает ids с `app.current_customer_ids()` (0037:173-174), видел 0 строк → `NotFoundError` до INSERT. Legacy `POST /agents/runs` на том же worker — 201 (сессия запроса уже в scope).

## 2. Правка (минимальная)

| Файл | Изменение |
| --- | --- |
| `backend/app/modules/identity/scope.py` | `apply_identity_scope(session, identity)` — тот же `set_config(..., true)`, что в `resolve_identity`; значения только из resolved identity |
| `backend/app/interfaces/analyst_api/agent_routes.py` | `_execute`: `apply_identity_scope(worker_session, identity)` до `runs.request_run`; сессия по-прежнему закрывается `with session_factory()`, `commit()` остался явным |
| `backend/tests/test_m9_06_pooled.py` | новый DB-backed тест-файл (5 кейсов) |
| `backend/tests/test_m9_06_wiring.py` | стаб `_Session` получил `execute` (запись scope); существующие assertions не менялись, добавлен отдельный unit-кейс на scope |
| `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts` | регенерация после правки docstring (см. §4) |

Widening исключён по построению: scope ставится из `identity.customer_ids`, которые резолвит `resolve_identity` под RLS; `runs.request_run` до чтения worker вызывает `require_customer_access(identity, customer_id)` (path). `set_config(..., true)` транзакционно-локальный, `commit()` его сбрасывает — на pooled-соединении ничего не остаётся.

## 3. DB-тест (без мока request_run)

`backend/tests/test_m9_06_pooled.py`, реальные worker/definition/decision через API, app на `database_url` с dev-identity:

1. `test_a_pooled_run_is_created_on_a_valid_worker` — 201, `customerId`/`workerId`, ровно 1 строка `agents.agent_runs`, id совпадает с ответом.
2. `test_a_pooled_replay_returns_the_same_run` — повтор 201, тот же id, 1 строка (идемпотентность).
3. `test_a_same_tenant_peer_may_pool_the_tenants_worker` — peer того же тенанта: 201 (worker тенант-wide, как в legacy).
4. `test_a_foreign_tenant_gets_no_worker_and_no_run` — чужой тенант со своим путём: 404; чужой тенант с путём тенанта A: 403; ни одного run, ни 500.
5. `test_a_forged_customer_scope_does_not_widen_the_worker_lookup` — SQL-проба: `app.user_id=ANALYST_A`, `app.customer_ids=ORG_B` → `workers.worker_row(session, ORG_A, worker_id) is None`, `agents.authorized_workers([ORG_A])` = 0 строк.

Итог: RED `1 failed`; GREEN `11 passed` (5 DB + 6 wiring) `EXIT=0`.

## 4. Требование 3: docstring — выбран вариант «сделать правдивой»

Docstring был `«one own session»`, что читалось как `agent_sessions`, хотя пишется только `agent_runs`. Новый текст: `«its own database session in a pool thread»` — описывает ровно то, что делает код.

Почему не `on_persisted`: pooled-роут не резолвит analyst key, а `request_run(on_persisted=...)` требует `vault://`-ссылку и падает 403 без ключа. Подключение сессии изменило бы поведение роута (новый обязательный ключ, новые 403) — это шире тикета и пересекается с открытым P2 «keyless legacy». Поэтому минимальный безопасный вариант — текст; запись `agent_sessions` остаётся за `POST /agents/sessions`.

Побочный эффект: docstring — часть публичного OpenAPI (`description`), поэтому регенерированы `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts`; после второй регенерации оба файла байт-стабильны (SHA256 до/после совпали).

## 5. Гейты (exit codes)

```text
scripts/test.ps1 -DbTests -E2E
  SQL-пробы 0027–0043 ............... PASS (ALL 0041/0042/0043 ... CHECKS PASSED)
  pytest ........................... 970 passed, 1 warning in 510.45s; EXIT=0
                                     (baseline 964 + 6 новых)
  vitest ........................... 15 files / 69 tests passed; EXIT=0
  Playwright ....................... 7 passed (1.2m); EXIT=0
  итог скрипта ..................... All requested test suites passed; EXIT=0

uv run ruff check app tests ........ All checks passed!; EXIT=0
uv run mypy app .................... Success: no issues found in 160 source files; EXIT=0
uv run lint-imports ................ Contracts: 2 kept, 0 broken; EXIT=0
pnpm --dir apps/analyst-web build .. built in 324ms; EXIT=0
pnpm --dir apps/analyst-web generate:api
  повторная генерация: openapi.json SHA256 stable=True, generated.ts stable=True; EXIT=0
uv run python export_openapi.py .... EXIT=0; повторная генерация stable=True
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json \
  contracts/operator/openapi.json apps/analyst-web/dist
  DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s).; EXIT=0
```

Целевой прогон контрактных и агентских тестов до полного гейта: `test_openapi_contract`, `test_m7d_contract`, `test_m8e_contract`, `test_m6r4d_contract`, `test_agents_sessions`, `test_m7c_agents` — `60 passed; EXIT=0`.

## 6. Открытые P2 (не трогались, нужен отдельный GO)

1. `agent_enabled.enabled` не гейтит запуск worker/run.
2. Hypothesis-роут без проверки роли и tool-allowlist.
3. Legacy `POST /agents/runs` без per-analyst ключа (keyless) разрешён.
4. Неатомарность записи Vault + строки БД.
5. Pre-M9 re-check в пуле.
6. Нет таймаута выполнения в пуле (`AgentPool.submit` ждёт вечно).

## 7. Не проверялось

- Живой Vault, провайдер LLM и Threadlinqs не вызывались: правка не выходит за пределы репозитория и тестовой БД.
- Нагрузка/конкурентный replay в пуле под параллельными запросами не измерялись.
- Merge, push, deploy не выполнялись — нужен отдельный письменный GO.
