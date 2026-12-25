# M11 H-08 — независимая VERIFY

- **Вердикт: BLOCKED** — полный гейт `scripts/test.ps1 -DbTests -E2E` завершился **exit 1**: Playwright `15 passed, 1 failed, 1 did not run (2.1m)`. Блокер один и он в E2E-фикстуре, не в продуктовом коде:
  **B-1 (test isolation, `apps/analyst-web/e2e/m11-demo.spec.ts`)**: `seedDatabase()` в `beforeAll` хардкодит `profile_revisions.revision_no = 2` (`:156`, approval `:164`) и `inventory_revisions.revision_no = 1` (`:173`, approval `:181`) для Meridian Fintech. В полном прогоне Playwright (alphabetical, 1 worker) раньше уже выполняются `m10-demo.spec.ts` и `m10-hunt-ui.spec.ts`, которые создают/одобряют ревизии того же тенанта: в БД уже есть profile `1,2,3` и inventory `1,2`. Вставка падает в `beforeAll` с `ERROR: duplicate key value violates unique constraint "uq_profile_revisions_no"` → оба теста `m11-demo` не выполняются.
- **Ветка:** `m11-08-ui`; проверяемый tip: `af06b063e228fcae8d21e1e28a096a3ac516adc1` (`refactor(M11-H-08): strip narration comments (CLEAN)`; код `473e29d` = feat `307a874` + RED `7e254f9`); база дельты `786a689` (`m11-integration`).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08`.
- **База:** `m11-integration @ 786a68962c2098070255c5d97769c24cf459bcc0`, `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронуты; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0046`, роли `cyberjab_app` (runtime) / `cyberjab_migrator` (DDL/seed).
- **Дата:** 2026-12-23.
- **Код не правился**; в ветку добавлен только этот evidence-файл (docs-коммит поверх `af06b06`).
- **Проверено против:** брифа Chief of Staff на H-08 verify, `M11-UI.md`, `M11-UI-clean.md`, `M11-tickets.md` §H-08.

## 1. Полный гейт (`scripts/test.ps1 -DbTests -E2E`) — FAIL (exit 1)

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -RepoRoot <wt-m11-08> -DbTests -E2E
```

- **Exit code: 1** (`GATE_EXIT=1 ELAPSED_SEC=800.6`); лог: `gate-h08.log`.
- Подготовка БД: `M3 test database prepared at head 0046.` дважды (перед pytest и перед Playwright); миграции `0001 → 0046`.
- SQL-пробы `0027–0046`: **PASS** — маркеры `ALL 00xx … PASSED` присутствуют для 0027–0046, включая `ALL 0045 HARNESS CHECKS PASSED` и `ALL 0046 HUNT_REPORT CHECKS PASSED`.
- pytest: **`1308 passed, 1 warning in 617.11s (0:10:17)`** (warning предсуществующий: `StarletteDeprecationWarning` из `starlette.testclient`).
- vitest: **`Test Files 19 passed (19)`, `Tests 90 passed (90)`**.
- Playwright: **`15 passed, 1 failed, 1 did not run (2.1m)`**; в этом же прогоне `m10-demo.spec.ts` — 3 passed, `m10-hunt-ui.spec.ts` — 5 passed, `m1-runtime`, `m2-customer-knowledge`, `m6-r4` — passed. Упал `m11-demo.spec.ts` в `beforeAll` (0 ms тело теста):

```
Error: psql execute failed: ERROR:  duplicate key value violates unique constraint "uq_profile_revisions_no"
  at seedDatabase (...\apps\analyst-web\e2e\m11-demo.spec.ts:310:3)
  at ...\apps\analyst-web\e2e\m11-demo.spec.ts:397:3
1 failed
  [chromium] › e2e\m11-demo.spec.ts:411:1 › M11-08: Run timeline, H1/H2/H3 gates, manual outcome, report draft and no SIEM execution
1 did not run
15 passed (2.1m)
Playwright failed with exit code 1
```

## 2. Root cause B-1 и минимальное воспроизведение

**Причина:** `m11-demo.spec.ts` считает БД пустой для Meridian Fintech и вставляет ревизии с фиксированными номерами; полный E2E-прогон делит одну disposable-БД между спеками, а M10-спеки (идут раньше по алфавиту) уже создали и одобрили profile/inventory ревизии этого же тенанта.

- `apps/analyst-web/e2e/m11-demo.spec.ts:152-167`: `INSERT INTO customers.profile_revisions … revision_no = 2` и approval с `revision_no = 2` (`:156`, `:164`).
- `apps/analyst-web/e2e/m11-demo.spec.ts:169-184`: `INSERT INTO customers.inventory_revisions … revision_no = 1` и approval с `revision_no = 1` (`:173`, `:181`).
- Вызов: `test.beforeAll` → `seedDatabase()` (`:397`) → `executeSql` (`:310`).
- Донор коллизии в gate: `m10-demo.spec.ts:363` (одобряет profile rev 2 и создаёт inventory rev 1 для Meridian Fintech), затем `m10-hunt-ui.spec.ts` (добавляет ещё ревизии). После падения gate в БД: Meridian profile `1,2,3`, inventory `1,2`; на чистом baseline — profile `1`, inventory пусто.

**Минимальное детерминированное репро** (`repro-h08.log`):

| Сценарий | Команды | Результат |
| --- | --- | --- |
| A. Чистый baseline + только `m11-demo` | `prepare` → `pnpm exec playwright test e2e/m11-demo.spec.ts` | **exit 0**, `2 passed (29.2s)`; до запуска Meridian profile `1`, inventory пусто |
| B. Чистый baseline + `m10-demo`, затем `m11-demo` | `prepare` → `m10-demo` (exit 0) → `m11-demo` | после `m10-demo`: Meridian profile `1,2`, inventory `1`; `m11-demo` — **exit 1**, `duplicate key … uq_profile_revisions_no` в `seedDatabase()` (`m11-demo.spec.ts:310`, `:397`) |

Вывод: продуктовый сценарий H-08 в изоляции зелёный; падает именно изоляция фикстуры `m11-demo` при совместном прогоне с M10. **Направление фикса (не применялся Verifier):** вычислять `revision_no` динамически (`COALESCE(MAX(revision_no),0)+1` в `INSERT` и то же значение в approval) либо завести отдельную синтетическую организацию/ревизии без пересечения с M10-спеками; затем повторить полный гейт.

## 3. Независимые пробы (собственные, не из отчёта Engineer)

### 3.1. Python HTTP/DB probe (`probe_h08.py`) — **3/3 PASS**, exit 0

Живой FastAPI через `TestClient` + `cyberjab_test @ 0046`, собственная синтетическая семья `00000000-…-0000118c/d…` и `h08v-…@test.local`; `SocketSpy`: `socket_attempts=1` (внутренний loopback psycopg), `socket_blocked=0`; `cleanup_counts=[0×10]`. Логи: `probe_h08.log`, `probe_h08_results.json`.

- **`h08_s0_context_draft` — PASS.** `GET /customers/{id}/harness/report-run-context?report_id=…`: ANALYST_A / REVIEWER_A / dual-role → 200 с идентичным телом; ровно 11 полей контракта; `reportId/reportRevisionId/reportDigest` = пины отчёта; `profileRevisionId/profileDigest` = PROFILE_A/DIGEST; `inventoryRevisionId/inventoryDigest` = INVENTORY_A/DIGEST; `relevance={outcome:"MATCH", ruleVersion:"relevance-v1", factors:["geography:MATCH","platform:MATCH","sector:MATCH","siem_inventory:UNKNOWN"]}`; `trigger.kind=REPORT_REVISION`, `triggerDigest` пересчитан независимо через `trigger_digest(TriggerRef)`; `scope` пустой; `stageSetVersion` совпал. 10 негативных вызовов: ANALYST_B/REVIEWER_B на tenant A → **404** без утечки digest; чужой report в своём tenant → **404**; несуществующий report → **404**; без заголовка и неизвестный пользователь → **401**; malformed/missing `report_id` → **422**; ANALYST_B на своём отчёте → **200**. Счётчики 19 таблиц (`harness.*`, `products.*`, `memory.*`, `analysis.*`, `hunting.*`, `governance.audit_events`, `intelligence.reports`, `relevance.*`) до/после всех 13 вызовов **совпали** (0 лишних записей).
- **`h08_p3_5_hunt_report_export` — PASS.** Полный S0→S7→H3 ACCEPT без `memoryRevisionId`: `memoryDeferred=true`, `reasonCode=MEMORY_CANDIDATE_DEFERRED`, `memoryRecordIds=[]`, run `COMPLETED/DONE`; создан 1 `HUNT_REPORT` (`hypothesis_id NULL`, `harness_run_id=run`, `revision_no=1`), 1 product revision, 0 memory, 0 deliveries, 0 exports. `POST /products/{id}/exports` по `HUNT_REPORT` → **409** `{"code":"CONFLICT","message":"NOT_APPROVED"}`; `warnings.catch_warnings` поймал **0 предупреждений** (`sawarning_count=0`); `GET /products/{id}/exports` → 200 `[]`; legacy `GET /products/{id}` → 404; legacy `GET /products` → 200 `[]`.
- **`h08_p3_6_denial_audit_rls` — PASS.** H3 ACCEPT с чужим tenant-B `memoryRevisionId` → **404** `NOT_FOUND`; повтор с несуществующим UUID → **404**. Аудит через runtime-роль (`cyberjab_app`, `apply_identity_scope`): identity A видит **2** строки `HARNESS_ACCESS_DENIED` / `payload.reason=MEMORY_REVISION_SCOPE`, у обеих `actor_id=REVIEWER_A`, `customer_id=CUSTOMER_A`, `object_type=harness_run`, `object_id=run_id`, `correlation_id=run_id`, `attempted_customer_id IS NULL`, `endpoint=…/runs/{run}/h3/decisions`; identity B видит **0**. Дельта строк за оба отказа: только `governance.audit_events +2`; products 0, memory 0, H3 gate 0, run остался `WAITING_HUMAN/H3`, artifact `HUNT_REPORT_DRAFT` = `PROPOSED`.

### 3.2. Собственный Playwright probe (`verifier-h08.spec.ts`, временный, удалён) — **2/2 PASS**, exit 0

Собственные синтетические tenant-данные в Meridian Fintech (`runTag` случайный, свои canary `CANARY_H08_PII_…`, `CANARY_H08_SECRET_vault://…`, `CANARY_H08_TOKEN_…`, фраза `Run in QRadar` в сыром теле отчёта), ревизии с динамическим `revision_no = MAX+1`; живой стенд `startAll`; лог `own-e2e-h08.log`, результаты `verifier-h08-playwright-probe.json`. `2 passed (41.9s)`; `pageErrors=[]`; единственные 4xx — три ожидаемых `403` self-review.

- **P1 (deferred H3, 16.4s):** `/run` — термины «аналитическая гипотеза», «хант-гипотеза», «Принята к охоте»; запуск run, S0-пины с MATCH, G0 PASS, S1–S4→H1; H1 ACCEPT+REJECT (уведомление «Хант-гипотеза принята к охоте», гейты H1 ACCEPT/REJECT=1/1, артефакт «Хант-гипотеза · Принята к охоте»); S6-форма: «Копировать AQL» (2 кнопки, клик → «Скопировано»), TP+UNDETERMINED → `SUPPORTED`, эскалация `SUSPICIOUS_SECURITY_EVENT` первой строкой и первым typed outcome; H2 ACCEPT; S7: «Черновик · 0 доставок», «Память — только после ручного H3», дисклеймер, первая секция `ESCALATION`, ≥2 `artifactRef`, 2 `MemoryCandidate`; H3 ACCEPT без ревизии → результат `DRAFT`, «0 доставок», **`MEMORY_CANDIDATE_DEFERRED`**, run `COMPLETED/DONE`, artifact `ACCEPTED`. SQL: `1|0|1|0|1|COMPLETED|DONE` (HUNT_REPORT=1, deliveries=0, H3 deferred=1, memory=0, artifact ACCEPTED=1).
- **P2 (self-review 403 в UI для H1/H2/H3 + ручная ревизия, 16.5s):** временно выдавался `REVIEWER` роли ANALYST (только в БД, затем снят; финальная пересборка БД). H1: клик «Принять» → сетевой **403**, баннер «Ошибка: Forbidden», success-notice отсутствует, очередь не изменилась, `H1 gate=0 / PROPOSED cards=2`. H2: author==reviewer, клик «Принять итоги» → **403**, баннер ошибки внутри панели, success-notice нет, `H2 gate=0`, run `WAITING_HUMAN/H2`. H3: подсказка self-review, клик «Принять отчёт» → **403**, `harness-h3-result` отсутствует, `H3 gate=0 / products=0 / memory=0`, run `WAITING_HUMAN/H3`, artifact `PROPOSED`. Затем REVIEWER принимает H3 с ручной `memoryRevisionId` → `harness-h3-result` «DRAFT», «0 доставок», `memory.accept`, записей 2; run `COMPLETED/DONE`. SQL: `1|0|2|1|0|COMPLETED|DONE` (HUNT_REPORT=1, deliveries=0, memory=2, H3 `HUNT_PUBLISHED`=1, exports=0).
- **DOM canary:** 16 проверок DOM (outerHTML + значения `input/textarea/select`) на `/run` (empty, S0, H1, после H1, S6-форма, S6-результат, report draft, H3-форма, H3-результат) и `/hunt-reviews` (H1 detail, H2 panel, H3 panel) — **80/80 `clean`**: нет `Run in QRadar` (case-insensitive), `CANARY_H08_PII_*`, `CANARY_H08_SECRET_*`, `CANARY_H08_TOKEN_*`, `vault://`.
- **360px:** **14 замеров**, на каждом `document.documentElement.scrollWidth = 360`, `body.scrollWidth = 360`, `clientWidth = 360`: `run-empty`, `run-s0`, `run-h1-waiting`, `review-h1-detail`, `run-s6-form`, `review-h2-panel`, `run-report-draft`, `review-h3-panel`, `run-h3-form`, `run-h3-result`, `review-h1-self`, `review-h2-self`, `run-h3-form-self`, `run-h3-result-memory`.

### 3.3. `m11-demo` / M10-регресс

- В полном гейте M10-демо зелёные: `m10-demo.spec.ts` — 3 passed, `m10-hunt-ui.spec.ts` — 5 passed (включая 360px). `m11-demo.spec.ts` в полном прогоне падает в `beforeAll` (см. §1–2); изолированно на чистом baseline — `2 passed (29.2s)`.

## 4. Регресс backend

- **H-03 regression probe** (`probe_h03_regress_h08.py`): **exit 0, `25/25 PASS`**, `cleanup_counts=[0,0,0]` (лог `probe_h03_regress_h08.log`, `SUMMARY {"total": 25, "passed": 25, "failed": 0, "cleanup_counts": [0, 0, 0]}`).
- **Целевой pytest** (последовательно на `cyberjab_test @ 0046`):

```
uv run --directory backend pytest -q tests/test_m11_report_memory.py tests/test_0046_hunt_report_product.py \
  tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_m11_s0_s2.py tests/test_m11_core.py \
  tests/test_0045_harness_schema.py tests/test_m10_log_onboarding.py tests/test_m10_review.py \
  tests/test_m10_sigma_aql.py tests/test_openapi_contract.py tests/test_review_and_products.py
```

**Exit 0, `271 passed, 1 warning in 92.90s (0:01:32)`** (warning тот же `StarletteDeprecationWarning`); лог `targeted-h08.log`.

## 5. Статика, контракты, замороженные файлы

| # | Команда/проверка | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `uv run --project backend python backend/export_openapi.py`; `pnpm --dir apps/analyst-web generate:api` | **0 / 0** | `generated.ts` SHA-256 до=после=`6591E0CB…D310A`; `openapi.json` до=после=`2D360B0D…BC12`; `git diff --exit-code -- generated.ts openapi.json` → **0** |
| S2 | OpenAPI diff `786a689 → af06b06` (`openapi_diff_h08.py`) | **0** | **ADDITIVE**: `paths_added=[/api/analyst/v1/customers/{customer_id}/harness/report-run-context]`, `paths_removed=[]`, `paths_changed=[]`; `schemas_added=[RelevanceAssessment, RunContextDraft, RunContextTrigger, Scope]`, `schemas_removed=[]`, `schemas_changed=[]`; `other_changed=[]`; `openapi 3.1.0` |
| S3 | `pnpm --dir apps/analyst-web lint` | **0** | eslint clean (вывода нет) |
| S4 | `pnpm --dir apps/analyst-web test` | **0** | `19` файлов, `90 passed` |
| S5 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build` успешно; предупреждение о размере чанка >500 kB — предсуществующее |
| S6 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S7 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` |
| S8 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| S9 | `denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `files_scanned=6, total_hits=0, missing_targets=0` |
| S10 | `denylist-scan.mjs --require-all` по изменённым/новым коду, контрактам, тестам и evidence | **0** | `files_scanned=30, total_hits=0, missing_targets=0` |
| S11 | `git diff --exit-code 786a689..af06b06 --` `0043–0046`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/*`, `hunting/contracts.py`, `memory/contracts.py`, `harness/contracts.py` | **0** | пусто; `git diff --check` → **0** |
| S12 | `rg -i 'qradar\|requests\|httpx\|urllib\|socket\|run_query\|execute_query\|run in qradar\|fetch(\|XMLHttpRequest\|axios\|WebSocket\|siem\.execute'` в `features/harness`, `HuntRunPage.tsx`, `HuntReviewQueuePage.tsx`, `HuntReviewDetail.tsx` | **1 (0 matches)** | 0 сетевых/SIEM-вызовов и `qradar` в новом UI |
| S13 | `rg -i 'qradar\|requests\|httpx\|urllib\|socket\|run_query\|execute_query\|siem\.execute'` в изменённых backend-файлах `router.py`, `release.py` | **1 (0 matches)** | в дельте H-08 только SQLAlchemy `session.execute(` (7 вхождений, SQL) — сетевых/SIEM-вызовов 0. Замечание: широкий `rg` по всему `backend/app/modules/harness` находит `policy_gate.py:122 "siem.execute_query": "EXTERNAL_EXECUTE"` — это неизменённая (diff 0 к `786a689`) строка политики запрета, не вызов |
| S14 | `rg` активных pin `0045` в `backend/tests scripts .github` | **1 (0 matches)** | пинов `0045` нет; `EXPECTED_HEAD=0046` в `scripts/test.ps1`, `scripts/m3-e2e-prepare.mjs`, `.github/workflows/ci.yml` |
| S15 | Финальная БД (`prepare` → `psql -f db-clean-check-h08.sql`) | **0** | `alembic=0046`; `harness.runs=0 artifacts=0 run_events=0 gate_results=0`; `hunt_hypotheses=0 feedback=0 evidence=0`; `products=0 HUNT_REPORT=0 product_revisions=0 deliveries=0 export_artifacts=0`; `memory.records=0 relationships=0`; `audit_events=6` (baseline seed); `advisory_locks=0`; синтетических остатков проб `h08v-*` = 0 |
| S16 | `git status --porcelain` до evidence-коммита; `git rev-parse main m11-integration HEAD` | — | дерево чисто; `main=b52a1cc…`, `m11-integration=786a689…`, `HEAD=af06b06…` |

## 6. Наблюдения (не блокеры)

1. `RunContextDraft.trigger.ref` сериализует опциональные поля `TriggerRef` как `null` (`analystQuestionDigest`, `priorOutcomeId`, `priorOutcomeDigest`); контракт и тест H-08 это допускают (сравнение по non-null полям), `triggerDigest` считается по `present()` — не дефект.
2. Формулировка ошибки self-review в UI — «Ошибка: Forbidden» (HTTP 403), без текста «self-review»; поведение корректное (ошибка, не успех), все три гейта H1/H2/H3 это подтвердили.
3. В `test_m11_s3_s4_h1.py` новый тест добавлен без пустой строки перед декоратором `@db` (стилистика, ruff проходит).

## 7. Что осталось / ограничения

- **Для READY:** Engineer должен устранить B-1 в `m11-demo.spec.ts` (динамический `revision_no` или изолированный тенант) и повторить **полный** `scripts/test.ps1 -DbTests -E2E` → exit 0 с `17 passed` (включая `m11-demo`), после чего нужна повторная проверка receipt. Продуктовый код H-08 по независимым пробам претензий не имеет.
- Код не правился; `main` и `m11-integration` не тронуты; push/merge/deploy не выполнялись; remote CI не запускался.
- Живые SIEM/LLM/Vault/реальные данные не использовались (P-4); сетевых вызовов нет (`SocketSpy`: 0 non-loopback).
- Логи, probe-скрипты и JSON-результаты лежат в рабочей папке Verifier `...\38a7b193-…\37168679-ebcd-45f4-9032-e31db96b1f83\` и в репозиторий не добавлялись; в ветку добавлен только этот файл.
