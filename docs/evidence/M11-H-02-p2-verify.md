# M11 H-02 — re-verify после закрытия review P2-1…P2-3

- **Вердикт:** **READY** (rework подтверждён независимыми пробами; код не правился).
- **Ветка:** `m11-02-0045`; проверяемый tip: `4d9933e3fe9fa489081da050852f7b637594e4bc` (`d23154e` fix + `4d9933e` evidence) поверх `2f223f5`.
- **Delta:** `git diff 2f223f5..4d9933e` — 6 файлов, `+262/−27`: `backend/alembic/versions/0045_harness_schema.py`, `backend/tests/test_0045_harness_schema.py`, `backend/tests/sql/0045_harness_{seed,probe,cleanup}.sql`, `docs/evidence/M11-H-02-p2.md`.
- **База:** `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронут; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0045`; `cyberjab_m5b_test` не использовался.
- **Дата:** 2026-12-23.

## 1. Статические инварианты

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `git diff --exit-code b52a1cc..4d9933e -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py` | **0** | пусто (замороженные файлы без diff) |
| S2 | `git diff --exit-code b52a1cc..4d9933e -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` | **0** | пусто (OpenAPI/`generated.ts` не менялись) |
| S3 | `rg -n 'HEAD_REVISION\s*=\s*"0044"\|EXPECTED_HEAD[^\n]*["'\'']0044["'\'']\|\?\?\s*["'\'']0044["'\'']\|_version\([^)]*\)\s*==\s*"0044"' backend/tests scripts .github/workflows` | **1** (0 совпадений) | активных head-pin `0044` нет |
| S4 | `rg -n -i 'qradar.*(post\|execute\|fetch)' backend/app apps/analyst-web/src` | **1** (0 совпадений) | в продовом коде нет QRadar post/execute/fetch |
| S5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S6 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 172 source files` |
| S7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| S8 | `git status --short` | **0** | рабочее дерево чистое до/после прогонов |

## 2. Полный гейт (реальный прогон)

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 `
  -RepoRoot <worktree cyberjab-m11-02> -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`)
- Prepare: `Running upgrade 0044 -> 0045`; `0045 (head)`; `M3 test database prepared at head 0045.` (повторно перед Playwright — тоже `0045 (head)`).
- SQL-пробы 0027–0045: **18/18 PASS**, включая новые кейсы 0045 (`0045 seed: rows and head are in place`; `ALL 0045 HARNESS CHECKS PASSED`; `0045 cleanup: synthetic fixtures removed`).
- pytest: `1149 passed, 1 warning in 564.08s (0:09:24)` (включая обновлённый `tests/test_0045_harness_schema.py` с новыми P2-кейсами).
- vitest: `Test Files 18 passed (18)`, `Tests 85 passed (85)`.
- Playwright: `15 passed (1.9m)`.
- Полный лог: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m11-h02-p2-gate.log`.

## 3. Независимые SQL/DB-пробы P2 (собственные скрипты Verifier)

Собственные seed/probe/cleanup в `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m11-h02-p2-verify\` (не скрипты Engineer); синтетическая семья UUID `00000000-0000-4000-8000-0000001a06*`: тенант A (два отчёта A1/A2 с одинаковым digest `a*64` и своими ревизиями, analyst + reviewer) и тенант B. Проба от `cyberjab_app` в транзакции с `ROLLBACK`.

| Шаг | Роль | Exit | Результат |
| --- | --- | --- | --- |
| `psql ... -v ON_ERROR_STOP=1 -f seed.sql` | `cyberjab_migrator` | **0** | `VERIFIER H02-P2 seed ready` |
| `psql ... -v ON_ERROR_STOP=1 -f probe.sql` | `cyberjab_app` | **0** | `ALL VERIFIER H02-P2 CHECKS PASSED` |

### P2-1 — `append_artifact` pin ревизии отчёта

- **Негатив:** отчёт A1 + ревизия **другого** отчёта A2 того же тенанта с тем же digest `a*64` → `insufficient_privilege` (SQLSTATE **42501**); чужая ревизия B1 → 42501. Строки не созданы.
- **Легальные сценарии целы:** свой отчёт A1 + своя ревизия A1 (digest `a*64`) проходит для `RUN_CONTEXT`, `INTEL_BRIEF`, `HUNT_PLAN`, `HYPOTHESIS_PROPOSAL`, `QUERY_DRAFT`, `HUNT_REPORT_DRAFT`; отдельно отчёт A2 + его собственная ревизия A2 с тем же digest `a*64` → проходит.

### P2-2 — `REQUEST_CHANGES` после финального решения

- **До финала:** `H1 REQUEST_CHANGES` на артефакте проходит (легальный сценарий).
- **После финала:** `H1 ACCEPT` → последующий `H1 REQUEST_CHANGES` → `serialization_failure` (**40001**); последующий `H1 REJECT` → 409-класс (`23505`/`40001`).
- Повторено на втором артефакте: `REQUEST_CHANGES` → `ACCEPT` → `REQUEST_CHANGES` → 40001; и на `H3`: `ACCEPT` → `REQUEST_CHANGES` → 40001.
- В проекции `authorized_gate_results` по run1 ровно **6** строк (G0 PASS + 2×H1 на h1 + 2×H1 на h2 + H3 ACCEPT) — отклонённые попытки не оставили строк.

### P2-3 — терминальный run

- **Легально в RUNNING:** `append_run_event` seq=2 и `append_gate_result` G0 PASS проходят.
- **Легально в WAITING_HUMAN:** после CAS `S0→S1→S2→WAITING_HUMAN` `append_run_event` seq=3 и `append_gate_result` G5 PASS проходят; `next_run_event_seq` = 4.
- **Терминальные статусы** `CANCELLED` (через `cancel_run`), `FAILED`, `NO_GO`, `COMPLETED` (через `cas_run_state`), а также `run1` после `cancel_run`: `append_run_event` → `check_violation` (SQLSTATE **23514**); `append_gate_result` → `check_violation` (**23514**) — 5 статусов × 2 функции = 10 отказов.
- `cancel_run` по-прежнему пишет `CANCELLED`-событие напрямую (seq=2 в проекции) — отмена работает.
- `append_artifact` на терминальном run отклоняется (`check_violation`, существующий guard цел).
- Несуществующий run: `append_run_event` и `append_gate_result` → `insufficient_privilege` (42501). Тенант B на run A → 42501 для обеих функций.

### 3.1. Downgrade / upgrade

| Шаг | Exit | Результат |
| --- | --- | --- |
| `PGOPTIONS='-c app.allow_m11_drop=true -c app.allow_m10_drop=true' uv run alembic downgrade 0044` | **0** | версия `0044`; `harness.runs` отсутствует; 2 UNIQUE-constraints = 0; `uq_report_revisions_id_digest` = 0; `hunting.insert_hunt_hypothesis_evidence` без substring-check (тело 0044) |
| `uv run alembic upgrade head` | **0** | версия `0045 (head)`; 4 таблицы harness; 14 definer-функций; substring-check восстановлен; 2 UNIQUE-constraints; `uq_report_revisions_id_digest` |

После проб: синтетические фикстуры Verifier удалены (0 строк по `verifier H02-P2%`), `harness.*` пуст, триггер `trg_intelligence_report_revisions_immutable` включён, версия БД `0045`; ownership-аудит `cyberjab_app` по 19 схемам = 0, прямых грантов на `harness.*` = 0.

## 4. Ограничения

- Живой P-4 (реальные QRadar-логи, Threadlinqs, LLM, PII-правила) не проверялся — вне scope H-02.
- Remote CI, push, merge, deploy не выполнялись; `main` и `origin/main` = `b52a1cc`, `cyberjab_m5b_test` не использовался.
- Код H-02 не правился; создан только этот evidence-файл (docs-коммит поверх `4d9933e`).
