# M13 H-05 REWORK — обновление устаревших M11-ожиданий HUNT_REPORT-экспорта (test-only)

- **Статус:** test-only правки готовы; полный гейт exit 0; продуктовый код H-05 (`release.py`) не изменялся; CLEAN → VERIFY → REVIEW — следующие шаги.
- **База / ветка:** `origin/m13-05-release-export @ cb65c0b735f98c85cee625f91332aa719dbe9978` (код H-05 `89d0de6`, evidence `cb65c0b`); worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-05`. `main` и `m13-integration` не изменялись, merge не выполнялся.
- **Причина (Chief scope amendment):** M13 OQ-05/H-05 разрешает экспорт `HUNT_REPORT` при валидном H3 `ACCEPT` (экспортёр ≠ автор ревизии; H3-ревьюер = `created_by` ревизии продукта). M11-тесты ожидали старый отказ 409 и при успешном экспорте оставляли бы immutable `products.export_artifacts`, который их cleanup не умеет удалять (append-only trigger). Chief разрешил точечные test-only правки этих тестов.

## Точные правки (только 2 тестовых файла, +23/−10)

### 1. `backend/tests/test_m11_report_memory.py` — `test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500`
- Сохранены все legacy `/products` проверки: list 200 только с legacy `ANALYSIS_BRIEF`, hunt by-id 404, hunt отсутствует в списке.
- Добавлена проверка, что `created_by` ревизии `HUNT_REPORT` == `REVIEWER_A` (H3-ревьюер — автор ревизии продукта).
- Блок «legacy export path rejects HUNT_REPORT 409 CONFLICT» заменён: POST `/products/{hunt_product_id}/exports` от имени `reviewer` (автора ревизии) → **403 `FORBIDDEN`**; `GET /exports` → `[]`; `SAWarning` отсутствует. Успешный экспорт аналитиком в этом legacy-тесте не выполняется, immutable-артефакт не создаётся.
- Комментарий обновлён под H-05/OQ-05 (H3 ACCEPT — гейт экспорта `HUNT_REPORT`, two-person сохраняется).

### 2. `backend/tests/test_m11_runtime_probes.py` — `test_probe_memory_only_after_h3_and_hunt_report_zero_deliveries`
- Добавлена проверка `product["created_by"] == REVIEWER_A`.
- Старый ассерт `refused_export` аналитиком (`409 NOT_APPROVED`) заменён на POST от имени `reviewer` (автора ревизии) → **403 `FORBIDDEN`** (`core/errors.py`: `ForbiddenError.code = "FORBIDDEN"`).
- Сохранены `_exports(migrator) == 0`, `_deliveries == 0`, `refused_delivery` 404, legacy list 200 `[]`, by-id 404, `/exports` 200 `[]`, `/deliveries` 200 `[]`; комментарий обновлён.

## Проверки (фактические exit codes и счётчики)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| T1 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` (перед точечным прогоном) | **0** | `new match revisions: 12`; `alembic current` → `0048 (head)`; `M3 test database prepared at head 0048.` |
| T2 | `uv run --directory backend pytest -q tests/test_m11_report_memory.py tests/test_m11_runtime_probes.py` | **0** | `38 passed, 1 warning in 61.33s` |
| T3 | prepare (повторно) → `uv run --directory backend pytest -q` (весь backend, все тесты с БД) | **0** | `1897 passed, 1 warning in 825.93s (0:13:45)` — других устаревших ожиданий HUNT-экспорта не найдено |
| GATE | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` | **0** | SQL-пробы 0027–0048: `ALL … CHECKS PASSED` (21 строка, включая 0027 assessment + review policy); pytest `1897 passed, 2 warnings in 816.71s (0:13:36)`; vitest `22 files / 139 passed`; Playwright `20 passed (3.1m)`; `All requested test suites passed.` |
| L1 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| L2 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| L3 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (210 files, 839 dependencies) |
| L4 | `git diff --exit-code origin/m13-integration -- contracts apps/analyst-web/src/api/generated.ts` | **0** | контракты и `generated.ts` без изменений |
| L5 | `git diff --exit-code HEAD -- backend/app/modules/products/release.py` | **0** | продуктовый код H-05 не изменён |
| L6 | `git diff --check` | **0** | whitespace-ошибок нет |

## Отклонения / примечания

1. **Формулировка брифа по runtime-probe vs утверждённый H-05:** в старом тесте `refused_export` аналитиком ждал `409 NOT_APPROVED`; при действующем `release.py` аналитик — не автор ревизии (`created_by == REVIEWER_A`) и валидный H3 `ACCEPT` пройден, поэтому его POST фактически возвращает 200 и создаёт `export_artifacts` (подтверждено первым RED-прогоном). Это соответствует утверждённому OQ-05/H-05 и покрыто `tests/test_m13_release_export.py`; в runtime-probe запрос аналитика заменён на запрос автора (`reviewer`) → 403 `FORBIDDEN`, чтобы сохранить нулевой экспорт и не оставлять immutable-артефакт. Продуктовый дефект не обнаружен, `release.py` не менялся.
2. **Warnings:** в полном pytest 2 warnings — `StarletteDeprecationWarning` (httpx/TestClient) и `UnsupportedFieldAttributeWarning` pydantic в `test_m13_intel_notifications.py`; к H-05 не относятся. В изолированном прогоне — 1 warning (httpx).
3. **Cleanup M11:** `DELETE FROM products.export_artifacts` в `_cleanup_extras` не отключает append-only trigger; при успешном экспорте в M11-тесте он бы падал на `InsufficientPrivilege`. Поэтому обновлённые тесты не создают артефактов; cleanup не менялся (вне объёма test-only ожиданий).
4. **Проверено:** T1–T3, полный GATE, L1–L6. Живые QRadar/Threadlinqs/LLM/Vault/PII и деплой не запускались. Push выполнен только в `origin/m13-05-release-export`.
