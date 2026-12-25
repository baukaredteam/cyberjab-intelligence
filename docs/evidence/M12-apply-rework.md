# M12 H-05 — REWORK round 1: P1-1, P2-1, P3-1, P2-2

- **Дата:** 2026-12-25
- **Ветка:** `m12-05-apply` (история не переписана; поверх `8cddb28`)
- **База реворка:** `8cddb28` (`docs(M12-H-05): add independent verification evidence (BLOCKED: P1 HUNT_PLAN apply)`), код до реворка — `db878cf`
- **Коммит реворка:** `f793db8` `fix(M12-H-05): fix real HUNT_PLAN apply, create new revisions on unchanged body, align advanceKey`; коммит с этим evidence — HEAD.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-05`
- **main / m12-integration:** не изменялись (`main=f0d87f3`, `m12-integration=fbd841b`); merge/push в `main` не выполнялись.
- **Контракт:** `openapi.json` и `generated.ts` в реворке **не менялись** (`git diff --exit-code 8cddb28 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` → 0; повторные `export_openapi.py` + нормализация EOL и `generate:api` → `git diff --exit-code HEAD` → 0).

## Что исправлено

### P1-1 (blocker) — реальная карточка `HUNT_PLAN` из H-04 теперь применяется

- **Причина:** H-04 `_tool_surface_run_artifact` (`service.py`, ветка `HUNT_PLAN`) писал в `CopilotHuntPlanBody.parentArtifactId/parentArtifactDigest` ссылку `plan.hypothesisRef` (S2 `HYPOTHESIS_PROPOSAL`), тогда как `targetRef` указывает на S3 `HUNT_PLAN`, а адаптер требует parent = S3-артефакт.
- **Фикс (2 места):**
  - `backend/app/modules/copilot/service.py`: `parentArtifactId=artifact_id`, `parentArtifactDigest=artifact_digest` (S3-артефакт; `hypothesisRef` остаётся в `targetRef.hypothesisRef` и в `HuntPlan.hypothesisRef`).
  - `backend/app/modules/copilot/adapters.py`: `apply_hunt_plan` принимает каноническую форму (`parent = targetRef.artifactId/artifactDigest`) и, для уже сохранённых карточек старой H-04-формы, legacy-форму (`parent = targetRef.hypothesisRef`), проверив совпадение `hypothesisRef` с parent `HuntPlan`; `parent_artifact_id` новой ревизии всегда = S3 `target_artifact_id`.
- **Тесты:** `test_real_turn_surface_hunt_plan_and_simplify_aql_apply_e2e` (реальный turn `surface_run_artifact` → HTTP Apply → 200 `HARNESS_ARTIFACT`/S3/GO, новая `PROPOSED`-ревизия с `parent_artifact_id = S3`, старая строка не изменена, G3 GO, 2 события `ARTIFACT_APPENDED`+`GATE_RESULT`, повторный Apply → 409) и `test_hunt_plan_apply_accepts_legacy_h04_parent_shape` (legacy-форма карточки → 200, parent = S3).

### P2-1 — `QUERY_DRAFT` из `simplify_aql` больше не no-op: создаётся новая ревизия + G4

- **Причина:** при совпадающем теле `harness.append_artifact` идемпотентно возвращает id родителя (`created=False`), адаптер отдавал 200 без новой строки/gate/событий.
- **Решение:** «всегда новая ревизия» (вариант 1 из brief): если рассчитанный `digest` уже есть среди артефактов этого типа в run (в т.ч. совпадает с родителем), адаптер пересобирает тело как следующую ревизию с `reworkRound = parent.reworkRound + bump` (перебор `bump=1..32`, детерминированно до первого digest, которого нет в run). `reworkRound` не влияет на G3/G4 и является единственным изменяемым полем в unchanged-случае; тело/запрос/маппинг/остальные поля не выдумываются. Для изменённого тела `reworkRound` остаётся прежним. После `append` адаптер требует `created=True`; если строка не создана (гонка/исчерпание раундов) → `409 COPILOT_APPLY_TARGET_CONFLICT` (`revision_conflict`), suggestion остаётся `PROPOSED`, ноль побочных записей. Правило одинаково для `QUERY_DRAFT` и `HUNT_PLAN`.
- **Реальный сценарий:** `simplify_aql → Apply` → **200**, `resultRef.artifactId` ≠ `sourceArtifactId`, в `harness.artifacts` +1 строка (`PROPOSED`, `parent_artifact_id = sourceArtifactId`, `reworkRound = parent+1`), `harness.gate_results` +1 (`G4 PASS`), `harness.run_events` +2; старый артефакт не изменён. Повторный Apply → 409. Дубликат той же карточки (другой suggestion id, то же тело) получает следующий `bump` → отдельная ревизия; при исчерпании раундов — 409 без записей.
- **Тесты:** `test_real_turn_surface_hunt_plan_and_simplify_aql_apply_e2e` (реальный turn `simplify_aql` → Apply: 200, новая S4-ревизия, `reworkRound=1`, G4 PASS, +2 gate/события на оба Apply) и прежний `test_long_valid_aql_2143_and_2100_chars_produce_suggestions` (изменённый длинный AQL → новая S4-ревизия).

### P3-1 — `advanceKey` приведён к формуле Orchestrator

- `adapters._advance_key`: `sha256("explicit|copilot:{suggestion_id}")` (совпадает с `Orchestrator._advance_key(idempotency_key=f"copilot:{suggestion_id}")`, `orchestrator.py:709-723`). Тест в реальном E2E проверяет `advanceKey` обоих событий.

### P2-2 (advisory) — оценка и осознанные остатки

- **`PolicyGate`/бюджет/`TOOL_DECISION`:** Apply — это human-initiated endpoint решения по карточке, а не tool-call модель-чата; H-01 §5.2 задаёт для Apply порядок «lock → CAS → роль → существующий сервис → `apply_suggestion` → аудит `COPILOT_SUGGESTION_APPLIED`» без PolicyGate/бюджета. Аудит `COPILOT_SUGGESTION_APPLIED` (и `COPILOT_APPLY_DENIED` при отказе матрицы) пишется как в тикете; `COPILOT_TOOL_DECISION` — атрибут turn'а H-04, не Apply. `budget_spent`/`TOOL_DECISION` не меняются осознанно (принятый остаток, зафиксирован здесь).
- **Родитель не `SUPERSEDED`:** тикет H-05 требует «старая ревизия не изменена»; дубли `PROPOSED` в surface допускаются O-02 и уже приняты как осознанное решение. `harness.authorized_artifacts` и `surface_run_artifact` отдают родителя и новую ревизию; `latest_artifact` выбирает дочернюю. Изменений в замороженный `hunting/harness` не вносилось.
- **Card views не обновляются:** adapter не двигает run state и не вызывает private `_persist_card_views`/`hunting.insert_hunt_hypothesis`; S4_VIEW/H1-карточка обновится при штатном `advance` harness. Принятый остаток (H-01 §5.2 «только PROPOSED-ревизия», run state не переводится — задокументировано в `M12-apply.md`).
- **Новых записей в `memory.*`/`products.*`/`hunting.*`** нет; прежние инварианты не изменены.

## TDD RED → GREEN (фактические exit codes)

- **RED (новые тесты на коде `8cddb28`, production-файлы временно убраны через `git stash`):**
  `uv run --directory backend pytest -q tests/test_m12_suggestions.py -k "real_turn or legacy_h04"` → **exit 1**:
  `2 failed, 1 passed, 12 deselected, 1 warning in 4.61s` — `test_real_turn_surface_hunt_plan_and_simplify_aql_apply_e2e` падал на P1-1 (`409 body_target_mismatch`), `test_hunt_plan_apply_accepts_legacy_h04_parent_shape` — на legacy-форме; `test_real_turn_other_card_kinds_apply_end_to_end` проходил и до фикса.
- **GREEN (новые тесты на фиксе):** та же команда → **exit 0**: `3 passed, 12 deselected, 1 warning in 3.97s`.
- **GREEN (весь файл):** `pytest -q tests/test_m12_suggestions.py` → **exit 0**: `15 passed, 1 warning in 16.46s` (было 12, добавлено 3 теста).

## Проверки (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
|---|---|---|---|
| R1 | `pytest -q tests/test_m12_suggestions.py tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` (`cyberjab_test`, head `0047`) | **0** | `480 passed, 1 warning in 52.63s` (477 + 3 новых) |
| R2 | `pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.52s` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| R6 | `git diff --exit-code 8cddb28 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts`; повторные `export_openapi.py` (+LF) и `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code HEAD` | **0 / 0** | контракт и клиент не менялись; byte-stable |
| R7 | `git diff --exit-code f0d87f3 -- backend/app/modules/harness backend/app/modules/hunting backend/app/modules/customers/field_onboarding.py backend/app/modules/memory backend/app/modules/products backend/app/modules/relevance` | **0** | замороженные модули не тронуты |
| R8 | `git diff --exit-code fbd841b -- backend/alembic/versions/0043_agent_control.py 0044 0045 0046 0047` | **0** | миграции 0043–0047 не тронуты |
| R9 | запрещённые сетевые токены в `modules/copilot/*.py` + `copilot_routes.py` (`httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter`) | **0 матчей** | `FORBIDDEN_TOKEN_MATCHES=0`; `test_m12_core.py::test_copilot_modules_have_zero_forbidden_egress_tokens` в R1 прошёл; `socket_guard()` вокруг реальных Apply в новых тестах — без сети |
| R10 | Denylist: `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py backend/tests/test_m12_suggestions.py docs/evidence/M12-apply.md docs/evidence/M12-apply-rework.md` (`DENYLIST_FILE` из основного чекаута) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 22 text file(s)`; `terms_loaded=5`, `files_scanned=22`, `missing_targets=[]`, `total_hits=0` |

## Прогон реальных проб Verifier (`C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-verify\`)

| Проба | Exit | Результат |
|---|---:|---|
| `probe_integration.py` | **0** | `FAILURES []`: реальная H-04 `HUNT_PLAN`-карточка → 200 (parent = S3, G3 GO, новая ревизия), counterfactual → 200 (ещё одна ревизия), реальная `QUERY_DRAFT` из `simplify_aql` → 200 (новая S4-ревизия + G4 PASS); `artifacts 5→8`, `gates 0→3` |
| `probe_real_flows.py` (с `PYTHONIOENCODING=utf-8`) | **1** | `SUMMARY total=31 passed=30 failed=1`: **30/31 PASS**, включая `real_hunt_plan_apply` (200), `real_query_draft_apply_http_200` (200), `real_query_draft_apply_new_revision_and_gate` (arts 6→7, gates 1→2, новый artifactId). Единственный FAIL — `real_hunt_plan_discard_200_409_no_target_change`: проба ожидает `discard → 200 DISCARDED` **после успешного Apply той же карточки**, что противоречит CAS-контракту H-05 (после `APPLIED` Discard обязан быть 409 `COPILOT_SUGGESTION_CONFLICT`; проба была написана под старое поведение, когда Apply падал 409 и карточка оставалась `PROPOSED`). Факт: `discard=409, repeat=409`, артефакты 5→6 (одна новая ревизия от Apply), цель не менялась. Остальные 30 проверок реальных turn'ов (HUNT_HYPOTHESIS, REPORT_DRAFT, MEMORY_CANDIDATE, NOTE×3, FIELD_MAPPING, QUERY_DRAFT, self-review, replay 409, аудит) — PASS. Для re-verify пробу нужно поправить: после 200 Apply ожидать 409 на Discard (или Discard проверять на отдельной PROPOSED-карточке). |
| `probe_harness_semantics.py` | **1** | `SUMMARY total=10 passed=9 failed=1`: `adapter_advance_key_matches_orchestrator_explicit_key` теперь **PASS** (P3-1 исправлен); единственный FAIL — `adapter_advance_key_in_events_differs_from_orchestrator`, т.е. старая проверка «ключ адаптера ДОЛЖЕН отличаться от Orchestrator», которая прямо противоречит P3-1 и проверке №2 того же скрипта. Оба условия одновременно невыполнимы; Verifier нужно инвертировать/удалить устаревшую проверку при re-verify. Остальные 8 проверок PASS (`plan_apply_200`, payload keys, no TOOL_DECISION/budget, run state not advanced, parent+child PROPOSED, latest=child, gate details). |
| `probe_matrix.py` | **0** | `SUMMARY total=42 passed=42 failed=0` |
| `probe_p24_boundary.py` | **0** | `P24_BOUNDARY_PASS: query 4000 accepted, 4001 rejected; suggestion free text 2001 rejected` |

## Изменённые файлы реворка (`8cddb28..f793db8`)

- `backend/app/modules/copilot/adapters.py` — P1-1 legacy/canonical parent для `HUNT_PLAN`; P2-1 уникальная новая ревизия (`reworkRound` bump при digest-коллизии, `created` обязателен, иначе 409 без записей) для `HUNT_PLAN`/`QUERY_DRAFT`; P3-1 `advanceKey`.
- `backend/app/modules/copilot/service.py` — P1-1: `CopilotHuntPlanBody.parentArtifactId/Digest` = S3-артефакт.
- `backend/tests/test_m12_suggestions.py` — +3 E2E/legacy теста (15 в файле).
- `docs/evidence/M12-apply-rework.md` (new) — этот файл.

Контракт `openapi.json`/`generated.ts`, замороженные модули, миграции и UI (кроме `generated.ts`, который не менялся) — без изменений. Решений, требующих нового тикета/эскалации, нет; два FAIL в старых пробах Verifier — устаревшие ассерты под pre-fix поведение (описаны выше), а не дефекты кода.
