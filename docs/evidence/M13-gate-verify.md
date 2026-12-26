# M13 H-08 — независимая верификация финального гейта (Verifier)

- **Вердикт: READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 2 advisory (не блокируют). H-08 подтверждён: независимый контрактный дельта-анализ, SQL-пробы (0048, 0018–0026, waiver 0048→0047→0048), два standalone-прогона E2E на свежей БД, мутационная проверка ассертов, полный `scripts\test.ps1 -DbTests -E2E` (exit 0) и статика — всё зелёное.
- **Проверенный кандидат:** `origin/m13-08-gate @ 0cd70ac20314584314f84745a0bda92c4cf4e769` (worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-08`, был чист). Коммиты H-08 поверх базы: `1169c0d` (3 test-файла), `d37d886` (docs `M13-gate.md`), `0cd70ac` (docs `M13-gate-clean.md`).
- **База:** `m13-integration = origin/m13-integration = 6c02f84c51e0f48d61ab065de34a8e077a6beb4b` (merge H-07, head миграции `0048`); `main = origin/main = 1d10236b5d6b87bd3ee9b335e8733c4ed48c8a46` не тронут.
- **Мой коммит поверх `0cd70ac`:** только этот файл. Product-код, тесты, контракты, `generated.ts`, миграции, `scripts`, `ci`, чужие e2e-спеки не изменялись; push только в `origin/m13-08-gate`; merge в `m13-integration`/`main` не выполнялся.
- **Окружение:** Windows, PostgreSQL 18, disposable `cyberjab_test`; HTTP/UI — `cyberjab_app` (RLS), seed/cleanup/migrator-пробы — `cyberjab_migrator`; Playwright Chromium (реальные backend `uvicorn` + Vite dev); `psql` 18. Артефакты и логи вне репозитория: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\verify-m13-08\` (`contract_delta.py`, `contract-delta.log`, `sql_0018_0026.py`, `sql-0018-0026.log`, `waiver_seed.sql`, `waiver_fingerprint.sql`, `waiver_probe.py`, `waiver.log`, `prepare-*.log`, `standalone1.log`, `standalone2.log`, `standalone{1,2}-artifacts\`, `mutation-*.log`, `mutation-summary.txt`, `manual_scan.py`, `manual-scan.log`, `denylist-official.log`, `gate.log`, `gate.exit`, `gate-artifacts\`).

---

## 1. Дифф кандидата и границы

| # | Команда | Exit | Факт |
| --- | --- | --- | --- |
| D1 | `git fetch origin; git status --porcelain=v1 -b; git rev-parse HEAD origin/m13-08-gate` | **0** | `HEAD = origin/m13-08-gate = 0cd70ac…`; worktree чист (`## m13-08-gate...origin/m13-08-gate`) |
| D2 | `git diff --numstat 6c02f84..0cd70ac` | **0** | ровно 5 файлов, `+2770/−0`: `m13-cti-loop.spec.ts` (+1339), `fixtures/m13-hunt-report.sql` (+302), `test_m13_contracts.py` (+802), `docs/evidence/M13-gate.md` (+268), `docs/evidence/M13-gate-clean.md` (+59). Production-код, контракты, `generated.ts`, `scripts`, `ci`, чужие тесты не тронуты |
| D3 | `git rev-parse main origin/main m13-integration origin/m13-integration 1d10236` | **0** | `main = origin/main = 1d10236…`; `m13-integration = origin/m13-integration = 6c02f84…`; не тронуты |
| D4 | `git diff --exit-code 1d10236 -- contracts/operator/openapi.json` | **0** | пусто; канонический SHA-256 `2ecf56e8…7c9d` совпадает с базой |
| D5 | `git diff --stat 1d10236 -- backend/app/modules/{harness,hunting,copilot,memory,relevance} backend/app/modules/customers/field_onboarding.py backend/alembic/versions/0043* … 0047*` | **0** | пусто (замороженные зоны не тронуты) |
| D6 | `git diff --check` | **0** | пусто |

## 2. Обязательные статические гейты

| # | Команда | Exit | Фактические счётчики |
| --- | --- | --- | --- |
| S1 | `pnpm --dir apps/analyst-web lint` | **0** | `$ eslint .`, без замечаний |
| S2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 25 passed (25)`, `Tests 201 passed (201)`, `Duration 1.99s` |
| S3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; `✓ 207 modules transformed`; `dist/index.html 0.47 kB`, `index-CNxRgUHf.css 43.72 kB`, `index-DTbiCfqN.js 554.53 kB`; `✓ built in 398ms` (только warning о chunk >500 kB) |
| S4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| S6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| S7 | `git diff --exit-code 1d10236 -- contracts/operator/openapi.json` | **0** | пусто (см. D4) |
| S8 | `git diff --stat 1d10236 -- <замороженные зоны>`; `git diff --check` | **0 / 0** | пусто (см. D5/D6) |

## 3. Контрактный дельта-анализ

### 3.1 Штатный тест H-08

`uv run --directory backend pytest -q tests/test_m13_contracts.py` → **exit 0**: `8 passed, 1 warning in 4.83s` (warning — сторонний `StarletteDeprecationWarning`). `generated.ts` при этом реально регенерировался в temp (node_modules есть) и сравнен байтово.

### 3.2 Независимая сверка `contracts/analyst/openapi.json` с `git show 1d10236:contracts/analyst/openapi.json`

Скрипт `verify-m13-08\contract_delta.py` (не использует код/хэши теста H-08, читает базу из git) → **exit 0**, `PROBLEMS: []`:

| Проверка | Факт |
| --- | --- |
| Пути | база **121** → сейчас **125**; удалено **0**; добавлено ровно 4: `/api/analyst/v1/customers/{customer_id}/intel-notifications` (`get`, `post`), `…/intel-notifications/{notification_id}` (`get`), `/api/analyst/v1/deliverables` (`get`), `/api/analyst/v1/feedback/{feedback_id}/triage` (`post`) |
| Новые операции | ровно **5** (4 логические группы; у `intel-notifications` две операции). Изменённых существующих path item — **0** |
| Схемы | база **207** → сейчас **213**; удалено **0**; добавлено ровно **6**: `DeliverableOut`, `DeliverableRevisionOut`, `FeedbackTriageRequest`, `HarnessArtifactRefOut`, `IntelNotificationOut`, `IntelNotificationRequest` (все `additionalProperties=false`) |
| Существующие схемы | **205 из 207** канонически идентичны базе; изменены ровно **2**: `ExportOut` и `FeedbackOut` |
| `ExportOut` | единственное отличие: `source_refs.items` = `anyOf:[{$ref: SourceRefOut}, {$ref: HarnessArtifactRefOut}]` вместо `{$ref: SourceRefOut}` |
| `FeedbackOut` | `status` `{"const":"DRAFT"}` → `{"enum":["DRAFT","TRIAGED"]}`; добавлены nullable `verdict` (`USEFUL|NOT_USEFUL|NEEDS_FOLLOWUP|null`), `triaged_at` (`date-time|null`), `triaged_by` (`uuid|null`); `required` не изменился |
| Замороженные DTO | `ProductOut`, `ProductRevisionOut`, `SourceRefOut`, `ProductDraftRequest`, `DeliveryOut`, `ExportRequest`, `DeliveryRequest`, `ErrorEnvelope` — канонически идентичны базе |
| `ProductDraftForm` | отсутствует и в базе, и сейчас; ни одной `*Form`-схемы в analyst (и operator) нет |
| Operator-surface | путей `/api/operator` в analyst — 0; operator-only свойства (`dedupe_key`, `adapter_key`, `invoke_count`, `budget`, `usage`, `spend`, `raw_error`) — 0; `contracts/operator/openapi.json` канонически идентичен базе (7 путей, 6 схем) |
| Сверка хэшей Engineer | `sha(existing paths)=f35eb95f…20b8b` и `sha(205 unchanged schemas)=e481fd4c…fd625` совпали с закреплёнными в `test_m13_contracts.py` |

### 3.3 `generated.ts` byte-stability

`pnpm --dir apps/analyst-web generate:api` (openapi-typescript **7.13.0**) → **exit 0**; `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` → **0** (файл не изменился); SHA-256 `81d44ac5057e3efae741c7e976729566ec7ce2302e23e8f8b4446ac153362419`, размер **610331** байт — совпадает с закреплённым в тесте. Worktree после регенерации чист.

## 4. SQL-пробы и waiver guard

| # | Проверка | Exit | Факт |
| --- | --- | --- | --- |
| Q1 | `EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs` (независимо, 4 раза перед standalone/мутациями/гейтом) | **0** | каждый раз `new match revisions: 12`, `alembic current → 0048 (head)`, `M3 test database prepared at head 0048.` |
| Q2 | 0048 вручную: seed (migrator) → probe (app) → cleanup (migrator) | **0 / 0 / 0** | `0048 seed: rows and head are in place`; `ALL 0048 INTEL NOTIFICATION CHECKS PASSED`; `0048 cleanup: synthetic fixtures removed` |
| Q3 | 0018–0026 по шагам `ci.yml` (свой `sql_0018_0026.py`, 9 сценариев) | **0** | **41/41** вызов `psql -X -w -v ON_ERROR_STOP=1` → exit 0; `ALL 0018-0026 SQL STEPS PASSED`: 0018 (3), 0019 (3), 0020 (7), 0021 (7), 0022 (7), 0023 (3), 0024 (3), 0025 (1), 0026 (7) |
| Q4 | Waiver без waiver: seed INTEL-продукт+ревизия+export+delivery+DRAFT task+triage (migrator) → `alembic downgrade 0047` | **seeded 0 / downgrade 1** | `0048 downgrade removes INTEL_NOTIFICATION products and all products.feedback_triage rows; set app.allow_m13_notification_drop=true with an owner waiver` |
| Q5 | Fingerprint до/после отказа (schema columns/checks/FKs/policies, version, counts, md5 данных products/revisions/artifacts/deliveries/tasks/triage/audit) | — | **идентичен** (`fingerprint unchanged after refusal: True`); до: `version=0048, triage_table=t, products=1, intel=1, triage=1, audit=6`; после — те же значения и те же md5 |
| Q6 | `PGOPTIONS="-c app.allow_m13_notification_drop=true"` → `alembic downgrade 0047` | **0** | `Running downgrade 0048 -> 0047`; `version=0047`, `triage_table=f`, `products=0`, `intel=0`, `triage_rows=absent`; checks: `ck_products_product_type` (SHA `0559e05d…`) + `ck_products_type_hunt`, FK `match_revision` нет; audit-база (6 строк) не тронута |
| Q7 | Тот же `PGOPTIONS` → `alembic upgrade head`; `alembic current` | **0 / 0** | `Running upgrade 0047 -> 0048`; `0048 (head)`; `triage_table=t`, checks `ck_products_product_type` (`43ae30ad…`) + `ck_products_type_shape`, `fk_products_match_revision` на месте; counts 0 (seed-строки удалены waiver-downgrade'ом) |
| Q8 | `waiver_probe.py` итог | **0** | `WAIVER_PROBE_OK=True` (лог `waiver.log`) |

Примечание: после Q7 БД пересоздана штатным prepare (Q1) перед standalone-прогонами и гейтом; одноразовый waiver использовался только в Q6–Q7.

## 5. E2E `apps/analyst-web/e2e/m13-cti-loop.spec.ts` — качество и независимый прогон

### 5.1 Статический разбор спека (1339 строк, 2 теста, 11 `runStep`)

- **Нет** `skip`/`only`/`fixme`/`xfail`/`expect.soft`/`pytest.mark.skip|skipif|xfail|only` и **нет** `allow_m13_notification_drop`: `rg` по 3 файлам H-08 → **exit 1, 0 совпадений**.
- Тест 1 (7 шагов): реальные UI-клики (`intel-card` → `detail-drawer` → `intel-notification-open` → форма → `intel-notification-create` ждёт реальный `POST /customers/{id}/intel-notifications` → клик `intel-notification-open-reports` → `/reports` → `export-create` ждёт реальный 403 и проверяет `export-error`; затем `delivery-load` → `triage-form` → `triage-submit` ждёт реальный `POST /feedback/{id}/triage` → `triage-status` «TRIAGED»+«Полезно»). Реальные API-проверки вторым человеком (md/json/скачивания/идемпотентность), DRAFT-доставка, 409-повтор, SQL-снимки состояния (`triage_rows=1`, точный `note`, точный payload аудита из 3 ключей, `outbox_events`/`matches`/`match_revisions` без изменений, `triage_events` 0→1), DOM- и audit-гигиена без canary, идемпотентность уведомления и ревизия 2 с точным payload аудита.
- Тест 2 (4 шага): HUNT fixture H3 ACCEPT (2 артефакта, gate `details`, refs в обратном порядке), карточки/бейдж/refs, экспорт md/json аналитиком, md `- artifact:` в stored-порядке, JSON `source_refs` глубоко равны stored, повтор md идемпотентен, 2 артефакта/2 аудита; битый HUNT → `409 CONFLICT/PROVENANCE_MISMATCH` + `correlation_id`, автор (`reviewer`) → `403 FORBIDDEN`, чужой tenant (`outsider`) → `404` на POST/GET и `[]` на `/deliverables`; у битого 0 артефактов/0 аудита; `/products` не содержит HUNT id; `/deliverables` содержит обе HUNT-строки и INTEL-строку; 360×800 — `scrollWidth <= innerWidth+1`, все карточки и форма в viewport, бейджи по типу, DOM-гигиена, `hygiene.json`.
- Guard консоли/сети: `pageerror`, `console.error`, `requestfailed` по `/api/`, ответы `/api/` ≥400, внешние запросы. Единственное разрешённое исключение — ожидаемый UI-баннер автора `POST /api/analyst/v1/products/<uuid>/exports → 403`, он требует наличия `response:`-записи и проверяется `expectGuardClean(guard, true/false)`; все прочие негативы идут через `apiCall` (вне page-guard).
- Canary генерируется в рантайме: `CANARY_TOKEN = \`${SK_PREFIX_TEXT}canary-${randomBytes(16).toString("hex")}\``, `SK_PREFIX_TEXT = "sk" + "-"`; литерала `sk-canary-…` в добавленных строках нет.

### 5.2 Два независимых standalone-прогона на свежей БД

Порядок: `EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs` → `pnpm --dir apps/analyst-web exec playwright test e2e/m13-cti-loop.spec.ts` (свой `M1_ARTIFACTS_DIR` на прогон).

| Прогон | Prepare | Playwright | Тесты | Счёт | Пост-состояние БД (после `afterAll`) |
| --- | --- | --- | --- | --- | --- |
| 1 | **exit 0** (`0048 (head)`, `M3 test database prepared at head 0048.`) | **exit 0** | `ok 1 … D-02 … (5.3s)`, `ok 2 … HUNT_REPORT … (4.1s)` | `2 passed (18.5s)` | `version=0048`, `products=0`, `runs=0`, `audit=6`, `intel=0`, `triage=0`, `fixture_products=0`, `outsider_users=0`, `disabled_triggers=0` |
| 2 (свежий prepare между прогонами) | **exit 0** | **exit 0** | `ok 1 … (5.6s)`, `ok 2 … (4.2s)` | `2 passed (19.0s)` | `version=0048`, `products=0`, `runs=0`, `audit=6`, `disabled_triggers=0` |

Артефакты прогона 1: `summary.json` — **11/11** шагов `passed`, `cleanup = {fixture_products:0, fixture_runs:0, outsider_users:0, total_products:0, total_runs:0}`; `hygiene.json` — `reports.metrics {scrollWidth:360, innerWidth:360, clientWidth:360}`, `card_count:3`, `product_types:[INTEL_NOTIFICATION, HUNT_REPORT, HUNT_REPORT]`, `three_types_visible:false` (на свежей БД нет `ANALYSIS_BRIEF`), `intelligence.metrics {360,360,360}`, `outcome:MATCH`, `title_prefill:"Endpoint hardening policy review"`; 6 скриншотов записаны (`m13-h08-*.png`), скриншот `m13-h08-reports-triaged.png` визуально подтверждает строку `TRIAGED · Полезно · 25.12.2026, 19:33 · 5f57b220-…` на карточке INTEL.

Сверка реальных ответов по `api-json/` (не только ассерты спека): доставка → `201`, `channel_code=HUMAN_RECORDED`, `feedback.status=DRAFT`, `verdict/triaged_at/triaged_by=null`; повтор триажа → `409`, `{code:CONFLICT, message:FEEDBACK_ALREADY_TRIAGED, correlation_id}`; битый HUNT → `409 {CONFLICT, PROVENANCE_MISMATCH, correlation_id}`; автор HUNT → `403 FORBIDDEN`; чужой tenant → `404 NOT_FOUND`; md-скачивание HUNT → `200`, `text/markdown`, `content-disposition: attachment; filename="product-…130901-rev-1.md"`, тело содержит `- artifact: …130802 (777…)` раньше `- artifact: …130801 (666…)`.

### 5.3 Мутационная проверка «зубов» ассертов (негативный контроль)

Временная копия спека `apps/analyst-web/e2e/_m13-mutation.spec.ts` (UTF-8 без BOM), по одной мутации, запуск, файл удалён; worktree чист. После каждого падения `afterAll`-teardown отработал (БД: `products=0, runs=0, audit=6, disabled_triggers=0`).

| Мутация | Ожидание | Факт |
| --- | --- | --- |
| M1: `expect(authorResponse.status()).toBe(403)` → `.toBe(200)` | тест 1 падает | **exit 1**: `Expected: 200`, `Received: 403` |
| M2: `triage-status` `toContainText("Полезно")` → `"MUTATED_COPY"` | тест 1 падает | **exit 1**: `unexpected value "TRIAGED · Полезно · 25.12.2026, 19:36 · 5f57b220-…"` |
| M3: `broken.body.message` `toBe("PROVENANCE_MISMATCH")` → `"MUTATED_PROVENANCE"` | тест 2 падает | **exit 1**: `1 passed`, `1 failed`: `Expected: "MUTATED_PROVENANCE"`, `Received: "PROVENANCE_MISMATCH"` |

## 6. Полный гейт `scripts\test.ps1 -DbTests -E2E` (один прогон)

`powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` (env `TEST_DATABASE_URL` / `TEST_DATABASE_URL_MIGRATOR`; лог `verify-m13-08\gate.log`, код `gate.exit`).

| Этап | Exit | Фактические счётчики / строки |
| --- | --- | --- |
| Гейт целиком | **0** | `All requested test suites passed.`; elapsed **1120.8s** (~18m 41s) |
| Prepare ×2 (перед pytest и перед Playwright) | **0 / 0** | `0048 (head)` ×2; `M3 test database prepared at head 0048.` ×2 |
| SQL probes `0027–0048` | **0** | **21/21** `ALL … CHECKS PASSED`: 0027 ASSESSMENT, 0027 REVIEW POLICY, 0028 HYPOTHESIS VALIDATION, 0029 PROVIDER BUDGET, 0030 APPROVED EXPORT, 0031 DELIVERY/FEEDBACK, 0032 SCOPED FTS, 0033 RELATIONAL MEMORY, 0034 ENVIRONMENT, 0035 FEED, 0036 ONBOARDING, 0037 AGENT, 0040 EGRESS, 0041 LINK, 0042 TENANT REPORT, 0043 AGENT CONTROL, 0044 HUNT HYPOTHESIS, 0045 HARNESS, 0046 HUNT_REPORT, 0047 COPILOT, 0048 INTEL NOTIFICATION; плюс `0048 seed: rows and head are in place` и `0048 cleanup: synthetic fixtures removed` |
| Backend pytest | **0** | `1919 passed, 3 warnings in 854.55s (0:14:14)` (0 failed/skipped/xfailed; +8 к базе 1911) |
| Vitest | **0** | `Test Files 25 passed (25)`, `Tests 201 passed (201)` |
| Playwright (все спеки) | **0** | `Running 22 tests using 1 worker` → `22 passed (3.4m)`; в т.ч. `ok 15 … m13-cti-loop.spec.ts … D-02 … (5.2s)` и `ok 16 … HUNT_REPORT … (4.8s)` |
| Артефакты H-08 в гейте | — | `gate-artifacts\m13-h08\summary.json`: steps **72/72 passed**; cleanup `total_products=4, total_runs=4, fixture_products=0, fixture_runs=0, outsider_users=0`; `hygiene.json`: `card_count=7`, `product_types=[INTEL_NOTIFICATION, HUNT_REPORT×4, ANALYSIS_BRIEF×2]`, `three_types_visible=true`, `reports 360/360`, `intelligence 360/360` |
| БД после гейта | — | `version=0048`; `products=4`, `runs=4` (остатки M11-спеков, как и описано в `M13-gate.md` §8.6); H-08-строки удалены: `fixture_prod=0`, `intel=0`, `triage=0`, `audit_triage=0`, `outsider=0`; `disabled_triggers=0` |

После гейта: `git status --porcelain=v1` → пусто; `HEAD = origin/m13-08-gate = 0cd70ac…`.

## 7. Denylist и ручной скан

- **Официальный скан:** `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` → **exit 2**: `No denylist configured. Set DENYLIST_TERMS, DENYLIST_FILE or create a gitignored .denylist-terms file.` + usage. Приватные термины локально не заданы — **официальный ноль hits не заявляется**; скан с приватными терминами остаётся для CI (e2e-job требует `DENYLIST_TERMS`).
- **Ручной скан добавленных строк H-08** (`6c02f84..0cd70ac`, `manual_scan.py`, 14 паттернов: private key, AWS/GitHub/Slack/Google keys, JWT, `sk-`-литерал, `Bearer`-литерал, secret/password/api_key assignment, `console.log(`, `print(`, `debugger`, `vault://`, URL с паролем): `ADDED_LINES=2770 HITS=8` — **все 8 ложные/негативные**:
  - `apps/analyst-web/e2e/m13-cti-loop.spec.ts` — 2 совпадения, оба литерал схемы `vault://` в негативной проверке DOM (`["vault-scheme", "vault://"]` и `expect(dom).not.toContain("vault://")`); `sk-`-литералов, ключей, `console.log`/`print`/`debugger` — **0**;
  - `docs/evidence/M13-gate.md` — 6 совпадений в пояснительном тексте (упоминания `vault://` ×3 и перечисление паттернов скана `console.log(` / `print(` / `debugger` в §5) — не секреты и не код;
  - `m13-hunt-report.sql` и `test_m13_contracts.py` — **0** совпадений.
- Реальных секретов/ключей/логов в добавленных строках — **0**; подозрительных имён файлов (`.env`, `.log`, ключи) среди изменённых нет; canary собирается в рантайме (см. §5.1), полного литерала `sk-canary-…` в диффе нет.

## 8. Итоговая сводка M13 для main (`1d10236..0cd70ac`)

- `git diff --shortstat 1d10236..0cd70ac`: **125 files changed, 20354 insertions(+), 326 deletions(-)**.
- Состав по областям (125 файлов): `docs/evidence` (34), `backend/app` (12), `backend/tests` (59), `backend/alembic` (1: `0048_intel_notification.py`), `contracts/analyst/openapi.json` (1), `apps/analyst-web/src` (12, включая `api/generated.ts`), `apps/analyst-web/e2e` (3), `scripts` (2: `m3-e2e-prepare.mjs`, `test.ps1`), `.github/workflows/ci.yml` (1).
- Ветка `m13-integration` (`6c02f84`) содержит merge-коммиты H-02…H-07 (`2d84db4`, `0f262f0`, `713c5c9`, `63f4a0f`, `59aac73`, `6c02f84`) и все их feat/fix/clean/verify/review-коммиты; H-08 (`0cd70ac`) — поверх неё, готов к merge в `m13-integration` (решение Chief), затем merge в `main` — только по отдельному письменному GO владельца.
- `main = origin/main = 1d10236` не изменён; `m13-integration = origin/m13-integration = 6c02f84` не изменён.

## 9. Находки

**P0 = 0, P1 = 0, P2 = 0.** Блокеров нет.

- **P3-1 (advisory, тест-качество):** спек сконфигурирован `test.describe.configure({ mode: "serial" })`; тест 2 зависит от `notification`, созданного тестом 1, а блок проверок INTEL-строки в `/deliverables` обёрнут в `if (notification) { … }` (`m13-cti-loop.spec.ts:1224-1234`) — при запуске теста 2 в изоляции эти 6 ассертов молча пропускаются. На свежей БД отсутствие INTEL всё равно ловится `expect(intelCard(page)).toBeVisible()` (`:1252`) и `triage-status` (`:1272`); оба standalone-прогона идемпотентны, в гейте оба теста прошли. Действий для READY не требуется.
- **P3-2 (advisory, docs):** в `docs/evidence/M13-gate.md` (§1 G1, §7) у pytest указано «1 warning», фактический прогон даёт `3 warnings` (сторонние deprecation-warning'и, как и в H-07); счётчики passed совпадают (`1919 passed`). На код и гейт не влияет.

## 10. Воспроизведение

```powershell
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:EXPECTED_HEAD              = '0048'
Set-Location 'C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-08'

node scripts\m3-e2e-prepare.mjs
pnpm --dir apps\analyst-web exec playwright test e2e/m13-cti-loop.spec.ts   # 2 passed (~19s)

uv run --directory backend pytest -q tests/test_m13_contracts.py           # 8 passed
uv run --directory backend ruff check .; uv run --directory backend mypy app; uv run --directory backend lint-imports
pnpm --dir apps\analyst-web lint; pnpm --dir apps/analyst-web test; pnpm --dir apps\analyst-web build
pnpm --dir apps\analyst-web generate:api; git diff --exit-code -- apps/analyst-web/src/api/generated.ts

powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E   # exit 0, ~18m41s
```

Не проверялось / вне scope: живые QRadar/Threadlinqs/LLM/Vault/PII; официальный denylist с приватными терминами (локально не настроены, exit 2); CI-прогон на GitHub Actions; deploy/staging.
