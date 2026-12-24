# M11 H-08 rework — независимая re-verify (round 2)

- **Вердикт: READY** — блокер B-1 из `M11-H-08-verify.md` (изоляция сида `m11-demo` от общих tenant-ревизий) закрыт и подтверждён независимо: RED на `eda5c47` (exit 1, `uq_profile_revisions_no`) → GREEN на `c78a2ef`; полный гейт `scripts/test.ps1 -DbTests -E2E` — **exit 0**; Playwright **17 passed** (15 + 2 `m11-demo`), pytest **1308 passed**, vitest **19 файлов / 90 тестов**, SQL-пробы `0027–0046` PASS; статика, контракты, denylist и замороженные файлы чисты; БД после проб чистая.
- **Оговорка O-1 (не блокер rework, см. §7):** в 1 из 5 совместных прогонов `m10-demo + m10-hunt-ui + m11-demo` (первый G2) проявился intermittent флейк evidence-gate — `GET …/timeline (net::ERR_ABORTED)` при навигации сразу после H1 REJECT; 3/3 повтора G2 и полный гейт зелёные. Причина — в неизменённых `HuntReviewQueuePage` / `invalidateHarness` / `watchPage`, не в дельте rework.
- **Ветка:** `m11-08-ui`; проверяемый tip: `c78a2ef4ab5bf7304a39c4e3ae55acc4300f0339` (`docs(M11-H-08): add rework evidence for E2E seed isolation`); rework-код: `110789b90294fdd1719ebc11905f3cb5e6fc537b` (родитель `eda5c4758f6ab2f38e5032c9ac861f408f48bbd9`); до rework (мой прошлый receipt): `af06b063e228fcae8d21e1e28a096a3ac516adc1`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08`.
- **База:** `m11-integration @ 786a68962c2098070255c5d97769c24cf459bcc0`, `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронуты; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0046`, роли `cyberjab_app` (runtime) / `cyberjab_migrator` (DDL/seed).
- **Дата:** 2026-12-23 (Pacific) / 2026-12-24 UTC (логи).
- **Код не правился**; в ветку добавлен только этот evidence-файл (docs-коммит поверх `c78a2ef`).
- **Проверено против:** брифа Chief of Staff на re-verify round 2, `M11-H-08-verify.md` (B-1), `M11-H-08-rework.md`, `M11-tickets.md` §H-08.

## 1. Дельта rework и сохранность сценария §5.1

- `git diff --name-status eda5c47..c78a2ef`: только `M apps/analyst-web/e2e/m11-demo.spec.ts`, `A docs/evidence/M11-H-08-rework.md`.
- `git diff --name-status af06b06..c78a2ef`: `M apps/analyst-web/e2e/m11-demo.spec.ts`, `A docs/evidence/M11-H-08-rework.md`, `A docs/evidence/M11-H-08-verify.md` (3 файла; продуктовый код, контракты, миграции, UI — не затронуты).
- `110789b` меняет только `seedDatabase()` в `m11-demo.spec.ts` (`17 insertions, 4 deletions`): `profile_revisions.revision_no` и `inventory_revisions.revision_no` вычисляются как `COALESCE(MAX(revision_no),0)+1` по `customer_id`, то же значение пишется в `customers.revision_approvals`; `executeSql` остался в конце `seedDatabase()`.
- `git diff -U0 af06b06..c78a2ef -- apps/analyst-web/e2e/m11-demo.spec.ts`: все hunk'и лежат в `seedDatabase()` (строки 150–194), тело тестов и `afterAll` не менялись.
- Сценарий §5.1 не ослаблен (проверено по `c78a2ef`): **13** вызовов `runStep(...)` (L429, 455, 466, 482, 505, 541, 557, 595, 614, 649, 673, 701, 755):
  1. Run page: terms, report picker, launch and cancel controls
  2. Cancel path: a second report run can be cancelled from the Run sheet
  3. Launch run for the external report; S0 pins context and G0 PASS
  4. S1–S4: analyst advances through G1–G4 PASS to the H1 human gate
  5. H1 queue: reviewer accepts one harness card and rejects the other with a note
  6. Run after H1: ACCEPT/REJECT gates and accepted hunt hypothesis terminology
  7. Outcome form: copy AQL, enter hits/dispositions, first line is escalation row
  8. H2 queue tab: a different reviewer accepts the outcome
  9. S7 draft: analyst generates report with artifactRefs, disclaimer and memory candidates
  10. H3 report draft: reviewer publishes with manual memory revision, 0 deliveries
  11. 360px viewport: Run and review queue have no horizontal scroll
  12. Repeat launch of the same report returns the same run; SQL shows no duplicates
  13. Tenant isolation: foreign customer timeline is 404 with no data
- Ключевые ассерты на месте: `CANARY_M11_PII_198.51.100.77` и `CANARY_M11_SECRET_sk-do-not-render` (по 1 определению + `assertNoSensitiveDom(page)` 10 вызовов, проверка `Run in QRadar`/canary/`vault://`), `setViewportSize({ width: 360, ... })` + `scrollWidth <= client+1` на `/run` и `/hunt-reviews`, `origin-note` `/self-review|403/i`, H3-форма `/только REVIEWER/i` + поле `harness-h3-memory-revision` = `PROMOTED_REVISION_ID`, `/DRAFT/` и `/0 доставок/`, SQL-ожидания `[1, 1, 1, 0, 0, 2, 1, 1, 0]` (1 run, 1 cancel, 1 HUNT_REPORT, 0 deliveries, 0 exports, 2 memory records, 1 H1 ACCEPT, 1 H1 REJECT, 0 H4) и `[1, 1, 1, 1, 1]` (G5 ESCALATE, H3 ACCEPT `HUNT_PUBLISHED`, report artifact, memory-candidate artifact, match); повторный запуск возвращает тот же `demoRunId` и `demoRuns count = 1`.
- Лог проверки: `scenario-asserts-h08r2.log`.

## 2. RED на `eda5c47` — подтверждён независимо (exit 1)

Временный detached-worktree `wt-m11-08-red` на `eda5c4758f6ab2f38e5032c9ac861f408f48bbd9` (после прогона удалён; рабочий worktree не переключался), лог `red-eda5c47.log`, `red-playwright.log`, артефакты `red-eda5c47\`.

```powershell
node scripts/m3-e2e-prepare.mjs            # PREPARE_EXIT=0; Meridian Fintech: profile=1, inventory пусто
pnpm --dir apps/analyst-web exec playwright test e2e/m10-demo.spec.ts e2e/m11-demo.spec.ts --reporter=list
```

```text
Running 5 tests using 1 worker
  ok 1  m10-demo.spec.ts:363:1  (4.4s)
  ok 2  m10-demo.spec.ts:472:1  (3.9s)
  ok 3  m10-demo.spec.ts:619:1  (2.6s)
  x  4  m11-demo.spec.ts:411:1  (0ms)
    Error: psql execute failed: ERROR:  duplicate key value violates unique constraint "uq_profile_revisions_no"
        at seedDatabase (...\wt-m11-08-red\apps\analyst-web\e2e\m11-demo.spec.ts:310:3)
  1 failed
  1 did not run
  3 passed (31.2s)
PLAYWRIGHT_EXIT=1
```

БД после RED: `Meridian Fintech|1,2|1` (profile `1,2`, inventory `1`) — ровно состояние, создаваемое `m10-demo`, на которое падает старый сид `m11-demo`.

## 3. GREEN на `c78a2ef` (worktree `wt-m11-08`, дерево чистое)

Каждый сценарий — с чистой пересборки БД (`EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs`, `PREPARE_EXIT=0`); сводка в `green-h08r2.log`, `g2-loop-h08r2.log`; сырые логи `green-pw-*.log`, `g2loop-pw-*.log`, артефакты в `green-*\`, `g2loop-*\`.

| Сценарий | Команда Playwright | Exit | Playwright | Evidence summary | БД Meridian Fintech после |
| --- | --- | --- | --- | --- | --- |
| **G1** `m10-demo + m11-demo` | `exec playwright test e2e/m10-demo.spec.ts e2e/m11-demo.spec.ts` | **0** | **5 passed** (47.7s) | `verdict=PASS`, steps=23, gate_failures=0, unexpected=0, network `{total:195, failed:0, 4xx:0, 5xx:0}` | profile `1,2,3`, inventory `1,2`; approvals `profile:2,3` и `inventory:1,2` = `APPROVED`, `agree=true`; mismatch=0 |
| **G2** `m10-demo + m10-hunt-ui + m11-demo` | `exec playwright test e2e/m10-demo.spec.ts e2e/m10-hunt-ui.spec.ts e2e/m11-demo.spec.ts` | **1** (флейк O-1, §7) → повторы: **0 / 0 / 0** | 9 passed + 10-й упал в `afterAll` (`Evidence gate FAIL: unexpected console/network: 1 message(s)`) → **10 passed (1.1m) ×3** | прогон 1: `FAIL`, steps=40, gate_failures=1, unexpected=1, network `{total:276, failed:1, 4xx:0, 5xx:0}`; повторы: `PASS`, steps=40, gate_failures=0, unexpected=0, network `{total:276/276/272, failed:0, 4xx:0, 5xx:0}` | прогон 1: profile `1,2,3,4`, inventory `1,2,3`; approvals `profile:2,3,4` и `inventory:1,2,3` = `APPROVED`, `agree=true`; mismatch=0, дублей `revision_no`=0 |
| **G3** `m11-demo` в одиночку | `exec playwright test e2e/m11-demo.spec.ts` | **0** | **2 passed** (29.0s) | `verdict=PASS`, steps=13, gate_failures=0, unexpected=0, network `{total:120, failed:0, 4xx:0, 5xx:0}` | profile `1,2`, inventory `1`; approvals `profile:2`, `inventory:1` = `APPROVED`, `agree=true`; mismatch=0 |

- M10-тесты не сломаны: `m10-demo` 3 passed и `m10-hunt-ui` 5 passed — и в G1/G2, и в полном гейте (§4).
- В G1 `m11-demo` добавил очередные `profile 3` / `inventory 2` к данным `m10-demo` (`profile 1,2` / `inventory 1`) — данные M10 сохранены, approval-номера совпадают с `revision_no` ревизий.

## 4. Полный гейт (`scripts/test.ps1 -DbTests -E2E`) — exit 0

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -RepoRoot <wt-m11-08> -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`, `GATE_EXIT=0 ELAPSED_SEC=801.8`); лог: `gate-h08r2.log`.
- Подготовка: `M3 test database prepared at head 0046.` дважды (перед pytest и перед Playwright); миграции `0001 → 0046`.
- SQL-пробы `0027–0046`: **19/19 PASS** — `0027 ASSESSMENT`, `0027 REVIEW POLICY`, `0028 HYPOTHESIS VALIDATION`, `0029 PROVIDER BUDGET`, `0030 APPROVED EXPORT`, `0031 DELIVERY/FEEDBACK`, `0032 SCOPED FTS`, `0033 RELATIONAL MEMORY`, `0034 ENVIRONMENT`, `0035 FEED`, `0036 ONBOARDING`, `0037 AGENT`, `0040 EGRESS`, `0041 LINK`, `0042 TENANT REPORT`, `0043 AGENT CONTROL`, `0044 HUNT HYPOTHESIS`, `0045 HARNESS`, `0046 HUNT_REPORT` (все `ALL 00xx … PASSED`).
- pytest: **`1308 passed, 1 warning in 605.51s (0:10:05)`** (warning предсуществующий `StarletteDeprecationWarning`).
- vitest: **`Test Files 19 passed (19)`**, **`Tests 90 passed (90)`**.
- Playwright: **`17 passed (2.3m)`** (15 прежних + 2 `m11-demo`), exit 0.

```text
ok  1 m1-runtime.spec.ts:138:1        (14.4s)
ok  2 m10-demo.spec.ts:363:1          (4.4s)
ok  3 m10-demo.spec.ts:472:1          (3.8s)
ok  4 m10-demo.spec.ts:619:1          (2.8s)
ok  5 m10-hunt-ui.spec.ts:220:1       (1.8s)
ok  6 m10-hunt-ui.spec.ts:271:1       (3.1s)
ok  7 m10-hunt-ui.spec.ts:339:1       (3.0s)
ok  8 m10-hunt-ui.spec.ts:429:1       (2.6s)
ok  9 m10-hunt-ui.spec.ts:490:1       (4.3s)
ok 10 m11-demo.spec.ts:424:1          (16.1s)  Run timeline, H1/H2/H3 gates, manual outcome, report draft and no SIEM execution
ok 11 m11-demo.spec.ts:778:1          (2.3s)   OpenAPI is additive and generated.ts is byte-stable
ok 12 m2-customer-knowledge.spec.ts:224:1 (18.5s)
ok 13 m6-r4-commit-before-response.spec.ts:90:1 (689ms)
ok 14 m7-feed-onboarding-agents.spec.ts:113:1 (330ms)
ok 15 m7-feed-onboarding-agents.spec.ts:258:1 (384ms)
ok 16 m7-feed-onboarding-agents.spec.ts:364:1 (306ms)
ok 17 m9-06-ui.spec.ts:55:1           (4.0s)
17 passed (2.3m)
```

- Evidence summary полного прогона (`wt-m11-08\test-results\2026-12-24T06-06-40-575Z\summary.json`): `verdict=PASS`, `steps=86`, `gate_failures=0`, `unexpected_errors=[]`, `network={"total":438,"failed":2,"http_4xx":0,"http_5xx":0}`, `expected_transition_events=2` (ожидаемые abort'ы при рестартах в других спеках), `working_tree_dirty=false`, `commit_sha=c78a2ef4ab5bf7304a39c4e3ae55acc4300f0339`, `branch=m11-08-ui`.
- SQL-артефакты `m11-demo` из гейта: `sql/m11-demo-final.txt` = `1 | 1 | 1 | 0 | 0 | 2 | 1 | 1 | 0`; `sql/m11-demo-gates.txt` = `1 | 1 | 1 | 1 | 1`; `sql/m11-mobile-run.txt` и `sql/m11-mobile-review.txt` = `{"doc":360,"body":360,"client":360}`; `contracts/openapi-removed.txt` = `0`.
- БД сразу после гейта: Meridian Fintech profile `1,2,3,4`, inventory `1,2,3`; approvals `m11-08` — `profile:4 APPROVED agree=true`, `inventory:3 APPROVED agree=true`; `mismatch_profile=0 mismatch_inventory=0`, `dup_profile=0 dup_inventory=0` (лог `db-after-gate-h08r2.log`).

## 5. Статика, контракты, denylist, замороженные файлы

Логи: `static-summary-h08r2.log`, `openapi-export-h08r2.log`, `generate-api-h08r2.log`, `openapi-diff-h08r2.json`, `lint-h08r2.log`, `vitest-h08r2.log`, `build-h08r2.log`, `ruff-h08r2.log`, `mypy-h08r2.log`, `lint-imports-h08r2.log`, `denylist-*.log/json`.

| # | Проверка | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `uv run --project backend python backend/export_openapi.py`; `pnpm --dir apps/analyst-web generate:api` | **0 / 0** | SHA-256 до=после: `generated.ts` `6591E0CB5AFE5788CEB8B62A11D27D41A6908B06C1C39B5C683003AA72ED310A`; `openapi.json` `2D360B0DEF64507B25BC3E90267B5D65535AE65429F9827678A113BA1085BC12` |
| S2 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` | **0** | diff пуст |
| S3 | OpenAPI diff `786a689 → HEAD` (`openapi_diff_h08r2.py`) | **0** | **ADDITIVE**: `paths_added=[/api/analyst/v1/customers/{customer_id}/harness/report-run-context]`, `paths_removed=[]`, `paths_changed=[]`; `schemas_added=[RelevanceAssessment, RunContextDraft, RunContextTrigger, Scope]`, `schemas_removed=[]`, `schemas_changed=[]`; `other_changed=[]`; `openapi 3.1.0` |
| S4 | `pnpm --dir apps/analyst-web lint` | **0** | eslint clean |
| S5 | `pnpm --dir apps/analyst-web test` | **0** | Test Files 19 passed (19); Tests 90 passed (90) |
| S6 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build` успешно (предупреждение >500 kB предсуществующее) |
| S7 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S8 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` |
| S9 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| S10 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)`; `missing_targets=0` |
| S11 | `denylist-scan.mjs --require-all` по изменённым/новым файлам H-08 + evidence (33 файла) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 33 text file(s)`; `missing_targets=0` |
| S12 | `git diff --exit-code 786a689..HEAD --` `0043_agent_control.py`, `0044_m10_hunt_hypotheses.py`, `0045_harness_schema.py`, `0046_hunt_report_product.py`, `cloud_model_adapter.py`, `vault_writer.py`, `modules/agents`, `hunting/contracts.py`, `memory/contracts.py`, `harness/contracts.py` | **0** | diff пуст |
| S13 | `git diff --check 786a689..HEAD` | **0** | пусто |
| S14 | `rg` сетевых/SIEM-вызовов в новом UI (`features/harness`, `HuntRunPage.tsx`, `HuntReviewQueuePage.tsx`, `HuntReviewDetail.tsx`) | **1 (0 matches)** | 0 совпадений |
| S15 | `rg` в изменённых backend-файлах `harness`, `router.py`, `release.py` | 1 совпадение | только `backend/app/modules/harness/policy_gate.py:122 "siem.execute_query": "EXTERNAL_EXECUTE"` — неизменённая (diff 0 к `786a689`) строка политики запрета, не вызов; сетевых/SIEM-вызовов 0 |
| S16 | Пины head | — | активных пинов `0045` нет (0 matches); `EXPECTED_HEAD`/`0046` в `scripts/test.ps1:52,149`, `scripts/m3-e2e-prepare.mjs:26`, `.github/workflows/ci.yml:31` |
| S17 | `git status --porcelain` до evidence-коммита | — | 0 строк (чисто) |

## 6. Чистота БД и ветки после проб

Финально: `EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs` → **exit 0** (`M3 test database prepared at head 0046.`, `final-prepare-h08r2.log`), затем `psql -f db-clean-check-h08r2.sql` (`PSQL_EXIT=0`, лог `db-clean-check-h08r2.log`):

```text
alembic=0046
harness.runs=0 artifacts=0 run_events=0 gate_results=0
hunting.hunt_hypotheses=0 feedback=0 evidence=0
products=0 HUNT_REPORT=0 product_revisions=0 deliveries=0 export_artifacts=0
memory.records=0 relationships=0
audit_events=6
advisory_locks=0
h08v_leftovers_users=0 orgs=0 h08_reports=0
meridian_profile=1 meridian_inventory=<none>
```

Ветка: `HEAD=c78a2ef4ab5bf7304a39c4e3ae55acc4300f0339` (`m11-08-ui`), `main=b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`, `m11-integration=786a68962c2098070255c5d97769c24cf459bcc0`; рабочее дерево чистое; push/merge/deploy не выполнялись.

## 7. Наблюдения (не блокеры rework)

### O-1. Intermittent флейк evidence-gate в `m11-demo` (pre-existing, не из дельты rework)

- **Факт:** первый прогон G2 (`green-pw-g2.log`, `green-g2\summary.json`) завершился **exit 1**: все 10 тел тестов прошли, но `afterAll` (`m11-demo.spec.ts:413-422`) бросил `Evidence gate FAIL: unexpected console/network: 1 message(s)`; `unexpected_errors = ["request failed: GET http://127.0.0.1:5173/api/analyst/v1/customers/…/harness/runs/207feb48-…/timeline (net::ERR_ABORTED)"]`, `network = {total:276, failed:1, 4xx:0, 5xx:0}`, `steps=40`, `gate_failures=1`.
- **Тайминг:** H1-шаг `05:47:32.237–05:47:33.755`; последний клик REJECT (`m11-demo.spec.ts:532`) → `POST …/h1/decisions 200` (`05:47:33.592`); шаг «Run after H1» стартует `05:47:33.755` с `page.goto('/run?run=…')` (`m11-demo.spec.ts:542`); abort таймлайна зафиксирован `05:47:33.776` (через 21 мс после старта шага). Бэкенд на этот запрос отвечал `200 OK` (`green-g2\backend.out.log`); повторный GET того же timeline в том же прогоне — `200` (`05:47:42.025`). Т.е. клиент отменил ещё шедший запрос при навигации.
- **Механизм (код неизменён со времён feat `307a874`, не входит в `af06b06..c78a2ef`):**
  - `HuntReviewQueuePage.tsx:37-40` подписан через `useHarnessTimelines(customerId, runIds, …)` на timeline **всех** run'ов тенанта;
  - `useDecideHarnessH1` (`hooks.ts:216+`) в `onSuccess` вызывает `invalidateHarness` (`hooks.ts:59-72`), который инвалидирует `["harness-timeline", identity, customerId]` → после REJECT стартует refetch timeline;
  - `page.goto` на следующем шаге отменяет in-flight GET → Playwright `requestfailed` c `net::ERR_ABORTED` → `watchPage` (`e2e/support/evidence.ts:102-114`) кладёт любой `/api/`-сбой в `unexpected` → `finalizeEvidence`/`computeGateVerdict` даёт `FAIL` → `afterAll` роняет файл.
- **Частота:** 1 провал из 5 совместных прогонов `m10-demo + m10-hunt-ui + m11-demo` (первый G2; затем `g2-loop-h08r2.log`: повторы 1–3 — **10 passed**, `verdict=PASS`, `network.failed=0`; полный гейт Playwright — **17 passed**, `unexpected=0`). В G1 (5 тестов), G3 (2 теста) и полном гейте флейк не проявился.
- **Оценка:** это флейк тестового evidence-gate/тайминга навигации, а не регресс rework (`110789b` меняет только SQL в `seedDatabase()`; `green-g2\summary.json` и `green-g2\network.log` — доказательства). Рекомендация: отдельным фиксом либо дренировать ожидаемый abort перед `page.goto` после H1-решений (`drainUnexpected("navigation")` в `m11-demo.spec.ts`), либо не инвалидировать timelines всех run'ов; на вердикт по B-1 не влияет.

### O-2. Прочее

- `Run in QRadar` / canary в DOM не появлялись: в G1/G2/G3 и гейте `unexpected=0` (кроме O-1), 4xx/5xx API = 0; `evidence`-гейт `m11-demo` проверяет DOM (`assertNoSensitiveDom` ×10) в каждом прогоне.
- Baseline-состояние `cyberjab_test`: у 6 сидированных тенантов profile rev 1 без approval-строки — так было и в round 1 (`orphan_profile=6` до любых прогонов); к ревизиям, создаваемым `m10-*`/`m11-demo`, отношения не имеет, `mismatch=0`.

## 8. Ограничения

- Код не правился; в ветку добавлен только этот файл (docs-коммит поверх `c78a2ef`); `main`/`m11-integration` не тронуты; push/merge/deploy не выполнялись; remote CI не запускался.
- Живые SIEM/LLM/Vault/реальные данные не использовались (P-4).
- Собственные пробники round 1 (`probe_h08.py`, `probe_h03_regress_h08.py`, `verifier-h08.spec.ts`: P3-5/P3-6, self-review 403, canary 80/80, 360px 14/14) в round 2 не перезапускались: продуктовый код H-08 с round 1 не менялся (дельта только `seedDatabase()` + docs), полный pytest 1308 + Playwright 17 + статика покрывают регресс; их результаты остаются в силе из `M11-H-08-verify.md`.
- Логи, скрипты и JSON-результаты round 2 лежат в рабочей папке Verifier `C:\Users\b.tole\.openmausbot\task-workspaces\38a7b193-a3da-483d-a5eb-98fa7bfe5a2e\3478fb13-e15d-4529-89b7-e283c9b317e3\` и в репозиторий не добавлялись, кроме этого файла.
