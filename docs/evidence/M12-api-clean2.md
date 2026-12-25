# M12 H-04 — CLEAN round 2 (`/unslop`)

- **Ветка:** `m12-04-api`; HEAD до CLEAN — `2ed27a2` (`956902c` fix+tests, `2ed27a2` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`.
- **Дельта:** `c83e846..2ed27a2` — 3 файла: `backend/app/modules/copilot/service.py` (+77/−17), `backend/tests/test_m12_api.py` (+335), `docs/evidence/M12-api-rework.md` (+66, evidence Engineer'а — не трогался).
- `main` и `m12-integration` не тронуты; merge и переписывание истории не выполнялись. `contracts/`, `generated.ts`, миграции `0043–0047`, прежние evidence-файлы не изменялись.

## Результат: чистить нечего (код не менялся)

- `backend/app/modules/copilot/service.py` — в новой дельте **нет ни одного комментария или докстринга**: `_lock_message_client_id`, переписанный `_existing_turn` (cid-lookup без окна 500) и guard `PATCH title` для archived-сессии читаются по коду; контрактные инварианты по-прежнему описаны только модульным докстрингом, который не дублирует код.
- `backend/tests/test_m12_api.py` — в 4 новых DB-тестах (`replay после 500`, `concurrent 6 воркеров`, `per-session single-flight`, `archived replay/title`) и их helper'ах (`_seed_bulk_messages`, `_copilot_counts`, `_turn_identity`) один комментарий:
  - `# The same cid in another session of the same user is a new turn.` — **сохранён**: фиксирует поведенческий инвариант следующего блока (cid скоупится сессией, а не пользователем), а не пересказывает строку.
- Баннеров, нумерованных секций, нарратива «Added for…», дублирующих докстрингов, мёртвых helper'ов и неиспользуемых импортов в дельте нет. `threading` и `ThreadPoolExecutor` в новом тесте используются; `ruff` чист.

## Что сохранено намеренно

- Модульные докстринги `service.py` и `test_m12_api.py` (контракт definer-only, отсутствие исполнения AQL/доставок, модель покрытия тестов).
- `# ruff: noqa: RUF001 ...` в обоих файлах (кириллица намеренна).
- Прежние why-комментарии теста (фикстуры `agents`, `count == 2`, идемпотентность `harness.create_run`, отказ по неизвестному интенту).
- Весь функциональный код и `docs/evidence/M12-api-rework.md` — без изменений.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| AST Python `2ed27a2` vs рабочее дерево (`ast.dump` полностью) для `service.py`, `test_m12_api.py` | **exit 0**; `AST_EQ=True` для обоих |
| `git diff --exit-code 2ed27a2 -- backend/app/modules/copilot/service.py backend/tests/test_m12_api.py` | **exit 0** — рабочий код не изменён |
| `git diff --check` | **exit 0** |
| `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` (с `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR` на `cyberjab_test`, head `0047`) | **exit 0** — `454 passed, 1 warning in 28.43s` |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 204 source files` |
| `uv run --directory backend lint-imports` | **exit 0** — `Analyzed 204 files, 789 dependencies. Contracts: 2 kept, 0 broken.` |

## Примечания и риски

- CLEAN round 2 — только evidence-файл; ни строки кода, комментариев или докстрингов не изменено. Риск регресса — нулевой (рабочее дерево байт-в-байт совпадает с `2ed27a2` по коду, AST идентичен, 454 теста зелёные).
- Полный гейт `scripts/test.ps1 -DbTests -E2E` не запускался: код не менялся.
