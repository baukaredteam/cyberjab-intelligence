# M11 H-03 — REWORK 2 (round 3): транзакционная сериализация бюджета PolicyGate + P2

- **База rework:** `m11-03-core @ a7aabab` (re-review verdict BLOCK; код `3cf28fd`, `m11-integration` уже `57b8445`, не мержился/не ребейзился).
- **Коммит исправлений:** `3b5b18cd2f9b8e7d8a3249af9b20e35b7c15eeae` — `fix(M11-H-03): serialize PolicyGate budget with transaction lock and close P2s`.
- **Ветка / worktree:** `m11-03-core` / `cyberjab-m11-03`; `main = b52a1cc` и `m11-integration = 57b8445` не тронуты; push/merge не выполнялись.

## P1 — гонка бюджета в `PolicyGate.authorize` закрыта

- **Фикс (`policy_gate.py`):** после проверки tenant/customer scope, до чтения `authorized_run`/событий и до расчёта бюджета берётся транзакционная advisory-блокировка на `(customer_id, run_id)`:
  `SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))` с `key = "harness.policy:<customer_id>:<run_id>"`. Блокировка удерживается до commit/rollback транзакции запроса; решение, `TOOL_DECISION` event и `governance.audit_events` пишутся в той же транзакции. Без DDL/новой миграции, `0045` не менялся; мёртвых/недостижимых путей нет.
- **Тест (`test_p1_budget_race_is_serialized_by_transaction_lock`):** run `maxToolCalls=1`, 8 реальных потоков/сессий с barrier одновременно вызывают `authorize`: ровно **1 `ALLOW/ALLOWED` + 7 `STOP/budget_stopped`**; в БД 8 `TOOL_DECISION` (1 ALLOW + 7 STOP), 8 аудитов (1 ALLOW), `budgetSpent.maxToolCalls == 1`.
- **Тест (`test_p1_denies_do_not_consume_budget_and_rollback_releases_lock`):** `INVALID_ARG_DIGEST` и `UNKNOWN_ACTOR_KIND` не списывают бюджет; после них ALLOW ещё доступен; отменённый run → `DENY/RUN_TERMINAL` audit-only; незакоммиченный ALLOW удерживает блокировку, `rollback` её освобождает (ожидающий поток успешно получает `ALLOW`), событие откатившегося ALLOW в БД отсутствует; canary не попадает в события/аудит.

## P2 — закрыто в этом заходе

- **P2-1 (`relevance.factors`):** `orchestrator._factor_codes` строит канонические коды из `gate_out.factors` (`"<factor>:<state>"`, sorted unique); `_verify_g0_authority` и `gates.evaluate_g0` сравнивают `outcome`, `ruleVersion` и `factors` с клиентскими; несовпадение → 409 `RELEVANCE_MISMATCH` до `append_artifact`/G0. В `G0 details` пишутся только серверные `factors`. Тест `test_p2_1_relevance_factors_are_server_authoritative`: `totally-fake-factor` → 409 + аудит; честный `UNKNOWN` → 200, сохранённые `factors` = `["geography:MATCH","platform:UNKNOWN","sector:MATCH","siem_inventory:UNKNOWN"]`, fake отсутствует.
- **P2-2 (`ANALYST_QUESTION`/`PRIOR_OUTCOME` без report-пина):** `_verify_g0_authority` допускает все три report-пина `None` для не-`REPORT_REVISION` триггеров: relevance детерминированно считается по пустым фактам отчёта → `UNKNOWN` → `NEEDS_CONTEXT` (без 409 `REPORT_PIN_REQUIRED`); при наличии пинов проверка `authorized_latest_report` сохраняется (чужие пины по-прежнему 403). Тест `test_p2_2_analyst_question_without_report_pin_is_allowed`: 200, `WAITING_HUMAN/S0`, `NEEDS_CONTEXT/RELEVANCE_UNKNOWN`, `reportId=None`, факторы `geography/platform/sector/siem_inventory:UNKNOWN`.
- **P2-3 (`actor_kind='ROOT'`):** `_record` пишет `TOOL_DECISION` только если `actor_kind in _ACTOR_KINDS`; невалидный `actor_kind` → audit-only `DENY/UNKNOWN_ACTOR_KIND`, без попытки записи события и без подмены на `RUN_TERMINAL`. Тест `test_p2_3_invalid_actor_kind_keeps_unknown_actor_kind_reason`.
- **P2-4 (ранний `SELECT ... FOR UPDATE` в `advance`):** `Orchestrator._lock_run` вызывает существующий definer `harness.next_run_event_seq(customer, run)` (внутри `SELECT ... FROM harness.runs ... FOR UPDATE`) после проверки существования run и до повторного чтения run/событий/решений; блокировка держится до commit. Тесты: `test_p2_4_advance_takes_run_lock_before_reading_events` (порядок SQL: `next_run_event_seq` раньше `authorized_run_events`); `test_p2_4_parallel_advance_serializes_and_creates_single_gate` (2 потока: один `S1`, второй 409 `STALE_RUN_REVISION`; в БД 1 артефакт, 1 gate_result, 3 события).

## TDD RED → GREEN

- **RED (на `a7aabab`, detached worktree, новые тесты без фиксов):** каждый из `test_p1_budget_race_is_serialized_by_transaction_lock`, `test_p1_denies_do_not_consume_budget_and_rollback_releases_lock`, `test_p2_1_relevance_factors_are_server_authoritative`, `test_p2_2_analyst_question_without_report_pin_is_allowed`, `test_p2_3_invalid_actor_kind_keeps_unknown_actor_kind_reason`, `test_p2_4_advance_takes_run_lock_before_reading_events` → exit **1** (FAILED).
- **GREEN:** `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` → exit **0**, `42 passed, 1 warning in 22.46s` (29 H-03 + 13 H-02).

## Гейты (exit codes и вывод)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` (disposable `cyberjab_test @ 0045`) | **0** | `42 passed, 1 warning in 22.46s` |
| G2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m10_ui_contract.py tests/test_m6r4d_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_m9_06_wiring.py` | **0** | `41 passed, 1 warning in 11.71s` |
| G3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 181 source files` |
| G5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G6 | `export_openapi.py` → **0**; `pnpm --dir apps/analyst-web generate:api` → **0**; `git diff --exit-code a7aabab -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | схема не менялась (diff **0**), rework только внутренняя логика harness |
| G7 | `git diff --exit-code 1074973 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/alembic/versions/0045_harness_schema.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py` | **0** | замороженные файлы и `0045` без diff |
| G8 | `psql "$MIGRATOR_URL" -Atc "SELECT harness counts, version"` | — | `0|0|0|0|0045`; `git status --short` чист после коммитов; `main=b52a1cc`, `m11-integration=57b8445`, `HEAD=3b5b18c` |

## Rollback

- `git revert 3b5b18c` (+ коммита evidence) в `m11-03-core`; миграций и изменений контракта нет; `main`/`m11-integration` не тронуты.

## Что не проверялось / отложено

- Полный E2E-гейт (`scripts/test.ps1 -DbTests -E2E`), CLEAN/Verifier/Reviewer, remote CI не запускались (по указанию CoS; E2E перезапустит Verifier).
- Живые LLM/Threadlinqs/QRadar/Vault не вызывались; сетевых/LLM-вызовов в harness-коде нет.
- Ранее зафиксированные отложенные хвосты без изменений: H3 `REQUEST_CHANGES → S7` (H-07 + аддитивная миграция `cas_run_state`), token/cost-бюджет и вызов `PolicyGate` стадиями S1–S7 (H-04), bounded-пагинация `timeline` (H-04/H-08).
