# M13 H-03 — CLEAN (`/unslop`)

- **Ветка:** `m13-03-intel-notifications`, CLEAN-коммит поверх `d09658464e149415d11f1d150793fec44cfdf29b`; база дельты `2d84db4751c42b83b8d0b29d4cc88ec3c3866250` (`m13-integration`, merge H-02).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-03`.
- `main` и `m13-integration` не тронуты; merge/push в них не выполнялся. `docs/evidence/M13-03-intel-notifications.md` не переписывался. Generated-файлы (`contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`) не изменялись и не пересобирались.

## Diffstat чистки (`d096584..CLEAN`)

| Файл | +/- |
|---|---|
| `backend/tests/test_m13_intel_notifications.py` | +0 / −3 |
| `docs/evidence/M13-03-intel-notifications-clean.md` | новый |

## Что удалено

- `backend/tests/test_m13_intel_notifications.py` — 3 комментария-пересказа перед assert-блоками (дублируют проверки непосредственно ниже):
  - `# POST: no access to the customer, foreign match revision, unknown revision.`
  - `# GET list: foreign customer is 404; own list returns only own intel products.`
  - `# GET detail: own product works; foreign/cross-tenant/non-intel are 404.`
- Других изменений кода нет: удалены только комментарии; ассерты, SQL/фикстуры, имена, сигнатуры, лимиты, DTO, маршруты и аудит-payload не менялись.

## Что сохранено намеренно

- **`intel_notifications.py`:** модульный докстринг (provenance только из БД; никаких approve/export/delivery/LLM); докстринг `create_intel_notification` (create-or-extend, как у публичных функций `delivery.py`/`service.py`).
- **`intel_notification_routes.py`:** модульный докстринг в стиле соседних `*_routes.py`; импортов/комментариев/мёртвого кода нет, `RESPONSES` и хелперы маппинга используются.
- **`analysis_schemas.py`, `router.py`:** только добавления DTO/импорта/`routes.extend`; чистки нет, существующие комментарии не трогались.
- **`test_m13_intel_notifications.py`:**
  - модульный докстринг (покрытие pure/DB тестов);
  - `# Clear the deferred revision pointers before deleting revision rows.` и `# Analysis rows point at both a match revision and a profile revision.` — порядок cleanup из-за FK;
  - `# SQL fixture for a missing report_revision_meta row: ...` и `# Negative fixture for the 64-hex digest check.` — зачем нужны синтетические строки;
  - `# A single path prefix, never doubled by include_router.` — инвариант контракта;
  - `# The seeded ANALYSIS_BRIEF analysis is the only analysis for the MATCH revision; ...` — почему ожидаемое число анализов условно;
  - `# Existing /products stays ANALYSIS_BRIEF-only and never shows intel drafts.` — регресс-контракт `/products`;
  - `# RLS defense in depth: the runtime role scoped to tenant A sees no tenant B rows.` — зачем отдельное runtime-соединение;
  - `# The foreign product row does exist for the migrator.` — контраст с RLS-проверкой (почему проверка migrator'ом).
- **Функциональные файлы H-03** (`intel_notifications.py`, `intel_notification_routes.py`, `analysis_schemas.py`, `router.py`): пересказов, баннеров, мёртвого кода и неиспользуемых импортов не найдено (`ruff` чист); не изменялись.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| AST Python `d096584` vs рабочее дерево (`ast.dump` полностью) для `test_m13_intel_notifications.py` | **exit 0**, `PY_AST_EQUAL: True` |
| `git diff --numstat d096584` | `0 3 backend/tests/test_m13_intel_notifications.py` (только 3 комментария) |
| `uv run --directory backend pytest -q tests/test_m13_intel_notifications.py tests/test_0048_intel_notification.py` (URL'ы `cyberjab_test`) | **exit 0** — `23 passed, 1 warning in 22.15s` |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 208 source files` |
| `uv run --directory backend lint-imports` | **exit 0** — `Analyzed 208 files, 831 dependencies.`; `Contracts: 2 kept, 0 broken.` |
| `git diff --exit-code d096584 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **exit 0** — генераты не менялись |
| `git diff --check` | **exit 0** |
| `git push origin m13-03-intel-notifications` | **exit 0** — `origin/m13-03-intel-notifications == HEAD` |

## Примечания

- Менялись только комментарии в одном тестовом файле; полный `scripts/test.ps1` не запускался (по регламенту — только targeted).
- Для DB-тестов использовались локальные `cyberjab_test` URL'ы (`cyberjab_app` / `cyberjab_migrator`), head `0048`.
