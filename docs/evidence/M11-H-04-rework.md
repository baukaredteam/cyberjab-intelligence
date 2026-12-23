# M11 H-04 — REWORK (round 1): budget boundary и межrun-дедуп

- **Ветка:** `m11-04-s0-s2`; **worktree:** `...\bfb7074c-...\baf4f68a-e9e0-4887-9308-ca2a15c9bc1c\cyberjab-m11-04`.
- **База:** `afa7e96` (`m11-integration`); rework-дельта: `57c1a40038392d0fd5b6bc220a4d1828532a2c7e` (`5a6524a..57c1a40`, код + тесты); docs-коммит — этот файл.
- **Ответ на:** `docs/evidence/M11-H-04-review.md` (BLOCK: P0=0, P1=2, P2=2, P3=3).
- **Изоляция:** `main (b52a1cc)`, `m11-integration (afa7e96)`, `m11-03-core`, `m11-p3-m10-mediums` не изменялись; push/merge не выполнялись.

## 1. P1-1 — STOP на входе в S1/S2 → FAILED/budget_stopped (исправлено)

- **Корень:** `StageBudgetStopped` из стартового `_authorize` в `_advance_s1`/`_advance_s2` не ловился; precheck в `advance` использовал `spent.maxToolCalls > budget.maxToolCalls`, пропуская равенство; `advance_run_route` не перехватывал `StageBudgetStopped` → HTTP 500 и откат транзакции с зависшим `RUNNING`.
- **Фикс (`orchestrator.py`):**
  - precheck до диспетчеризации стадий: `maxStages >=`; для S1/S2 `spent.maxToolCalls >= budget.maxToolCalls`; для S2 также `spent.maxTokens >= budget.maxTokens` или `spent.maxCost >= budget.maxCost`; при исчерпании → `_fail_run(... reason="budget_stopped", audit_action="HARNESS_RUN_BUDGET_STOPPED")`.
  - диспетчеризация S1/S2 обёрнута в единый `try/except StageBudgetStopped` → `_fail_run(... budget_stopped ...)`; внутренние частичные `try/except` в `_advance_s1`/`_advance_s2` убраны. Это покрывает STOP и на стартовом `_authorize`, и в середине стадии (`complete_hypothesis`/usage callback).
  - `_fail_run` пишет `STAGE_FAILED(reasonCode=budget_stopped)`, аудит `HARNESS_RUN_BUDGET_STOPPED` и CAS `RUNNING → FAILED` с сохранением `currentStage`; транзакция коммитится, HTTP отвечает `200`, повторный advance → `409 RUN_TERMINAL`.
- **HTTP-регрессии (`test_db_policy_stop_at_stage_entry_fails_run_cleanly_over_http`, `TestClient`):**

| Кейс бюджета | Точка STOP | HTTP | Итог run | `STAGE_FAILED(budget_stopped)` | аудит `HARNESS_RUN_BUDGET_STOPPED` | повторный advance |
|---|---|---|---|---|---|---|
| `maxToolCalls=0` | вход в S1 (precheck) | 200 | `FAILED:S1` | да | да | 409 |
| `maxToolCalls=2` | вход в S2 (precheck, ровно исчерпан) | 200 | `FAILED:S2` | да | да | 409 |
| `maxTokens=0` | вход в S2 (token/cost precheck) | 200 | `FAILED:S2` | да | да | 409 |
| `maxToolCalls=1` | середина S1 (`propose_intel_brief` → STOP) | 200 | `FAILED:S1` | да | да (+persisted `TOOL_DECISION STOP`) | 409 |

## 2. P1-2 — гонка межrun-дедупа (исправлено)

- **Корень:** per-run advisory-lock не сериализовал два run одного `(customer, report)`; оба S2 читали `existing_keys` до commit другого и оба получали `G2 PASS`.
- **Фикс (`run_service.py`, `orchestrator.py`):**
  - добавлен транзакционный advisory-lock `harness.dedup:<customer_id>:<report_id>` (`acquire_report_dedup_lock`), без DDL (`0045` не меняется).
  - **Порядок блокировок:** `advisory(run)` → `row FOR UPDATE` run → `advisory(report dedup)`. Report-lock берётся только после run-lock; другие пути (PolicyGate, stop_for_budget, S0/S1) report-lock не берут → цикла нет.
  - в `_advance_s2` после проверки `RunContext`/`INTEL_BRIEF` и до чтения `existing_keys`/сборки/записи берётся report-lock, затем читается снимок `existing_keys`; сборка батча и `G2` идут под этим локом до commit.
  - **Семантика дедупа (выбрана «дедуп без дублей»):** proposal-ключи `(customerId, reportId, techniqueId, contentDigest)`, уже существующие у клиента по этому отчёту, отбрасываются **до** записи артефакта. Если после фильтра в батче ничего не осталось, G2 возвращает `FAIL/EMPTY_HYPOTHESES` → repair ≤2 → `NO_GO/DONE`; если остались только новые гипотезы — G2 оценивает их и может дать `PASS`. Дубликаты внутри одного батча по-прежнему ловит G2 (`DUPLICATE_HYPOTHESIS`); снимок `existing_keys` в `evaluate_g2` также сохранён для defense-in-depth.
- **Тест (`test_db_parallel_s2_on_two_runs_dedups_with_report_lock_and_no_deadlock`):** два run одного клиента/отчёта (REPORT_REVISION и ANALYST_QUESTION с теми же report-пинами), S0/S1 пройдены, два S2 `advance` одновременно (2 сессии, `Barrier(2)`):
  - ровно один `G2 PASS/HYPOTHESIS_QUALITY_OK` → `RUNNING:S3`;
  - второй `G2 FAIL/EMPTY_HYPOTHESES` → `RUNNING:S2` (repair round 1), затем два repair-advance → `NO_GO/DONE`;
  - в БД все proposal-строки всех `HYPOTHESIS_PROPOSAL`-артефактов: число ключей `(techniqueId, contentDigest)` == числу уникальных (дублей нет), `G2 PASS` ровно 1, `pg_locks(advisory)=0`, потоков-зависаний/ошибок нет.
  - RED до фикса на этом тесте: оба run `RUNNING:S3`, оба `PASS/HYPOTHESIS_QUALITY_OK` (гонка Reviewer'а воспроизведена).
- **Существующий межrun-тест** переименован в `test_db_cross_run_duplicate_hypothesis_is_deduplicated`: второй последовательный run получает `FAIL/EMPTY_HYPOTHESES`, его батч-артефакт пуст (`proposals == []`), дублей ключей нет.

## 3. Advisory P2/P3

- **P2-1 (частично, остальное отложено):** `_existing_hypothesis_keys` теперь одним запросом читает `id, current_stage` из `harness.authorized_runs`, пропускает текущий run и run'ы на `S0/S1` (там S2-артефакта быть не может), фильтрует proposal'ы по `reportId`. Полный индексный dedup-стол/индекс `(customer_id, report_id, technique_id, content_digest)` требует миграции `0046` — `0045` заморожен; отложено до H-07 (владелец head `0046`). До этого S2 одного отчёта сериализованы report-lock, корректность не зависит от числа run.
- **P2-2 (отложено в H-05, зафиксировано):** в H-04 нет production-маршрутов H1–H3/decision, к которым применим `assert_not_self_review`; `advance` — не review-решение (аналитик продвигает свой run). Остаются helper `assert_not_self_review` + DB-дефинер `append_gate_result` (self-review → `42501`). Подключение к H1/H2/H3-маршрутам и HTTP-тест 403 — обязательный пункт H-05. Формулировка «self-review → 403 подтверждён HTTP» для H-04 не заявляется.
- **P3-1 (исправлено):** `evaluate_g1(..., accepted_admiralty=...)` проверяет `admiraltyProposal.confidence <= weakest accepted` (`ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST`); `evaluate_g2(..., report_id=..., allowed_techniques=...)` проверяет `proposal.reportId`, `proposal.reportRevisionId/reportDigest` (`REPORT_PIN_MISMATCH`) и `techniqueId ∈ brief.techniques` (`TECHNIQUE_NOT_IN_BRIEF`). Оркестратор передаёт эти параметры. Тесты: `test_g1_rejects_admiralty_above_accepted_weakest`, `test_g2_rejects_proposal_outside_pinned_report_and_brief`.
- **P3-2 (исправлена только документация):** `evaluate_g1` в H-04 возвращает `PASS/FAIL` (без `NEEDS_CONTEXT`); переход `G1 NEEDS_CONTEXT → WAITING_HUMAN/S1` в `registry.py` остаётся зарезервированным и в H-04 не эмитится. Утверждение из `M11-S0-S2.md` §1 про G1 `NEEDS_CONTEXT` считать недействующим.
- **P3-3 (исправлено):** replay S0 с явным `idempotencyKey`, но без `artifact`, при наличии в prior `RUN_CONTEXT`-артефакта теперь отклоняется `409 IDEMPOTENCY_KEY_REUSED`; легитимный replay S1/S2 без артефакта и replay S0 с телом работают. Тест: `test_db_replay_s0_without_artifact_is_rejected`.

## 4. TDD RED → GREEN

1. **RED на `5a6524a`:** добавлены 5 регрессионных тестов; `uv run --directory backend pytest -q tests/test_m11_s0_s2.py -k "outside_pinned_report or admiralty_above_accepted or policy_stop_at_stage_entry or parallel_s2_on_two_runs or replay_s0_without"` → **exit 1, 5 failed** (TypeError на новых kwargs G1/G2; HTTP-кейсы бюджета; оба параллельных S2 `PASS/HYPOTHESIS_QUALITY_OK`; replay 200 вместо 409).
2. **GREEN:** `uv run --directory backend pytest -q tests/test_m11_s0_s2.py` → **exit 0, 26 passed, 1 warning**.
3. **Targeted + регрессии (последовательно, один pytest на `cyberjab_test @ 0045`):**

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'

uv run --directory backend pytest -q tests/test_m11_s0_s2.py tests/test_m11_core.py tests/test_0045_harness_schema.py tests/test_m10_hunt_card.py tests/test_m8d_cloud_model_adapter.py tests/test_m9_egress.py
# 175 passed, 1 warning in 34.79s — exit 0

uv run --directory backend ruff check .
# All checks passed! — exit 0

uv run --directory backend mypy app
# Success: no issues found in 187 source files — exit 0

uv run --directory backend lint-imports
# Contracts: 2 kept, 0 broken. — exit 0

git diff --exit-code afa7e96 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/alembic/versions/0045_harness_schema.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts
# exit 0

$env:DENYLIST_FILE='...\cyberjab-intelligence\.denylist-terms'
node scripts/denylist-scan.mjs --require-all backend/app/modules/harness backend/tests/test_m11_s0_s2.py
# DENYLIST PASS: 0 hits; 5 term(s) across 15 text file(s). — exit 0
```

- **DB после прогонов:** `harness.runs=0, artifacts=0, run_events=0, gate_results=0, h04_orgs=0, alembic_version=0045, pg_locks(advisory)=0`.
- **Не запускалось:** полный `scripts/test.ps1 -DbTests -E2E` — передаётся Verifier.

## 5. Итог и отложенное

- P1-1 и P1-2 закрыты с HTTP/DB-регрессиями; P3-1 и P3-3 исправлены; P3-2 отражено в документации.
- Отложено: P2-1 полный индексный dedup-стол/индекс — H-07 (`0046`, `0045` заморожен); P2-2 проводка `assert_not_self_review` в H1–H3 production-маршруты и HTTP 403 — H-05; S3–S4, `HuntPlan`, реальный AQL и `hunting.*` — H-05+; проводка облачного адаптера с per-call `vault://` ключом в HTTP — H-05/H-08.
