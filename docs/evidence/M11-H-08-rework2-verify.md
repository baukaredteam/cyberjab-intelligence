# M11 H-08 rework 2 — независимая re-verify (round 3)

- **Вердикт: READY.** Дельта `ce0ccd8..090ce3b` соответствует P2-1…P2-4; полный гейт `scripts/test.ps1 -DbTests -E2E` — **exit 0** (799.7s): SQL-пробы `0027–0046` 19/19 PASS, pytest **1309 passed**, vitest **20 файлов / 97 тестов**, Playwright **17 passed**. Независимые пробы подтвердили: G2-связка ×5 — **5/5 exit 0** (`unexpected=0`, `gate_failures=0`); живой HTTP `report-run-context` — 404/403 + корректный denial-аудит и RLS, 200 — 0 записей; живой UI H3 REJECT — честная панель/результат и 0 продуктов/памяти/доставок; инъекция 500 на timeline — `harness-timeline-error` + retry, M10-решение доступно и после retry всё восстанавливается.
- **Ветка:** `m11-08-ui`; проверяемая вершина: `090ce3b0d647ecae21dec3b4fdcda603b7ec1a57` (`docs(M11-H-08): add rework 2 evidence`); rework-код: `6a0cbfa` (`fix(M11-H-08)…`) поверх RED-тестов `6aac411`; дельта `ce0ccd8..090ce3b`: **12 файлов, +870/−62**.
- **База:** `main = b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`, `m11-integration = 786a68962c2098070255c5d97769c24cf459bcc0` — не тронуты; push/merge/deploy не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08` (дерево чистое до этого docs-коммита).
- **БД:** disposable `cyberjab_test` @ `localhost:5432`, head `0046` (runtime `cyberjab_app`, migrator `cyberjab_migrator`).
- **Дата:** 2026-12-23 (Pacific) / 2026-12-24 UTC (логи).
- **Логи/артефакты:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\h08r2-reverify\` (`gate.log`, `gate-exit.log`, `gate-artifacts\summary.json`, `g2-loop.log`, `g2-1..5\summary.json`, `probe_api_reverify.json`, `probe_api_reverify.log`, `probe-reject.log`, `probe-reject\summary.json`, `p24-ui-probe.json`, `probe-p24.log`, `targeted-pytest.log`, `h03-probe.log`, `scenario-static.log`, `scenario-counts.log`, статические логи и JSON).
- **Код не правился**; в ветку добавлен только этот evidence-файл (docs-коммит поверх `090ce3b`). Временные Playwright-пробы создавались вне индекса и удалены после прогонов.

## 1. Дельта `ce0ccd8..090ce3b` и сохранность сценария

- `git diff --name-status ce0ccd8..090ce3b`: 11 продуктовых/тестовых файлов + `docs/evidence/M11-H-08-rework2.md`; стат совпадает с брифом (12 файлов, +870/−62).
- **P2-1:** `hooks.ts` — `harnessInvalidationKeys` возвращает точный ключ timeline `["harness-timeline", identity, customerId, runId]` только при переданном `runId`; `invalidateHarness` вызывается с `variables.runId` в **6** мутациях (`advance`, `cancel`, `outcome`, H1, H2, H3); дубль инвалидации `hunt-hypothesis` в H1 удалён. В `m11-demo.spec.ts` — ровно **5** добавленных `waitForLoadState("networkidle")` (L538, 593, 613, 673, 702), включая H1 перед следующим `goto`.
- **P2-2:** `harness_routes.py` — общий `enforce_harness_read_scope` (`require_tenant` + `require_role` → `_record_denial`); `router.py` — `report_run_context` вызывает только его. В `harness_routes.py` **10** роутов и **10** вызовов `_record_denial` в `except _DENIED`; иных `require_tenant`/`require_role` в роутах нет, обходного пути нет.
- **P2-3:** `h3Notices.ts` + ветка REJECT в `HarnessH3Result`/`HarnessReportDraftPanel`/`HarnessReviewPanels`; REJECT показывает «не публиковался / память не записывалась / 0 доставок / HUMAN_REJECTED», без DRAFT-пилюли и `memory.accept`; ACCEPT-ветки не изменены по смыслу.
- **P2-4:** `useHarnessTimelines` возвращает `pendingRunIds/failedRunIds/retry`; `huntReviewControls` разблокирует M10 после settle, `HarnessTimelineError` с кнопкой повтора показывается в harness-блоке.
- **Сценарий §5.1 не ослаблен:** `runStep` — **13** (L429, 455, 466, 482, 505, 542, 558, 597, 617, 652, 677, 706, 760); `assertNoSensitiveDom` — **10**; canary `CANARY_M11_PII_198.51.100.77` / `CANARY_M11_SECRET_sk-do-not-render` на месте; 360px-метрики `scrollWidth <= client+1` и `setViewportSize({width:360})` на месте; self-review `/self-review|403/i`, ручная `PROMOTED_REVISION_ID`, `0 доставок`, повторный запуск и SQL-проверки дублей не менялись. `apps/analyst-web/e2e/support/evidence.ts` относительно `ce0ccd8` — **diff 0**; `m11-demo.spec.ts` изменён только 5 добавленными ожиданиями сети.

## 2. Полный гейт (`scripts/test.ps1 -DbTests -E2E`) — exit 0

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:M1_ARTIFACTS_DIR='C:\Users\b.tole\AppData\Local\Temp\2\opencode\h08r2-reverify\gate-artifacts'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

- **Exit code 0**, `GATE_EXIT=0 ELAPSED_SEC=799.7`; БД дважды пересобрана до `0046` (перед pytest и перед Playwright).
- SQL-пробы `0027–0046`: **19/19 PASS** (`0027 ASSESSMENT`, `0027 REVIEW POLICY`, `0028`, `0029`, `0030`, `0031`, `0032`, `0033`, `0034`, `0035`, `0036`, `0037`, `0040`, `0041`, `0042`, `0043`, `0044`, `0045`, `0046`).
- pytest: **`1309 passed, 1 warning in 600.78s`** (предсуществующий `StarletteDeprecationWarning`).
- vitest: **`Test Files 20 passed (20)`**, **`Tests 97 passed (97)`**.
- Playwright: **`17 passed (2.4m)`** (включая `m11-demo` 2 passed; `m10-demo` 3, `m10-hunt-ui` 5, `m9-06-ui`, `m1-runtime` и др.).
- `gate-artifacts\summary.json`: `verdict=PASS`, `commit_sha=090ce3b0…`, `branch=m11-08-ui`, `working_tree_dirty=false`, `steps=86`, `gate_failures=0`, `unexpected_errors=0`, `console.errors=0`, `network={total:430, failed:4, http_4xx:0, http_5xx:0}`; 4 `failed` — ожидаемые abort'ы deliberate restart в других спеках (`expected_transition_events`).

## 3. Независимые пробы

### P2-1 — G2-связка ×5 (`m10-demo + m10-hunt-ui + m11-demo`)

Перед каждой итерацией: `EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs` → exit 0; `M1_ARTIFACTS_DIR=…\g2-<i>`; `pnpm --dir apps/analyst-web exec playwright test e2e/m10-demo.spec.ts e2e/m10-hunt-ui.spec.ts e2e/m11-demo.spec.ts --reporter=line`.

| Итерация | Prepare | Playwright | Exit | `summary.json` (`m11-demo`) | Elapsed |
| --- | --- | --- | --- | --- | --- |
| 1 | 0 | 10 passed | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:272, failed:0, 4xx:0, 5xx:0}` | 72.9s |
| 2 | 0 | 10 passed | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:272, failed:0, 4xx:0, 5xx:0}` | 73.2s |
| 3 | 0 | 10 passed | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:272, failed:0, 4xx:0, 5xx:0}` | 73.1s |
| 4 | 0 | 10 passed | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:272, failed:0, 4xx:0, 5xx:0}` | 72.8s |
| 5 | 0 | 10 passed | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:268, failed:0, 4xx:0, 5xx:0}` | 73.1s |

Итог: **5/5 exit 0**, все 50 Playwright-тестов зелёные, `unexpected=0`, `gate_failures=0`, `network.failed=0`, `4xx/5xx=0`.

### P2-2 — живой HTTP `GET …/harness/report-run-context` (uvicorn `127.0.0.1:8017`, health 200)

| Проба | HTTP | Аудит/RLS | Побочные записи |
| --- | --- | --- | --- |
| ANALYST_A / REVIEWER_A (свой tenant) | **200 / 200**, корректный `RunContextDraft` | `HARNESS_ACCESS_DENIED` для обоих = **0** | дельта строк = **0** (повторно тоже 0) |
| ANALYST_B на tenant A | **404** | 1 строка: `action=HARNESS_ACCESS_DENIED`, `object_type=harness_runs`, `object_id=CUSTOMER_A`, `customer_id=NULL`, `attempted_customer_id=CUSTOMER_A`, `payload={reason:TENANT_SCOPE, endpoint:/api/analyst/v1/customers/{A}/harness/report-run-context, method:GET}`, `correlation_id` заполнен; runtime B видит **0** (fail-closed RLS) | продуктов/памяти/gate не создано |
| roleless A (доступ к A без ANALYST/REVIEWER) | **403** | 1 строка: `object_type=harness_runs`, `object_id=CUSTOMER_A`, `customer_id=CUSTOMER_A`, `attempted_customer_id=NULL`, `payload={reason:ROLE_DENIED, endpoint:…, method:GET}`, `correlation_id` заполнен; RLS: A видит **1**, B видит **0** | продуктов/памяти/gate не создано |

### P2-3 — живой UI H3 REJECT + API/DB ACCEPT/REJECT

- **UI H3 REJECT** (временная Playwright-проба по сценарию `m11-demo` с заменой H3-шага на REJECT; удалена после прогона): **exit 0**, `2 passed (26.3s)`; `summary.json`: `verdict=PASS`, `steps=10`, `gate_failures=0`, `unexpected=0`, `network={total:95, failed:0}`. После REJECT видны `harness-h3-result` («H3 REJECT · HUMAN_REJECTED», «не публиковался», «0 доставок», `harness-h3-memory-result` = «память не записывалась», без `memory.accept`/`HUNT_REPORT DRAFT`) и rejected-панель `harness-report-draft` (`REJECTED · 0 доставок`, `harness-h3-status` с «H3 REJECT… HUMAN_REJECTED… память не записывалась», без «Черновик · 0 доставок», «остаётся DRAFT», `memory.accept`, «HUNT_REPORT DRAFT создан»). SQL пробы: `[products, memory, deliveries, h3_reject_human_rejected, h3_accept, rejected_artifact] = [0,0,0,1,0,1]`.
- **API/DB H3 ACCEPT с ручной ревизией:** HTTP 200, `memoryRecordIds=2`, `productId/productRevisionId` заполнены, run `COMPLETED/DONE`; БД: `hunt_report_products=1`, `product_revisions=1`, `deliveries=0`, `memory_delta=2`, gate `H3 ACCEPT / HUNT_PUBLISHED` = **1**.
- **API/DB H3 REJECT (отдельный run):** HTTP 200, `productId=null`, `productRevisionId=null`, `memoryRecordIds=[]`, `memoryDeferred=false`, gate `H3 REJECT / HUMAN_REJECTED`; run `COMPLETED/DONE`; артефакт `HUNT_REPORT_DRAFT` = `REJECTED`; дельта БД по продукту/ревизиям/доставкам/памяти = **0** (изменились только `run_events +3`, `gate_results +1`, `audit_events +1`).
- **Наблюдение O-1 (не блокер):** на странице Run после H3 REJECT локальный form-notice `harness-review-notice` не рендерится (панель переключается на rejected-ветку), поэтому текст `h3PanelNotice(REJECT)` в этом месте не виден; фактическое состояние показывают rejected-панель и `HarnessH3Result`, ложных DRAFT/`memory.accept` нет. В очереди H3 `h3QueueNotice` остаётся фактическим (Vitest).

### P2-4 — ошибка timeline не блокирует M10-решения (живой Playwright)

На baseline сначала `m10-hunt-ui` (1 тест-сид, 2 M10-карточки), затем полный `m11-demo` (создан harness-run); временная проба с перехватом `…/harness/runs/*/timeline` → 500 удалена после прогона.

- **Exit 0**, `1 passed (9.6s)`; `p24-ui-probe.json`: `status=PASS`, `timeline500=2`, `m10Before=2`, `m10After=1`, `retryRecovered=true`, `m10AcceptEnabledAfterRetry=true`. Два ожидаемых console-error — только от инъецированных 500.
- При 500 на timeline виден `harness-timeline-error` с текстом «Решения по M10-гипотезам доступны» и кнопка `harness-timeline-retry`; M10-карточки (`hunt-review-item`, 2 шт.) кликабельны, `hunt-review-accept` **enabled**, решение ACCEPT прошло (уведомление «Гипотеза принята», карточек стало 1), ошибка timeline при этом оставалась.
- После снятия инъекции клик retry → timeline GET вернули **2×HTTP 200**, `harness-timeline-error` исчез, оставшаяся M10-карточка снова открывается и `hunt-review-accept` enabled. Vitest-юниты `harness-p2.test.tsx` (включая `HarnessTimelineError`) входят в 97/97.

## 4. Регресс backend и P-3/M10

- Целевой pytest (`test_m11_s3_s4_h1`, `test_m11_report_memory`, `test_m11_outcome`, `test_m11_s0_s2`, `test_m11_core`, `test_0046_hunt_report_product`, `test_openapi_contract`, `test_m10_hunt_card`, `test_m10_review`, `test_m10_sigma_aql`, `test_m10_demo`, `test_m10_ui_contract`): **exit 0, 261 passed, 1 warning in 85.14s** (лог `targeted-pytest.log`).
- H-03 probe (`probe_h03_regress_h08.py`, re-verify-копия): **exit 0**, `SUMMARY {"total": 25, "passed": 25, "failed": 0, "cleanup_counts": [0, 0, 0]}` (лог `h03-probe.log`).
- P-3/M10 smoke: M10 backend-файлы (`test_m10_*`) — в целевом pytest 261 passed; M10 UI-смоук `m10-demo` (3) + `m10-hunt-ui` (5) зелёные в каждой из 5 G2-связок и в полном гейте; P-3 не входил в продуктовую дельту.

## 5. Статика, контракты, denylist, замороженные файлы

| Проверка | Exit | Результат |
| --- | --- | --- |
| `pnpm --dir apps/analyst-web lint` | **0** | eslint clean |
| `pnpm --dir apps/analyst-web test` | **0** | `Test Files 20 passed (20)`, `Tests 97 passed (97)` |
| `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; JS 511.66 kB (gzip 142.18), CSS 30.34 kB; предсуществующее предупреждение >500 kB |
| `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` |
| `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| `uv run --project backend python backend/export_openapi.py`; `pnpm --dir apps/analyst-web generate:api` | **0 / 0** | SHA-256 стабильны: `openapi.json` `2D360B0DEF64507B25BC3E90267B5D65535AE65429F9827678A113BA1085BC12`; `generated.ts` `6591E0CB5AFE5788CEB8B62A11D27D41A6908B06C1C39B5C683003AA72ED310A` |
| `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | diff пуст |
| OpenAPI diff `786a689 → HEAD` | **0** | ADDITIVE: `paths_added=[/api/analyst/v1/customers/{customer_id}/harness/report-run-context]`, `paths_removed=[]`, `paths_changed=[]`; `schemas_added=[RelevanceAssessment, RunContextDraft, RunContextTrigger, Scope]`, `schemas_removed=[]`, `schemas_changed=[]`, `other_changed=[]` |
| `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)`; `missing_targets=0` |
| `denylist-scan.mjs --require-all` по 36 изменённым файлам ветки | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 36 text file(s)`; `missing_targets=0` |
| `git diff --exit-code 786a689..HEAD` по `0043`–`0046` миграциям, `cloud_model_adapter.py`, `vault_writer.py`, `modules/agents`, `hunting/contracts.py`, `harness/contracts.py` | **0** | diff пуст |
| `git diff --check 786a689..HEAD` | **0** | пусто |

## 6. Чистота БД и ветки после всех проб

`EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs` → **exit 0**; затем `psql` (migrator, `PSQL_EXIT=0`, лог `db-clean.log`):

```text
alembic=0046
harness.runs=0 artifacts=0 run_events=0 gate_results=0
hunting.hunt_hypotheses=0 feedback=0 evidence=0
products=0 HUNT_REPORT=0 product_revisions=0 deliveries=0 export_artifacts=0
memory.records=0 relationships=0
audit_events=6
advisory_locks=0
probe_leftovers_users=0 orgs=0
meridian_profiles=1 meridian_inventory=0
```

Перед этим docs-коммитом: `HEAD=090ce3b` (`m11-08-ui`), `main=b52a1cc`, `m11-integration=786a689`, `git status --porcelain` — пусто; временные `zz-verifier-*.spec.ts` удалены.

## 7. Ограничения

- Код не правился; в ветку добавлен только этот файл (docs-коммит поверх `090ce3b`). `main`/`m11-integration` не тронуты; push/merge/deploy и remote CI не выполнялись.
- Живые SIEM/LLM/Vault/реальные данные не использовались (P-4); все canary/фикстуры синтетические.
- Проба P2-4 намеренно возвращала 500 на timeline и зафиксировала 2 ожидаемых console-error от инъекции; вне инъекции `unexpected=0` в G2-прогонах и полном гейте.
- Наблюдение O-1 (отсутствие transient form-notice на Run-странице после H3 REJECT при наличии фактической rejected-панели/результата) не блокирует P2-3 и вынесено как замечание, не требующее rework по текущим критериям.
