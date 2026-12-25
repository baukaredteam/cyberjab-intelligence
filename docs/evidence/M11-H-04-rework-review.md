# M11 H-04 — RE-REVIEW round 2 (two-axis + interrogate): дельта `5a6524a..e1a6eeb`

- **Вердикт:** **PASS** — P0 = 0, **P1 = 0**, P2 = 3 advisory (P2-1 и P2-2 приняты как отложенные в H-07/H-05 по решению Chief of Staff; P2-3 новое), P3 = 3 advisory (P3-2 остаточный doc drift, P3-4, P3-5); прежние P3-1 и P3-3 закрыты и подтверждены.
- **Ветка / tip:** `m11-04-s0-s2 @ e1a6eeb` (`57c1a40` fix → `0afaeda` rework evidence → `e1a6eeb` re-verify evidence); дельта `5a6524a..e1a6eeb`: 6 файлов (`harness/{gates,orchestrator,run_service}.py`, `tests/test_m11_s0_s2.py`, 2 docs). Поверх добавлен только этот docs-файл.
- **База / refs:** `main @ b52a1cc`, `m11-integration @ afa7e96` не тронуты; код Reviewer не правил; push/merge не выполнялись.
- **Дата:** 2026-12-23.
- **Метод:** чтение delta-диффа и окружающего кода (`orchestrator.py:262-450,704-1087,1089-1387`, `gates.py:218-523`, `run_service.py:101-128,455-508`, `policy_gate.py:280-287,407-482`, `0045:527-559,896-982,1060-1130`); собственный пробник Reviewer на disposable `cyberjab_test @ 0045`: `...\Temp\2\opencode\h04-review-probe\probe_rework.py` (вывод `probe_rework-output.json`, exit 0); целевой `pytest tests/test_m11_s0_s2.py`; ruff/mypy/lint-imports/frozen diff/diff --check.

---

## 1. P1-1 — ЗАКРЫТ: границы бюджета S1/S2 → HTTP 200 `FAILED:<stage>` + `STAGE_FAILED(budget_stopped)` + аудит

- **Что в коде:** precheck до диспетчеризации (`orchestrator.py:375-401`): для S1/S2 `spent.maxToolCalls >= budget.maxToolCalls`, для S2 также `spent.maxTokens >= budget.maxTokens` или `spent.maxCost >= budget.maxCost`, `spent.maxStages >= budget.maxStages`; исчерпание → `_fail_run(reason="budget_stopped", audit_action="HARNESS_RUN_BUDGET_STOPPED")`. Диспетчеризация S1/S2 обёрнута в `try/except StageBudgetStopped` (`orchestrator.py:416-446`) → тот же `_fail_run`; частичные `try/except` в `_advance_s1`/`_advance_s2` убраны. `_fail_run` пишет `STAGE_FAILED(reasonCode=budget_stopped)` (`:717-731`), аудит (`:732-739`) и CAS `RUNNING→FAILED` с сохранением `currentStage` (`:740-746`; `0045:935-962`). Артефакт стадии при STOP в середине S2 не создаётся: `StageBudgetStopped` возникает в `authorize`/`on_usage` до `seal_stage_artifact` (`orchestrator.py:1283-1314,1334-1349`).
- **Проба Reviewer (HTTP `TestClient`, `raise_server_exceptions=False`, свежая БД на кейс; 8/8 PASS):**

| Кейс | Бюджет tokens/cost/tools/stages | Точка STOP | HTTP | run в БД / в ответе | `STAGE_FAILED(budget_stopped)` | аудит | persisted `TOOL_DECISION STOP` | USAGE | артефактов | гейт остановленной стадии | повтор |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `tool0_s1_entry` | 2000/1/0/12 | вход S1 (precheck) | 200 | `FAILED:S1` / `FAILED:S1` | 1 | 1 | 0 | 0 | 1 | G1: 0 | 409 `RUN_TERMINAL`, без мутации |
| `tool1_mid_s1` | 2000/1/1/12 | середина S1 (`propose_intel_brief`) | 200 | `FAILED:S1` / `FAILED:S1` | 1 | 1 | 1 | 0 | 1 | G1: 0 | 409 `RUN_TERMINAL`, без мутации |
| `stages1_s1_entry` | 2000/1/12/1 | вход S1 (stages) | 200 | `FAILED:S1` / `FAILED:S1` | 1 | 1 | 0 | 0 | 1 | G1: 0 | 409 `RUN_TERMINAL`, без мутации |
| `tool2_s2_entry` | 2000/1/2/12 | вход S2 (tools ровно исчерпан) | 200 | `FAILED:S2` / `FAILED:S2` | 1 | 1 | 0 | 0 | 2 | G2: 0 (G1 PASS до этого) | 409 `RUN_TERMINAL`, без мутации |
| `tokens0_s2_entry` | 0/1/12/12 | вход S2 (tokens) | 200 | `FAILED:S2` / `FAILED:S2` | 1 | 1 | 0 | 0 | 2 | G2: 0 | 409 `RUN_TERMINAL`, без мутации |
| `cost0_s2_entry` | 2000/0/12/12 | вход S2 (cost) | 200 | `FAILED:S2` / `FAILED:S2` | 1 | 1 | 0 | 0 | 2 | G2: 0 | 409 `RUN_TERMINAL`, без мутации |
| `stages2_s2_entry` | 2000/1/12/2 | вход S2 (stages) | 200 | `FAILED:S2` / `FAILED:S2` | 1 | 1 | 0 | 0 | 2 | G2: 0 | 409 `RUN_TERMINAL`, без мутации |
| `tool3_mid_s2` | 2000/1/3/12 | середина S2 (`complete_hypothesis`, после `read_artifact`) | 200 | `FAILED:S2` / `FAILED:S2` | 1 | 1 | 1 | 0 | 2 | G2: 0 | 409 `RUN_TERMINAL`, без мутации |

  Во всех кейсах: ровно один `STAGE_FAILED(budget_stopped)`, ровно один аудит `HARNESS_RUN_BUDGET_STOPPED`, `revision_id`/`status`/`currentStage`/число артефактов после повтора не изменились, 500/зависшего `RUNNING` нет. Повторный advance отклонён с аудитом `HARNESS_ADVANCE_BLOCKED(reason=RUN_TERMINAL)`.
- **Инвариант:** исчерпанный бюджет (`spent >= limit`) fail-closed останавливает стадию до входа; частично израсходованный tool-бюджет в середине стадии останавливается через `PolicyGate` → тот же `_fail_run`; транзакция коммитится, замок отпускается.

## 2. P1-2 — ЗАКРЫТ: гонка межrun-дедупа сериализована report-lock, дублей ключей нет

- **Что в коде:** `report_dedup_lock_key` = `harness.dedup:<customer_id>:<report_id>`, `acquire_report_dedup_lock` (`run_service.py:116-128`) — транзакционный `pg_advisory_xact_lock(hashtextextended(key,0))`. В `_advance_s2` (`orchestrator.py:1238-1250`) лок берётся после проверки `RunContext`/`INTEL_BRIEF` и до чтения `existing_keys`/`_authorize`/сборки/записи/`evaluate_g2`; удерживается до commit. `_existing_hypothesis_keys` (`orchestrator.py:1039-1087`) читает `authorized_runs`, пропускает `exclude_run_id`, run'ы на `S0/S1` и proposal'ы чужого `reportId`; фильтр `novel_proposals` (`:1315-1333`) отбрасывает уже существующие ключи до `seal_stage_artifact`; `evaluate_g2` получает `report_id`, `allowed_techniques` из brief (`:1365-1375`).
- **Пробы Reviewer (независимые `Session`/`begin()`, `Barrier`, отдельный blocker-транзакция на канале, свежая БД на прогон):**

| Прогон | Потоков S2 | `waiters` под блокером | Результаты S2 | G2 PASS / FAIL | proposal-ключей всего / уникальных | ремонт проигравших | advisory после / deadlock |
|---|---|---|---|---|---|---|---|
| 2 run, без блокера | 2 | — | `r0 RUNNING:S3 PASS:HYPOTHESIS_QUALITY_OK`; `r1 RUNNING:S2 FAIL:EMPTY_HYPOTHESES` | 1 / 1 | 2 / 2 | r1: repair1 `RUNNING:S2 FAIL:EMPTY` → repair2 `NO_GO:DONE FAIL:EMPTY` | 0 / нет (join ≤40 s, errors=[]) |
| 2 run, с блокером | 2 | **2** | `r0 RUNNING:S3 PASS:HYPOTHESIS_QUALITY_OK`; `r1 RUNNING:S2 FAIL:EMPTY_HYPOTHESES` | 1 / 1 | 2 / 2 | то же | 0 / нет |
| 4 run | 4 | — | 1× `RUNNING:S3 PASS:HYPOTHESIS_QUALITY_OK`; 3× `RUNNING:S2 FAIL:EMPTY_HYPOTHESES` | 1 / 3 | 2 / 2 | все 3 → repair×2 → `NO_GO:DONE` | 0 / нет |

  После repair-раундов: набор ключей не изменился, дублей 0, `G2 PASS` по-прежнему 1 на отчёт. Тест `test_db_parallel_s2_on_two_runs_dedups_with_report_lock_and_no_deadlock` (`test_m11_s0_s2.py:2341`) независимо проходит в составе `pytest` (26 passed).

## 3. Lock-order — цикла нет (статика + смешанная проба)

- **Порядок в коде:** `advance`: `acquire_run_advisory_lock` (`orchestrator.py:284`) → `_lock_run` row `FOR UPDATE` через `next_run_event_seq` (`:287,501-514`, `0045:543-547`) → в `_advance_s2` только `acquire_report_dedup_lock` (`:1243`). Другие пути report-lock не берут: `PolicyGate.authorize` (`policy_gate.py:436`) и `stop_for_budget` (`orchestrator.py:467`) берут только run advisory; `cancel_run` (`run_service.py:476-486`, `0045:1082-1087`) — только row lock; `_existing_hypothesis_keys` — обычные SELECT без блокировок. Обратного порядка «report → run/row» нет.
- **Смешанная проба (blocker держит report-lock; одновременно 2× S2 advance на разных run одного отчёта + `stop_for_budget(run0)` + `PolicyGate.authorize(run1)`):** `waiters_during_block=3` (2 S2 на report-lock + stop на run0 advisory; `authorize(run1)` успел пройти до захвата run1 advisory вторым S2), результаты: `s2_r0 RUNNING:S3 PASS:HYPOTHESIS_QUALITY_OK`, `s2_r1 RUNNING:S2 FAIL:EMPTY_HYPOTHESES`, `auth_r1 ALLOW:ALLOWED`, `stop_r0 BLOCKED:STALE_RUN_REVISION`; `errors=[]`, все потоки завершились (join ≤40 s), `pg_locks(advisory)=0`, итог run'ов `RUNNING:S3`/`RUNNING:S2`. Цикл не воспроизводится.

## 4. P3-1 и P3-3 — закрыты; регрессий нет

| Проверка Reviewer | Ожидаемо | Факт |
|---|---|---|
| G1 baseline brief LOW против accepted `D/4/LOW` | `PASS/INTEL_QUALITY_OK` | совпало |
| G1 подделанный brief `A/1/HIGH` против accepted `D/4/LOW` (`gates.py:298-301`) | `FAIL/ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST` | совпало |
| G2 baseline с `report_id` и `allowed_techniques` | `PASS/HYPOTHESIS_QUALITY_OK` | совпало |
| G2 чужой `reportId`, чужая `reportRevisionId`, чужой `reportDigest` (`gates.py:351-356`) | `FAIL/REPORT_PIN_MISMATCH` | 3/3 совпало |
| G2 `techniqueId=T1059.003` вне brief (`gates.py:357-360`) | `FAIL/TECHNIQUE_NOT_IN_BRIEF` | совпало |
| HTTP replay S0 с тем же ключом без `artifact` (`orchestrator.py:305-318`) | `409`, аудит `HARNESS_ADVANCE_BLOCKED(reason=IDEMPOTENCY_KEY_REUSED)`, counts без изменений | 409, reason совпал, counts не изменились |
| HTTP replay S0 с тем же ключом и тем же телом | `200`, `replayed=true`, тот же artifact id, counts без изменений | совпало |
| HTTP replay S0 с тем же ключом и другим телом (digest) | `409`, counts без изменений | совпало |
| HTTP replay S1/S2 без артефакта (тот же ключ) | `200`, `replayed=true`, тот же artifact id, counts без изменений; S2 gate `PASS/HYPOTHESIS_QUALITY_OK` | совпало (S1, S2) |
| Тот же ключ S0 повторно использован на S1 | `409`, аудит `IDEMPOTENCY_KEY_REUSED` | совпало (fail-closed) |

## 5. Advisory (не блокируют)

### P2-1 — N+1-скан истории клиента на S2 `advance` (отложено в H-07, принято)

- **Где:** `orchestrator.py:1039-1087`: один `authorized_runs`, затем `fetch_artifacts` + `parse_hypothesis_batch` на каждый run клиента, уже прошедший S1, под report-lock. Частично улучшено (пропуск `S0/S1`, фильтр по `reportId`), но при 10x числе run/артефактов стоимость S2 растёт как `O(runs клиента)` под блокировкой. Полный индексный dedup-стол/индекс `(customer_id, report_id, technique_id, content_digest)` требует `0046`; `0045` заморожен. **Фикс:** H-07 (`0046`, владелец head `0046`).

### P2-2 — `assert_not_self_review` не подключён к production-маршрутам H1–H3 (отложено в H-05, принято)

- **Где:** `stages/card_composition.py:31-36` — helper; маршрутов H1/H2/H3 в `harness_routes.py` нет. В H-04 подтверждены helper и DB-дефинер `append_gate_result` (`0045:819-832`). **Фикс:** H-05 — вызывать helper до записи в H1/H2/H3 и покрыть HTTP 403 production-маршрута; заявление «self-review → 403» для H-04 не заявлять.

### P2-3 — НОВОЕ: report-lock удерживается на всё время генерации S2; ожидающие run'ы держат run advisory + row lock (head-of-line / cancel latency)

- **Где:** `orchestrator.py:1243-1245` (lock) → `:1303-1314` (`build_hypothesis_batch`, включая вызовы модели) → `:1334-1375` (`seal`/`append`/`G2`) — лок удерживается до commit. Ожидающий run B уже захватил свои `advisory(run)` + row `FOR UPDATE` (`:284-287`) и висит на `pg_advisory_xact_lock` без таймаута. Как следствие, пока A генерирует, `cancel_run` для B блокируется на `SELECT ... FOR UPDATE` (`0045:1082-1087`), а `PolicyGate.authorize`/`stop_for_budget` для B — на run advisory B (`policy_gate.py:436`, `orchestrator.py:467`). Также растёт число одновременно занятых соединений пула на один отчёт.
- **Сценарий 10x:** при облачном/медленном per-call LLM (H-05/H-08) и всплеске run'ов на один популярный отчёт все S2 этого отчёта выстраиваются за одним лидером; зависший лидер блокирует отмену/остановку очереди. Целостность данных не страдает, дедлока нет, задержка ограничена временем лидера.
- **Фикс:** в H-07 после `0046` выполнять генерацию вне report-lock, под локом только перечитать существующие ключи, отфильтровать/вставить (уникальный индекс → конфликт = дубликат); либо промежуточно задать `lock_timeout`/`statement_timeout` для report-lock и возвращать штатный `ADVANCE_BUSY`/409. В H-04 допустимо как сознательный trade-off «сериализация одного отчёта без DDL»; P1-2 закрыт.

### P3-2 (остаточно) — `docs/evidence/M11-S0-S2.md:17` всё ещё заявляет `G1 NEEDS_CONTEXT → WAITING_HUMAN/S1`

- **Где:** `M11-S0-S2.md:17` (утверждение о переходе G1 `NEEDS_CONTEXT`), `registry.py:64` (переход зарезервирован), `gates.py:312-318` (G1 возвращает только PASS/FAIL). Rework-документ `M11-H-04-rework.md:44` объявляет утверждение недействующим, но исходный `M11-S0-S2.md` не поправлен. **Фикс:** поправить `M11-S0-S2.md:17` (или убрать строку) при следующем docs-коммите; на код не влияет.

### P3-4 — НОВОЕ: новый HTTP-регресс бюджета проверяет не все заявленные инварианты

- **Где:** `tests/test_m11_s0_s2.py:2321`: `assert stage_failed` (любое непустое), persisted `TOOL_DECISION STOP` проверяется только для `index == 3` (`:2322-2330`); не утверждаются `len(stage_failed) == 1`, `len(audits) == 1`, отсутствие гейта остановленной стадии, неизменность числа артефактов и `revision_id` после повтора `409`. Reviewer покрыл это своими пробами (§1), поэтому дефект не блокирует; **фикс:** усилить ассерты теста при следующем касании (H-05+).

### P3-5 — НОВОЕ (семантика, подтверждена как намеренная): ключи из G2-FAIL артефактов тоже считаются существующими

- **Где:** `orchestrator.py:1069-1086` — `_existing_hypothesis_keys` собирает все `HYPOTHESIS_PROPOSAL` артефакты run'а (включая артефакт, чей G2 завершился `FAIL`, например `RUBRIC_BELOW_THRESHOLD`), не фильтруя по `gate_results.outcome='PASS'`. Сценарий: run A сохранил смешанный батч (P1 качественный, P2 с низким rubric) → G2 FAIL; run B по тому же отчёту получит P1/P2 отфильтрованными (возможно пустой батч → `EMPTY_HYPOTHESES` → repair ≤2 → `NO_GO`). Это не регрессия относительно round 1 (там было `DUPLICATE_HYPOTHESIS` → тот же `NO_GO`), и не дубль; но если продуктово «занятыми» должны считаться только proposal'ы, прошедшие G2, — в H-07 писать ключи в dedup-таблицу только после `G2 PASS`. Advisory.

---

## 6. Статика, тесты, состояние

| Проверка | Результат |
|---|---|
| `uv run --directory backend pytest -q tests/test_m11_s0_s2.py` (disposable `cyberjab_test @ 0045`) | **exit 0**: `26 passed, 1 warning in 10.23s` |
| `uv run --directory backend ruff check .` | **exit 0**: `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0**: `Success: no issues found in 187 source files` |
| `uv run --directory backend lint-imports` | **exit 0**: `Contracts: 2 kept, 0 broken.` |
| `git diff --exit-code afa7e96 -- 0043 0044 0045 cloud_model_adapter.py vault_writer.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **exit 0** (пусто) |
| `git diff --check 5a6524a..e1a6eeb` | **exit 0** |
| Состояние БД после проб и pytest | `alembic_version=0045`; `harness.runs/artifacts/run_events/gate_results = 0/0/0/0`; `pg_locks(advisory)=0` |
| Git | до этого файла `git status --porcelain` пуст; `HEAD=e1a6eeb`, `main=b52a1cc`, `m11-integration=afa7e96`; код не правился |

## 7. Не проверялось Reviewer'ом

- Полный `scripts/test.ps1 -DbTests -E2E` не перезапускался: опираемся на `docs/evidence/M11-H-04-rework-verify.md` (exit 0; pytest 1235, vitest 85, Playwright 15, 18 SQL-маркеров, head 0045). Reviewer независимо прогнал целевой `test_m11_s0_s2.py` и собственный пробник.
- Живой P-4 (QRadar/Threadlinqs/LLM/Vault/PII-правила), S3–S7, `HuntPlan`, реальный AQL — вне scope H-04.
- Проводка `assert_not_self_review` в H1–H3 и индексный dedup `0046` — H-05 / H-07 (P2-2 / P2-1 / P2-3).

## 8. Итог

**PASS**: P0 = 0, **P1 = 0** (P1-1 и P1-2 закрыты и подтверждены независимыми HTTP/DB/конкурентными пробами; lock-order без цикла). P2 = 3 advisory (2 приняты как отложенные в H-07/H-05, 1 новое — удержание report-lock на время генерации), P3 = 3 advisory. Merge/push/deploy не выполнялись.
