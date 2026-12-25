# M11 P3 — CLEAN (deslop)

- **Ветка:** `m11-p3-m10-mediums`
- **SHA до:** `27b0f96040a659edb4d66374879a1a7e46a2cb77`
- **SHA после:** этот коммит (`refactor(M11-P3): strip narration comments and dead code (CLEAN)`) поверх `27b0f96`.
- **Область:** только комментарии/docstring'и в 3 файлах продакшн-кода из диффа `0c60003..27b0f96`. Код, сигнатуры, SQL/DDL, OpenAPI, тесты, `0043`/`0044`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/definitions|runs|sessions`, `docs/evidence` по существу не менялись.

## Что удалено / переписано

- `backend/app/modules/hunting/generation_service.py`
  - `_require_definition_enabled`: убрана тикет-метка `(P3-06/P2)` из docstring; «why»-инвариант fail-closed и семантика 404/403 сохранены.
  - `_lock_generation`: убрана тикет-метка `(P3-05/M-7)`; описание advisory-lock инварианта сохранено.
  - комментарий перед `read_report_attachments`: убрана ссылка на тикет/решение (`P3-04 (M-5, decision b)`), суть (детерминированный маппинг, 422, без лишних исходящих полей) сохранена.
- `backend/app/modules/hunting/hunt_card_generator.py`
  - комментарий к `LLM_MAPPING_ENABLED_IN_HTTP`: убраны ссылки на тикет и `docs/evidence`; инвариант «HTTP-путь не просит модель мапить неоднозначные поля» сохранён.
- `backend/app/modules/customers/field_onboarding.py`
  - docstring `redact_text`: убраны исторические метки срезов `M7-B`/`M10`; описание конфигурируемой маскировки сохранено.

Оставлены как высокосигнальные «why»-комментарии: guard цитат в `SqlHuntCardStore.save` (доверие `p_verified` до 0045), семантика fail-closed/tenant-scope в гейте определения, advisory lock, детерминированный маппинг без исходящих сокетов, `Defense in depth` в тесте редактирования, причина расширения race-window в тесте.

Мёртвого кода, неиспользуемых импортов/переменных и дублирующих docstring'ов в диффе не найдено (`ruff`/`mypy` чистые).

## Проверки (после чистки)

- `uv run --directory backend pytest -q tests/test_m10_hunt_card.py tests/test_m10_log_onboarding.py tests/test_m10_sigma_aql.py tests/test_m10_demo.py tests/test_m10_review.py tests/test_0044_m10_schema.py tests/test_m7b_onboarding.py tests/test_agents_roles.py` → exit **0** (`163 passed, 45 skipped`; skip'ы — DB-тесты без `TEST_DATABASE_URL(_MIGRATOR)`, как и до чистки).
- `uv run --directory backend ruff check .` → exit **0** (`All checks passed!`).
- `uv run --directory backend mypy app` → exit **0** (`Success: no issues found in 172 source files`).
- `uv run --directory backend lint-imports` → exit **0** (`Contracts: 2 kept, 0 broken`).
- `git diff 27b0f96 -- backend/tests backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py` → пусто (exit 0); `main` не тронут.

## Diffstat чистки

```
 backend/app/modules/customers/field_onboarding.py  |  6 +++---
 backend/app/modules/hunting/generation_service.py  | 11 +++++------
 backend/app/modules/hunting/hunt_card_generator.py |  3 +--
 docs/evidence/M11-P3-clean.md                      | добавлен
```

Поведение не изменено: правки затрагивают только текст комментариев и docstring'ов; исполняемый AST модулей (без docstring-констант) и все тестовые файлы идентичны `27b0f96`.
