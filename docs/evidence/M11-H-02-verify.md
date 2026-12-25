# M11 H-02 — независимая VERIFY: `0045_harness_schema` + head-pins

- **Вердикт:** **READY** (код не правился; все проверки — реальные прогоны с exit codes).
- **Ветка:** `m11-02-0045`; проверяемый SHA: `a3146328a8264cd2dacc4596e8c04675a2c5e5e4` (CLEAN поверх `549a5c3`; коммиты `7167334` → `549a5c3` → `a314632`).
- **База:** `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронут; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0045`; `cyberjab_m5b_test` не использовался.
- **Дата:** 2026-12-23.

## 1. Статические инварианты

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `git diff --exit-code b52a1cc..a314632 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py` | **0** | пусто (замороженные файлы без diff) |
| S2 | `git diff --exit-code b52a1cc..a314632 -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` | **0** | пусто (OpenAPI/`generated.ts` не менялись) |
| S3 | `rg -n 'HEAD_REVISION\s*=\s*"0044"\|EXPECTED_HEAD[^\n]*["'\'']0044["'\'']\|\?\?\s*["'\'']0044["'\'']\|_version\([^)]*\)\s*==\s*"0044"' backend/tests scripts .github/workflows` | **1** (0 совпадений) | активных head-pin `0044` нет |
| S4 | `rg -n -i 'qradar.*(post\|execute\|fetch)' backend/app apps/analyst-web/src` | **1** (0 совпадений) | в продовом коде нет QRadar post/execute/fetch |
| S5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S6 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 172 source files` |
| S7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| S8 | `uv run --directory backend python -c "from app.core.db import APPLICATION_SCHEMAS; ..."` | **0** | 19 схем, все уникальны, `harness` входит; `SCHEMAS_OK` |
| S9 | `uv run --directory backend pytest --collect-only -q tests/test_0045_harness_schema.py` | **0** | `13 tests collected` |
| S10 | `git status --short` | **0** | рабочее дерево чистое до/после прогонов |

Примечание к S4: совпадения по `rg -i 'qradar.*(post|execute|fetch)'` без фильтра есть только в `docs/evidence/M10-0044.md` (историческое evidence) и в `backend/tests/test_m10_sigma_aql.py:570` (сам regex denylist-теста) — в `backend/app` и `apps/analyst-web/src` их 0.

## 2. Полный гейт (реальный прогон)

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 `
  -RepoRoot <worktree cyberjab-m11-02> -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`)
- Prepare: `Running upgrade 0044 -> 0045`; `0045 (head)`; `M3 test database prepared at head 0045.` (повторно перед Playwright — тоже `0045 (head)`).
- SQL-пробы 0027–0045: **все PASS**, включая новые `0045_harness_{seed,probe,cleanup}.sql` (`0045 seed: rows and head are in place`; `ALL 0045 HARNESS CHECKS PASSED`; `0045 cleanup: synthetic fixtures removed`). Полный список: 0027 assessment, 0027 review policy, 0028, 0029, 0030, 0031, 0032, 0033, 0034, 0035, 0036, 0037, 0040, 0041, 0042, 0043, 0044, 0045 — 18/18 PASS.
- pytest: `1149 passed, 1 warning in 550.02s (0:09:10)` (включая `tests/test_0045_harness_schema.py`, 13 тестов).
- vitest: `Test Files 18 passed (18)`, `Tests 85 passed (85)`.
- Playwright: `15 passed (1.9m)`.
- Полный лог: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m11-h02-gate.log`.

## 3. Независимые SQL/DB-пробы (собственные скрипты Verifier)

Собственные seed/probe/fk-trigger/cleanup-скрипты (не скрипты Engineer) в `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m11-h02-verify\`; синтетическая семья UUID `00000000-0000-4000-8000-0000001a05*`, два тенанта A/B, два пользователя A (analyst/reviewer) и один B. Все функциональные пробы — от `cyberjab_app` в транзакции с `ROLLBACK`; FK/триггерные — от `cyberjab_migrator` в транзакции с `ROLLBACK`.

| Шаг | Роль | Exit | Результат |
| --- | --- | --- | --- |
| `psql ... -v ON_ERROR_STOP=1 -f seed.sql` | `cyberjab_migrator` | **0** | `VERIFIER H02 seed ready` |
| `psql ... -v ON_ERROR_STOP=1 -f probe.sql` | `cyberjab_app` | **0** | `ALL VERIFIER H02 APP CHECKS PASSED` |
| `psql ... -v ON_ERROR_STOP=1 -f fk_triggers.sql` | `cyberjab_migrator` | **0** | `ALL VERIFIER H02 FK/TRIGGER CHECKS PASSED` |

### 3.1. Метаданные (V1, от `cyberjab_app`)

- 4 таблицы `harness.{runs,run_events,artifacts,gate_results}` существуют; `relrowsecurity=true` и `relforcerowsecurity=true` у всех 4 (4/4).
- `harness.execution_approvals` отсутствует (`to_regclass` IS NULL).
- Политики: ровно 4 в схеме `harness`, все `roles={cyberjab_migrator}`, `cmd=ALL`, `USING(true) WITH CHECK(true)`; политик на `cyberjab_app`/`public` — 0.
- Прямые привилегии `cyberjab_app` на 4 таблицах: `has_table_privilege` по SELECT/INSERT/UPDATE/DELETE/TRUNCATE — все false; `aclexplode(relacl)` с grantee `PUBLIC` (0) или `cyberjab_app` — 0 записей. `information_schema.role_table_grants` по схеме `harness` — **0** строк.
- Definer-функции: ровно 14 `prosecdef=true` и `proconfig @> ARRAY['search_path=pg_catalog']` (6 проекций + 8 записей/CAS); других `SECURITY DEFINER` в `harness` нет.
- Guard-функции: `guard_run_mutation()`, `guard_artifact_mutation()` — `prosecdef=false`, `search_path=pg_catalog`; всего `guard_*` — 2.
- Триггеры: 4 (`trg_harness_runs_guard`, `trg_harness_artifacts_guard`, `trg_harness_run_events_immutable`, `trg_harness_gate_results_immutable`).
- `uq_profile_revisions_customer_id`, `uq_inventory_revisions_customer_id` — UNIQUE-constraints есть; `intelligence.uq_report_revisions_id_digest` — unique, valid, колонки ровно `(id, content_digest)`.
- Ownership-аудит `cyberjab_app` по 19 схемам: relations **0**, functions **0**, schemas **0**.

### 3.2. Функциональные пробы (V2, от `cyberjab_app`)

- `create_run`: создаёт run (`created=true`); повтор с тем же `idempotency_key` и другим `id` возвращает тот же `run_id` с `created=false`; `authorized_runs` = 1 строка.
- `next_run_event_seq`: после `RUN_CREATED` → 2; после события seq=2 → 3. Не-gapless seq=3 при ожидаемом 2 → `check_violation`; запрещённый ключ `token` в payload → `check_violation`.
- `append_artifact`: дедуп по `(run_id, artifact_type, digest)` возвращает исходный `artifact_id`, второй строки нет; дочерний артефакт с `parent_artifact_id` принят; собственные проекции: run=1, events=2, artifacts=5, artifact=1, gate_results=1.
- `append_gate_result` G0 PASS: строка создана и зеркалирована в `governance.audit_events` (`action='HARNESS_GATE_RESULT'`, 1 строка).
- `cas_run_state`: stale/повторный `revision_id` → `serialization_failure` (40001); валидный переход S0→S1 ротирует `revision_id`.
- `cas_artifact_status`: stale `revision_id` → 40001; `PROPOSED→ACCEPTED` → `ACCEPTED→SUPERSEDED` (при наличии child) OK; `PROPOSED→REJECTED` OK; `PROPOSED→SUPERSEDED` OK; `REJECTED→ACCEPTED` → `check_violation`.
- Human gate: self-review (author = decider) → `insufficient_privilege` (42501); REVIEWER `ACCEPT` с `expectedArtifactDigest` → OK; повтор финального решения (`REJECT`) → SQLSTATE 409-класса (`23505`/`40001`; зафиксирован `serialization_failure`).
- `cancel_run`: `CANCELLED/DONE`, новый `revision_id`, gapless событие `CANCELLED` seq=3; повторный cancel терминального run → `check_violation`.
- Прямой DML от `cyberjab_app` на всех 4 таблицах (UPDATE/DELETE `runs`, `run_events`, `gate_results`, `artifacts`) → `insufficient_privilege` (42501).
- Tenant B: все 6 definer-проекций возвращают **0 строк** для данных A — как с `p_customer_ids=[A]`, так и с `[B]` при сессии B (12 проверок). Все 8 definer-записей/CAS от B на tenant A → `insufficient_privilege` (42501); `cas_run_state` с customer B на run A → 42501.
- P3-01 `hunting.insert_hunt_hypothesis_evidence`: поддельная цитата с `p_verified=true` → `check_violation`; case-changed, whitespace-padded, пустая/пробельная цитаты → `check_violation`; чужая ревизия B → `insufficient_privilege`; после отказов в проекции 0 строк; легальная точная подстрока → сохранена и спроецирована (`verified=true`, 1 строка); `verified=false`/`NULL` с поддельной цитатой сохраняются, но в проекцию не попадают (итог 1 verified-строка).

### 3.3. Композитные FK, append-only и CAS-флаги (V3, от `cyberjab_migrator`)

- 9 негативных FK-проб, все отвергнуты `foreign_key_violation` (23503):
  1. `run_events` tenant B → run A; 2. `artifacts` tenant B → run A; 3. `artifacts` A → `profile_revision_id` B; 4. `artifacts` A → `inventory_revision_id` B; 5. `artifacts` с парой `(report_revision_id A, report_digest B)`; 6. `run_events` A → artifact B; 7. `run_events` → artifact другого run того же tenant; 8. `gate_results` tenant B → run A; 9. `gate_results` → artifact другого run.
- `run_events`: UPDATE/DELETE → `insufficient_privilege` (42501, `app.forbid_mutation()`); `gate_results`: UPDATE/DELETE → 42501.
- `runs`: прямой UPDATE/DELETE без флага → 42501; с `app.harness_run_cas=true` изменение неизменяемой колонки `budget` → 42501, а `status/updated_at` применяется (1 строка); после сброса флага DELETE снова 42501.
- `artifacts`: прямой UPDATE/DELETE без флага → 42501; с `app.harness_artifact_cas=true` UPDATE `body` → 42501 и UPDATE `digest` → 42501; UPDATE `status/revision_id/updated_at` применяется (1 строка, `body`/`digest` нетронуты); после сброса флага DELETE → 42501.

### 3.4. Downgrade guard (реальный `alembic`)

| Шаг | Exit | Результат |
| --- | --- | --- |
| seed строки в `harness.runs` (1 строка) | **0** | `harness_runs_before_downgrade = 1` |
| `uv run alembic downgrade 0044` (без waiver, `PGOPTIONS` снят) | **1** | `RaiseException: 0045 downgrade drops the M11 harness objects; set app.allow_m11_drop=true with an owner waiver`; версия осталась `0045`, `harness.runs` существует (1 строка) |
| `PGOPTIONS='-c app.allow_m11_drop=true -c app.allow_m10_drop=true' uv run alembic downgrade 0044` | **0** | версия `0044`; `harness.runs` отсутствует; 2 UNIQUE-constraints = 0; `uq_report_revisions_id_digest` = 0; `hunting.insert_hunt_hypothesis_evidence` восстановлена к телу 0044 (substring-check отсутствует) |
| `uv run alembic upgrade head` | **0** | версия `0045 (head)`; 4 таблицы harness; 14 definer-функций; substring-check в `hunting.insert_hunt_hypothesis_evidence` восстановлен; 2 UNIQUE-constraints; `uq_report_revisions_id_digest` |

После проб: synthetic-фикстуры Verifier удалены (0 строк по `verifier H02%`), триггеры append-only включены (`tgenabled='O'`, 3/3), версия БД `0045`, harness-таблицы пусты. (Строки `profile_revisions`/`inventory_revisions`/`report_revisions` append-only, поэтому при уборке собственных фикстур триггеры временно отключались в одной транзакции и сразу включены обратно; схема не менялась.)

## 4. Ограничения

- Живой P-4 (реальные QRadar-логи, Threadlinqs, LLM, PII-правила) **не проверялся** — вне scope H-02 и P-4.
- Remote CI, push, merge, deploy не выполнялись; `main`, `origin/main`, `m11-p3-m10-mediums` не тронуты.
- Код H-02 не правился; создан только этот evidence-файл (docs-коммит поверх `a314632`).
- Повторный полный гейт Engineer (падение Playwright на 4 спеках в первой попытке, G6 в `M11-0045.md`) не воспроизвёлся: независимый прогон `scripts/test.ps1 -DbTests -E2E` прошёл с первой попытки, `15 passed`, exit 0.
