# M12 H-05 — CLEAN round 2 (`/unslop`)

- **Ветка:** `m12-05-apply`; HEAD до CLEAN — `adc99d82adc4d2288741cc986f49c4eb0e1a210e` (`f793db8` fix+tests, `adc99d8` evidence `M12-apply-rework.md`).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-05`.
- **Дельта:** `db878cf..adc99d8`; по коду — `8cddb28..adc99d8`: `backend/app/modules/copilot/adapters.py` (+139/−83), `backend/app/modules/copilot/service.py` (+2/−2: `parentArtifactId/Digest` пина HUNT_PLAN), `backend/tests/test_m12_suggestions.py` (+350/−1); плюс evidence-файлы Engineer'а (`M12-apply-rework.md`, `M12-apply-verify.md` — не трогались).
- `main` и `m12-integration` не тронуты; merge и переписывание истории не выполнялись. `docs/evidence/M12-apply.md`, `M12-apply-rework.md`, `M12-apply-verify.md`, `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, миграции `0043–0047` и замороженные модули не изменялись.

## Результат: чистить нечего (код не менялся)

- **`adapters.py` и `service.py`:** добавленных/удалённых комментариев — 0, добавленных/изменённых докстрингов — 0 (проверено `tokenize` Counter и `ast.get_docstring` по `8cddb28` vs `adc99d8`). Новый код (`legacy_parent`/`canonical_parent` для HUNT_PLAN, пересборка `seal_plan`/`seal_batch` с bump `reworkRound`, `_MAX_REVISION_ROUNDS`, безусловная запись gate/events после `if not created: raise`) комментариев не содержит; контрактные модульные докстринги не менялись.
- **`test_m12_suggestions.py`:** добавлено 7 комментариев, удалённых нет:
  - `# P1-1: the card parent is the S3 artifact it points at, not hypothesisRef.` — регрессионный инвариант исправления P1-1, **сохранён**.
  - 6 меток сценариев реальных H-04 turn'ов в двух длинных e2e-тестах (`test_real_turn_surface_hunt_plan_and_simplify_aql_apply_e2e`, `test_real_turn_other_card_kinds_apply_end_to_end`): `# Real H-04 surface_run_artifact turn -> HUNT_PLAN card.`, `# Real H-04 simplify_aql turn -> QUERY_DRAFT card -> Apply creates a new S4 revision.`, `# HUNT_HYPOTHESIS from real generate_hypothesis turn.`, `# REPORT_DRAFT + MEMORY_CANDIDATE from real surface_run_artifact turn (H3).`, `# NOTE from real draft_note turn.`, `# FIELD_MAPPING from real draft_field_mapping turn.` — **сохранены**: индексируют, какой вид карточки и какой реальный turn проверяет следующий блок из ~20–50 строк, а не пересказывают одну строку кода.
- Мёртвого кода, неиспользуемых импортов/констант и дублирующих докстрингов в дельте нет (`ruff` чист; новые helper'ы `seal_plan`/`seal_batch` используются, публичные `apply_*` вызываются из `apply_for_kind`/`suggestions.py`).
- Баннеров, нумерованных секций и нарратива «Added for…» в дельте нет.

## Что сохранено намеренно

- Модульные докстринги `adapters.py`, `suggestions.py` и `test_m12_suggestions.py`; why-докстринги `_record_apply_denied`, `FieldSuggestionPortLike`, `suggestion_out`.
- `# ruff: noqa: RUF001 ...` в тесте и `service.py`.
- Прежние why-комментарии теста (инварианты безопасности/атомарности/регрессий, сохранённые в CLEAN round 1).
- Весь функциональный код, SQL/definer-вызовы и тесты — без изменений.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| `tokenize` (Counter комментариев) + `ast.get_docstring` по `8cddb28` vs `adc99d8` для `adapters.py`, `service.py`, `test_m12_suggestions.py` | **exit 0** — в `adapters.py`/`service.py` добавлено 0 комментариев и 0 докстрингов; в тесте +7 сценарных меток, все сохранены осознанно |
| AST Python `adc99d82adc4d2288741cc986f49c4eb0e1a210e` vs рабочее дерево (`ast.dump` полностью) для `adapters.py`, `service.py`, `test_m12_suggestions.py` | **exit 0**; `AST_EQ=True` для всех трёх |
| `git diff --exit-code adc99d82adc4d2288741cc986f49c4eb0e1a210e -- backend/app/modules/copilot/adapters.py backend/app/modules/copilot/service.py backend/tests/test_m12_suggestions.py` | **exit 0** — рабочий код не отличается от HEAD |
| `git diff --check` | **exit 0** |
| `uv run --directory backend pytest -q tests/test_m12_suggestions.py tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` (с `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR` на `cyberjab_test`, head `0047`) | **exit 0** — `480 passed, 2 warnings in 53.38s` |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 206 source files` |
| `uv run --directory backend lint-imports` | **exit 0** — `Analyzed 206 files, 819 dependencies. Contracts: 2 kept, 0 broken.` |
| `git diff --exit-code adc99d8 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **exit 0** — generated не менялись |

## Примечания и риски

- CLEAN round 2 — только evidence-файл; ни строки кода, комментариев или докстрингов не изменено. В новом коде дельты добавленных комментариев/докстрингов нет, а 7 новых комментариев теста — регрессионный инвариант P1-1 и осмысленные метки сценариев e2e. Риск регресса — нулевой (рабочее дерево байт-в-байт совпадает с `adc99d8` по коду, AST идентичен, 480 тестов зелёные).
- Полный гейт `scripts/test.ps1 -DbTests -E2E` не запускался: код не менялся.
