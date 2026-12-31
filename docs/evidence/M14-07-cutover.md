# M14-07 — Cutover: v2 default для новых Run, env kill-switch, v1 replay и rework-совместимость

- **Ticket:** `M14-tickets.md` §M14-07 (строки 352–373; AC1–AC9), спека `M14-hypothesis-from-report-grill-spec.md` §0 п.12, OQ-18A.
- **Branch / worktree:** `m14-07-cutover`, `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m14-07`, база `c774e589c243c5997af52635f5869a5407475584` (`m14-05-s4-h1`, содержит main `13be405` + M14-05/06). `main = origin/main = 07eed2d` (merge M14-05) не тронут; push/merge не выполнялись.
- **CLEAN:** отдельный коммит поверх кандидата `99565d7e803a2bff0a92f78a8f55402a60cd55fe` — удалены неиспользуемые `ENV_V2`, `Identity`, `run_row`/возврат `_drive_to_h3`, сквозной wrapper `_decide` и однострочный `_env`, вынесены локальные импорты в `test_m14_cutover_v1.py`; ассерты, env-логика, изоляция фикстур, pinned version и evidence-цифры без изменений. Post-CLEAN: `1 passed, 12 skipped` (pure), `13 passed` (seeded), `ruff check .` / `mypy app` / `lint-imports` / `git diff --check` / frozen diff → exit 0.
- **Date:** 2026-12-31 (America/Los_Angeles).
- **DDL / контракты / роуты / frontend:** без изменений; head миграций `0048`; `socket_guard()` = 0; новые env-переменные не добавлены (только чтение `os.environ["HARNESS_HYPOTHESIS_V2"]`).

## 1. TDD — RED → GREEN → REFACTOR

| Step | Command | Exit | Result / cause |
|---|---|---|---|
| RED | `pytest -q tests/test_m14_cutover_v1.py -k env_matrix` (до правки прода) | **1** | `assert 1 == 2` в `test_env_matrix_default_v2_fail_safe_and_pure` |
| GREEN (pure) | `pytest -q --tb=short tests/test_m14_cutover_v1.py` (без DB env) | **0** | `1 passed, 12 skipped, 1 warning in 0.21s` |
| GREEN (seeded) | `pytest -q --tb=short tests/test_m14_cutover_v1.py` (`cyberjab_m1407_seed`, head `0048`) | **0** | `13 passed, 1 warning in 17.55s` |
| REFACTOR | ruff-чистка импортов/переменных в `test_m14_cutover_v1.py`, без изменения ассертов | **0** | `ruff check .` → `All checks passed!` |

## 2. Verification commands (финальное дерево)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `pytest -q --tb=short tests/test_m14_cutover_v1.py` (pure, без `TEST_DATABASE_URL*`) | **0** | `1 passed, 12 skipped, 1 warning in 0.21s` |
| 2 | `pytest -q --tb=short tests/test_m14_cutover_v1.py` (seeded `cyberjab_m1407_seed`, head `0048`) | **0** | `13 passed, 1 warning in 17.55s` |
| 3 | `pytest -q --tb=short` AC-8 регрессия: `test_m11_s0_s2.py`, `test_m11_s3_s4_h1.py`, `test_m11_outcome.py`, `test_m11_report_memory.py`, `test_v2_imported_report_run.py`, `test_m14_s2_g2.py`, `test_m14_s3_g3.py`, `test_m14_s4_g4_h1.py`, `test_m12_core.py`, `test_m12_api.py` (seeded `cyberjab_m1407_seed`) | **0** | `617 passed, 1 warning in 137.52s` |
| 4 | `pytest -q --tb=short` (полный backend, fresh disposable БД `cyberjab_m1407_full4`, `scripts/seed.py`, head `0048`, CI env `APP_ENV=test AUTH_MODE=mock`) | **0** | `2505 passed, 3 skipped, 2 warnings in 953.49s` (skip: `test_0027/0028/0033_downgrade_guard` — отсутствие versioned source_ref fixture) |
| 5 | `ruff check .` | **0** | `All checks passed!` |
| 6 | `mypy app` | **0** | `Success: no issues found in 219 source files` |
| 7 | `lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (`219 files, 892 dependencies`) |
| 8 | `git diff --exit-code f896be9 -- backend/alembic backend/app/interfaces/analyst_api contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | пустой diff (frozen) |
| 9 | `git diff --check c774e589` | **0** | без whitespace-ошибок |
| 10 | `alembic current` на `cyberjab_m1407_seed` / `cyberjab_m1407_full4` | **0** | `0048 (head)` |
| 11 | `node scripts/denylist-scan.mjs --require-all` (6 изменённых/новых файлов, `DENYLIST_FILE`) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s).` |

Предупреждение pytest — существующее `StarletteDeprecationWarning` (`httpx` в `starlette.testclient`).

## 3. Реализация / решения для review

- **Touched files (6):** `backend/app/modules/harness/hypothesis_v2.py`, `backend/app/modules/harness/orchestrator.py`, `backend/tests/test_m14_cutover_v1.py` (new), `backend/tests/conftest.py`, `backend/tests/test_m14_s2_g2.py`, `docs/evidence/M14-07-cutover.md` (этот файл).
- **`hypothesis_schema_version(env=None)`** (`hypothesis_v2.py:76-89`): `source = os.environ if env is None else env`, sentinel `missing` отличает отсутствие ключа от явного `None`; unset → `2`; `1/true/on/yes` (`.strip().casefold()`) → `2`; `0/false/off/no`, `""`, `"2"`, `"maybe"`, `None`, прочие типы → `1` (fail-safe). Чтение `os.environ` при `env is None` необходимо, чтобы реальный kill-switch работал через API (`harness_routes.py` создаёт `Orchestrator(session)` без `env`); в тестах `Orchestrator(env=...)` остаётся инъекцией.
- **`orchestrator._advance_s2`** (`:1386-1397`): `prior = latest_artifact(..., "HYPOTHESIS_PROPOSAL", "S2")` без условия `rework_round > 0`; если `prior_body["schemaVersion"] ∈ (1, 2)`, версия фиксируется равной `prior_version` (и v1, и v2), иначе `hypothesis_schema_version(self.env)`. S3/S4/H1/S6/S7 env не читают.
- **Тестовая изоляция (AC-8):** `backend/tests/conftest.py` добавляет autouse-фикстуру `_pin_legacy_v1_flag`, выставляющую `HARNESS_HYPOTHESIS_V2=0` для унаследованных фикстур M10–M12/V2-01; `test_m14_cutover_v1.py` явно снимает/меняет переменную через `monkeypatch`, проверяя и default=2, и реальный kill-switch через `os.environ`. В `test_m14_s2_g2.py` обновлены две ассерции про default (`1`→`2`) и имени теста. Продакшн-поведение при unset не изменено конftest-фикстурой.
- **V1-паритет к `f896be9`:** эталонный S0→H1 прогон на `c774e589` (v1-база с неизменным v1-путём M14-01…06; v1-путь байт-в-байт совпадает с `f896be9`) с фиксированными UUID: `BASE_S2_DIGEST = c1d43b6f327e0620f5ac1767b47a202add440e29ec78b029800c53e93240c49d`, нормализованный SHA bodies+gate triples `BASELINE_F896BE9_H1_SHA = c457f815f22e4d53be5b4b8f4335984917ca8e8c68fc34d41edbebfac0a478da` (маскируются только часы/вложенные clock-зависимые 64-hex дайджесты). Kill-switch `0/off/FALSE/no/""/"2"/"maybe"` в каждом из 7 параметров совпал с эталоном; V2-01 API-прогон на `f896be9` дополнительно сверен по структуре полей.

## 4. Покрытие AC

| AC | Тесты / доказательства |
|---|---|
| 1 | `test_env_matrix_default_v2_fail_safe_and_pure` (`socket_guard()` = 0, без файлов/сети) |
| 2 | `test_db_default_cutover_full_path_v2_draft_and_zero_deliveries` (S2 v2 → S0→H1 → HuntCardViewV2 → H1 ACCEPT `REVIEWER ≠ author`, self-review `HarnessRoleDenied` → S6→H2→S7→H3, `HUNT_REPORT` DRAFT, `products.deliveries=0`) |
| 3 | `test_db_kill_switch_v1_parity_with_f896be9` ×7 флагов (`HuntCardView`, `schemaVersion=1`, `BASE_S2_DIGEST`, `BASELINE_F896BE9_H1_SHA`) |
| 4 | `test_db_v1_replay_at_default_v2_h1_decisions_and_digest_unchanged` (S2 при env=0, S3/S4/H1 при default=2, `contentDigest` не пересчитан, без v2-полей, ACCEPT/REJECT/REQUEST_CHANGES) |
| 5 | `test_db_inflight_v2_with_env_off_continues_as_v2` (S2 при unset, S3/S4/H1 при `off`, v2-карточки и assessment) |
| 6 | `test_db_rework_pins_version_across_env_flip` ×2 (v1→default2 и v2→env0; новый S2-батч сохраняет версию Run, reworkRound=1, 1×REQUEST_CHANGES, ≤2 кругов, self-review/CAS не изменены) |
| 7 | verification #8/#10; `alembic current` = `0048 (head)`, frozen diff 0, только чтение `os.environ` |
| 8 | verification #3/#4/#5/#6/#7 |
| 9 | этот файл; skip-тесты: 12 DB-gated в pure-прогоне и 3 (`test_0027/0028/0033_downgrade_guard`, нет versioned source_ref fixture) в полном прогоне; падений нет |

## 5. Отклонения от AC / открытые хвосты

- Отклонений от AC нет. `backend/tests/conftest.py` и `backend/tests/test_m14_s2_g2.py` затронуты минимально для сохранения клиентской изоляции унаследованных v1-фикстур после смены default на 2 (прод-файлы вне списка scope не менялись).
- Внешние интеграции, UI Playwright и merge/push не проверялись (вне scope).
- В одном из промежуточных полных прогонов зафиксирован флейк `test_agents_keys.py::test_the_stdlib_transport_never_forwards_the_token_across_a_redirect` (`WinError 10053` на локальном сокете); изолированный и финальный полный прогоны — `passed`.
