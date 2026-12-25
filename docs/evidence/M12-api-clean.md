# M12 H-04 — CLEAN (`/unslop`)

- **Ветка:** `m12-04-api`, коммит CLEAN поверх `ae3f216`; база дельты `4427630` (`m12-integration`).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`.
- `main` и `m12-integration` не тронуты; merge не выполнялся. `docs/evidence/M12-api.md` не переписывался. Generated-файлы (`contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`) не изменялись.

## Diffstat чистки (`ae3f216..CLEAN`)

| Файл | +/- |
|---|---|
| `backend/tests/test_m12_api.py` | +0 / −5 |
| `docs/evidence/M12-api-clean.md` | новый |

## Что удалено

- `backend/tests/test_m12_api.py` — 5 комментариев-пересказов, дублирующих соседние проверки:
  - `# Another analyst in the same tenant and the reviewer do not see it.`
  - `# The owner sees both; q and status filter work.`
  - `# PATCH title, PATCH context, then archive.`
  - `# Messages list, ascending seq and afterSeq filter; suggestions nested.`
  - `# Explain relevance on the HARNESS_RUN context reports RUN_G0.`

Других пересказов кода, нумерованных секций/баннеров, дублирующих докстрингов, мёртвого кода и неиспользуемых импортов в дельте `4427630..ae3f216` не найдено: `service.py` (2982 строки) и `copilot_routes.py` (228 строк) практически без комментариев, `ruff` не находил неиспользуемых импортов/переменных; все helper-функции `service.py` и `test_m12_api.py` имеют вызовы.
`router.py` (+2 строки: импорт и `include_router`) не трогался.

## Что сохранено намеренно

- **Модульные докстринги-контракты:** `service.py` (definer-функции 0047, запрет исполнения AQL/доставки/человеческих гейтов, единственный model-adjacent путь — `harness.create_run`), `copilot_routes.py` (префикс путей, инвариант сохранения cross-tenant denial до 404, вся доменная работа в `service.py`), `test_m12_api.py` (что и как покрывают DB-тесты).
- **Докстринг `_ensure_customer_access`** — почему отказ пишется на отдельном соединении и клиент видит 404.
- **Why-комментарии в тесте:**
  - `# ruff: noqa: RUF001 - Russian message fixtures are intentional.` — кириллица намеренна.
  - `# Agent definitions: one approved capable, one approved log_parser, one approved capable but disabled.` — смысл фикстурных записей.
  - `# Unknown intent is an honest refusal, zero tool calls.` — контракт поведения при нераспознанном интенте.
  - `# The same report revision is idempotent in harness.create_run.` — почему повторный turn не создаёт второй run.
  - `# seeded H1 run + the separately seeded H3 run` (inline) — откуда `count == 2`.
- **Функциональный код не менялся.**

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| AST Python `ae3f216` vs рабочее дерево (`ast.dump` полностью) для `service.py`, `copilot_routes.py`, `router.py`, `test_m12_api.py` | **exit 0**; `AST_EQ=True` для всех 4, `ALL_AST_EQ: True` |
| `git diff --check` | **exit 0** |
| `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` (с `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR` на `cyberjab_test`, head `0047`) | **exit 0** — `450 passed, 1 warning in 20.17s` |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 204 source files` |
| `uv run --directory backend lint-imports` | **exit 0** — `Analyzed 204 files, 789 dependencies. Contracts: 2 kept, 0 broken.` |
| `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **exit 1** (`rg`: 0 совпадений — ожидаемо) |
| `git diff --exit-code ae3f216 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **exit 0** — generated-файлы в рабочем дереве не менялись (изменения `4427630..ae3f216` — сама фича H-04, не CLEAN) |
| `git status --short` до коммита | только `M backend/tests/test_m12_api.py` |

## Примечания и риски

- Менялись только комментарии в одном тестовом файле; `service.py`, `copilot_routes.py`, `router.py`, generated-файлы и `docs/evidence/M12-api.md` не тронуты. Полный гейт `scripts/test.ps1 -DbTests -E2E` не запускался по регламенту (только комментарии).
- Наблюдаемое отличие — только отсутствие 5 комментариев; AST (включая докстринги), сигнатуры, маршруты, DTO, SQL/definer-вызовы и поведение тестов не менялись. Риск регресса — нулевой (AST идентичен, 450 тестов зелёные).
