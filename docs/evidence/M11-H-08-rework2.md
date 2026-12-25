# M11 H-08 rework 2 — закрытие P2-1…P2-4 ревью

- **Статус: READY (rework 2).** Reviewer PASS (`M11-H-08-review.md`: P0=0, P1=0) не ослаблен; все четыре P2 advisory закрыты RED→GREEN тестами и кодом. P3 не трогались, кроме тривиального удаления дубля инвалидации `hunt-hypothesis` в `useDecideHarnessH1` (P3-1).
- **Ветка:** `m11-08-ui`; **код:** `6aac411` (`test(M11-H-08): add failing tests for review P2-1..P2-4`, RED) → `6a0cbfa` (`fix(M11-H-08): close review P2-1..P2-4 (invalidation, denial audit, H3 reject copy, queue isolation)`, GREEN); этот docs-файл добавлен docs-коммитом поверх `6a0cbfa`.
- **База:** `main = b52a1cc`, `m11-integration = 786a689` — не тронуты; push/merge/deploy не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08` (дерево чистое).
- **БД:** disposable `cyberjab_test` @ head `0046` (runtime `cyberjab_app`, migrator `cyberjab_migrator`).
- **Дата:** 2026-12-23 (Pacific) / 2026-12-24 UTC (логи).
- **Логи и артефакты прогонов:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\h08-rework2\` (`red-vitest.log`, `red-backend.log`, `green-vitest-harness.log`, `green-backend.log`, `lint.log`, `vitest.log`, `build.log`, `ruff.log`, `mypy.log`, `lint-imports.log`, `openapi-export.log`, `generate-api.log`, `denylist-*.log`, `gate.log`, `gate-artifacts\summary.json`, `g2-prepare-1..5.log`, `g2-1..5.log`, `g2-1..5\summary.json`, `final-prepare.log`, `db-clean.log`).

---

## 1. Что изменено по пунктам

### P2-1 — флейк O-1: точечная инвалидация timeline + ожидание refetch перед навигацией

- `apps/analyst-web/src/features/harness/hooks.ts`:
  - добавлена `harnessInvalidationKeys(context, customerId, runId?)`; при наличии `runId` ключ timeline — точный `["harness-timeline", identity, customerId, runId]` вместо префикса на все run'ы тенанта; без `runId` (create) timeline не инвалидируется вовсе;
  - `invalidateHarness(..., runId?)` проходит по этим ключам; все мутации с `variables.runId` (`advance`, `cancel`, `outcome`, `H1`, `H2`, `H3`) передают `variables.runId`;
  - из `useDecideHarnessH1` удалён дубль инвалидации `["hunt-hypothesis", …]` (P3-1, тривиально).
- `apps/analyst-web/e2e/m11-demo.spec.ts`: `await page.waitForLoadState("networkidle")` после H1-решений (перед `page.goto` на следующий шаг), после outcome-шага, после H2-решения, после H3-решения и после 360px-шага. Evidence-gate (`e2e/support/evidence.ts`) не менялся — `requestfailed` под `/api/` по-прежнему `unexpected`.
- Эффект в сети: в G2-прогонах `timeline`-запросов 27/29/29/29/29 (ранее после каждого решения перезапрашивались timeline всех run'ов); `network.failed=0` во всех 5 прогонах.

### P2-2 — denial-аудит `GET …/harness/report-run-context`

- `backend/app/interfaces/analyst_api/harness_routes.py`: добавлен `enforce_harness_read_scope(request, identity, customer_id)` — тот же `require_tenant`/`require_role` в `try/except _DENIED` с вызовом общего `_record_denial` (тот же путь и формат аудита, что у 11 harness-роутов).
- `backend/app/interfaces/analyst_api/router.py`: `report_run_context` принимает `request: Request` и вызывает `enforce_harness_read_scope` вместо прямых `require_tenant`/`require_role`; пути/схемы/OpenAPI не менялись.
- `backend/tests/test_m11_s3_s4_h1.py`: новый `@db` тест `test_db_report_run_context_denials_are_audited_and_tenant_scoped`:
  - 200 для ANALYST/REVIEWER → 0 записей `HARNESS_ACCESS_DENIED`;
  - чужой `ANALYST_B` → 404 + 1 строка `HARNESS_ACCESS_DENIED` (`reason=TENANT_SCOPE`, `endpoint=/api/analyst/v1/customers/{A}/harness/report-run-context`, `method=GET`, `actor=ANALYST_B`, `object_type=harness_runs`, `object_id=CUSTOMER_A`, `customer_id=NULL`, `attempted_customer_id=CUSTOMER_A`);
  - пользователь с доступом к тенанту A без ролей ANALYST/REVIEWER → 403 + 1 строка `HARNESS_ACCESS_DENIED` (`reason=ROLE_DENIED`, `customer_id=CUSTOMER_A`, `attempted_customer_id=NULL`);
  - RLS-видимость под runtime-ролью (`apply_identity_scope`): `ROLE_DENIED` виден для `(CUSTOMER_A)`, не виден для `(CUSTOMER_B)`; `TENANT_SCOPE` (customer_id NULL) runtime-роли не виден — fail-closed; счётчики `harness.runs/artifacts`, `hunting.hunt_hypotheses`, `products.products`, `memory.records` по CUSTOMER_A = 0.

### P2-3 — честные тексты H3 REJECT

- Новый `apps/analyst-web/src/features/harness/h3Notices.ts`: `h3QueueNotice` (REJECT: «H3 REJECT: отчёт отклонён · HUNT_REPORT не создан · память не записана · 0 доставок.»; ACCEPT без ревизии: `MEMORY_CANDIDATE_DEFERRED`; ACCEPT с ревизией: как было) и `h3PanelNotice` (REJECT — фактическое состояние; ACCEPT — как было).
- `HarnessReviewPanels.tsx`: notice очереди H3 строится через `h3QueueNotice`; `HarnessH3Result.tsx`: для REJECT — «Продукт HUNT_REPORT не создан (не публиковался) · 0 доставок», строка памяти «память не записывалась» (без `memory.accept`), гейт `H3 REJECT · HUMAN_REJECTED`; ACCEPT (с ревизией/без) — как было.
- `HarnessReportDraftPanel.tsx`: при `reportArtifact.status === "REJECTED"` вместо DRAFT-панели рисуется компактное состояние `harness-report-draft`: пилюля `REJECTED · 0 доставок`, notice «H3 REJECT: продукт не публиковался, память не записывалась, 0 доставок. Run: COMPLETED / DONE · гейт H3 REJECT / HUMAN_REJECTED», без секций черновика/кандидатов/«Черновик · 0 доставок»/«остаётся DRAFT»/`memory.accept`; ACCEPT-путь не менялся.
- E2E-ассерт на REJECT не добавлялся: сценарий §5.1 (`m11-demo`, 13 шагов) не расширялся/не ослаблялся; REJECT покрыт Vitest-тестами (3 новых: `HarnessH3Result`, `h3QueueNotice`, rejected-панель `HarnessReportDraftPanel`).

### P2-4 — ошибка timeline не блокирует M10-решения

- `hooks.ts`: `useHarnessTimelines` теперь возвращает `{ timelines, pendingRunIds, failedRunIds, retry }` (успешные, ожидающие и упавшие run'ы раздельно; `retry` перезапрашивает только упавшие запросы).
- `HuntReviewQueuePage.tsx`: `harnessSettled = harnessRunsQuery.status !== "pending" && pendingRunIds.length === 0`; упавший timeline считается завершённым (settled) и больше не блокирует M10; выделена чистая `huntReviewControls({ binding, harnessSettled, canDecide, pending })` — harness-карточка решается по своему binding, M10-карточка доступна сразу после settle (включая ошибку). В H1-вкладке при `harnessFailed` показывается `HarnessTimelineError` с кнопкой «Повторить загрузку harness» (`data-testid="harness-timeline-error"` / `"harness-timeline-retry"`), очередь и действия M10 остаются доступными.
- `HarnessReviewPanels.tsx`: принимает `pendingRunIds`, `failedRunIds`, `onRetry`; при упавших timeline показывает `HarnessTimelineError` с retry вместо бесконечного «Загрузка H3…»; успешно загруженные панели продолжают рисоваться. `retry: false` у запросов сохранён; повтор — явной кнопкой.

---

## 2. RED → GREEN (логи в `h08-rework2\`)

| Пункт | RED на `6aac411` | GREEN на `6a0cbfa` |
| --- | --- | --- |
| P2-1 | `vitest harness-p2.test.tsx`: обе проверки `harnessInvalidationKeys` падают (`TypeError: harnessInvalidationKeys is not a function`) | `pnpm --dir apps/analyst-web test`: **exit 0, 20 files / 97 tests passed** (в `harness-p2.test.tsx` 7/7) |
| P2-2 | `pytest -q tests/test_m11_s3_s4_h1.py -k report_run_context_denials`: **exit 1, 1 failed** — `assert set(rows) == {ANALYST_B, ROLELESS_A}` получил `set()` (0 denial-строк); логи сначала показали 404/403 | `pytest -q tests/test_m11_s3_s4_h1.py -k report_run_context`: **exit 0, 2 passed, 22 deselected** (включая существующий draft-тест) |
| P2-3 | `vitest`: `HarnessH3Result` показывает `HUNT_REPORT DRAFT не создан` + `memory.accept · записей памяти 0` без «не публиковался»/«память не записывалась»; `h3QueueNotice` отсутствует; rejected-панель содержит «Черновик · 0 доставок» и «остаётся DRAFT» | `vitest`: 3 новых теста P2-3 + прежние ACCEPT-тесты `harness.test.tsx` зелёные |
| P2-4 | `vitest`: `huntReviewControls` отсутствует; `HarnessReviewPanels` с `failedRunIds=["run-2"]` рендерит «Загрузка H3…» без error/retry | `vitest`: `huntReviewControls` (binding/settled/pending) и рендер error-блока с кнопкой retry зелёные |

RED-лог: `red-vitest.log` — `Test Files 1 failed (1)`, `Tests 7 failed (7)`, `VITEST_EXIT=1`; `red-backend.log` — `1 failed, 23 deselected, 1 warning`, `PYTEST_EXIT=1`.
GREEN-лог: `green-vitest-harness.log` — `Test Files 2 passed (2)`, `Tests 10 passed (10)`, `VITEST_EXIT=0`; `green-backend.log` — `2 passed, 22 deselected`, `PYTEST_EXIT=0`.

Примечание по RED-коммиту: после первого GREEN-прогона в самом новом backend-тесте исправлены ожидания самого теста (`endpoint` в аудите — путь без query, как `request.url.path`; очистка синтетического roleless-пользователя и его audit-строк в `finally`) — это входит в `6a0cbfa`, продакшн-код на эти правки не влиял.

---

## 3. Полный гейт (`scripts/test.ps1 -DbTests -E2E`) — exit 0

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:M1_ARTIFACTS_DIR='C:\Users\b.tole\AppData\Local\Temp\2\opencode\h08-rework2\gate-artifacts'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -RepoRoot C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08 -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`, `GATE_EXIT=0 ELAPSED_SEC=810.4`), лог `gate.log`, сводка `gate-artifacts\summary.json`.
- Подготовка БД: `M3 test database prepared at head 0046.` дважды (перед pytest и перед Playwright); downgrade/upgrade `0001 ↔ 0046`.
- SQL-пробы: **19/19 PASS** — `0027 ASSESSMENT`, `0027 REVIEW POLICY`, `0028 HYPOTHESIS VALIDATION`, `0029 PROVIDER BUDGET`, `0030 APPROVED EXPORT`, `0031 DELIVERY/FEEDBACK`, `0032 SCOPED FTS`, `0033 RELATIONAL MEMORY`, `0034 ENVIRONMENT`, `0035 FEED`, `0036 ONBOARDING`, `0037 AGENT`, `0040 EGRESS`, `0041 LINK`, `0042 TENANT REPORT`, `0043 AGENT CONTROL`, `0044 HUNT HYPOTHESIS`, `0045 HARNESS`, `0046 HUNT_REPORT`.
- pytest: **`1309 passed, 1 warning in 611.73s (0:10:11)`** (warning — предсуществующий `StarletteDeprecationWarning`).
- vitest: **`Test Files 20 passed (20)`**, **`Tests 97 passed (97)`**.
- Playwright: **`17 passed (2.4m)`** (15 прежних + 2 `m11-demo`; 13 шагов §5.1, `m10-demo`, `m10-hunt-ui`, `m9-06-ui`, `m1-runtime` и др. зелёные).
- Evidence summary полного прогона: `verdict=PASS`, `commit_sha=6a0cbfa…`, `branch=m11-08-ui`, `working_tree_dirty=false`, `steps=86`, `gate_failures=0`, `unexpected_errors=0`, `network={total:430, failed:4, http_4xx:0, http_5xx:0}` (4 `failed` — ожидаемые abort'ы при рестартах в других спеках, учтены в `expected_transition_events`).

---

## 4. Связка G2 ×5 (`m10-demo + m10-hunt-ui + m11-demo`)

Перед каждой итерацией: `EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs` → exit 0; `M1_ARTIFACTS_DIR=…\g2-<i>`; `pnpm --dir apps/analyst-web exec playwright test e2e/m10-demo.spec.ts e2e/m10-hunt-ui.spec.ts e2e/m11-demo.spec.ts --reporter=line`.

| Итерация | Prepare | Playwright | Exit | `summary.json` (m11-demo) | timeline GET |
| --- | --- | --- | --- | --- | --- |
| 1 | 0 | 10 passed (1.2m) | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:270, failed:0, 4xx:0, 5xx:0}` | 27 |
| 2 | 0 | 10 passed (1.2m) | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:272, failed:0, 4xx:0, 5xx:0}` | 29 |
| 3 | 0 | 10 passed (1.2m) | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:268, failed:0, 4xx:0, 5xx:0}` | 29 |
| 4 | 0 | 10 passed (1.2m) | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:272, failed:0, 4xx:0, 5xx:0}` | 29 |
| 5 | 0 | 10 passed (1.2m) | **0** | `verdict=PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:272, failed:0, 4xx:0, 5xx:0}` | 29 |

Итог: **5/5 зелёные, 0 падений, 0 `ERR_ABORTED`, 0 `gate_failures`, 0 `unexpected_errors`, 0 failed/4xx/5xx в сети**.

---

## 5. Статика, контракты, замороженные файлы, denylist

| Проверка | Exit | Результат |
| --- | --- | --- |
| `pnpm --dir apps/analyst-web lint` | **0** | eslint clean (вывода нет) |
| `pnpm --dir apps/analyst-web test` | **0** | 20 files / 97 tests passed |
| `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; JS 511.66 kB (gzip 142.18), CSS 30.34 kB; предупреждение >500 kB предсуществующее |
| `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` |
| `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| `uv run --project backend python backend/export_openapi.py` + `pnpm --dir apps/analyst-web generate:api` | **0 / 0** | SHA-256 до=после: `openapi.json` `2D360B0DEF64507B25BC3E90267B5D65535AE65429F9827678A113BA1085BC12`; `generated.ts` `6591E0CB5AFE5788CEB8B62A11D27D41A6908B06C1C39B5C683003AA72ED310A` |
| `git diff --exit-code -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` | **0** | diff пуст (байт-стабильны) |
| OpenAPI diff `786a689 → HEAD` | — | **ADDITIVE**: `paths_added=[/api/analyst/v1/customers/{customer_id}/harness/report-run-context]`, `paths_removed=[]`, `paths_changed=[]`; `schemas_added=[RelevanceAssessment, RunContextDraft, RunContextTrigger, Scope]`, `schemas_removed=[]`, `schemas_changed=[]` |
| `denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)`; `missing_targets=0` |
| `denylist-scan.mjs --require-all` по изменённому коду/тестам/папке `features/harness` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 19 text file(s)`; `missing_targets=0` |
| `git diff --exit-code 786a689..HEAD --` `0043_m9_agent_control.py`, `0044_m10_hunt_hypotheses.py`, `0045_harness_schema.py`, `0046_hunt_report_product.py`, `harness/contracts.py`, `hunting/contracts.py`, `modules/agents`, `cloud_model_adapter.py`, `vault_writer.py` | **0** | diff пуст |
| `git diff --check 786a689..HEAD` | **0** | пусто |

---

## 6. Чистота БД и ветки

После всех прогонов: `EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs` → exit 0, затем `psql -X -w -tA -c …` (лог `db-clean.log`, `PSQL_EXIT=0`):

```text
alembic=0046|harness.runs=0|harness.artifacts=0|gate_results=0|hunt_hypotheses=0|products=0|deliveries=0|memory=0
```

`git status --porcelain` до docs-коммита: 0 строк; `main=b52a1cc`, `m11-integration=786a689`, код-вершина ветки `m11-08-ui=6a0cbfa`.

---

## 7. Ограничения

- Push/merge/deploy не выполнялись; remote CI не запускался.
- Живые SIEM/LLM/Vault/реальные данные не использовались (P-4).
- P3-2…P3-7 не трогались (advisory); P3-1 закрыт в части веера инвалидаций удалением дубля и сужением ключа timeline.
- Повторный независимый ревью/verify этого rework-раунда — за Reviewer/Verifier.
