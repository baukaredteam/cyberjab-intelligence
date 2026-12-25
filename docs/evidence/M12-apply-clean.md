# M12 H-05 — CLEAN (`/unslop`)

- **Ветка:** `m12-05-apply`; база `fbd841b`; HEAD до CLEAN — `84b2d2b89f6ba1b5575888ce72aefbcc85703a11`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-05`.
- **Дельта:** `fbd841b..84b2d2b` — новые `backend/app/modules/copilot/suggestions.py`, `adapters.py`, `backend/tests/test_m12_suggestions.py`, правки `copilot_routes.py`, `service.py`, generated-контракты и `docs/evidence/M12-apply.md`.
- `main` и `m12-integration` не тронуты; merge и переписывание истории не выполнялись. `docs/evidence/M12-apply.md`, `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, миграции `0043–0047` и замороженные модули не изменялись.

## Diffstat чистки (`84b2d2b..CLEAN`)

| Файл | +/- |
|---|---|
| `backend/app/modules/copilot/service.py` | +0 / −1 |
| `backend/tests/test_m12_suggestions.py` | +2 / −25 |
| `docs/evidence/M12-apply-clean.md` | новый |

## Что удалено

- `backend/app/modules/copilot/service.py`:
  - докстринг `_screen_query_text`: `Screen AQL text with the contract limit of 4000 characters.` — дублирует имя приватного helper'а и константу `MAX_QUERY_CONTENT = 4000` в теле.
- `backend/tests/test_m12_suggestions.py`:
  - мёртвый helper `_session_context(customer_id=CUSTOMER_A) -> {"kind": "CLIENT"}` — 0 вызовов по всему репозиторию, параметр не использовался (проверено `rg`).
  - 19 комментариев-пересказов, дублирующих соседние проверки/ассерты:
    - метки фикстурных блоков `# RUN_H1 artifacts.`, `# RUN_PLAN artifacts.`, `# RUN_QUERY artifacts.`, `# RUN_H3 artifacts.`, `# RUN_H3SELF artifacts.` (навигационный шум; метки `RUN_H1SELF`/`RUN_LONG` с содержательными деталями и `# Runs: ...`, `# Onboarding thread ...` сохранены);
    - сценарные пересказы ожидаемых исходов: `# Wrong digest and a non-H1 target leave the suggestion PROPOSED.`, `# Non-owner gets 404 and no APPLIED audit.`, `# Owner REVIEWER cannot Apply HUNT_*: 403 COPILOT_ROLE_DENIED + audit.`, `# Foreign customer: 404 + CUSTOMER_ACCESS_DENIED on the denial connection.`, `# ANALYST cannot Apply FIELD_MAPPING / REPORT_DRAFT; STEWARD cannot Apply REPORT_DRAFT.`, `# Roleless owner cannot Discard either.`, `# Owner REVIEWER can Discard even though Apply is forbidden for HUNT_*.`, `# Stale inventory digest is a target conflict.`, `# Failing port: 503 and no onboarding suggestion row is kept.`, `# Run not at H3 -> 409 COPILOT_APPLY_TARGET_NOT_READY, PROPOSED stays.`, `# Stale artifact digest -> 409 COPILOT_APPLY_TARGET_CONFLICT, PROPOSED stays.`, `# Missing target object -> 404 COPILOT_CONTEXT_NOT_FOUND and no note audit.`, `# NOTE on an existing REPORT target (digest pin matches).`, `# The created suggestion can be applied through H-05 to a new S4 revision.`
  - снят баннерный префикс `---` у двух сценарных заголовков: `# --- H1:` → `# H1:`, `# --- H3:` → `# H3:` (смысл заголовков сохранён).

В `suggestions.py`, `adapters.py`, `copilot_routes.py` комментариев/докстрингов сверх контрактных нет; мёртвых helper'ов, неиспользуемых импортов/констант не найдено (`ruff` чист, все helper'ы вызываются).

## Что сохранено намеренно

- **Модульные докстринги-контракты:** `suggestions.py` (CAS/409, откат транзакции, блокировка строки definer'ом 0047), `adapters.py` (только публичные сервисы/гейты, новые PROPOSED-ревизии, старый артефакт и run не трогаются), `test_m12_suggestions.py` (что сеет и как проверяет).
- **Why-докстринги:** `_record_apply_denied` (почему denial пишется отдельным соединением), `FieldSuggestionPortLike` (структурный порт без integration-импорта), `suggestion_out` (публичная обёртка для H-05 Apply/Discard).
- **Why/инварианты в `test_m12_suggestions.py`:**
  - `# Onboarding thread with three confirmed-redaction uploads.`, `# Runs: H1, plan (active S3), query (active S4), H3, H1/H3 self-review, long AQL.`, `# RUN_H1SELF artifacts (card authored by ANALYST_A, run requested by ANALYST_REVIEWER_A).`, `# RUN_LONG artifacts (2143-char valid AQL draft).`, `# Denial rows carry customer_id NULL; look them up by actor instead.` — смысл фикстур/схемы.
  - `# The old artifact is untouched (same status, revision and digest).`, `# The run state is not decided by Copilot: still RUNNING/S3.`, `# A G3 failure (feasibility NO-GO vs inventory) is 409 and writes nothing.`, `# Unavailable feasibility mismatch (status says missing, inventory says available).`, `# FAIL static check (unknown field) is refused with no artifact and no gate.`, `# Happy path: the existing onboarding propose service creates a PROPOSED field suggestion.`, `# Self-review: STEWARD+REVIEWER proposes, then tries to decide the same suggestion.`, `# A different REVIEWER is not the proposer and can decide it.`, `# Repeat Apply -> 409; each Apply wrote exactly one audit row.`, `# REPORT_DRAFT error before H3 must never invoke publish_hunt_report.`, `# NOTE is allowed for any chat role (REVIEWER owner) on an existing run.`, `# NOTE target write (audit) happens before the suggestion CAS; force a CAS failure.`, `# Freeze the patch state: retry without the patch succeeds and writes both rows.`, `# QUERY_DRAFT simplify: 2143-char valid AQL must not be rejected by suggestion limits.`, `# HUNT_HYPOTHESIS card with a 2100-char aqlDraft.query keeps its card.` — инварианты безопасности/атомарности/регрессий.
- Прежние комментарии и докстринги `service.py`, `copilot_routes.py` не тронуты.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| AST Python `84b2d2b` vs рабочее дерево, `service.py` (без docstring-узлов) | **exit 0**; `AST_EQ_no_docstrings=True`; полный AST отличается только удалённым докстрингом `_screen_query_text` |
| AST Python `84b2d2b` vs рабочее дерево, `test_m12_suggestions.py` (без docstring-узлов, минус удалённый dead-node `_session_context`) | **exit 0**; `AST_EQ=True` после исключения узла `_session_context`; комментарии AST не меняют |
| `git diff --check` | **exit 0** |
| `uv run --directory backend pytest -q tests/test_m12_suggestions.py tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` (с `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR` на `cyberjab_test`, head `0047`) | **exit 0** — `477 passed, 3 warnings in 50.67s` |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 206 source files` |
| `uv run --directory backend lint-imports` | **exit 0** — `Analyzed 206 files, 819 dependencies. Contracts: 2 kept, 0 broken.` |
| `git diff --exit-code 84b2d2b -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **exit 0** — generated не менялись |

## Примечания и риски

- Изменены только комментарии/один докстринг и удалён неиспользуемый тестовый helper; сигнатуры, маршруты, DTO, SQL/definer-вызовы, коды ошибок и проверки не менялись.
- Единственные AST-отличия: у `_screen_query_text` `__doc__` теперь `None`; удалён узел `_session_context` (0 ссылок). Риск регресса — минимальный: AST остального кода идентичен, 477 тестов зелёные.
- Полный гейт `scripts/test.ps1 -DbTests -E2E` не запускался: поведение не менялось.
