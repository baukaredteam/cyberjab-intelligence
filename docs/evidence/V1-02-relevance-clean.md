# V1-02 — CLEAN (`/unslop`)

- **Ветка:** `v1-02-relevance-report`; база `341f3a7328b008796022c0c027c7021de33766b0` (`feat(relevance): V1-02 recompute relevance for one report`), поверх `origin/main` = `126393432973ad79ddec72465227e174b9a0ce25`.
- **CLEAN-коммит кода:** `09c07aac41a99a96e60c962195efab2d933c3d98` — `refactor(V1-02): drop unused test harness seams (CLEAN)`; поверх — docs-коммит с этим файлом.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v1-02`.
- `main` не тронут; push/merge не выполнялись. `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, `contracts/operator/openapi.json` не изменялись и не перегенерировались. Миграций нет (head `0048`).
- Исходный `docs/evidence/V1-02-relevance.md` не переписывался; этот файл — отдельный CLEAN-рекорд.

## Diffstat чистки (`341f3a7..09c07aa`)

| Файл | + | − |
|---|---|---|
| `backend/tests/test_v1_relevance_recompute.py` | 1 | 8 |
| **Итого** | **1** | **8** |

## Что удалено

- **`backend/tests/test_v1_relevance_recompute.py`:**
  - неиспользуемый keyword-параметр `platforms` у `_report_body` (ни один вызов его не передавал) и ветка `["windows_sysmon"] if platforms is None else platforms` — заменена фиксированным значением по умолчанию, которое и было единственным фактическим;
  - мёртвый `runtime = create_engine(RUNTIME_URL)` в фикстуре `harness` (движок нигде не использовался, только создавался и закрывался);
  - нечитаемые ключи `"runtime"` и `"user_id"` в словаре, который отдаёт `harness` (`user_id` остаётся локальной переменной и используется в `_purge_all` при teardown);
  - соответствующий `runtime.dispose()` в `finally`.

## Что осознанно оставлено

- **`backend/app/modules/relevance/service.py` и `backend/scripts/recompute_relevance.py`** — в дельте V1-02 нет пересказывающих комментариев; новые строки (`report_id`-фильтр, `argparse --report-id`, help-текст) несут только код и пользовательский help. Не изменялись.
- **`recompute_all` docstring** — фиксирует контракт возврата (число новых ревизий) и область (все пары или один отчёт).
- **Модульный docstring скрипта** — пример запуска и новая опция `[--report-id UUID]`.
- **Комментарий `# Single-writer: two concurrent recomputes would race on unique constraints.`** в `recompute_relevance.py` — существовавший до V1-02 why-комментарий про гонку и advisory lock; сохранён дословно.
- **Модульный docstring `test_v1_relevance_recompute.py`** — объясняет, какие тесты не требуют БД и почему остальные пропускаются без URL.
- **Все ассерты, фикстуры, SQL, тестовые данные и сигнатуры тестов** — без изменений; `_report_body` возвращает те же тела запросов.

## Проверки (фактические exit codes и счётчики)

Выделенная disposable БД `cyberjab_v102_test` (head `0048`, 6 organizations / 2 reports до прогона), роли `cyberjab_app` / `cyberjab_migrator`.

| # | Команда | Exit | Результат |
|---|---|---|---|
| C0 | `uv run --directory backend pytest tests/test_v1_relevance_recompute.py -q` до чистки | **0** | `10 passed, 1 warning in 15.58s` |
| C1 | `uv run --directory backend pytest tests/test_v1_relevance_recompute.py -q` после чистки | **0** | `10 passed, 1 warning in 15.70s` |
| C2 | `uv run --directory backend pytest tests/test_v1_relevance_recompute.py tests/test_relevance_engine.py tests/test_intelligence_api.py tests/test_analysis_workflow.py -q` | **0** | `42 passed, 1 warning in 24.55s` |
| C3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C3 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 212 source files` |
| C3 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
