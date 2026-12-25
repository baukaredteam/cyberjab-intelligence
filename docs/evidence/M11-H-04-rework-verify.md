# M11 H-04 — независимая RE-VERIFY (round 2): бюджетные границы S1/S2 и межrun-дедуп

- **Вердикт:** **READY** — код не правился; полный гейт exit 0; независимые пробы 3/3 PASS (8 HTTP-кейсов бюджета, 2 конкурентных race-прогона S2 на 2 и 4 run, P3-1/P3-3); регресс H-04 10/10 PASS, регресс H-03 25/25 PASS; статика и замороженные файлы — 0 diff / 0 ошибок.
- **Ветка:** `m11-04-s0-s2`; проверяемый tip: `0afaeda08b1d6a24c684ae47d2aa8df10f969682` (`57c1a40038392d0fd5b6bc220a4d1828532a2c7e` fix → `0afaeda` rework evidence).
- **Дельта rework:** `5a6524a92fb24843f2b0af19506e66ae027c4e24..57c1a40` — только `backend/app/modules/harness/gates.py`, `orchestrator.py`, `run_service.py`, `backend/tests/test_m11_s0_s2.py` (+568/−79); `0afaeda` — только `docs/evidence/M11-H-04-rework.md`.
- **База:** `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`, `m11-integration @ afa7e96eca05547eb41e2dd2dce8fe8db2f1c0ae` — не тронуты; push/merge/deploy не выполнялись; поверх `0afaeda` добавлен только этот docs-файл.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0045`; порты 8000/5173 перед гейтом свободны.
- **Дата:** 2026-12-23.
- **Проверено против:** `docs/evidence/M11-H-04-review.md` (P1-1, P1-2, P3-1, P3-3), `M11-H-04-rework.md`, `M11-S0-S2.md`, бриф Chief of Staff.

## 1. Полный гейт (`scripts/test.ps1 -DbTests -E2E`)

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -RepoRoot <worktree cyberjab-m11-04> -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`, `GATE_EXIT=0`, elapsed 736.9 s); лог: `...\e5ccde63-...\gate-h04-rework.log`.
- Подготовка: `M3 test database prepared at head 0045.` дважды (перед pytest и перед Playwright) — гейт пересобрал disposable-БД из миграций `0001 → 0045`.
- SQL-пробы `0027–0045`: **PASS** (18 маркеров `ALL 00xx … PASSED`, включая `0045 HARNESS CHECKS PASSED`).
- pytest: **`1235 passed, 1 warning in 564.97s (0:09:24)`** (1230 прежних + 5 новых: 26 тестов в `test_m11_s0_s2.py`); warning — внешний `StarletteDeprecationWarning` (httpx/testclient), не ошибка.
- vitest: `Test Files 18 passed (18)`, `Tests 85 passed (85)`.
- Playwright: **`15 passed (1.9m)`** — все 15 E2E-сценариев `ok` (включая M10-07 / M10-06 / M2-07 / M6-R4 / M7-D / M9-06).
- Во время гейта БД-пробы/пробники не запускались; после гейта `harness.runs/artifacts/run_events/gate_results = 0/0/0/0`, `alembic_version=0045`, `pg_locks(advisory)=0` (после `m3-e2e-prepare.mjs`, `PREPARE_EXIT=0`).

## 2. Независимый пробник re-verify (`probe_h04_rework.py`)

Собственный пробник Verifier (лежит в рабочей папке Verifier, в репозиторий не коммитился) — живое FastAPI-приложение через `TestClient` (`X-Dev-User`) + PostgreSQL `cyberjab_test @ 0045`; своя синтетическая семья UUID `116e/116f` (`h04v-`), `SocketSpy`; **exit 0, `SUMMARY {"total": 3, "passed": 3, "failed": 0, "cleanup_counts": [0,0,0,0,0,0]}`**, результаты: `probe_h04_rework_results.json`, лог `probe_h04_rework.log`. Первые запуски падали только на ошибках самого пробника (чтение `harness.artifacts` под `cyberjab_app` вместо migrator; `create_run` идемпотентно вернул 200 на повторный тот же trigger для последовательного run; `_ACTIVE_RUN_ID` для pure G2; проверка текста 409-конверта вместо аудита) — после исправлений пробника: 3/3 PASS.

### P11 — HTTP-границы бюджета S1/S2 (`p11_http_budget_boundaries`)

Все кейсы — `REPORT_REVISION` run, `POST .../advance`; для S2-кейсов предварительно пройдены S0→S1 (`RUNNING/S2`, G1 PASS). Проверено: HTTP `200` (не 500), persisted `FAILED:<стадия>` (не `RUNNING`), ровно 1 `STAGE_FAILED(reasonCode=budget_stopped)` на стадии остановки, 1 аудит `HARNESS_RUN_BUDGET_STOPPED(reason=budget_stopped)`, гейт остановленной стадии (`G1`/`G2`) не записан, USAGE-событий нет, артефакты/гейты не выросли, повторный `advance` → `409` без мутации строк.

| Кейс | `budget` (`tokens/cost/tools/stages`) | Точка STOP | HTTP | persisted run | `STAGE_FAILED` | аудит | persisted `TOOL_DECISION STOP` | повторный advance | counts (r/a/g/e) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `tool0_s1_entry` | `2000/1/0/12` | вход в S1 (precheck) | 200 | `FAILED:S1` | 1 | 1 | 0 | 409 | `1/1/1/4` |
| `tool2_s2_entry` | `2000/1/2/12` | вход в S2 (precheck, ровно исчерпан) | 200 | `FAILED:S2` | 1 | 1 | 0 | 409 | `1/2/2/8` |
| `tool1_mid_s1` | `2000/1/1/12` | середина S1 (`propose_intel_brief`) | 200 | `FAILED:S1` | 1 | 1 | 1 | 409 | `1/1/1/6` |
| `tokens0_s2_entry` | `0/1/12/12` | вход в S2 (token precheck) | 200 | `FAILED:S2` | 1 | 1 | 0 | 409 | `1/2/2/8` |
| `cost0_s2_entry` | `2000/0.0/12/12` | вход в S2 (cost precheck) | 200 | `FAILED:S2` | 1 | 1 | 0 | 409 | `1/2/2/8` |
| `tool3_mid_s2` | `2000/1/3/12` | середина S2 (`complete_hypothesis`) | 200 | `FAILED:S2` | 1 | 1 | 1 | 409 | `1/2/2/10` |
| `stages1_s1_entry` | `2000/1/12/1` | вход в S1 (stage precheck) | 200 | `FAILED:S1` | 1 | 1 | 0 | 409 | `1/1/1/4` |
| `stages2_s2_entry` | `2000/1/12/2` | вход в S2 (stage precheck) | 200 | `FAILED:S2` | 1 | 1 | 0 | 409 | `1/2/2/8` |

Во всех кейсах число аудитов `HARNESS_TOOL_DECISION` совпало с числом `TOOL_DECISION`-событий.

### P12 — реальная конкурентная гонка S2 (`p12_concurrent_s2_dedup_race`)

Два прогона: (a) 2 run на одном `(customer, report)` — первый `REPORT_REVISION`, второй `ANALYST_QUESTION` с теми же report-пинами; (b) 4 run на одном отчёте. S0/S1 пройдены последовательно через HTTP, затем одновременный `S2 advance` из разных потоков (`Barrier`, отдельные `Session`, `session.begin()`, `Orchestrator.advance`). В прогоне (a) до старта потоков отдельная транзакция-блокер брала сырой `pg_advisory_xact_lock(hashtextextended('harness.dedup:<customer>:<report>',0))`; после старта потоков зафиксировано **2 ожидающих** (`pg_locks.advisory NOT granted = 2`) — оба S2 реально ждали dedup-лок; затем блокер отпустил лок.

| Прогон | Потоков | `waiters_seen` | Результаты (итог по каждому run) | G2 PASS / FAIL | proposal-ключей всего / уникальных | ремонт проигравшего | advisory-локи / deadlock |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `blocked_two_runs` | 2 | **2** | 1× `RUNNING:S3:PASS:HYPOTHESIS_QUALITY_OK`; 1× `RUNNING:S2:FAIL:EMPTY_HYPOTHESES` | 1 / 1 | 2 / 2 (у проигравшего `proposals == []`) | repair1 `RUNNING:S2:FAIL:EMPTY_HYPOTHESES` → repair2 `NO_GO:DONE:FAIL:EMPTY_HYPOTHESES` | 0 / нет (join ≤40 s, errors=[]) |
| `four_runs` | 4 | — (без блокера) | 1× `RUNNING:S3:PASS:HYPOTHESIS_QUALITY_OK`; 3× `RUNNING:S2:FAIL:EMPTY_HYPOTHESES` | 1 / 3 | 2 / 2 (у всех 3 проигравших `proposals == []`) | все 3: repair1 `RUNNING:S2:FAIL:EMPTY_HYPOTHESES` → repair2 `NO_GO:DONE:FAIL:EMPTY_HYPOTHESES` | 0 / нет (join ≤40 s, errors=[]) |

- **Последовательный хвост** (после `blocked_two_runs`): новый третий run (`ANALYST_QUESTION`) на тот же отчёт после S0/S1 → S2 `200`, G2 `FAIL/EMPTY_HYPOTHESES`, `RUNNING/S2`, артефакт `HYPOTHESIS_PROPOSAL` с `proposals == []`; два repair-advance → `NO_GO/DONE`; новых proposal-ключей не добавилось.
- **Глобальная проверка после всех прогонов:** 4 proposal-ключа по всем `HYPOTHESIS_PROPOSAL`-артефактам tenant A — 4 уникальных (по 2 на каждый из двух отчётов), дублей нет; `pg_locks(advisory)=0`; `G2 PASS` ровно 1 на отчёт (2 PASS всего), остальные G2 — `FAIL/EMPTY_HYPOTHESES`.

### P13 — P3-1 (G1/G2) и P3-3 (replay S0 без артефакта)

| Проверка | Ожидаемо | Факт |
| --- | --- | --- |
| G1 baseline (brief LOW против accepted `D/4/LOW`) | `PASS/INTEL_QUALITY_OK` | `PASS/INTEL_QUALITY_OK` |
| G1 подделанный brief `A/1/HIGH` против accepted `D/4/LOW` | `FAIL/ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST` | `FAIL/ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST` |
| G2 baseline с `report_id` + `allowed_techniques ∈ brief` | `PASS/HYPOTHESIS_QUALITY_OK` | `PASS/HYPOTHESIS_QUALITY_OK` |
| G2 чужой `proposal.reportId` | `FAIL/REPORT_PIN_MISMATCH` | `FAIL/REPORT_PIN_MISMATCH` |
| G2 чужая `reportRevisionId` | `FAIL/REPORT_PIN_MISMATCH` | `FAIL/REPORT_PIN_MISMATCH` |
| G2 чужой `reportDigest` | `FAIL/REPORT_PIN_MISMATCH` | `FAIL/REPORT_PIN_MISMATCH` |
| G2 `techniqueId=T1059.003` вне brief (`T1059.001`, `T1053.005`) | `FAIL/TECHNIQUE_NOT_IN_BRIEF` | `FAIL/TECHNIQUE_NOT_IN_BRIEF` |
| HTTP replay S0 с тем же ключом без `artifact` | `409`, строки не меняются, аудит `HARNESS_ADVANCE_BLOCKED(reason=IDEMPOTENCY_KEY_REUSED)=1` | `409`, counts без изменений, аудит 1 |
| HTTP replay S0 с тем же ключом и тем же артефактом | `200`, `replayed=true`, тот же artifact id, counts без изменений | `200`, `replayed=true`, id совпал |
| HTTP replay S1 без артефакта (тот же ключ) | `200`, `replayed=true`, тот же artifact id | `200`, `replayed=true`, id совпал |
| HTTP S2 + replay S2 без артефакта | S2 `200` `PASS/HYPOTHESIS_QUALITY_OK`; replay `200`, `replayed=true`, тот же artifact id | совпало |

## 3. Регресс прежних пробников

- **H-04 round 1 (`probe_h04.py`, 10 проб → 10/10 PASS, exit 0, `cleanup_counts [0,0,0,0,0,0]`, лог `probe_h04_regress.log`):**
  - `p01` HTTP S0→S1→S2 vertical + replay/timeline; `p02` HTTP-путь не вызывает облачный адаптер; `p03` чистый egress-spy (`LLMSpy` + `CloudModelAdapter`): ровно 4 поля `{organizationName, logSourceTypes, fieldNames, techniqueId}`, per-call `vault://` ref, `detect_forbidden == {}`, canary отчёта/IP/домен/free-text/few-shot не утекают, сокетов 0; `p04` DB-путь с инъецированным облачным адаптером: 4 поля, `detect_forbidden == {}`, few-shot изоляция tenant A/B; `p05` матрица отказов G1/G2 (включая `ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST`, `DUPLICATE_HYPOTHESIS`, `UNVERIFIED_EVIDENCE`, `EMPTY_HYPOTHESES` и др.) + card contract (16 полей, `PROPOSED`, placeholder AQL); `p06` G1/G2 repair×2 → `NO_GO/DONE`, self-review helper/HTTP 403; `p07` 5 смешанных раундов `advance` + `PolicyGate.authorize` (Barrier), deadlock нет, 5×`ALLOW/ALLOWED`, advisory-локов 0; `p08` token/cost STOP (35 токенов, `maxTokens=30`, `maxCost=0.00001`) + zero-budget HTTP → `FAILED/S2`, аудит, 0 USAGE; `p09` G0 `UNKNOWN`/`NO_MATCH`/forged claims; `p10` секрет-скан (audit/events/artifacts/gates) `leaks=[]`, tenant-проекции, прямой SELECT под `cyberjab_app` заблокирован.
  - **Адаптация пробника (1 строка):** в `p06` monkeypatch-батч использовал `techniqueId="T1547.001"`, которого нет в brief отчёта; новый P3-1 корректно добавил к `RUBRIC_BELOW_THRESHOLD` код `TECHNIQUE_NOT_IN_BRIEF` (до адаптации: 9/10, падал только `p06` — подтверждение нового инварианта). После замены техники на `T1059.001` (из brief) — 10/10 PASS; лог первой попытки сохранён: `probe_h04_regress_before_adapt.log`.
- **H-03 regression (`probe_h03_regress_h04.py`, 25 проб → 25/25 PASS, exit 0, `cleanup_counts [0,0,0]`, лог `probe_h03_regress.log`):** роли/идемпотентность, tenant isolation, guards/forged pins, G0 relevance, PolicyGate pure/DB, canary digest, kill-switch/stale, budget semantics, list_runs N+1, registry, FK mapping, cancel/terminal, budget-zero/maxStages, budget race max1/max2, denies/terminal no-consume, rollback lock release, parallel advance, authoritative factors, question prior outcome, unknown actor, secrets/egress/projections. Адаптация `p03` под H-04 (S1 реализован) сохранена с прошлого раунда.

## 4. Статика и инварианты

| # | Команда/проверка | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `git diff --exit-code afa7e96 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/alembic/versions/0045_harness_schema.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | diff пустой: 0043/0044/0045, `cloud_model_adapter.py`, `vault_writer.py`, OpenAPI и `generated.ts` не менялись (включая rework-коммит) |
| S2 | SHA-256 `apps/analyst-web/src/api/generated.ts` | — | `7AD124EDB75E2F01513B4AAADACDEC4E14604FCA22C9869EF7A206DA4D02F6FB` (byte-стабилен, совпадает с H-03/round-1 verify) |
| S3 | `git diff --check afa7e96..0afaeda` | **0** | whitespace-ошибок нет |
| S4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 187 source files` |
| S6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (187 files, 673 dependencies) |
| S7 | `node scripts/denylist-scan.mjs --require-all backend/app/modules/harness backend/tests/test_m11_s0_s2.py backend/tests/test_m11_core.py` (`DENYLIST_FILE=…\.denylist-terms`) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 16 text file(s).` |
| S8 | AST-скан импортов 15 файлов `backend/app/modules/harness/**/*.py` + `harness_routes.py` | — | 160 импортов; сетевых/LLM-библиотек (`socket, requests, httpx, urllib, urllib3, aiohttp, openai, anthropic, http, ssl, subprocess, ftplib, smtplib, telnetlib, websockets, grpc`) = **0**; `CloudModelAdapter(` / `select_hypothesis_model(` / `KilledHypothesisModel(` в harness = 0 |
| S9 | Скан `requests\.|httpx\.|urlopen|socket\.|eval\(|exec\(|qradar.*(post|execute|fetch)` по harness + routes | — | **0** совпадений (QRadar execute / сетевые вызовы отсутствуют) |
| S10 | Lock-order в коде | — | `orchestrator.py:284` `acquire_run_advisory_lock` (advance) → `_lock_run` row FOR UPDATE → `orchestrator.py:1243` `acquire_report_dedup_lock` (только `_advance_s2`); `orchestrator.py:467` `stop_for_budget` и `policy_gate.py:436` `authorize` берут только run advisory; report-lock другими путями не берётся; ключ `harness.dedup:<customer_id>:<report_id>` через `hashtextextended(…,0)` (без DDL, `0045` не меняется) |
| S11 | Diff rework `5a6524a..57c1a40` | — | 4 файла: `gates.py`, `orchestrator.py`, `run_service.py`, `test_m11_s0_s2.py` (+568/−79); `main`/`m11-integration` не изменялись; до docs-коммита `git status --porcelain` пуст |

## 5. Состояние после прогонов

- После гейта: `alembic=0045`, `harness.runs/artifacts/run_events/gate_results = 0/0/0/0`, `advisory=0`; `m3-e2e-prepare.mjs` → `PREPARE_EXIT=0`.
- После всех пробников: `harness=0/0/0/0`, `advisory=0`, `orgs_h04v=0`, `orgs_h03v2=0`, `hunt_hypotheses/feedback=0/0`; финальный `m3-e2e-prepare.mjs` → `FINAL_PREPARE_EXIT=0`, `0045 (head)`, повторно `alembic=0045`, `harness=0/0/0/0`, `advisory=0`.
- `main = b52a1cc`, `m11-integration = afa7e96` без изменений; push/merge не выполнялись; поверх `0afaeda` добавлен только `docs/evidence/M11-H-04-rework-verify.md` (docs-коммит в `m11-04-s0-s2`).

## 6. Ограничения (вне scope H-04 / отложенное)

- S3–S7, `HuntPlan`, реальный AQL (Sigma→AQL), `hunting.*` — H-05+; `advance` из S3 → 409 `STAGE_NOT_IMPLEMENTED`.
- P2-1 (полный индексный dedup-стол/индекс `(customer_id, report_id, technique_id, content_digest)`) отложен до H-07 (`0046`, `0045` заморожен); до этого S2 одного отчёта сериализованы report-lock, корректность не зависит от числа run — подтверждено race-пробами на 2 и 4 run.
- P2-2 (`assert_not_self_review` в production-маршрутах H1–H3 и HTTP 403) — H-05; в H-04 подтверждены helper и DB-дефинер.
- Живой P-4 (реальные QRadar-логи, Threadlinqs, реальный LLM, PII-правила) не проверялся — вне scope H-04; сетевых/LLM-импортов в harness нет, egress-изоляция подтверждена spy-пробами.
- Файлы пробников/логов в репозиторий не добавлялись: `probe_h04_rework.py`, `probe_h04.py`, `probe_h03_regress_h04.py`, `probe_h04_rework_results.json`, `probe_h04_results.json`, `probe_h03_regress_h04_results.json`, `probe_h04_regress.log`, `probe_h04_regress_before_adapt.log`, `probe_h03_regress.log`, `gate-h04-rework.log`, `prepare-after-gate.log`, `prepare-final.log` — в рабочей папке Verifier `...\38a7b193-...\e5ccde63-...\`.
