# M11 H-08 — rework: изоляция E2E-фикстуры от общих tenant-ревизий

- **Ветка:** `m11-08-ui`; база rework — `eda5c4758f6ab2f38e5032c9ac861f408f48bbd9` (`docs(M11-H-08): add independent verification receipt (BLOCKED on E2E seed isolation)`).
- **Коммиты:**
  - `110789b` — `test(M11-H-08): isolate E2E seed from shared tenant fixtures` (фикс только тестовой фикстуры).
  - этот файл — `docs(M11-H-08): add rework evidence for E2E seed isolation`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08`.
- **База ветки:** `m11-integration @ 786a68962c2098070255c5d97769c24cf459bcc0`; `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронуты; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), роли `cyberjab_app` (runtime) / `cyberjab_migrator` (DDL/seed), head `0046`.
- **Дата:** 2026-12-23.
- **Устранён блокер:** B-1 из `docs/evidence/M11-H-08-verify.md` (коллизия `revision_no` в `m11-demo.spec.ts` при полном Playwright-прогоне).

## 1. Причина и фикс

`seedDatabase()` в `apps/analyst-web/e2e/m11-demo.spec.ts` вставлял ревизии Meridian Fintech с жёсткими номерами (`profile_revisions.revision_no = 2`, `inventory_revisions.revision_no = 1`) и такими же номерами в `revision_approvals`. В общем E2E-прогоне `m10-demo.spec.ts` и `m10-hunt-ui.spec.ts` (идут раньше по алфавиту) уже создают и одобряют ревизии этого же тенанта → `duplicate key value violates unique constraint "uq_profile_revisions_no"`.

**Фикс (только тестовая фикстура, 1 файл):**

- В `DO`-блоке `seedDatabase()` номера вычисляются по тенанту: `SELECT COALESCE(MAX(revision_no), 0) + 1 INTO v_profile_revision_no FROM customers.profile_revisions WHERE customer_id = ...` и аналогично `v_inventory_revision_no` для `customers.inventory_revisions`.
- Одно и то же вычисленное значение используется в `INSERT` ревизии и в соответствующем `INSERT customers.revision_approvals`.
- Продуктовый код, контракты, миграции и E2E-сценарий §5.1 не менялись: 13 шагов, canary DOM, 360px, self-review 403, HUNT_REPORT/0 доставок, tenant isolation — без ослабления.
- Cleanup в `m11-demo` отсутствует (append-only вставки в рамках runTag); данные M10 не изменяются и не удаляются. Имена/tenant остались прежними, коллизии с M10 устранены динамической нумерацией.

```diff
@@ -148,12 +148,20 @@ function seedDatabase(): void {
   const sql = `
 DO $$
+DECLARE
+  v_profile_revision_no integer;
+  v_inventory_revision_no integer;
 BEGIN
+  SELECT COALESCE(MAX(revision_no), 0) + 1
+    INTO v_profile_revision_no
+  FROM customers.profile_revisions
+  WHERE customer_id = CAST(${sqlText(customerId)} AS uuid);
+
   INSERT INTO customers.profile_revisions
     (id, customer_id, revision_no, content, content_digest)
   VALUES
     (CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid),
-     CAST(${sqlText(customerId)} AS uuid), 2,
+     CAST(${sqlText(customerId)} AS uuid), v_profile_revision_no,
...
-     'profile', CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid), 2,
+     'profile', CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid), v_profile_revision_no,
...
+  SELECT COALESCE(MAX(revision_no), 0) + 1
+    INTO v_inventory_revision_no
+  FROM customers.inventory_revisions
+  WHERE customer_id = CAST(${sqlText(customerId)} AS uuid);
...
-     CAST(${sqlText(customerId)} AS uuid), 1,
+     CAST(${sqlText(customerId)} AS uuid), v_inventory_revision_no,
...
-     'inventory', CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid), 1,
+     'inventory', CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid), v_inventory_revision_no,
```

**Diffstat (`eda5c47..110789b`):**

```
 apps/analyst-web/e2e/m11-demo.spec.ts | 21 +++++++++++++++++----
 1 file changed, 17 insertions(+), 4 deletions(-)
```

## 2. TDD RED → GREEN (минимальная связка baseline → m10-demo → m11-demo)

Env для всех команд ниже:

```powershell
$env:DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:EXPECTED_HEAD='0046'
```

### RED на `eda5c47` (до фикса) — exit 1

Команды: `node scripts/m3-e2e-prepare.mjs` → `PREPARE_EXIT=0`, `M3 test database prepared at head 0046`; затем

```powershell
pnpm --dir apps/analyst-web exec playwright test e2e/m10-demo.spec.ts e2e/m11-demo.spec.ts --reporter=list
```

```text
Running 5 tests using 1 worker

ok 1 [chromium] › e2e\m10-demo.spec.ts:363:1 › M10-08: client profile and log onboarding produce approved context and a masked structure (4.5s)
ok 2 [chromium] › e2e\m10-demo.spec.ts:472:1 › M10-08: authorized report generates a verified card with AQL; reviewer accepts (3.9s)
ok 3 [chromium] › e2e\m10-demo.spec.ts:619:1 › M10-08: next generation reuses accepted few-shot; reviewer rejects with a note (2.8s)
x  4 [chromium] › e2e\m11-demo.spec.ts:411:1 › M11-08: Run timeline, H1/H2/H3 gates, manual outcome, report draft and no SIEM execution (0ms)
Error: psql execute failed: ERROR:  duplicate key value violates unique constraint "uq_profile_revisions_no"
at seedDatabase (...\apps\analyst-web\e2e\m11-demo.spec.ts:310:3)
at ...\apps\analyst-web\e2e\m11-demo.spec.ts:397:3
1 failed
1 did not run
3 passed (27.8s)
PLAYWRIGHT_EXIT=1
```

Лог: `...\182f4254-9d1f-4803-80d9-9662a9449b06\logs\red-m10-m11.log`.

### GREEN после `110789b` — exit 0

Команды: `node scripts/m3-e2e-prepare.mjs` → `PREPARE_EXIT=0`; затем та же команда Playwright:

```text
Running 5 tests using 1 worker

ok 1 [chromium] › e2e\m10-demo.spec.ts:363:1 › M10-08: client profile and log onboarding produce approved context and a masked structure (4.6s)
ok 2 [chromium] › e2e\m10-demo.spec.ts:472:1 › M10-08: authorized report generates a verified card with AQL; reviewer accepts (3.9s)
ok 3 [chromium] › e2e\m10-demo.spec.ts:619:1 › M10-08: next generation reuses accepted few-shot; reviewer rejects with a note (2.6s)
ok 4 [chromium] › e2e\m11-demo.spec.ts:424:1 › M11-08: Run timeline, H1/H2/H3 gates, manual outcome, report draft and no SIEM execution (16.7s)
ok 5 [chromium] › e2e\m11-demo.spec.ts:778:1 › M11-08: OpenAPI is additive and generated.ts is byte-stable (2.3s)

5 passed (48.1s)
PLAYWRIGHT_EXIT=0
```

Лог: `...\182f4254-9d1f-4803-80d9-9662a9449b06\logs\green-m10-m11.log`. Evidence summary: `verdict=PASS`, 23 шага, `gate_failures=0`, `unexpected_errors=0`, network failed/4xx/5xx = 0/0/0.

После `m10-demo` + `m11-demo` в БД Meridian Fintech: `profile=1,2,3`, `inventory=1,2`, approvals `inventory:1,2:APPROVED`, `profile:2,3:APPROVED` — `m11-demo` добавил очередные `profile 3` и `inventory 2` с совпадающими approval, данные M10 сохранены.

## 3. Полный гейт `scripts/test.ps1 -DbTests -E2E` — exit 0

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

- **Exit code: 0**; `GATE_EXIT=0 ELAPSED_SEC=797.2`; лог: `...\logs\gate-rework.log`.
- Подготовка БД: `M3 test database prepared at head 0046.` дважды (перед pytest и перед Playwright); миграции `0001 → 0046`.
- SQL-пробы `0027–0046`: **PASS** — `ALL 0027 … PASSED`, `ALL 0028 … PASSED`, `ALL 0029 … PASSED`, `ALL 0030 … PASSED`, `ALL 0031 … PASSED`, `ALL 0032 … PASSED`, `ALL 0033 … PASSED`, `ALL 0034 … PASSED`, `ALL 0035 … PASSED`, `ALL 0036 … PASSED`, `ALL 0037 … PASSED`, `ALL 0040 … PASSED`, `ALL 0041 … PASSED`, `ALL 0042 … PASSED`, `ALL 0043 … PASSED`, `ALL 0044 … PASSED`, `ALL 0045 HARNESS CHECKS PASSED`, `ALL 0046 HUNT_REPORT CHECKS PASSED`.
- pytest: **`1308 passed, 1 warning in 601.96s (0:10:01)`** (warning предсуществующий: `StarletteDeprecationWarning` из `starlette.testclient`).
- vitest: **`Test Files 19 passed (19)`, `Tests 90 passed (90)`**.
- Playwright: **`17 passed (2.3m)`** (15 старых + 2 `m11-demo`), exit 0; `All requested test suites passed.`.

```text
Running 17 tests using 1 worker

  ok  1 [chromium] › e2e\m1-runtime.spec.ts:138:1 › M1-07 runtime release gate (14.5s)
  ok  2 [chromium] › e2e\m10-demo.spec.ts:363:1 › M10-08: client profile and log onboarding produce approved context and a masked structure (4.7s)
  ok  3 [chromium] › e2e\m10-demo.spec.ts:472:1 › M10-08: authorized report generates a verified card with AQL; reviewer accepts (3.8s)
  ok  4 [chromium] › e2e\m10-demo.spec.ts:619:1 › M10-08: next generation reuses accepted few-shot; reviewer rejects with a note (2.6s)
  ok  5 [chromium] › e2e\m10-hunt-ui.spec.ts:220:1 › M10-07: hunt hypothesis card shows statement, Admiralty, verified quotes, ATT&CK, log source and AQL (1.6s)
  ok  6 [chromium] › e2e\m10-hunt-ui.spec.ts:271:1 › M10-07: review queue accepts with note and asset linkage and rejects with a note (3.1s)
  ok  7 [chromium] › e2e\m10-hunt-ui.spec.ts:339:1 › M10-07: hunt log onboarding redacts raw values before the DOM; EVENT NAME, proposal and inventory work (2.7s)
  ok  8 [chromium] › e2e\m10-hunt-ui.spec.ts:429:1 › M10-07: customer profile edits sector, geo, technologies and website; reviewer approves (2.6s)
  ok  9 [chromium] › e2e\m10-hunt-ui.spec.ts:490:1 › M10-07: 360px viewport has no horizontal scroll on the M10 sheets (4.3s)
  ok 10 [chromium] › e2e\m11-demo.spec.ts:424:1 › M11-08: Run timeline, H1/H2/H3 gates, manual outcome, report draft and no SIEM execution (16.1s)
  ok 11 [chromium] › e2e\m11-demo.spec.ts:778:1 › M11-08: OpenAPI is additive and generated.ts is byte-stable (2.3s)
  ok 12 [chromium] › e2e\m2-customer-knowledge.spec.ts:224:1 › M2-07 customer knowledge runtime release gate (18.3s)
  ok 13 [chromium] › e2e\m6-r4-commit-before-response.spec.ts:90:1 › profile approval is visible to the next GET under a slow commit (678ms)
  ok 14 [chromium] › e2e\m7-feed-onboarding-agents.spec.ts:113:1 › M7-D: feed fetch, Admiralty proposal and human decision (319ms)
  ok 15 [chromium] › e2e\m7-feed-onboarding-agents.spec.ts:258:1 › M7-D: raw log upload, field suggestion and human approval (387ms)
  ok 16 [chromium] › e2e\m7-feed-onboarding-agents.spec.ts:364:1 › M7-D: agent version, human approval, budgeted mock run (294ms)
  ok 17 [chromium] › e2e\m9-06-ui.spec.ts:55:1 › M9-06: Agents and Sessions sheets work; the raw key never appears (3.7s)

  17 passed (2.3m)
All requested test suites passed.
```

- Evidence summary полного прогона (`test-results\2026-12-24T05-35-28-988Z\summary.json`): `verdict=PASS`, `steps=86`, `gate_failures=0`, `unexpected_errors=0`, `network 4xx/5xx=0/0`, `working_tree_dirty=false`, `commit_sha=110789b90294fdd1719ebc11905f3cb5e6fc537b`.
- SQL-срезы `m11-demo` в полном прогоне: `m11-demo-final.txt` → `1 | 1 | 1 | 0 | 0 | 2 | 1 | 1 | 0`; `m11-demo-gates.txt` → `1 | 1 | 1 | 1 | 1`; `m11-mobile-run.txt` / `m11-mobile-review.txt` → `{"doc":360,"body":360,"client":360}`; `contracts/openapi-removed.txt` → `0`.

## 4. Статика, контракты, denylist, замороженные файлы

| # | Команда/проверка | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `pnpm --dir apps/analyst-web lint` | **0** | eslint clean (вывода нет) |
| S2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 19 passed (19)`, `Tests 90 passed (90)` |
| S3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build` успешно (предупреждение о размере чанка >500 kB предсуществующее) |
| S4 | `uv run --project backend python backend/export_openapi.py`; `pnpm --dir apps/analyst-web generate:api` | **0 / 0** | `openapi.json` записан; `generated.ts` сгенерирован (`openapi-typescript 7.13.0`) |
| S5 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` | **0** | diff 0 (контракты byte-stable, additive) |
| S6 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` (`DENYLIST_FILE`) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)`; `missing_targets=0` |
| S7 | `node scripts/denylist-scan.mjs --require-all` по изменённым/новым файлам H-08 (31 файл: код, контракты, тесты, evidence; `DENYLIST_FILE`) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 31 text file(s)`; `missing_targets=0` |
| S8 | `git diff --exit-code 786a689..HEAD --` `0043`–`0046`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/*`, `hunting/contracts.py`, `memory/contracts.py`, `harness/contracts.py` | **0** | пусто; замороженные файлы без diff |
| S9 | `git diff --check` | **0** | пусто |

## 5. Чистота БД и ветки после прогонов

- `node scripts/m3-e2e-prepare.mjs` (финально) → **exit 0**, `M3 test database prepared at head 0046.`; лог `...\logs\final-prepare.log`.
- Запросы к `cyberjab_test` после финального `prepare`:

```text
alembic=0046
harness.runs=0 artifacts=0 run_events=0 gate_results=0
hunt_hypotheses=0 feedback=0 evidence=0
products=0 HUNT_REPORT=0 product_revisions=0 deliveries=0 export_artifacts=0
memory.records=0 relationships=0
audit_events=6
advisory_locks=0
meridian_profile=1 inventory=
```

- Рабочее дерево чистое; в ветке только коммит фикстуры `110789b` и этот evidence-файл. `main=b52a1cc…`, `m11-integration=786a689…`, `HEAD` — `m11-08-ui`; push/merge/deploy не выполнялись.

## 6. Ограничения

- Продуктовый код H-08 не менялся; независимые пробы Verifier (pytest 1308, vitest 90, 360px 14/14, canary 80/80, self-review 403, P3-5/P3-6, H-03 probe 25/25) остаются в силе, но в этом rework повторно не запускались — повторный receipt за Verifier.
- Живые SIEM/LLM/Vault/реальные данные не использовались; сетевых вызовов в E2E нет.
- Логи и артефакты rework лежат в рабочей папке `...\182f4254-9d1f-4803-80d9-9662a9449b06\logs\` и в репозиторий не добавлялись, кроме этого файла.
