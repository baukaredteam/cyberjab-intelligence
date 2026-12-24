# M11 H-09 — финальный runtime-гейт, probes и evidence

- **Вердикт: READY.** Полный гейт `scripts/test.ps1 -DbTests -E2E` на disposable БД @ `0046` — **exit 0** (877.2 s): SQL-пробы `0027–0046` 19/19 PASS, pytest **1332 passed** (1309 прежних + 23 новых probe-теста), vitest **20 файлов / 97 тестов**, Playwright **19 passed** (17 прежних + 2 новых probe-теста). Runtime probes подтвердили все инварианты Rules §0 п.1–14; P0/P1/P2-дефектов не найдено, код/миграции H-01…H-08 не менялись.
- **Ветка:** `m11-09-verify` от `m11-integration @ 64e52f6fb36945dd8db68634f4cc38ab0b7ba8d8`.
  - probe-коммит: `ada141c731b9d6cd333e2628c88b4bcc0e89cd55` — `test(M11-H-09): add runtime probes and RED evidence` (только 2 новых файла: `backend/tests/test_m11_runtime_probes.py`, `apps/analyst-web/e2e/m11-runtime.probe.spec.ts`).
  - docs-коммит (этот файл): следующий коммит поверх `ada141c` — `docs(M11-H-09): add final runtime evidence`.
- **База/не тронуто:** `main = b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`, `m11-integration = 64e52f6fb36945dd8db68634f4cc38ab0b7ba8d8`; push/merge/deploy не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-09`.
- **БД:** disposable `cyberjab_test @ localhost:5432`, head `0046` (runtime `cyberjab_app`, migrator `cyberjab_migrator`).
- **Дата:** 2026-12-24 (Pacific/UTC логи).
- **Логи/артефакты:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\h09-evidence\` (`gate.log`, `gate.exit`, `gate-artifacts\summary.json`, `gate-artifacts\m11-runtime-probe.json`, `db-prepare.log`, `db-clean.log`, `ruff.log`, `mypy.log`, `lint-imports.log`, `ui-lint.log`, `ui-test.log`, `ui-build.log`, `openapi-export.log`, `generate-api.log`, `openapi-diff.json`, `openapi-headpin.log`, `denylist.log`); RED-логи: `h09-red-0-base.log`, `h09-red-1-tenant.log`, `h09-red-2-selfreview.log`, `h09-red-3-egress.log`, `h09-red-4-outcome.log`, `h09-red-5-memory.log`, `h09-red-6-downgrade.log`; GREEN-логи: `h09-probes-green5.log`, `h09-pw-probe2.log`, `h09-artifacts\probe2\m11-runtime-probe.json`.

## 1. Полный гейт — exit 0

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:M1_ARTIFACTS_DIR='...\h09-evidence\gate-artifacts'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

- **Exit code 0**, `[GATE] EXIT=0 ELAPSED_SEC=877.2`; БД дважды пересобрана до `0046` (перед pytest и перед Playwright).
- **SQL-пробы `0027–0046`: 19/19 PASS** — `0027 ASSESSMENT`, `0027 REVIEW POLICY`, `0028`, `0029`, `0030`, `0031`, `0032`, `0033`, `0034`, `0035`, `0036`, `0037`, `0040`, `0041`, `0042`, `0043`, `0044`, `0045 HARNESS`, `0046 HUNT_REPORT`.
- **pytest: `1332 passed, 1 warning in 648.36s`** (предсуществующий `StarletteDeprecationWarning`; 1332 = 1309 + 23 новых probe-теста `tests/test_m11_runtime_probes.py`).
- **vitest: `Test Files 20 passed (20)`, `Tests 97 passed (97)`**.
- **Playwright: `19 passed (2.9m)`** — 17 прежних + 2 новых теста `e2e/m11-runtime.probe.spec.ts`; `gate-artifacts\summary.json` (`m11-demo`): `verdict=PASS`, `commit_sha=ada141c731b9d6cd333e2628c88b4bcc0e89cd55`, `branch=m11-09-verify`, `working_tree_dirty=false`, `steps=86`, `gate_failures=0`, `unexpected_errors=0`, `console.errors=0`, `network={total:428, failed:2, http_4xx:0, http_5xx:0}`; 2 `failed` — ожидаемые abort'ы deliberate restart в `m1-runtime` (как в H-08).
- `gate-artifacts\m11-runtime-probe.json`: `verdict=PASS`, `steps=11`, `issues=[]`, `sql.h3_deferred = [1,0,0,0,1]`, `sql.mobile_360={doc:360, body:360, client:360}`, `legacy_products_status=200`.

### Итерация гейта (честно)

Первый запуск гейта завершился **exit 1**: 4 guard-теста (`test_0043_m9_schema.py::test_no_head_pin_still_says_0044`, `test_0044_m10_schema.py::test_no_active_head_pin_still_says_0044`, `test_0045_harness_schema.py::test_no_active_head_pin_still_says_0044`, `test_0046_hunt_report_product.py::test_no_active_head_pin_still_says_0045`) нашли в тексте нового probe-файла литералы `_version(migrator) == "0045"` / `"0044"`. Продуктовый код не менялся: в probe-файле ожидания версий вынесены в константы `REV_0043..REV_0045` (плюс `HEAD_REVISION`), probe-коммит исправлен, guard-тесты и полный гейт перезапущены → **exit 0** (лог выше).

## 2. Новые probes и матрица Rules §0 п.1–14

### 2.1. Python HTTP/SQL probe — `backend/tests/test_m11_runtime_probes.py` (23 теста)

Реальный FastAPI (`TestClient`, dev identity `X-Dev-User`) + PostgreSQL `cyberjab_test @ 0046`; фикстура `seeded` изолирует данные (seed → teardown `_cleanup_extras` + `_reset` + удаление roleless-пользователя). Все 23 теста PASS в полном гейте; отдельный прогон — `23 passed, 1 warning in 42.73s` (`h09-probes-green5.log`).

| Probe | Что проверено на runtime | Результат |
| --- | --- | --- |
| `test_probe_tenant_404_denial_audit_and_rls_ab` | ANALYST_B на tenant A: create/list/get/timeline/advance/cancel/outcome/H1/H2/H3/report-run-context → **11×404** `NOT_FOUND`, доменные таблицы без записей; 11 denial-строк `HARNESS_ACCESS_DENIED/TENANT_SCOPE` (`attempted_customer_id=A`, `customer_id=NULL`, endpoint/method/correlation); roleless → **403** `ROLE_DENIED` (1 строка); RLS через `harness.authorized_run/artifacts/gate_results/run_events`: A/A → `1/N/M/K`, B/B, B/A, A/B → `0`; RLS аудита: роль-denial виден только A, tenant-denial не виден runtime | PASS |
| `test_probe_self_review_h1_author_403_without_writes`, `…h1_requester…`, `…h2_author…`, `…h2_requester…`, `…h3_requester…`, `…h3_author…` | H1/H2/H3: author и requester (раздельно) → **403** `FORBIDDEN`/`HARNESS_SELF_REVIEW_DENIED`, доменные счётчики до=после (0 gate-строк H1/H2/H3, 0 feedback, 0 products/memory/deliveries/exports, гипотезы `PROPOSED`); разрешённый REVIEWER_A → 200; advance на H1 → 409 + `HARNESS_ADVANCE_BLOCKED` | PASS |
| `test_probe_gate_skip_409_replay_idempotency_and_no_duplicates` | create дважды → 201/200 один run, 1 строка; advance без S0-артефакта → **409** `STAGE_ARTIFACT_MISSING` + 1 аудит; H1/H2/H3 до стадии → **409** `RUN_NOT_AT_H1/H2/H3` + аудиты, 0 gate-строк; replay S0/S1 с тем же key → 200 `replayed=true`, те же artifact id/gate id/revision, счётчики не растут, seq без дублей; тот же key с другим телом → 409 | PASS |
| `test_probe_egress_spy_four_fields_vault_per_call` | `CloudModelAdapter` + `LLMSpy`: `CLOUD_REQUEST_KEYS == {organizationName, logSourceTypes, fieldNames, techniqueId}`; 2 вызова = 2 resolve `vault://`, `api_key_ref` `vault://`; в каждом теле ровно 4 ключа (и после `canonical_body`), `detect_forbidden=={}`, нет `SYNTHETIC_REPORT_BODY_`, `Authorization=<MASKED>`; budgetSpent.maxTokens=70 | PASS |
| `test_probe_socket_guard_in_contour_pipeline` | in-contour `Orchestrator` S0→S2 под `socket_guard()`: 0 Python-сокетов, gates G0/G1/G2 PASS, `budgetSpent.maxStages=3` | PASS |
| `test_probe_static_check_pinned_revision_g4_pass` | валидная Sigma по пиненной inventory v1: G4 PASS, QUERY_DRAFT 2 драфта `staticCheck=PASS`, 2 карточки | PASS |
| `test_probe_static_check_pinned_inventory_fail_and_no_go` | после появления v2 (`NewField`): S3 `GO`, S4 #1 `G4 FAIL/STATIC_CHECK_FAILED`, `UNKNOWN_FIELD`, `repairRound=1`, драфт `FAIL` с `NewField`, карточек/гипотез 0; S4 #2 → `FAIL`, run `NO_GO/DONE`, G4 rows `[FAIL,FAIL]` | PASS |
| `test_probe_outcome_untriaged_hit_is_undetermined_and_escalates` | hit без disposition → `UNDETERMINED` (не BENIGN), `untriagedHits=1`, `UNTRIAGED_HIT`, `INCONCLUSIVE`, `escalate=true`, `typedOutcomes[0]=SUSPICIOUS_SECURITY_EVENT`, G5 `ESCALATE`, run `WAITING_HUMAN/H2` | PASS |
| `test_probe_outcome_tp_escalates_and_s7_puts_escalation_first` | TP+BENIGN → `SUPPORTED`, `escalate=true`, `TRUE_POSITIVE`, G5 `ESCALATE`; H2 ACCEPT → S7: `escalation=true`, `sections[0].heading=ESCALATION - SUSPICIOUS_SECURITY_EVENT`, тело с `ESCALATION:`, `typedOutcomes[0]=SUSPICIOUS_SECURITY_EVENT` | PASS |
| `test_probe_outcome_explicit_undetermined_escalates` | UNDETERMINED → `INCONCLUSIVE`, `escalate=true`, `UNDETERMINED_HIT`, `SUSPICIOUS_SECURITY_EVENT` первым, G5 `ESCALATE` | PASS |
| `test_probe_outcome_safe_cell_is_refuted` | все истории + coverage + полное окно + только FP/BENIGN → `REFUTED`, `escalate=false`, `COVERAGE_CONFIRMED`, нет `SUSPICIOUS_SECURITY_EVENT`, G5 `PASS` | PASS |
| `test_probe_outcome_no_coverage_is_not_refuted` | `coverage=false` → `INCONCLUSIVE`, `COVERAGE_UNCONFIRMED`, G5 `INCONCLUSIVE` | PASS |
| `test_probe_outcome_incomplete_stories_is_not_refuted` | `queriesRun=[story-1]` из 2 → `INCONCLUSIVE`, `INCOMPLETE_STORIES`, `allStoriesExecuted=false` | PASS |
| `test_probe_outcome_shortened_window_is_not_refuted` | окно короче планового → `INCONCLUSIVE`, `WINDOW_SHORTENED`, `plannedWindowCovered=false` | PASS |
| `test_probe_memory_only_after_h3_and_hunt_report_zero_deliveries` | до H3: products/memory/deliveries/exports=0, отчёт `DRAFT/REFUTED`, disclaimer, `artifactRefs` в каждой секции, 2 кандидата retention 1826; H3 ACCEPT без ревизии → `memoryDeferred=true`, `memoryRecordIds=[]`, `MEMORY_CANDIDATE_DEFERRED`, run `COMPLETED/DONE`; 1 `HUNT_REPORT` (`hypothesis_id=NULL`, `harness_run_id=run`, rev 1, тело DRAFT, `source_refs`), deliveries/exports=0, memory=0; legacy: `GET /products` 200 `[]` (HUNT_REPORT скрыт), `GET /products/{id}` 404, `GET exports/deliveries` 200 `[]`, `POST exports` 409 `NOT_APPROVED`, `POST deliveries` 404 | PASS |
| `test_probe_h3_accept_with_promoted_revision_writes_memory` | ручная `PROMOTED`-ревизия: H3 ACCEPT → `memoryDeferred=false`, `HUNT_PUBLISHED`, 2 `memoryRecordIds`; 2 записи `memory.records` (`HYPOTHESIS`, `ACCEPTED`, `OBSERVATION`+`DECISION`, `entity_id/revision_id` = promoted, `scope_key=harness:<run>`, retention 1826 дней), 1 DRAFT `HUNT_REPORT`, deliveries/exports=0, feedback reviewer=`REVIEWER_A` | PASS |
| `test_probe_h3_reject_writes_nothing` | H3 REJECT → `productId=null`, `memoryRecordIds=[]`, `HUMAN_REJECTED`, memory/products/deliveries/exports=0, артефакт `REJECTED` | PASS |
| `test_probe_downgrade_guards_0046_0045_0044` | с непустыми строками: `downgrade 0045` без waiver → non-zero «0046 downgrade removes HUNT_REPORT products», версия 0046; с `app.allow_m11_report_drop=true` → 0, 0045, колонки `product_type` нет, products=0; `downgrade 0044` без waiver → non-zero «0045 downgrade drops the M11 harness objects», 0045; с `app.allow_m11_drop=true` → 0, 0044, `harness.runs` отсутствует; `downgrade 0043` без waiver → non-zero «0044 downgrade drops the M10 hunt hypotheses objects», 0044; с `app.allow_m10_drop=true` → 0, 0043, `hunting.hunt_hypotheses` отсутствует; `upgrade head` → 0, 0046, схемы восстановлены | PASS |

### 2.2. Playwright runtime probe — `apps/analyst-web/e2e/m11-runtime.probe.spec.ts` (2 теста)

Синтетические данные (canaries `CANARY_M11_RUNTIME_PII_198.51.100.88` / `CANARY_M11_RUNTIME_SECRET_sk-do-not-render`), живой backend+vite через `startAll()`, `watchPage` локально считает console.error/pageerror/requestfailed/API≥400. Отдельный прогон: `2 passed (21.9s)` (`h09-pw-probe2.log`, `h09-artifacts\probe2\m11-runtime-probe.json`: `verdict=PASS`, 11 шагов, `issues=[]`).

1. **Run page hygiene, gates/timeline, 360px, no SIEM execution:** термины «аналитическая гипотеза» / «хант-гипотеза» / «Принята к охоте»; в DOM/`input`/`textarea` нет `Run in QRadar`, canary PII/секрета, `vault://`, `SYNTHETIC_RAW_LOG_`; запуск run → S0 `MATCH` → S1…S4 → H1 (`WAITING_HUMAN`), G0–G4 PASS/GO, ≥7 артефактов, `QUERY_DRAFT`, `HUNT_PLAN`, «Хант-гипотеза»; 360px `scrollWidth ≤ clientWidth+1` (`doc=360, body=360, client=360`); 0 console/page/network ошибок.
2. **H3 deferred path (без memoryRevisionId):** H1 ACCEPT обеих карточек (origin-note: analyst/reviewer/self-review 403), S6 outcome FP/BENIGN → `REFUTED`, H2 ACCEPT, S7: «Черновик · 0 доставок», «Память — только после ручного H3», disclaimer «внешний отчёт ≠ локальная валидация», ≥2 `artifactRefs`, 2 `MemoryCandidate`; H3 ACCEPT с пустым полем ревизии → панель `H3 ACCEPT · MEMORY_CANDIDATE_DEFERRED`, `HUNT_REPORT DRAFT создан`, `0 доставок`, `MEMORY_CANDIDATE_DEFERRED · память отложена до ручного memoryRevisionId`, run `COMPLETED/DONE`, артефакт `ACCEPTED`; SQL по run: `[HUNT_REPORT=1, deliveries=0, exports=0, memory=0, H3 deferred gate=1]`; legacy `GET /products` = 200; 0 ошибок.

### 2.3. Матрица Rules §0 п.1–14 → доказательство

| § | Требование | Доказательство в H-09 (runtime/гейт) | Статус |
| --- | --- | --- | --- |
| 1 | Orchestrator = код, не LLM | HTTP-probes гоняют S0→S4/H1/H2/H3/outcome без выбора шага моделью: gate-skip 409, replay, G0–G4 PASS/FAIL, H1–H3; `test_m11_core.py` (pure `StageRegistry.next`, G0-ветки) в 1332 passed | PASS |
| 2 | Артефакты immutable + digest | replay S0/S1 → те же artifact id/digest/gate id/revision, 0 дублей; H1/H2/H3 привязаны к artifact+digest; стадия читает артефакт по id/digest (409 на несоответствия в `test_m11_s3_s4_h1`/`test_m11_report_memory` в гейте); `test_contracts_are_frozen_strict_and_canonical_digest_is_stable` passed; `HUNT_REPORT.source_refs` = `artifactRefs` | PASS |
| 3 | Policy gate default-deny + kill-switch | В 1332 passed: `test_policy_gate_default_deny_never_allows_external_execute_or_human_tools`, `test_policy_gate_records_tool_decisions_and_denies_external_execute`, `test_kill_switch_fails_run_before_any_stage_write_and_is_audited`, `test_budget_exhaustion_stops_run_before_gate`, `test_p1_budget_race_is_serialized_by_transaction_lock`; egress/socket probes: 0 внешних сокетов; статический AST-запрет сетевых/исполнительных импортов в harness (в гейте) | PASS |
| 4 | AI предлагает — человек решает | Probe self-review: H1/H2/H3 author и requester → 403 + 0 записей; gate-skip 409; H3 REJECT ничего не пишет; memory до H3 = 0; H3 без ручной ревизии → `MEMORY_CANDIDATE_DEFERRED`; с ручной ревизией → `memory.accept`; H1/H2/H3 разрешены только другому REVIEWER | PASS |
| 5 | Tenant isolation | Probe tenant: 11×404 + 11 denial-строк TENANT_SCOPE + ROLE_DENIED; RLS A/B (A/A видит, B/B, B/A, A/B → 0); RLS аудита; 403 self-review/roleless не пишут доменных строк | PASS |
| 6 | Egress = ровно 4 поля | Egress-probe: 4 ключа в `CLOUD_REQUEST_KEYS` и каждом теле, per-call `vault://` (resolves=attempts=2), `<MASKED>` header, `detect_forbidden=={}`, тело отчёта/free-text не уходят; in-contour `socket_guard()`; denylist 0; OpenAPI diff 0 (additive) | PASS |
| 7 | Никакого SIEM execute в M11 | Нет `execution_approvals` и новых миграций (frozen diff 0; `test_migration_chain_is_additive`/schema tests в гейте); Playwright probe: нет `Run in QRadar` в DOM; статический AST-тест `test_s3_s4_modules_have_no_network_or_aql_execution_imports` в гейте; egress-сокетов 0 | PASS |
| 8 | Две сущности гипотез | Playwright probe: термины «аналитическая гипотеза», «хант-гипотеза», «Принята к охоте»; `m11-demo` (2 passed) в гейте; M10 card contract (`hunting/contracts.py`) diff 0; H1 ACCEPT → `ACCEPTED` только у hunt-гипотезы, `analysis.*` не создаётся (probe promoted-ревизия только читается) | PASS |
| 9 | Отдельный HuntOutcome | Outcome-probes: untriaged→`UNDETERMINED`+escalate, TP/UNDETERMINED→`ESCALATE`+`SUSPICIOUS_SECURITY_EVENT` первым, `REFUTED` только в безопасной ячейке, unsafe→`INCONCLUSIVE`; S7 ставит `ESCALATION` первой секцией; `hunting.hunt_hypotheses` статус не мутируется (в `test_m11_outcome` гейта + probe не меняет hypotheses при outcome/H3) | PASS |
| 10 | Память только `memory.accept` на H3 | Probe memory: до H3 `memory.records=0`; H3 без ревизии → deferred/0 memory; H3 с promoted-ревизией → 2 записи `HYPOTHESIS`/`ACCEPTED`, `OBSERVATION`+`DECISION`, retention 1826 дней, `scope_key=harness:<run>`; H3 REJECT → 0; DDL `memory` не менялся (frozen diff 0) | PASS |
| 11 | Запуск и роли | `ANALYST` запускает/вводит итоги (HTTP probes: ANALYST_A создаёт, advance, outcome), `REVIEWER` решает (H1/H2/H3 allowed только REVIEWER_A/REVIEWER_B); roleless → 403 `ROLE_DENIED`; self-review → 403; новых ролей нет (diff 0) | PASS |
| 12 | HUNT_REPORT DRAFT, 0 доставок | Probe memory: 1 `HUNT_REPORT` DRAFT (`hypothesis_id=NULL`, `harness_run_id`, rev 1), deliveries/exports=0, legacy `/products` 200/404/200/409/404; Playwright probe: DRAFT/0 доставок/deferred + SQL `[1,0,0,0,1]`; `test_0046_hunt_report_product.py` и `test_m11_report_memory.py` в гейте | PASS |
| 13 | Границы MVP | `git diff --exit-code 64e52f6..HEAD -- backend/app backend/alembic backend/tests/sql contracts apps/analyst-web/src` → exit 0 (0 изменений продуктового кода/миграций/контрактов); нет новых ролей/воркеров/SIEM execute/free-text полей; `execution_approvals` не создаётся (schema tests в гейте) | PASS |
| 14 | Пайплайн/гейт | Полный гейт exit 0; `ruff` 0, `mypy` 0 (193 файла), `lint-imports` 0 (2 kept/0 broken), UI lint/test/build 0, denylist 0, OpenAPI additive `removed/changed=0`, `generated.ts` byte-stable (SHA256 `6591E0CB…ED310A`), head-pin 0045 active=0, frozen diff 0; push/merge/deploy не выполнялись | PASS |

## 3. TDD RED → GREEN → REFACTOR для новых probes

**RED-0 (отсутствие реализации, `main @ b52a1cc`)** — `backend/tests/test_m11_runtime_probes.py`, скопированный в detached worktree `wt-m11-09-red-base` (`b52a1cc`): **exit 2** (`h09-red-0-base.log`): `ModuleNotFoundError: No module named 'app.modules.harness'` — collection error до реализации M11.

**RED по дефектам/отсутствию инварианта** — одноразовый detached worktree `wt-m11-09-red @ 64e52f6` (мутации не коммитились, после каждой `git checkout --`), GREEN-интерпретатор `wt-m11-09\backend\.venv\Scripts\python.exe`:

| RED | Внесённый дефект (временный, откатан) | Целевой probe | Exit | Ключевой симптом |
| --- | --- | --- | --- | --- |
| R1 | `run_service.require_tenant` → no-op (tenant guard снят) | `test_probe_tenant_404_denial_audit_and_rls_ab` | **1** | `GET /customers/{A}/harness/runs` для ANALYST_B → **200** вместо 404 (`h09-red-1-tenant.log`) |
| R2 | `assert_not_self_review` → no-op + 3 requester-проверки в `human_gates.py` отключены | `test_probe_self_review_h1_author_403_without_writes` | **1** | нет `HARNESS_SELF_REVIEW_DENIED` аудита (DB-дефинер `append_gate_result` остался второй линией и вернул 403) (`h09-red-2-selfreview.log`) |
| R3 | `CLOUD_REQUEST_KEYS` расширен ключом `notes` | `test_probe_egress_spy_four_fields_vault_per_call` | **1** | `Extra items in the left set: 'notes'` (расширение allowlist поймано) (`h09-red-3-egress.log`) |
| R4 | `outcome.py`: untriaged hit → `BENIGN` вместо `UNDETERMINED` | `test_probe_outcome_untriaged_hit_is_undetermined_and_escalates` | **1** | `assert 'BENIGN' == 'UNDETERMINED'` (`h09-red-4-outcome.log`) |
| R5 | `human_gates.py`: `memory_deferred = False` (deferred-путь скрыт) | `test_probe_memory_only_after_h3_and_hunt_report_zero_deliveries` | **1** | `assert False is True` на `memoryDeferred` (`h09-red-5-memory.log`) |
| R6 | `0046` downgrade guard: условие `IF false AND …` (waiver не требуется) | `test_probe_downgrade_guards_0046_0045_0044` | **1** | downgrade без waiver вернул `returncode=0` вместо отказа; `finally` probe вернул БД на 0046 (`h09-red-6-downgrade.log`) |

**GREEN** — те же probes на `HEAD` без мутаций: `23 passed, 1 warning in 42.73s` (`h09-probes-green5.log`); Playwright probe `2 passed (21.9s)` (`h09-pw-probe2.log`); полный гейт — **exit 0**.

**REFACTOR** — косметика без изменения инвариантов: ожидания версий вынесены в константы `REV_0043/0044/0045` (см. «Итерация гейта»); инварианты/assertions не ослаблялись.

## 4. Статика, контракты, denylist, head-pin, заморозка

| Проверка | Exit | Результат / лог |
| --- | --- | --- |
| `uv run --directory backend ruff check .` | **0** | `All checks passed!` (`ruff.log`) |
| `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` (`mypy.log`) |
| `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (`lint-imports.log`) |
| `pnpm --dir apps/analyst-web lint` | **0** | eslint clean (`ui-lint.log`) |
| `pnpm --dir apps/analyst-web test` | **0** | `Test Files 20 passed (20)`, `Tests 97 passed (97)` (`ui-test.log`) |
| `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; JS 511.66 kB / CSS 30.34 kB (`ui-build.log`; предсуществующее предупреждение >500 kB) |
| `uv run --project backend python backend/export_openapi.py`; `pnpm --dir apps/analyst-web generate:api` | **0 / 0** | `openapi-export.log`, `generate-api.log`; SHA256 `openapi.json = 2D360B0D…085BC12`, `generated.ts = 6591E0CB…2ED310A` (совпадают с H-08) |
| `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | diff пуст (после регенерации; export пишет CRLF, git нормализует в LF; рабочее дерево восстановлено `git checkout --`) |
| OpenAPI diff `64e52f6 → HEAD` | **0** | `openapi-diff.json`: `paths added/removed/changed = []/[]/[]`, `schemas added/removed/changed = []/[]/[]`, `other_changed=[]`, `additive=true` (в H-09 контракт не менялся; аддитивность H-03…H-08 подтверждена их evidence) |
| `node scripts/denylist-scan.mjs --require-all …` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 456 text file(s)` (`denylist.log`); цели: `contracts/analyst/openapi.json`, `contracts/operator/openapi.json`, `apps/analyst-web/dist`, `backend/app`, `backend/tests`, `apps/analyst-web/src`. Термины — 5 синтетических canary через `DENYLIST_TERMS` (боевой GitHub secret локально недоступен; CI использует `secrets.DENYLIST_TERMS`); список не коммитился |
| Active head-pin `0045` = 0 | **0** | `openapi-headpin.log`: `ACTIVE_HEAD_PIN_0045_HITS=0` (тот же regex, что в `test_0046_hunt_report_product.py`); 4 guard-теста `test_0043/0044/0045/0046` passed в гейте |
| Заморозка `0043`–`0046`, adapter, vault, agents, M10-карточка | **0** | `git diff --exit-code 64e52f6..HEAD -- backend/app backend/alembic backend/tests/sql contracts apps/analyst-web/src` → 0; `git diff --stat 64e52f6..HEAD` (до docs-коммита) — только 2 новых probe-файла, 2248 insertions, 0 deletions |
| `git diff --check` | **0** | пусто |

## 5. Чистота БД и дерева после всех проб

`EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs` → **exit 0** (`db-prepare.log`: `0046 (head)`, `M3 test database prepared at head 0046.`); затем `psql` (migrator, `PSQL_EXIT=0`, лог `db-clean.log`):

```text
alembic=0046
harness.runs=0 artifacts=0 run_events=0 gate_results=0
hunting.hunt_hypotheses=0 feedback=0 evidence=0
products=0 HUNT_REPORT=0 product_revisions=0 deliveries=0 export_artifacts=0
memory.records=0 relationships=0
audit_events=6 advisory_locks=0
users=6 orgs=6
```

Дерево: `git status --porcelain` пуст после docs-коммита; `main=b52a1cc`, `m11-integration=64e52f6` не тронуты; push/merge/deploy не выполнялись. Временные worktree `wt-m11-09-red`, `wt-m11-09-red-base` и логи — вне репозитория.

## 6. P-4 (живой прогон на реальных данных) — **BLOCKED**, не блокер

Ни один из пунктов ниже не эмулировался как «пройденный»; все canary/фикстуры/модели синтетические (stub/spy/`socket_guard`):

- живой QRadar-лог и реальная выгрузка/поля заказчика (raw logs) — не запрашивались; проверены только редакция/структура на синтетике;
- реальный Threadlinqs (живой feed/токен) — не подключался; используются синтетические feed items;
- реальный облачный LLM-ключ и живой egress — не вызывался; проверен `LLMSpy`/`CloudModelAdapter` с in-memory транспортом (4 поля, per-call `vault://`, 0 сокетов);
- живые PII-правила и живой Vault (секреты/резолв) — не подключались; `vault://` только синтетические ссылки;
- remote CI и боевой `DENYLIST_TERMS` secret — не запускались; локально — синтетические canary-термины;
- deploy/merge в `main`/`m11-integration` — вне scope H-09 (только по письменному GO владельца).

## 7. Отложенные advisory P2/P3 по H-01…H-08 (не блокируют)

Все пункты — из evidence-документов соответствующих тикетов; ни один не нарушает инварианты Rules §0 и не воспроизводится как P0/P1/P2 в H-09 (P0/P1/P2 = 0).

| Тикет | Advisory (ID) | Суть | Почему не блокирует / статус |
| --- | --- | --- | --- |
| H-01 | — | Дизайн-карточки; «open for owner» (TTL строк `harness.*`) | Реализовано по OQ-01…18; TTL — отдельное решение later, append-only не влияет на инварианты |
| H-02 | P3-1…P3-5 | DB не проверяет роль REVIEWER/соответствие gate↔artifact (P3-1); `append_artifact` без `FORBIDDEN_KEYS` в body (P3-2); `create_run` под non-READ COMMITTED (P3-3); порядок проекций/лишний индекс (P3-4); `append_run_event` без `FOR UPDATE` (P3-5) | Defense-in-depth/производительность; app-слой и definer-гварды (self-review, digest, role) закрывают; P2-1…P2-3 закрыты в H-02 P2-раунде |
| H-03 | P2-1, P2-2 (round 2) | Инверсия порядка блокировок PolicyGate/advance; scope-хвосты token/cost/PolicyGate | Закрыты в H-04 (единый lock order, бюджет в PolicyGate); в H-03 не воспроизводились |
| H-04 | P2-1, P2-3; P3-2, P3-4, P3-5 | N+1-скан истории на S2 (P2-1); report-lock на всё время S2 (P2-3); doc drift (P3-2); неполные assert'ы теста бюджета (P3-4); G2-FAIL ключи считаются существующими (P3-5) | Производительность/латентность и точность тестов; семантика P3-5 — намеренная и задокументирована; P2-2 закрыт H-05 |
| H-05 | P2-R1, P2-R2; P3-R1…P3-R4 | `reworkRound` глобально по run (P2-R1); note 4000→500 и `vault://`→422 (P2-R2); порядок проверки роли на M10-маршруте (P3-R1); Python-фильтр feed attachments (P3-R2); legacy H1 `details.techniqueId` (P3-R3); пустая заметка REJECT/REQUEST_CHANGES (P3-R4) | Лимиты кругов соблюдаются (≤2), note валидируется/маскируется, digest-пины проверяются; UX-замечания не нарушают инварианты |
| H-06 | P2-1, P2-2; P3-1…P3-5 | Дубли untriaged hits → 409 `OUTCOME_INTEGRITY_FAILED` (P2-1); G5 не сверяет `untriagedHits` в подделанном теле (P2-2); note H2 необязателен (P3-1); повтор тела после REJECT → 409 `OUTCOME_UNCHANGED` (P3-2); ANALYST может указать `SUSPICIOUS_SECURITY_EVENT` без TP (P3-3); docs-only denylist-hit в `M11-outcome-clean.md` (P3-4); `H2DecisionOut.round` информационный (P3-5) | P2-1/P2-2 требуют экзотического ввода/подделки тела (digest immutable, HTTP-путь не проходит); остальное — UX/доки; G5/вердикт в новых probes считаются кодом и проверены |
| H-07 | P3-1…P3-6 | P3-1…P3-4 объяснены/приняты в round 1; P3-5 (legacy export `SAWarning` на HUNT_REPORT), P3-6 (аудит под migrator) | P3-5 и P3-6 **закрыты в H-08** (409 `NOT_APPROVED` до `session.get`; runtime-чтение аудита); P2-1 закрыт в rework |
| H-08 | P3-2…P3-7 (перенесённые), P3-8…P3-10 (новые) | Stale S0-пины (P3-2); generic `Ошибка: Conflict` (P3-3); активные мутации UI для не-ANALYST (P3-4); OpenAPI не документирует 403/409 (P3-5); дублирование S0-логики (P3-6); гигиена/лишние запросы (P3-7); текст баннера при падении `/harness/runs` (P3-8); notice REJECT не рендерится в rejected-ветке (P3-9, наблюдение O-1); юнит-тесты не покрывают проводку P2-1/P2-4 (P3-10) | P2-1…P2-4 и P3-1 закрыты в rework2 (Reviewer round 2 PASS); остальные — UX-тексты/полнота OpenAPI/тестовая гигиена; фактические состояния UI корректны (H3 REJECT показывает rejected-панель/результат без ложных DRAFT/`memory.accept`), живые пробы H-08 и новые probes зелёные |

## 8. Ограничения

- Код/миграции/контракты H-01…H-08 не менялись; в ветке только 2 probe-файла (коммит `ada141c`) и этот evidence-документ (docs-коммит поверх него).
- Живые SIEM/LLM/Vault/реальные данные не использовались (P-4, §6); denylist локально проверен синтетическими canary-терминами.
- Первый запуск гейта был exit 1 из-за литералов версий в probe-файле, пойманных head-pin guard-тестами; исправлено в probe-файле до финального зелёного гейта (см. §1).
- Reviewer-проход H-09 — отдельный шаг (за Chief of Staff / Reviewer); данный документ фиксирует Verifier-вердикт READY.
