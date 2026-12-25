# M11 H-07 rework — P1-1 (legacy `/products` 500) и P2-1 (denial-аудит `memoryRevisionId`)

- **Ветка / worktree:** `m11-07-report-memory` / `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-07`.
- **База rework:** `8b860e9` (`docs(M11-H-07): add independent two-axis review evidence (BLOCK, P1)`); `main = b52a1cc` и `m11-integration = 9e022e0` не тронуты; push/merge не выполнялись.
- **Коммиты rework:** `6c3680f` (`test(M11-H-07): add failing legacy products and memory denial audit tests`, RED), `52a00e4` (`fix(M11-H-07): keep legacy products routes on HUNT_REPORT and audit memory denials`, GREEN), evidence — отдельным коммитом.

## P1-1 — H3 ACCEPT ломал legacy `GET /products` и `GET /products/{id}` (500)

- **Причина:** `products.service.list_products` выбирал все типы продуктов, включая новый `HUNT_REPORT`; legacy `_product_out` (`review_routes.py:159-175`) строит строгий `ProductOut`/`SourceRefOut` и падал на `hypothesis_id=None` и `source_refs=[{artifactId,digest}]` → HTTP 500 для всего tenant, включая старые `ANALYSIS_BRIEF`.
- **Фикс (`backend/app/modules/products/service.py`):**
  - `list_products` — `Product.product_type == "ANALYSIS_BRIEF"` (legacy-список отдаёт только brief-черновики);
  - `get_product` — `NotFoundError` (404) для любого `product_type != "ANALYSIS_BRIEF"`.
  - `ProductOut`/`SourceRefOut`/OpenAPI/`generated.ts` не менялись; `products.create_draft` не менялся.
- **Регресс-тест:** `test_m11_report_memory.py::test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500`: создаётся старый `ANALYSIS_BRIEF` через `products.create_draft`; до H3 `GET /api/analyst/v1/products` → 200 и содержит brief; после H3 ACCEPT с `HUNT_REPORT`: list → 200 только с brief (HUNT_REPORT не в списке), `GET /products/{brief_id}` → 200, `GET /products/{hunt_report_id}` → 404 (не 500).
- **RED на `8b860e9`:** тот же тест → **exit 1**: `pydantic_core._pydantic_core.ValidationError: 3 validation errors for SourceRefOut` на `review_routes.py:171`, HTTP 500 (`Unhandled error: ValidationError`).
- **GREEN:** после фикса тест → 200/404, проходит.

## P2-1 — чужой/несуществующий `memoryRevisionId` → 404 без denial-аудита

- **Фикс:** добавлено `HarnessMemoryRevisionDenied(NotFoundError)` (`contracts.py`, `audit_action="HARNESS_ACCESS_DENIED"`, `reason_code="MEMORY_REVISION_SCOPE"`, `customer_id`/`run_id` для аудита); `_resolve_promoted_revision` (`human_gates.py`) бросает его при отсутствии ревизии или `customer_id !=`; класс добавлен в `_DENIED` (`harness_routes.py`), поэтому роут пишет denial-аудит через существующий `_record_denial` и возвращает 404. Записей в `products.*`/`memory.*`/`gate_results` нет (транзакция откатывается).
- **Тест:** `test_m11_report_memory.py::test_db_h3_tenant_role_binding_and_foreign_memory_revision_are_refused` расширен: foreign `memoryRevisionId` (tenant B) → 404 + ровно 1 аудит `HARNESS_ACCESS_DENIED` с `payload.reason="MEMORY_REVISION_SCOPE"` и `actor_id=REVIEWER_A`; несуществующий UUID → 404 + второй такой аудит; продуктов/памяти/H3 gate-строк 0; затем H3 с собственной ревизией → 200.
- **RED на `8b860e9`:** `assert len(scope_denials) == 1` → `0 == 1` (аудита не было), exit 1.
- **GREEN:** оба теста → `2 passed`.

## Проверки (exit codes)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| R1 | `uv run --directory backend pytest -q tests/test_m11_report_memory.py::test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500 tests/test_m11_report_memory.py::test_db_h3_tenant_role_binding_and_foreign_memory_revision_are_refused` на `6c3680f` (RED) | **1** | P1-1: 500/`ValidationError` `SourceRefOut`; P2-1: `0 == 1` denial-аудит |
| R2 | та же команда после `52a00e4` | **0** | `2 passed, 1 warning in 4.66s` |
| R3 | `uv run --directory backend pytest -q tests/test_0046_hunt_report_product.py tests/test_m11_report_memory.py tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_m11_s0_s2.py tests/test_m11_core.py tests/test_openapi_contract.py tests/test_review_and_products.py` | **0** | `151 passed, 1 warning in 81.47s` |
| R4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` |
| R6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| R7 | `uv run --project backend python backend/export_openapi.py`; `pnpm --dir apps/analyst-web generate:api`; `git diff --exit-code -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` | **0** | OpenAPI и `generated.ts` без изменений (byte-stable, hash `9A33F67F…5595`) |
| R8 | `git diff --exit-code 8b860e9 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/alembic/versions/0045_harness_schema.py backend/alembic/versions/0046_hunt_report_product.py backend/app/modules/memory backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py` | **0** | замороженные файлы (`0043`–`0046`), `memory/*`, адаптеры без diff |
| R9 | `DENYLIST_FILE=<repo>\.denylist-terms node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend/app/modules/harness backend/app/interfaces/analyst_api/harness_routes.py backend/app/modules/products backend/tests/test_m11_report_memory.py backend/tests/test_0046_hunt_report_product.py backend/tests/sql/0046_hunt_report_probe.sql backend/alembic/versions/0046_hunt_report_product.py docs/evidence/M11-S7.md docs/evidence/M11-H-07-rework.md` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 35 text file(s).` |

Diff rework: `git diff --stat 8b860e9..HEAD` — 5 файлов, `+107/-5` до evidence-коммита (`products/service.py`, `harness/contracts.py`, `harness/human_gates.py`, `harness_routes.py`, `test_m11_report_memory.py`) + `docs/evidence/M11-H-07-rework.md`. Миграций и изменений OpenAPI нет.

## Advisory P3 (не трогались — допустимо брифом)

- P3-1: `H3DecisionRequest.decision` остаётся `ACCEPT|REJECT`, `REQUEST_CHANGES` → 422 без записей (соответствует каталогу H3).
- P3-2: H3 ACCEPT по-прежнему пишет `ACCEPT`/`EDIT` фидбек через M10 definer (дедуп в `SqlFewShotFeedback` сохраняет выдачу ≤3); семантика двух записей не менялась.
- P3-3: `product.hunt_report.draft_created` без `correlation_id=run_id` (связь через `payload.harness_run_id`).
- P3-4: `MEMORY_CANDIDATE` остаётся `PROPOSED` после терминального H3.

## Не проверялось

- Полный `scripts/test.ps1 -DbTests -E2E`, CLEAN, Verifier, повторное ревью Reviewer — следующие шаги пайплайна.
- Живой прогон на реальных данных (P-4); remote CI/deploy.
- DB-прогоны выполнялись последовательно на `cyberjab_test @ 0046`.
