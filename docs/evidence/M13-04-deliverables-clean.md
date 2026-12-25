# M13 H-04 — CLEAN (`/unslop`)

- **Ветка:** `m13-04-deliverables`, CLEAN-коммит (только этот evidence-файл) поверх `c0fd6931df8261a9a6114731b4146caa4d25a961`; база дельты H-04 `0f262f0ceb9e63f55fe24ee999b5f2ca0dd09b5e` (`m13-integration`, merge H-03).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-04`.
- **Вердикт:** код H-04 чист — **изменений кода нет**, только этот evidence-файл. `main` и `m13-integration` не тронуты; merge/push в них не выполнялся. `docs/evidence/M13-04-deliverables.md` не переписывался. Generated-файлы (`contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`) не изменялись и не пересобирались.

## Diffstat чистки (`c0fd693..CLEAN`)

| Файл | +/- |
|---|---|
| `docs/evidence/M13-04-deliverables-clean.md` | новый |

## Что проверено (6 Python-файлов H-04)

- **`backend/app/modules/products/deliverables.py`** (new, 72 строки): модульный докстринг фиксирует инвариант read-only (не пишет, не экспортирует, не доставляет, не зовёт модель); докстринг `list_deliverables` в стиле публичных сервисов (`delivery.py`/`service.py`). Комментариев-пересказов, баннеров, мёртвого кода и неиспользуемых импортов нет; `DELIVERABLE_TYPES`, `select`, join/where/order-by и ранний `[]` при пустом `customer_ids` — рабочий код, не трогались.
- **`backend/app/interfaces/analyst_api/deliverables_routes.py`** (new, 80 строк): модульный докстринг в стиле соседних `*_routes.py`; `RESPONSES`, `_source_refs_out`, `_deliverable_out`, `DeliverableType` используются. Fail-closed `ValueError` на неизвестной форме ref — намеренная защита (без подмены), не defensive boilerplate. Комментариев и мёртвого кода нет.
- **`backend/app/interfaces/analyst_api/analysis_schemas.py`** (append): только три DTO (`HarnessArtifactRefOut`, `DeliverableRevisionOut`, `DeliverableOut`) с `extra="forbid"`; комментариев/импортов/кода сверх DTO нет, существующие DTO не трогались.
- **`backend/app/interfaces/analyst_api/export_routes.py`**: изменены только импорт `HarnessArtifactRefOut`, тип `ExportOut.source_refs` и union-ветка в `_export_out` (ровно `{"artifactId","digest"}` → `HarnessArtifactRefOut`, иначе `SourceRefOut`). Комментариев-пересказов и мёртвого кода нет.
- **`backend/app/interfaces/analyst_api/router.py`**: только импорт `deliverables_router` и один `routes.extend(...)`; чистить нечего.
- **`backend/tests/test_m13_deliverables.py`** (new, 1821 строка): все импорты и хелперы (`_property_names`, `_is_nullable_uuid`, `_union_refs`, `_insert_*`, `_point_product`, `_cleanup`, `_seed`, `_add_hunt_product`, `_rows`, `_scalar`, `_snapshot`, `_expected_a_ids`) используются; мёртвых веток и unused imports нет. Все 12 комментариев — why/invariant, не пересказы:
  - `# Stored order is deliberately not sorted by artifact id.` — инвариант порядка HUNT-refs;
  - `# A tenant A product pointing at a foreign tenant's revision.` — назначение фикстуры;
  - `# Same created_at for HUNT_A and INTEL_A; INTEL_A has the larger id.` — причина ожидаемого tie-break порядка;
  - `# Existing analyst product routes and their DTOs stay untouched.` — регресс-контракт `/products`;
  - `# HUNT references keep their stored order and exact shape.` — инвариант «как stored, без подмены»;
  - `# A user with access to both tenants sees exactly both tenants' products.`, `# Missing/foreign current_revision_id products never appear.` — сценарии tenant/exclusion-контракта;
  - `# RLS defense in depth: the runtime role scoped to tenant A never sees B.` — зачем отдельное runtime-соединение и контраст с migrator-проверкой ниже;
  - `# Empty identity short-circuits without touching the database at all.` — инвариант 0 SQL;
  - `# The HTTP route performs no writes and leaves every row untouched.` — инвариант read-only;
  - `# Foreign tenant cannot list either product's artifacts.` — контракт 404.

## Что сохранено намеренно

- Модульные и публичные докстринги `deliverables.py` / `deliverables_routes.py` — описывают инварианты (read-only, единый read-model), а не пересказывают построчный код.
- Осмысленные why-комментарии теста (см. выше) — инварианты порядка refs, tenant/RLS, read-only, 0 SQL, регресс `/products`.
- `DeliverableType` + `cast` в `deliverables_routes.py` — типизация `Literal` для `DeliverableOut.product_type`, не мёртвый код.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| `git diff --exit-code c0fd693 -- backend/app/modules/products/deliverables.py backend/app/interfaces/analyst_api/deliverables_routes.py backend/app/interfaces/analyst_api/analysis_schemas.py backend/app/interfaces/analyst_api/export_routes.py backend/app/interfaces/analyst_api/router.py backend/tests/test_m13_deliverables.py` | **exit 0** — Python-код H-04 байт-в-байт равен `c0fd693` (AST_EQ тривиально: `True`, изменений нет) |
| `uv run --directory backend pytest -q tests/test_m13_deliverables.py tests/test_m13_intel_notifications.py tests/test_m5a_export.py tests/test_m5b_delivery_feedback.py tests/test_openapi_contract.py` (URL'ы `cyberjab_test`, head `0048`) | **exit 0** — `44 passed, 1 warning in 32.30s` (11 H-04 тестов: 5 pure + 6 DB; без URL'ов DB-тесты скипаются: `16 passed, 28 skipped`) |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 210 source files` |
| `uv run --directory backend lint-imports` | **exit 0** — `Analyzed 210 files, 838 dependencies.`; `Contracts: 2 kept, 0 broken.` |
| `git diff --exit-code c0fd693 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **exit 0** — генераты не менялись |
| `git diff --check` | **exit 0** |
| `git push origin m13-04-deliverables` | **exit 0** — `origin/m13-04-deliverables == HEAD` |

## Примечания

- Поведение, контракты, имена DTO/путей, порядок `anyOf`-валидации, tenant-фильтр/сортировка и ассерты тестов не менялись — код не редактировался.
- Полный `scripts/test.ps1` не запускался (по регламенту — только targeted). Для DB-тестов использовались локальные `cyberjab_test` URL'ы (`cyberjab_app` / `cyberjab_migrator`), head `0048`.
- Дальше: VERIFY → REVIEW (Chief of Staff).
