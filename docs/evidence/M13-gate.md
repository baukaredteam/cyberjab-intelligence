# M13 H-08 — сквозное доказательство CTI Loop Closure (E2E, contract delta, SQL gates, denylist, полный гейт)

- **Статус:** DONE (CLEAN → VERIFY → REVIEW впереди). Production-код, миграции, контракты, `generated.ts`, `scripts/test.ps1`, `m3-e2e-prepare.mjs`, `ci.yml` и чужие e2e-спеки **не менялись**.
- **База:** `origin/m13-integration @ 6c02f84c51e0f48d61ab065de34a8e077a6beb4b` (merge H-07; `main = 1d10236` не тронут).
- **Ветка / worktree:** `m13-08-gate` / `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-08`.
- **Коммиты:**
  - `1169c0d` (`2026-12-25T19:00:06-08:00`) — `test(M13-H-08): add M13 E2E loop, contracts delta and SQL gates`
  - следующий коммит в этой ветке — `docs(M13-H-08): add M13 gate evidence` (только этот файл)
- **Новые файлы (4):**
  - `apps/analyst-web/e2e/m13-cti-loop.spec.ts` (2 теста, 11 `runStep`-шагов, `test.describe.configure({ mode: "serial" })`)
  - `apps/analyst-web/e2e/fixtures/m13-hunt-report.sql` (идемпотентная SQL-фикстура, выполняется `executeSql` от `cyberjab_migrator`)
  - `backend/tests/test_m13_contracts.py` (8 тестов, self-contained, без git-истории)
  - `docs/evidence/M13-gate.md` (этот файл)
- **Дата прогонов:** 2026-12-25 (America/Los_Angeles) / 2026-12-26 UTC.
- **Окружение:** Windows, PowerShell 5.1; disposable `cyberjab_test`; `TEST_DATABASE_URL=postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test`; `psql` = `C:\Program Files\PostgreSQL\18\bin\psql.exe`; `EXPECTED_HEAD=0048`.

---

## 1. Итоговая таблица

| # | Проверка | Команда | Exit | Ключевой результат |
| --- | --- | --- | --- | --- |
| G1 | Полный гейт (один прогон) | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` | **0** | pytest **1919 passed** (860.44s), vitest **25 files / 201 tests**, Playwright **22 passed** (3.4m), SQL probes 0027–0048 PASS; всего 1129s |
| E1 | Новый E2E standalone на свежей БД | `EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs` → `pnpm --dir apps/analyst-web exec playwright test e2e/m13-cti-loop.spec.ts` | **0 / 0** | `2 passed (18.7s)`; после teardown: products=0, runs=0, audit=6 (baseline), head 0048 |
| E2 | Новый E2E в полном гейте | внутри G1 | 0 | `ok 15` (5.3s) и `ok 16` (4.8s) из 22 |
| C1 | Contract delta | `uv run --directory backend pytest -q tests/test_m13_contracts.py` | **0** | `8 passed` (4.13s); `REMOVED_PATHS=0`, `REMOVED_SCHEMAS=0`, 4 новых пути / 5 операций, 6 новых схем, 2 расширения |
| S1 | Prepare 0048 | `EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs` | **0** | `0048 (head)`, `M3 test database prepared at head 0048.` |
| S2 | SQL probes 0018–0026 (вне `test.ps1`, как в `ci.yml`) | 9 сценариев, 41 вызов `psql -f` от migrator/app | **0** | `ALL 0018-0026 SQL STEPS PASSED` |
| S3 | 0048 seed/probe/cleanup вручную | `psql` seed (migrator) → probe (app) → cleanup (migrator) | **0 / 0 / 0** | `ALL 0048 INTEL NOTIFICATION CHECKS PASSED` |
| S4 | SQL probes 0027–0048 в гейте | внутри G1 | 0 | 21 строка `ALL 00xx ... CHECKS PASSED` (0027 дважды: assessment + review policy) |
| S5 | Downgrade guard без waiver | `uv run --directory backend alembic downgrade 0047` (INTEL + triage строки есть) | **1** (ожидаемо) | `0048 downgrade removes INTEL_NOTIFICATION products and all products.feedback_triage rows; set app.allow_m13_notification_drop=true with an owner waiver`; fingerprint БД до/после совпал |
| S6 | Waived downgrade + upgrade | `PGOPTIONS="-c app.allow_m13_notification_drop=true"` → `alembic downgrade 0047` → `alembic upgrade head` | **0 / 0** | 0047 (`feedback_triage` = null, `match_revision_id` = 0, INTEL = 0, CHECK только 2 типа) → 0048 (`feedback_triage` есть, `match_revision_id` = 1) |
| W1 | web lint / test / build | `pnpm --dir apps/analyst-web lint`, `test`, `build` | **0 / 0 / 0** | `25 passed (25)`, `201 passed (201)`; build `207 modules transformed`, `built in 392ms`, dist 0.47 kB / 43.72 kB / 554.53 kB |
| B1 | ruff | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| B2 | mypy app | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| B3 | lint-imports | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| D1 | Denylist (официальный) | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **2** | `No denylist configured. Set DENYLIST_TERMS, DENYLIST_FILE or create a gitignored .denylist-terms file.` — приватные термины не настроены локально, скан остаётся для CI |
| D2 | Ручной скан новых строк | regex-скан 3 добавленных файлов (см. §5) | 0 hits | `manual secret/log scan hits=0` |
| F1 | Operator snapshot | `git diff --exit-code 1d10236 -- contracts/operator/openapi.json` | **0** | пусто |
| F2 | Замороженные зоны | `git diff --stat 1d10236 -- backend/app/modules/{harness,hunting,copilot,memory,relevance} backend/app/modules/customers/field_onboarding.py backend/alembic/versions/0043* … 0047*` | **0** | пусто |
| F3 | whitespace | `git diff --check` | **0** | пусто |

---

## 2. E2E `apps/analyst-web/e2e/m13-cti-loop.spec.ts`

Поддержка: `support/api` (`apiCall`, `apiContext`), `support/servers` (`startAll`, `stopAll`), `support/evidence` (`executeSql`, `runStep`, `screenshot`, `steps`, `writeJsonArtifact`), `support/env` (`identities`, `frontendUrl`, `repoRoot`, `ensureArtifacts`). Только реальный backend (`uvicorn app.main:create_app --factory`) + Vite dev + disposable `cyberjab_test` на head 0048. `skip`/`fixme`/`only`/`xfail` и soft-ассерты в спеке отсутствуют; негативы проверяются по HTTP-статусу и `code`/`message` (`FORBIDDEN`, `CONFLICT`+`PROVENANCE_MISMATCH`, `CONFLICT`+`FEEDBACK_ALREADY_TRIAGED`, `NOT_FOUND`).

### 2.1. Тест 1 — D-02, второй человек, доставка, триаж (7 шагов)

| Шаг | Что доказано (assertions) |
| --- | --- |
| D-02: analyst creates an intel notification from the overview drawer | `/intelligence` → `org-selector` = «Northwind Aviation» → `intel-list`/`intel-card` «Endpoint hardening policy review» → `detail-drawer`, `tab-overview` (`aria-selected=true`) → `intel-notification-open` → `intel-notification-form`; `intel-notification-outcome` = «Итог матча: MATCH»; `intel-notification-title` prefill = `item.title`; body пуст; `intel-notification-create` disabled без body и enabled после ввода; POST `/customers/{id}/intel-notifications` → 200; `product_type=INTEL_NOTIFICATION`, `customer_id`, `revision_no=1`, `source_refs` = `[report, match]` (match.revision_id = `match_revision_id`); `intel-notification-result` содержит «…ревизия 1»; `intel-notification-open-reports` `href=/reports` → клик → URL `/reports` |
| D-02: /reports card, copy and author 403 | карточка `data-product-type="INTEL_NOTIFICATION"` с заголовком; бейдж «Из разведданных»; `deliverable-refs` = 2 `li` («Отчёт …», «Матч …», короткие id/digest совпадают с `source_refs`); H1 «Отчёты и уведомления»; текст содержит «экспорт, запись доставки человеком и триаж фидбэка»; **нет** «из утверждённых гипотез» и «Отправка и доставка в M1 отсутствуют»; `product-list` не содержит «Отправить»; клик `export-create` → POST → **403**, `export-error` содержит `FORBIDDEN` и «второму человеку», `export-status` отсутствует; API-экспорт автором → **403** `code=FORBIDDEN`; `GET /products` не содержит продукт; `GET /products/{id}` → 404; SQL: 0 артефактов, 0 `product.export.created`, 1 ревизия |
| Second person exports md and json, downloads both and is idempotent | `reviewerCtx` POST `format=md` → 200 и `format=json` → 200 (`actor_id` = reviewer, `source_refs` = `[report, match]`); `GET /export?export_id=…` md → 200, содержит `# <title>`, body, `- report: <report_revision_id> (<digest>)`, `- match: <match_revision_id> (<digest>)`, report раньше match; JSON-скачивание → `schema=product-export/v1`, `format=json`, title/body/`source_refs` совпадают; повторный POST md → тот же `id`; SQL: 2 артефакта, 2 аудита `product.export.created` |
| Reviewer records a human delivery and its DRAFT feedback task | `reviewerCtx` POST `/products/{id}/deliveries` (`revision_id`, `export_id`=md, `actor_id`=reviewer, `expected_revision_id`, `note=null`) → **201**; `channel_code=HUMAN_RECORDED`, `feedback.status=DRAFT`, `verdict/triaged_at/triaged_by=null`; `GET /deliveries` аналитиком → 1 строка, тот же `feedback.id`, `DRAFT`; снимок счётчиков до триажа (`triage_events=0`) |
| Analyst triages the DRAFT feedback in the Reports UI | `/reports` → карточка → `delivery-load` → `delivery-row` содержит `DRAFT`, `triage-form` видна, `triage-status` отсутствует; `triage-verdict` = `USEFUL`; `triage-note` = заметка с canary-токеном/URL/email (сгенерированы в рантайме из `randomBytes`/`runTag`); `triage-submit` → POST `/feedback/{fid}/triage` → 200; ответ: `status=TRIAGED`, `verdict=USEFUL`, `triaged_by` = analyst, `triaged_at!=null`, `due_at`/`occurred_at`/`id`/`delivery_id` совпадают с DRAFT; в UI `triage-status` содержит «TRIAGED» и «Полезно», форма исчезла, `triage-error` нет, карточка не содержит canary/URL/`sk-`; скриншот `m13-h08-reports-triaged.png` |
| Repeat triage is 409, SQL state is exact and DOM/audit carry no canary | повторный POST триажа → **409** `message=FEEDBACK_ALREADY_TRIAGED`; счётчики `relevance.matches`, `relevance.match_revisions`, `operations.outbox_events` до/после равны, `product.feedback.triaged` = 1; SQL: `products.feedback_triage` = **1 строка**, `verdict=USEFUL`, `actor_id` = analyst, `note` = `Клиент подтвердил полезность уведомления. [redacted] [redacted] [redacted]` (точно), `feedback_tasks.status='DRAFT'`; аудит: 1 строка, `payload` **точно** `{feedback_id, delivery_id, verdict}`, ключи `["delivery_id","feedback_id","verdict"]`, `actor_id` = analyst, `object_type=product`, `object_id` = product, `revision_id` = revision, в payload и note нет canary/`sk-`/`https://`/`@canary`; DOM после триажа (innerHTML+innerText+поля) без canary/URL/секрет-префикса/`vault://`/`Traceback` |
| D-02 API idempotency and new revision keep the audit trail exact | повторный POST с теми же title/body → 200, тот же product id, `current_revision.id` и `revision_no=1`; SQL: 1 ревизия, 1 аудит `product.intel_notification.draft_created`; POST с изменённым title → `revision_no=2`, новый `current_revision.id`, те же `source_refs`; SQL: 2 ревизии, 2 аудита, payload второго = `{match_revision_id, revision_no: 2, product_type: "INTEL_NOTIFICATION"}` |

### 2.2. Тест 2 — G-2 HUNT_REPORT, отказы, 360px/hygiene (4 шага)

Фикстура `apps/analyst-web/e2e/fixtures/m13-hunt-report.sql` (от migrator, идемпотентна: сначала удаляет свою фиксированную семью `00000000-0000-4000-8000-000000130*`, затем вставляет; immutable/guard-триггеры отключаются только внутри транзакции и включаются обратно; `SET CONSTRAINTS ALL IMMEDIATE` перед re-enable):

- для «Northwind Aviation»: `harness.runs` `…130701` (`WAITING_HUMAN`/`H3`, `ANALYST_QUESTION`), 2 артефакта `HUNT_REPORT_DRAFT` `ACCEPTED` (`…130801` digest `6×64`, `…130802` digest `7×64`), gate `H3/ACCEPT` `…130a01` с `details = {expectedArtifactDigest: 6×64, productId: …130901, productRevisionId: …130902}`; `HUNT_REPORT`-продукт `…130901` (`created_by` = `reviewer@cyberjab.local`, НЕ экспортёр) и ревизия `…130902` с `source_refs` `[{artifactId: …130802, digest: 7×64}, {artifactId: …130801, digest: 6×64}]` (обратный порядок артефактов — доказывает сохранение порядка), `content_digest=9af23cb1…35a6e`;
- «битый» продукт `…130903`: run `…130702`, `ACCEPTED`-артефакт `…130803` (digest `8×64`), **без** H3 gate; ревизия `…130904` с 1 ref;
- чужой tenant: организация `M13 H08 Foreign Tenant` (`…1300f0`) + пользователь `m13-h08-outsider@example.test` (`…1300f1`, роль ANALYST, доступ только к своей организации).

Teardown (`afterAll`) удаляет и фикстуру, и рантайм-продукт `INTEL_NOTIFICATION` с ревизиями/экспортами/доставкой/фидбэком/триажем/аудитом; пишет `m13-h08/summary.json` с `cleanup`-счётчиками (standalone: `fixture_products=0, fixture_runs=0, outsider_users=0, total_products=0, total_runs=0`; в полном гейте `total_products=4, total_runs=4` — это строки M11-спеков, наши удалены).

| Шаг | Что доказано (assertions) |
| --- | --- |
| G-2: /reports shows both HUNT_REPORT cards | обе карточки `HUNT_REPORT` с заголовками фикстуры видимы; бейдж «Отчёт ханта»; `deliverable-refs` валидной = 2 `li` точно `Артефакт: <id> (<digest12>…)` в stored-порядке (`…130802`, затем `…130801`); «битой» = 1 `li` (`…130803`) |
| G-2: analyst exports the valid HUNT_REPORT as md and json | `analystCtx` POST md → 200 (`actor_id` = analyst, `source_refs` = stored, порядок сохранён); md-скачивание → `- artifact: …130802 (777…)` и `- artifact: …130801 (666…)`, порядок строк совпадает; POST json → 200; JSON-payload: `schema=product-export/v1`, `source_refs` глубоко равны stored; повтор md → тот же `id`; SQL: 2 артефакта, 2 аудита |
| G-2: broken 409, author 403, foreign tenant 404, zero stray artifacts, /products excludes HUNT | «битый» экспорт → **409**, `code=CONFLICT`, `message=PROVENANCE_MISMATCH`, `correlation_id` есть; экспорт автором (`reviewerCtx`) → **403** `FORBIDDEN`; чужой tenant (`outsiderCtx`) POST export → **404** `NOT_FOUND`, GET exports → 404, GET `/deliverables` → `[]`; SQL: у битого 0 артефактов и 0 аудита, у валидного 2/2; `GET /products` не содержит оба HUNT id; `GET /deliverables` содержит обе HUNT-строки (`product_type=HUNT_REPORT`, `hypothesis_id=null`, `match_revision_id=null`, `harness_run_id=…130701`, `source_refs` = stored) и INTEL-строку (`product_type=INTEL_NOTIFICATION`, `hypothesis_id=null`, `harness_run_id=null`, `match_revision_id` = match, `source_refs` = `[report, match]`) |
| Hygiene: 360px /reports and /intelligence form | viewport 360×800: `/reports` — `documentElement.scrollWidth <= innerWidth + 1` (**360 <= 361**, фактически 360/360), каждая `product-card` в пределах [0, 360.5], бейдж каждой карточки соответствует `data-product-type`; типы включают `INTEL_NOTIFICATION`, `HUNT_REPORT` (в полном гейте также `ANALYSIS_BRIEF` — `three_types_visible=true`, 7 карточек: 1 INTEL + 4 HUNT + 2 ANALYSIS_BRIEF; standalone на свежей БД — 3 карточки: 1 INTEL + 2 HUNT, `three_types_visible=false`); `delivery-load` на INTEL-карточке → `triage-status` «TRIAGED» виден и карточка в пределах viewport; нет старой копии, `product-list` на месте, «Отправить» отсутствует; DOM без `vault://`/canary/`Traceback`/секрет-префикса; скриншот `m13-h08-reports-360.png`. `/intelligence` — org A → карточка → drawer → `intel-notification-open` → форма видна, outcome «Итог матча: MATCH», title prefill = `item.title`, body пуст, форма и `intel-notification-create` в пределах [0, 360.5], scrollWidth 360/360, DOM чист; скриншот `m13-h08-intelligence-form-360.png`; метрики в `m13-h08/hygiene.json` |

**Консоль/сеть.** В каждом тесте локальный guard (не общий `watchPage`, чтобы не влиять на соседние спеки) собирает `pageerror`, `console.error`, `requestfailed` по `/api/`, ответы `/api/` ≥ 400 и запросы не со своего origin. Единственное допустимое исключение — ожидаемый UI-баннер автора: `POST /api/analyst/v1/products/<uuid>/exports` → 403 (запись `response:` + возможный `console: 403`); он проверяется явно (`allowedAuthorForbidden` содержит `response:`, тест 1), в тесте 2 `allowedAuthorForbidden == []`. Все остальные негативы (409/403/404) выполняются через `apiCall`, не через UI-fetch. Итог: `pageErrors=[]`, `consoleErrors=[]`, `requestFailures=[]`, `apiErrors=[]`, `externalRequests=[]` в обоих тестах.

**Canary.** Токен, URL и email генерируются в рантайме (`randomUUID().slice(0,8)`, `randomBytes(16)`, префикс собирается из `"sk" + "-"`); литерала секрета в коде нет. Проверено: после триажа canary отсутствует в DOM и в аудите, а `products.feedback_triage.note` равен ровно `Клиент подтвердил полезность уведомления. [redacted] [redacted] [redacted]`.

**Артефакты (полный гейт):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\h08-gate\gate-artifacts\`
- `m13-h08/summary.json` (шаги 72/72 passed — в одном worker-процессе с предыдущими спеками; наш teardown `cleanup` внутри), `m13-h08/hygiene.json` (`three_types_visible=true`, `card_count=7`, `scrollWidth=360`, `innerWidth=360`), `playwright-report.json`;
- `screenshots/m13-h08-intel-notification-form.png`, `m13-h08-intel-notification-created.png`, `m13-h08-reports-author-forbidden.png`, `m13-h08-reports-triaged.png`, `m13-h08-reports-360.png`, `m13-h08-intelligence-form-360.png`;
- `api-json/m13-*.json` (все `apiCall`-ответы), `backend.*.log`, `frontend.*.log`.

**Standalone (финальный коммит, свежая БД):** `prepare-standalone-final.log` exit 0 → `playwright test e2e/m13-cti-loop.spec.ts` exit 0: `ok 1 … (5.5s)`, `ok 2 … (4.2s)`, `2 passed (18.7s)`; после teardown `products=0, runs=0, audit=6, version=0048`. Логи: `h08-gate\standalone-final.log`, артефакты — `h08-gate\standalone-final-artifacts\m13-h08\{summary,hygiene}.json`.

---

## 3. Контрактный дельта-тест `backend/tests/test_m13_contracts.py`

Self-contained: эталон `1d10236` вшит как списки имён (121 путь, 207 схем) и канонические SHA-256 (`json.dumps(sort_keys=True, separators=(",",":"))`), без обращения к git. 8 тестов: `8 passed, 1 warning in 4.13s` (warning — сторонний `StarletteDeprecationWarning`).

| Проверка | Факт |
| --- | --- |
| Удалённые пути | **0** (`set(BASE_PATH_NAMES) - set(paths) == set()`) |
| Новые пути | ровно 4: `/api/analyst/v1/customers/{customer_id}/intel-notifications` (get, post), `/api/analyst/v1/customers/{customer_id}/intel-notifications/{notification_id}` (get), `/api/analyst/v1/deliverables` (get), `/api/analyst/v1/feedback/{feedback_id}/triage` (post) |
| Новые операции | ровно **5** |
| Существующие 121 path item | `_sha(existing) == BASE_PATHS_SHA256` (`f35eb95f…20b8b`) — ни один не изменён |
| Удалённые схемы | **0** |
| Существующие 207 схем | все, кроме `ExportOut` и `FeedbackOut`, совпадают по каноническому хешу с базой (`BASE_SCHEMAS_SHA256 = e481fd4c…fd625`, 205 схем) |
| Новые схемы (6) | `DeliverableOut`, `DeliverableRevisionOut`, `FeedbackTriageRequest`, `HarnessArtifactRefOut`, `IntelNotificationOut`, `IntelNotificationRequest`; все `additionalProperties=false`; общий хеш `38273a9b…c537`; контракты проверены по полям |
| Замороженные DTO | `ProductOut`, `ProductRevisionOut`, `SourceRefOut`, `ProductDraftRequest`, `DeliveryOut`, `ExportRequest`, `DeliveryRequest`, `ErrorEnvelope` — побайтно базовые (индивидуальные SHA-256 в тесте) |
| Operator snapshot | канонический SHA-256 `2ecf56e8…7c9d` совпадает с базой; 7 путей `OPERATOR_PATHS`; 6 схем; нет `/api/analyst`; `git diff --exit-code 1d10236 -- contracts/operator/openapi.json` → 0 |
| Analyst без operator-surface | нет путей `/api/operator`, нет operator-only свойств (`dedupe_key`, `adapter_key`, `invoke_count`, `budget`, `usage`, `spend`, `raw_error`) нигде в контракте и ни в одной из 6 новых схем |
| `generated.ts` | содержит 4 новых пути, 6 новых типов, `status: "DRAFT" | "TRIAGED";`, `verdict?:`, `triaged_at?: string | null;`, `triaged_by?: string | null;`, `source_refs: (SourceRefOut | HarnessArtifactRefOut)[];`; SHA-256 `81d44ac5057e3efae741c7e976729566ec7ce2302e23e8f8b4446ac153362419` |
| `generated.ts` byte-stability | `node node_modules/openapi-typescript/bin/cli.js contracts/analyst/openapi.json -o <tmp>` → exit 0, байты идентичны `src/api/generated.ts` (610331 байт). В backend CI job `node_modules` нет — тогда тест проверяет закреплённый SHA-256 (описано в docstring); frontend CI job независимо делает `pnpm generate:api` + `git diff --exit-code` |

**5 keys vs 4 логических группы.** В тикете H-08 (и H-01 §2.1.1) «новые пути ровно 4» — это 4 различных пути (path keys) в `paths`: `…/intel-notifications`, `…/intel-notifications/{notification_id}`, `/deliverables`, `/feedback/{feedback_id}/triage`. OpenAPI-операций (пар method+path) среди них **5**, потому что `…/intel-notifications` несёт и `get` (список), и `post` (создание). Тест фиксирует оба числа: `len(added) == 4`, `len(NEW_OPERATIONS) == 5` (`NEW_OPERATIONS` — отсортированный список из 5 пар).

### 3.1. Два осознанных расширения (цитаты из `contracts/analyst/openapi.json`)

1. `ExportOut.source_refs.items` стал `anyOf` (`SourceRefOut | HarnessArtifactRefOut`). Точная цитата:
```json
"source_refs": {"items": {"anyOf": [{"$ref": "#/components/schemas/SourceRefOut"}, {"$ref": "#/components/schemas/HarnessArtifactRefOut"}]}, "title": "Source Refs", "type": "array"}
```
Тест доказывает, что это единственное отличие: если вернуть `items` к `{"$ref": "#/components/schemas/SourceRefOut"}`, хеш `ExportOut` становится равен базовому `68bc6740…356c7`.

2. `FeedbackOut.status` расширен до `DRAFT|TRIAGED`, добавлены nullable-поля. Точные цитаты:
```json
"status": {"enum": ["DRAFT", "TRIAGED"], "title": "Status", "type": "string"}
"verdict": {"anyOf": [{"enum": ["USEFUL", "NOT_USEFUL", "NEEDS_FOLLOWUP"], "type": "string"}, {"type": "null"}], "title": "Verdict"}
"triaged_at": {"anyOf": [{"format": "date-time", "type": "string"}, {"type": "null"}], "title": "Triaged At"}
"triaged_by": {"anyOf": [{"format": "uuid", "type": "string"}, {"type": "null"}], "title": "Triaged By"}
```
`required` остался `[id, delivery_id, status, due_at, occurred_at]`; если убрать три новых поля и вернуть `status: {"const": "DRAFT"}`, хеш равен базовому `718a3b2b…c376`.

Примечание: `ProductDraftForm` из текста тикета в аналитическом (и операторском) контракте отсутствует — ни в базе, ни сейчас нет ни одной `*Form`-схемы; это явно закреплено тестом, а все 207 базовых схем покрыты общим хешем.

---

## 4. SQL probes и waiver-проба

### 4.1. Prepare и 0048 (вручную)

```
EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs   → exit 0; "0048 (head)"; "M3 test database prepared at head 0048."
psql "$MIGRATOR_URL" -f backend/tests/sql/0048_intel_notification_seed.sql     → exit 0 ("0048 seed: rows and head are in place")
psql "$APP_URL"      -f backend/tests/sql/0048_intel_notification_probe.sql    → exit 0 ("ALL 0048 INTEL NOTIFICATION CHECKS PASSED")
psql "$MIGRATOR_URL" -f backend/tests/sql/0048_intel_notification_cleanup.sql  → exit 0 ("0048 cleanup: synthetic fixtures removed")
```
Лог: `h08-gate\sql-0048.log`.

### 4.2. SQL-шаги 0018–0026 (не входят в `scripts/test.ps1`; прогнаны по шагам `ci.yml`, скрипт вне репозитория `h08-gate\run-0018-0026.mjs`)

Все 41 вызов `psql -X -w -v ON_ERROR_STOP=1 -f …` (seed/cleanup — migrator, probe — app) завершились `exit=0`; итог `ALL 0018-0026 SQL STEPS PASSED`, exit **0**. Лог: `h08-gate\sql-0018-0026.log`.

| Сценарий | Проверка | Exit |
| --- | --- | --- |
| 0018 pointer ties | seed → `0018_pointer_ties.sql` (app) → cleanup | 0 |
| 0019 insert ties | seed 0018 → `0019_insert_ties.sql` (app) → cleanup | 0 |
| 0020 residual ties | seed 0018 + 0020 + 0026 seed → `0020_residual_ties.sql` (app) → cleanup | 0 |
| 0021 insert parent ties | seed 0018 + 0020 + 0021 → `0021_insert_parent_ties.sql` (app) → cleanup | 0 |
| 0022 tenant move guard | seed 0018 + 0020 + 0022 → `0022_tenant_move_guard.sql` (app) → cleanup | 0 |
| 0023 operator scope | seed → `0023_operator_scope.sql` (app; он же алиас `0023_operator_scope_probe.sql`) → cleanup | 0 |
| 0024 budget probe | seed → `0024_budget_probe.sql` (app) → cleanup | 0 |
| 0025 budget grant probe | `0025_budget_grant_probe.sql` (app) → `ALL 0025 BUDGET-GRANT CHECKS PASSED` | 0 |
| 0026 self approval | seed 0018 + 0020 + 0026 → `0026_self_approval_probe.sql` (app) → cleanup | 0 |

### 4.3. SQL probes 0027–0048 в полном гейте (внутри `test.ps1 -DbTests`)

21 строка `ALL … CHECKS PASSED`: `0027 ASSESSMENT`, `0027 REVIEW POLICY`, `0028 HYPOTHESIS VALIDATION`, `0029 PROVIDER BUDGET`, `0030 APPROVED EXPORT`, `0031 DELIVERY/FEEDBACK`, `0032 SCOPED FTS`, `0033 RELATIONAL MEMORY`, `0034 ENVIRONMENT`, `0035 FEED`, `0036 ONBOARDING`, `0037 AGENT`, `0040 EGRESS`, `0041 LINK`, `0042 TENANT REPORT`, `0043 AGENT CONTROL`, `0044 HUNT HYPOTHESIS`, `0045 HARNESS`, `0046 HUNT_REPORT`, `0047 COPILOT`, `0048 INTEL NOTIFICATION`; в логе также `0048 seed: rows and head are in place`, `0048 cleanup: synthetic fixtures removed`.

### 4.4. Waived downgrade/upgrade 0048 → 0047 → 0048 (disposable БД, отдельно)

Скрипт `h08-gate\run-waiver.mjs`, лог `h08-gate\waiver-probe.log`, exit **0**. Данные для guard: в подготовленную 0048-БД от migrator добавлены `INTEL_NOTIFICATION`-продукт `…1e0001` с ревизией (refs report+match из реальной ревизии матча) и полная цепочка `export_artifacts` → `deliveries` → `feedback_tasks (DRAFT)` → `feedback_triage (USEFUL)`.

| Шаг | Exit | Ключевые строки / состояние |
| --- | --- | --- |
| fingerprint до | — | `{"version":"0048","triage_table":"products.feedback_triage","match_col":1,"intel_products":1,"products":1}` |
| `alembic downgrade 0047` **без** waiver | **1** | `psycopg.errors.RaiseException: 0048 downgrade removes INTEL_NOTIFICATION products and all products.feedback_triage rows; set app.allow_m13_notification_drop=true with an owner waiver` |
| fingerprint после отказа | — | идентичен: `0048 / products.feedback_triage / match_col=1 / intel_products=1 / products=1` → **схема и данные не изменились** |
| `PGOPTIONS="-c app.allow_m13_notification_drop=true"` `alembic downgrade 0047` | **0** | `Running downgrade 0048 -> 0047…`; `{"version":"0047","triage_table":null,"match_col":0,"intel_products":0,"products":0}`; `ck_products_product_type = CHECK (product_type = ANY (ARRAY['ANALYSIS_BRIEF','HUNT_REPORT']))` |
| `alembic upgrade head` (с тем же `PGOPTIONS`) | **0** | `Running upgrade 0047 -> 0048…`; `{"version":"0048","triage_table":"products.feedback_triage","match_col":1,"intel_products":0,"products":0}` |

**Waiver'ы:** в этой пробе использован ровно один — `app.allow_m13_notification_drop=true` (и только для downgrade-шага и последующего upgrade). Осознанное следствие: waived downgrade удаляет **все** строки `products.feedback_triage` и **все** `INTEL_NOTIFICATION`-продукты с зависимостями; в пробе это были только синтетические строки `…1e000*`. Полный `m3-e2e-prepare.mjs` (H-02) содержит свой обычный набор waiver'ов для сброса disposable БД; в обычных тестах waiver не выставляется. После пробы БД повторно подготовлена clean prepare (и затем ещё дважды — гейтом).

**Отсутствие waived/skip/xfail в обычных тестах:** в 3 новых файлах H-08 нет `skip`/`fixme`/`only`/`xfail`/`pytest.mark.skip` и нет `allow_m13_notification_drop` (grep — 0 совпадений); из 1919 pytest-тестов 0 skipped/xfailed (`1919 passed, 1 warning`); Playwright — `22 passed`, без `skipped`.

---

## 5. Denylist и ручной скан

```
pnpm --dir apps/analyst-web build   → exit 0
  207 modules transformed; dist/index.html 0.47 kB; dist/assets/index-CNxRgUHf.css 43.72 kB (gzip 7.56); dist/assets/index-DTbiCfqN.js 554.53 kB (gzip 153.57); built in 392ms
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist
  → exit 2
  "No denylist configured. Set DENYLIST_TERMS, DENYLIST_FILE or create a gitignored .denylist-terms file."
```
Локально приватные термины не заданы (`DENYLIST_TERMS`/`DENYLIST_FILE` пусты, `.denylist-terms` отсутствует) — **официальный скан с приватными терминами остаётся для CI** (в `ci.yml` e2e-job требует `DENYLIST_TERMS` и запускает `denylist-scan.mjs`). Ноль hits официально не заявляется.

Ручной скан всех добавленных строк H-08 (3 файла до docs) по паттернам private key / `ghp_` / `github_pat_` / `AKIA` / `xox[baprs]-` / `Bearer <token>` / `password|secret|api_key|token = "…"` / `sk-<token>` / `console.log(` / `print(` / `debugger` / `vault://<path>`: **`manual secret/log scan hits=0`**. В коде спеки нет `console.log`; canary генерируется в рантайме; `vault://` встречается только в негативных проверках DOM и комментарии.

---

## 6. Статические проверки и границы

| Команда | Exit | Ключевая строка |
| --- | --- | --- |
| `pnpm --dir apps/analyst-web lint` | 0 | `$ eslint .` без замечаний |
| `pnpm --dir apps/analyst-web test` | 0 | `Test Files 25 passed (25)`, `Tests 201 passed (201)` |
| `pnpm --dir apps/analyst-web build` | 0 | `tsc --noEmit && vite build`; `built in 392ms` |
| `uv run --directory backend ruff check .` | 0 | `All checks passed!` |
| `uv run --directory backend mypy app` | 0 | `Success: no issues found in 210 source files` |
| `uv run --directory backend lint-imports` | 0 | `Contracts: 2 kept, 0 broken.` |
| `git diff --exit-code 1d10236 -- contracts/operator/openapi.json` | 0 | пусто (канонический SHA-256 `2ecf56e8…`) |
| `git diff --stat 1d10236 -- backend/app/modules/harness … backend/alembic/versions/0043* 0044* 0045* 0046* 0047*` | 0 | пусто |
| `git diff --check` | 0 | пусто |
| `git diff --stat 6c02f84..1169c0d` | — | 3 файла: `m13-hunt-report.sql` (+302), `m13-cti-loop.spec.ts` (+1339), `test_m13_contracts.py` (+802); production-код не затронут |

---

## 7. Финальный гейт (один прогон)

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E
→ exit 0   (elapsed 1129s ≈ 18m 49s)
```
Лог: `h08-gate\full-gate.log`; артефакты Playwright: `h08-gate\gate-artifacts\`.

- Prepare: `alembic downgrade base` → `alembic upgrade 0048` → seed → import fixtures → recompute relevance → `0048 (head)` → `M3 test database prepared at head 0048.`
- SQL probes 0027–0048: все `ALL … CHECKS PASSED` (21 строка, см. §4.3); 0048 seed/probe/cleanup отработали внутри гейта.
- `uv run pytest`: `================= 1919 passed, 1 warning in 860.44s (0:14:20) =================` (база до H-08: 1911 → +8 контрактных тестов `test_m13_contracts.py`).
- `pnpm vitest run`: `Test Files 25 passed (25)`, `Tests 201 passed (201)`, `Duration 1.81s`.
- Prepare перед Playwright: `0048 (head)`, `M3 test database prepared at head 0048.`
- Playwright: `Running 22 tests using 1 worker` → `22 passed (3.4m)`; в т.ч. `ok 15 … m13-cti-loop.spec.ts … D-02 intel notification, two-person export, human delivery and feedback triage (5.3s)` и `ok 16 … HUNT_REPORT H3 ACCEPT export, refusals and 360px/DOM hygiene (4.8s)`.
- Итог скрипта: `All requested test suites passed.`

---

## 8. Отклонения / примечания

1. **`ProductDraftForm`** из формулировки тикета отсутствует в контракте (база и текущее состояние); тест явно проверяет отсутствие `*Form`-схем и пинит все 207 базовых схем общим хешем.
2. **`generated.ts` byte-stability в backend CI job:** там не ставится `node_modules`, поэтому тест переключается на закреплённый SHA-256; локальный гейт и этот прогон выполнили реальную регенерацию `openapi-typescript@7.13.0` в tmp → байтовое равенство; frontend CI job независимо делает `pnpm generate:api` + `git diff --exit-code`.
3. **360px «три типа карточек»:** на свежей standalone-БД в `/reports` есть только 2 типа (INTEL_NOTIFICATION + 2×HUNT_REPORT из фикстуры), потому что baseline не содержит `ANALYSIS_BRIEF`-продуктов. В полном гейте (после `m1-runtime`) на 360px отрендерились все 7 карточек трёх типов (`hygiene.json`: `product_types=[INTEL_NOTIFICATION, HUNT_REPORT×4, ANALYSIS_BRIEF×2]`, `three_types_visible=true`, `scrollWidth=360=innerWidth`). Пустое состояние `/reports` проверяется Vitest-тестом H-07.
4. **Чужой tenant (404):** поскольку все сеяные пользователи имеют доступ к Northwind Aviation, фикстура создаёт отдельного аналитика `m13-h08-outsider@example.test` с доступом только к собственной организации; его запросы к HUNT-продукту дают 404, его `/deliverables` — `[]`.
5. **Ожидаемый 403 в UI:** единственный UI-запрос с ошибкой — авторский `export-create` (403), который проверяется как ожидаемый баннер `export-error`; он явно допускается guard'ом по method+path+status и фиксируется в `allowedAuthorForbidden`; все остальные негативы идут через `apiCall`.
6. **Число карточек в полном гейте:** M11-спеки оставляют в общей БД свои `HUNT_REPORT`/`ANALYSIS_BRIEF`-продукты; тест H-08 не требует ровно двух HUNT-карточек, а проверяет наличие обеих своих карточек, их refs/бейджи и корректность бейджа у каждой карточки на странице; teardown удаляет только строки H-08 (фиксированные id + созданный в тесте INTEL-продукт), не трогая чужие.
7. **`m13-h08/summary.json` в полном гейте** содержит 72 passed-шага, т.к. Playwright переиспользует worker-процесс между файлами и `steps` из `support/evidence` накапливается по процессу; все 72 — `passed`; в standalone-прогоне там 11 шагов H-08.

---

## 9. Воспроизведение

```powershell
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:DATABASE_URL               = $env:TEST_DATABASE_URL
$env:DATABASE_URL_MIGRATOR      = $env:TEST_DATABASE_URL_MIGRATOR
$env:EXPECTED_HEAD              = '0048'

# standalone E2E на свежей БД
node scripts\m3-e2e-prepare.mjs
pnpm --dir apps\analyst-web exec playwright test e2e/m13-cti-loop.spec.ts

# контрактный дельта-тест
uv run --directory backend pytest -q tests/test_m13_contracts.py

# полный гейт
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E

# waived downgrade (disposable, осознанно удаляет feedback_triage и INTEL_NOTIFICATION)
$env:PGOPTIONS = '-c app.allow_m13_notification_drop=true'
uv run --directory backend alembic downgrade 0047
uv run --directory backend alembic upgrade head; Remove-Item Env:PGOPTIONS
```
