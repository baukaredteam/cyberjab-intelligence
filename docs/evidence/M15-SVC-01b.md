# M15-SVC-01b — Синхронизация head-pin'ов `0049 → 0050` в тестах и SQL-seed'ах

- **Тикет:** `M15-tickets.md` §2A «M15-SVC-01b» (выделен из `M15-SVC-01` 2026-01-01 по образцу `M15-01b`).
- **Ветка / worktree:** `m15-multiagent`, `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m15-multiagent`; база — tip `e3b7eca` (merge M15-04 + M15-04a + M15-SVC-01 + M15-03, head миграций `0050`). `main = 4f02d38` не тронут; push/merge не выполнялись.
- **БД:** disposable `cyberjab_test`, head `0050`, seeded через `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0050`).
- **Дата:** 2026-01-02 (America/Los_Angeles).
- **Итог:** механическая замена head-pin'ов `0049 → 0050`; логика тестов/сидов, `0001–0049`, прод-код и frozen v2 не изменены. Закрыт открытый пункт `M15-SVC-01` §6 (head-pin + пробы `0050` в `scripts/test.ps1`).

## 1. Объём (63 файла, +121/−107)

| Группа | Кол-во | Что заменено |
| --- | ---: | --- |
| `backend/tests/test_*.py` | 51 | `HEAD_REVISION = "0049" → "0050"` (50 файлов) + точечный `_version(migrator) != "0049"` в `test_m11_runtime_probes.py`; литералы `== "0049"` (`test_m6r4a_declaration`, `test_m7a_feed`, `test_m8a_egress_policy`); сообщения `"0049 must be the head"` (6 файлов); докстринги «head pin to 0049» / «at head 0049» (3 файла); seed-list-ассерты и gate/ci/prepare-ассерты в `test_0044…0048` |
| `backend/tests/sql/*.sql` | 9 | 7 forward-compatible seed'ов `0042–0048` (`IN (…, '0049') → IN (…, '0049', '0050')`) + строгий `<> '0049'` в `0049_multiagent_seed.sql` и `0049_multiagent_cleanup.sql` → `NOT IN ('0049', '0050')` |
| `scripts/`, `.github/` | 3 | `test.ps1` (`EXPECTED_HEAD` ×2, комментарий `0027-0049→0027-0050`, +3 строки проб `0050_sync_*`), `m3-e2e-prepare.mjs` (default `0049→0050` + комментарии), `ci.yml` (`EXPECTED_HEAD`) |

**Уточнение vs образец M15-01b («7 SQL-seed'ов»):** в M15-01b новейшим был seed `0049` (создан в том же тикете `M15-01` на head `0049`) — его не трогали. Здесь seed/cleanup `0049` стали «старыми» и на head `0050` падали (`<> '0049'`), поэтому их head-pin расширен до `NOT IN ('0049', '0050')` — тот же приём, что и у forward-compatible списков `0042–0048`. Пробник `0049_multiagent_probe.sql` head-pin не содержит — не изменён.

**Отклонение от «только константы» (форматирование, без логики):** расширение seed-list-ассерта `seed_0042` до 10 элементов перевело 5 строк `test_0044…0048` за `E501` (101 > 100) → ассерт обёрнут в скобки (`assert (` … `)`); сама проверка идентична. Это следствие расширения пина, логика теста не изменена.

## 2. TDD: RED → GREEN

| Шаг | Команда | Exit | Результат |
| --- | --- | ---: | --- |
| RED (тесты) | `pytest -q tests/test_0025_budget_grant.py tests/test_m9_06_pooled.py tests/test_0048_intel_notification.py::test_sql_seed_head_pins_accept_0048_and_gate_lists_the_new_probes tests/test_m15_model_gateway.py` (head `0050`, пины `0049`) | **1** | `3 failed, 71 passed, 5 errors` — `AssertionError: assert '0050' == '0049'` / `"0049 must be the head"` |
| RED (SQL) | `psql $MIGRATOR_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0049_multiagent_seed.sql` (head `0050`) | **3** | `ERROR: 0049 seed: fixtures or head are missing` |
| GREEN (пины) | тот же targeted-прогон | **0** | `79 passed, 1 warning` |
| GREEN (полный) | `uv run --directory backend pytest -q --tb=short` на seeded БД `0050` | **0** | `2843 passed, 2 warnings in 996.78s (0:16:36)` |

## 3. Верификация (реальные exit codes)

| # | Команда | Exit | Output / counts |
| --- | --- | ---: | --- |
| 1 | `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0050`: reset → base → 0050 → seed → fixtures → relevance) | **0** | `M3 test database prepared at head 0050.` |
| 2 | **полный** `uv run --directory backend pytest -q --tb=short` (`TEST_DATABASE_URL(_MIGRATOR)=…cyberjab_test`) | **0** | **`2843 passed, 2 warnings in 996.78s (0:16:36)`** (0 failed / 0 errors / 0 skipped; 2 `StarletteDeprecationWarning` / `UnsupportedFieldAttributeWarning`) |
| 3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 239 source files` |
| 5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| 6 | `uv run --directory backend alembic current` | **0** | `0050 (head)` |
| 7 | Полный SQL-гейт: все **69** шагов `$sqlSteps` из `scripts/test.ps1` (0027…0050: seed → probe → cleanup, `psql -v ON_ERROR_STOP=1`) | **0** | `69/69 passed, failures=0` (в т.ч. seed'ы `0042–0048` с расширенным списком, `0049` seed/cleanup, пробы `0050_sync_*`) |
| 8 | `git diff --stat b659fe1 -- "backend/alembic/versions/0001..0049*"` | **0** | пусто (пути-паттерн совпадает с 0 файлов; отдельно `git diff b659fe1 -- 0001..0048` — пусто, миграции не тронуты) |
| 9 | `git diff --stat e3b7eca -- backend/app backend/alembic backend/contracts contracts` | **0** | пусто — прод-код, миграции, контракты не изменены |
| 10 | `git diff --name-status e3b7eca` | **0** | 63 файла: 51 `backend/tests/test_*.py`, 9 `backend/tests/sql/*.sql`, `scripts/test.ps1`, `scripts/m3-e2e-prepare.mjs`, `.github/workflows/ci.yml` |
| 11 | grep `+`/`−` строк diff | **0** | каждая удалённая строка несёт `0049`; добавленные строки — только `0049→0050` пины, 5 обёрток `assert (`, комментарий `m3-e2e-prepare.mjs` и запятая в списке проб `test.ps1`; иной логики нет |
| 12 | targeted по 5 изменённым seed-list-тестам (`test_0044…0048`) | **0** | `54 passed, 1 warning in 43.02s` |

## 4. Покрытие AC

| AC | Доказательство |
| --- | --- |
| 1 (`0001–0049` и прод-код diff 0) | Верификация #8, #9 |
| 2 (полный backend-набор ≥1269 passed, 0 failed) | Верификация #2: **2843 passed, 0 failed** |
| 3 (ruff/mypy/lint-imports exit 0) | Верификация #3, #4, #5 |
| 4 (в diff только head-pin константы) | Верификация #10, #11; отклонение — 5 обёрток `assert (` (§1) |

## 5. Список изменённых файлов (63)

**9 SQL:** `0042_tenant_report_seed.sql`, `0043_agent_control_seed.sql`, `0044_hunt_seed.sql`, `0045_harness_seed.sql`, `0046_hunt_report_seed.sql`, `0047_copilot_seed.sql`, `0048_intel_notification_seed.sql`, `0049_multiagent_seed.sql`, `0049_multiagent_cleanup.sql`.

**51 тест** (`backend/tests/`): `test_0023_downgrade_guard.py`, `test_0024_downgrade_guard.py`, `test_0025_budget_grant.py`, `test_0026_downgrade_guard.py`, `test_0027_downgrade_guard.py`, `test_0028_downgrade_guard.py`, `test_0029_downgrade_guard.py`, `test_0030_downgrade_guard.py`, `test_0031_downgrade_guard.py`, `test_0032_downgrade_guard.py`, `test_0033_downgrade_guard.py`, `test_0034_downgrade_guard.py`, `test_0035_downgrade_guard.py`, `test_0036_downgrade_guard.py`, `test_0037_downgrade_guard.py`, `test_0040_downgrade_guard.py`, `test_0041_downgrade_guard.py`, `test_0043_m9_schema.py`, `test_0044_m10_schema.py`, `test_0045_harness_schema.py`, `test_0046_hunt_report_product.py`, `test_0047_copilot_schema.py`, `test_0048_intel_notification.py`, `test_agents_keys.py`, `test_agents_roles.py`, `test_agents_sessions.py`, `test_m10_log_onboarding.py`, `test_m11_core.py`, `test_m11_runtime_probes.py`, `test_m11_s0_s2.py`, `test_m11_s3_s4_h1.py`, `test_m12_api.py`, `test_m12_purge.py`, `test_m12_suggestions.py`, `test_m13_deliverables.py`, `test_m13_intel_notifications.py`, `test_m13_release_export.py`, `test_m15_contracts_yaml_keys.py`, `test_m15_model_gateway.py`, `test_m6r4a_declaration.py`, `test_m6r4b_environment_check.py`, `test_m7a_feed.py`, `test_m7b_onboarding.py`, `test_m7c_agents.py`, `test_m8a_egress_policy.py`, `test_m8c_report_link.py`, `test_m8f_tenant_report_revision.py`, `test_m9_06_pooled.py`, `test_v1_relevance_recompute.py`, `test_v1_report_import.py`, `test_v2_imported_report_run.py`.

**3 скрипта/CI:** `scripts/test.ps1`, `scripts/m3-e2e-prepare.mjs`, `.github/workflows/ci.yml`.

## 6. Что не проверялось

- `scripts/test.ps1 -DbTests -E2E` единым прогоном (frontend `vitest`, Playwright) не запускался; проверены его backend-составляющие по отдельности: prepare `0050`, полный pytest `2843 passed` и весь SQL-гейт `69/69` (Верификация #1, #2, #7).
- Живые внешние интеграции / Vault / OIDC / LLM, `uv pip check`, `pip-audit`, `pnpm audit` — вне scope.
- Негативный тест на refusal guard `0050` без waiver в этом тикете не добавлялся (guard `0050` покрыт SQL-пробой `0050` и `M15-10`).
