# M12 H-06 — независимая verify (UI Copilot): BLOCKED

- **Вердикт:** **BLOCKED** — **P0 = 0, P1 = 3, P2 = 1, P3 = 2 (advisory)**. Функциональный скоуп H-06 подтверждён независимой браузерной пробой (**10/10 PASS**), но ветка ломает два существующих Playwright-гейта (`m1-runtime.spec.ts` M1-07 и `m2-customer-knowledge.spec.ts` M2-07) и оставляет утечку в общий `unexpected`-буфер для следующего spec; собственный `e2e/m12-copilot.spec.ts` флейкует из-за гонки заголовка. Канонический полный набор на свежей БД (`m3-e2e-prepare` → `playwright test`): **exit 1, `2 failed, 18 passed (3.1m)`**.
- **Проверенный HEAD:** `5d69446f1343ea6f76aeb5ab956992811d98cbfd` (`docs(M12-H-06): add CLEAN evidence (no comment changes)`) = `origin/m12-06-ui`; проверяемый код `ad62ae2` (`9e2bec8` feat + `ad62ae2` evidence), база `m12-integration @ b9bdc58`; `main = f0d87f3` и `m12-integration` не тронуты; merge/push в `main` не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-06` (код не правился; этот файл — единственное добавление).
- **БД:** disposable `cyberjab_test` (PostgreSQL 18, `localhost:5432`), head `0047`, пересобиралась `scripts/m3-e2e-prepare.mjs` (как в `scripts/test.ps1:149-157`) перед каждым каноническим прогоном.
- **Дата:** 2026-12-25.
- **Артефакты проб (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-06-verify\` (логи `g*`, `iso-*`, `probe-*`; артефакты Playwright `pw-spec`, `pw-full`, `pw-full-fresh`, `pw-probe`; исходник пробы `zz-h06-verifier.probe.spec.ts`).

## 0. Находки

| ID | Severity | Суть | Root cause (`file:line`) |
| --- | --- | --- | --- |
| **P1-1** | P1 | **Регресс M1-07 (`m1-runtime.spec.ts`)**: новый безусловный `GET /harness/report-run-context` при открытии отчёта клиента без approved profile/inventory отвечает **409**; `watchPage` пишет `API 409` в `unexpected`, шаг 12 падает (`ERR_ABORTED` expected). На свежей БД падает детерминированно, в т.ч. изолированно. | `apps/analyst-web/src/pages/IntelligencePage.tsx:603` (`useReportRunContext(...)` без гейтов) + `apps/analyst-web/src/features/harness/hooks.ts:153-164` (`enabled: Boolean(customerId && reportId)`, `retry:false`); бэкенд `backend/app/interfaces/analyst_api/router.py:307-310` (409 без approved profile/inventory) |
| **P1-2** | P1 | **Регресс M2-07 (`m2-customer-knowledge.spec.ts`)**: тот же вызов под `CUSTOMER_STEWARD` (m2 мапит браузерную identity analyst→steward) отвечает **403** + `console.error ... 403 Forbidden`; шаг 10 падает на drain. Изолированно на свежей БД — детерминированно. | `IntelligencePage.tsx:603`; бэкенд `backend/app/interfaces/analyst_api/harness_routes.py:137-146` + `run_service.py:45` (`READ_ROLES=("ANALYST","REVIEWER")`) |
| **P1-3** | P1 | **Утечка `unexpected` из `m12-copilot.spec.ts` в следующий spec (`m2`)**: намеренный `422` шага «422 secret rejection» остаётся в модульном массиве `unexpected`; при `workers: 1` следующий файл (`m2`) на шаге restart дренает чужой `API 422: POST .../copilot/sessions/<id из m12>/messages` → FAIL. В полном наборе воспроизведено дважды (fresh и polluted). | `apps/analyst-web/e2e/m12-copilot.spec.ts:496` (`watchPage(page)`) + шаг `:620-639` (422 без `drainUnexpected`); `apps/analyst-web/e2e/support/evidence.ts:45` (`unexpected` на уровне модуля), `:133-135` (любой API ≥400 → `unexpected`), `finalizeEvidence` `:507-553` массив не очищает |
| **P2-1** | P2 | **Гонка заголовка REPORT-сессии → флейк `m12-copilot.spec.ts`**: `copilot-ask` включается по готовности `reportRunContext.data`, не дожидаясь `detail.data`; при быстром клике сессия получает заголовок **«Отчёт: …»** (навсегда, PATCH title в UI нет), и шаг «Session filters…» не находит элемент по `REPORT_TITLE`. Воспроизведено: fresh DB, `playwright test e2e/m12-copilot.spec.ts e2e/m2-customer-knowledge.spec.ts` → m12 FAIL на `m12-copilot.spec.ts:588`. | `IntelligencePage.tsx:691` (`title={detail.data?.title ?? "…"}`) → `DetailDrawerHead` → `CopilotEntryButton` (`title={\`Отчёт: ${title}\`}`, `IntelligencePage.tsx:575`); `CopilotEntryButton.tsx:65` (`disabled={pending || !context}` — только по context) |
| P3-1 | P3 (advisory) | `HuntHypothesisPage`: блок `hunt-sheet__actions` теперь рендерится всегда, подпись «id … · решение принимает REVIEWER» показывается и для решённых карточек (ACCEPTED/REJECTED) — косметика; существующие тесты не ломаются (18 passed). | `apps/analyst-web/src/pages/HuntHypothesisPage.tsx:105-121` |
| P3-2 | P3 (advisory) | `CopilotEntryButton`: при `context=null` (`data-context={context?.kind ?? "CLIENT"}`) отчёт без контекста помечается как `CLIENT`; title навсегда «Контекст объекта загружается…» вместо причины (нужен approved профиль/инвентарь или роль). | `apps/analyst-web/src/features/copilot/CopilotEntryButton.tsx:64-71` |

### P1-1 — воспроизведение (детерминированно)

```
node scripts/m3-e2e-prepare.mjs                                    # exit 0, alembic current 0047 (head)
pnpm --dir apps/analyst-web exec playwright test e2e/m1-runtime.spec.ts   # exit 1
```
Факт (`m12-06-verify\iso-m1.log`, `iso-m1\playwright-report.json`):
`Expected substring: "ERR_ABORTED"`, `Received string: "API 409: GET http://127.0.0.1:5173/api/analyst/v1/customers/0c74040a-7420-54db-81a6-ae82da757b64/harness/report-run-context?report_id=5e9bb900-7bc7-5fd3-9efb-46e61f459f93"`, `m1-runtime.spec.ts:585`.
`iso-m1\network.log`: **3×** `GET 409 .../report-run-context?report_id=5e9bb900...` (Northwind Aviation, отчёт «Endpoint hardening policy review»); `summary.json`: `verdict=FAIL`, `network={total:41, http_4xx:3}`, gate failure «step 12: restart persistence with cleared localStorage».
В полном наборе на свежей БД (`g4c-pw-full-fresh.log`): `2 failed` — `e2e\m1-runtime.spec.ts:138 M1-07 runtime release gate` (тот же `API 409 ...report-run-context`) и `e2e\m2-customer-knowledge.spec.ts:224 M2-07` (см. P1-3); `18 passed (3.1m)`.
Побочный UX-эффект (проба T8): на Northwind Aviation (нет match/approved-контура) `report-run-context` → `404 NOT_FOUND`, drawer открывается, кнопка `copilot-ask` внутри `copilot-ask-report` — `disabled=true`, `data-context="CLIENT"`, `title="Контекст объекта загружается…"` (скриншот `h06-verify-report-no-approvals.png`).

### P1-2 — воспроизведение (детерминированно)

```
node scripts/m3-e2e-prepare.mjs                                    # exit 0
pnpm --dir apps/analyst-web exec playwright test e2e/m2-customer-knowledge.spec.ts   # exit 1
```
Факт (`m12-06-verify\iso-m2.log`, `iso-m2\summary.json`): `Received string: "API 403: GET http://127.0.0.1:5173/api/analyst/v1/customers/0c74040a-.../harness/report-run-context?report_id=5e9bb900..."`, `m2-customer-knowledge.spec.ts:547`; `expected_transition_events` содержит и `API 403 ...`, и `console.error: Failed to load resource: the server responded with a status of 403 (Forbidden)`; `network={total:90, failed:0, http_4xx:1}`.
Причина: в m2 браузерная identity `analyst` мапится на `steward@cyberjab.local` (`m2-customer-knowledge.spec.ts:157-166`), `CUSTOMER_STEWARD` не входит в `READ_ROLES` harness-эндпоинта.

### P1-3 — воспроизведение (полный набор)

Факт (оба полных прогона):
- fresh (`g4c-pw-full-fresh.log`, `pw-full-fresh\playwright-report.json`): `m2` FAIL — `Received string: "API 422: POST http://127.0.0.1:5173/api/analyst/v1/customers/185fbc6c-e185-5672-a63d-87776eb518dd/copilot/sessions/e04db3dc-80f3-40ee-b7c1-42e3f8d051ba/messages"`, `m2-customer-knowledge.spec.ts:547`.
- polluted (`pw-full\playwright-report.json`): то же с сессией `b946bd2c-...`.
Проверка принадлежности сессии (SQL): `select title from copilot.sessions where id='e04db3dc-...'` → `Отчёт: M12 H-06 synthetic copilot report 2d308c00`, `user=analyst@cyberjab.local`, `created_at=03:36:58-08` — сессия создана шагом m12-copilot (тег `2d308c00` = `runTag` того прогона); m2 к Copilot API не обращается.
Направление фикса: в `m12-copilot.spec.ts` не использовать общий `watchPage` (свои слушатели) или вызвать `drainUnexpected("deliberate 422 secret rejection")` после 422-шага; `support/evidence.ts` не менять без нужды (заморожен по смыслу для других спеков).

### P2-1 — воспроизведение

```
node scripts/m3-e2e-prepare.mjs
pnpm --dir apps/analyst-web exec playwright test e2e/m12-copilot.spec.ts e2e/m2-customer-knowledge.spec.ts   # exit 1
```
Факт (`iso-pair.log`, `iso-pair\playwright-report.json`): `m12-copilot.spec.ts:588` — `Locator: getByTestId('copilot-session-item').filter({ hasText: 'M12 H-06 synthetic copilot report d82f236d' }) ... element(s) not found` (15s timeout); в БД единственная сессия прогона: `a95675e1-... | Отчёт: … | REPORT | 03:42:00-08`. В dedicated-прогоне и во fresh-полном прогоне заголовок успевал загрузиться (`Отчёт: M12 H-06 synthetic copilot report ...`) — т.е. флейк по таймингу.
Направление фикса: включать `copilot-ask` только при загруженном `detail.data` (или не подставлять «…» в title), а в spec дожидаться заголовка отчёта перед кликом.

## 1. Гейты (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| G1 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без замечаний |
| G2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 22 passed (22)`, `Tests 136 passed (136)`, `Duration 1.60s` |
| G3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`, `206 modules transformed`, `dist/assets/index-D_ddYMkB.css 41.27 kB`, `dist/assets/index-D4X7KHM1.js 544.60 kB`, `built in 354ms`; только pre-existing warning chunk >500 kB |
| G4 | `pnpm --dir apps/analyst-web exec playwright test e2e/m12-copilot.spec.ts` (M1_ARTIFACTS_DIR=`pw-spec`) | **0** | `1 passed (18.0s)` |
| G5 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)`; JSON: `missing_targets: []`, `total_hits: 0` |
| G6 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** | пусто |
| G7 | `git diff --exit-code -- apps/analyst-web/src/api/client.ts` | **0** | пусто |
| G8 | `git diff --exit-code b9bdc58 -- backend contracts apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/client.ts` | **0** | `git diff --name-only b9bdc58..HEAD -- backend contracts apps/analyst-web/src/api` — пусто; `0043–0047` не затронуты |
| G9 | `git diff --check` | **0** | whitespace OK |
| G10 | `rg -n "dangerouslySetInnerHTML\|localStorage\|sessionStorage\|console\.(log\|debug)\|innerHTML\|eval\(\|new Function" apps/analyst-web/src/features/copilot apps/analyst-web/src/pages/CopilotPage.tsx` | **1** (0 матчей) | запрещённых API/хранилищ в Copilot-коде нет |
| G11 | `rg -n "fetch\(\|axios\|XMLHttpRequest" apps/analyst-web/src/features/copilot apps/analyst-web/src/pages/CopilotPage.tsx` | **1** (0 матчей) | сеть только через `api/client.ts` |
| G12 | `git diff --name-only b9bdc58..HEAD -- apps/analyst-web/e2e/m1-runtime.spec.ts apps/analyst-web/e2e/m2-customer-knowledge.spec.ts apps/analyst-web/e2e/support scripts/m3-e2e-prepare.mjs` | **0** (пусто) | существующие спеки/харнесс не менялись — их падения вызваны только дельтой H-06 |
| G13 | `node scripts/m3-e2e-prepare.mjs` (EXPECTED_HEAD=0047) | **0** | `alembic current 0047 (head)`, `M3 test database prepared at head 0047.` |

## 2. Playwright: полный набор и регресс

| Прогон | Exit | Результат |
| --- | ---: | --- |
| Dedicated `e2e/m12-copilot.spec.ts` (G4) | **0** | `1 passed (18.0s)` |
| Полный набор **на свежей БД** (`prepare` → `playwright test`, `pw-full-fresh`) | **1** | **`2 failed, 18 passed (3.1m)`**: `m1-runtime.spec.ts:138` (P1-1, `API 409 report-run-context`), `m2-customer-knowledge.spec.ts:224` (P1-3, утёкший `API 422 .../copilot/sessions/<m12>/messages`). Остальные 18 спеков (включая `m12-copilot`, `m10-*`, `m11-*`, `m6-r4`, `m7-*`, `m9-06`) — passed; известный флейк `m11-runtime.probe.spec.ts:442` в этом прогоне прошёл. |
| Полный набор **без `prepare`** (загрязнённая БД после предыдущих прогонов, `pw-full`) | **1** | `6 failed, 6 did not run, 8 passed (3.5m)` — informational, не канонический: 4 падения (`m10-demo:363`, `m10-hunt-ui:271`, `m11-demo:424`, `m11-runtime.probe:442`) вызваны накопленными данными в `cyberjab_test` (ожидаемо: `scripts/test.ps1:49,153` пересобирает БД перед E2E); `m1`/`m2` — те же P1-1/P1-3. После `m3-e2e-prepare` эти спеки зелёные. |
| Изолированно: `prepare` → `m1-runtime.spec.ts` (`iso-m1`) | **1** | P1-1: `Received string: "API 409: GET .../harness/report-run-context?report_id=5e9bb900..."` (3× в network.log) |
| Изолированно: `prepare` → `m2-customer-knowledge.spec.ts` (`iso-m2`) | **1** | P1-2: `Received string: "API 403: GET .../harness/report-run-context?report_id=5e9bb900..."` + `console.error ... 403 (Forbidden)` |
| `prepare` → `m12-copilot.spec.ts` + `m2-customer-knowledge.spec.ts` (`iso-pair`) | **1** | P2-1: m12 FAIL `:588` (`Отчёт: …` вместо `REPORT_TITLE`); m2 FAIL `:547` на своём `API 403` (m12 упал раньше 422-шага) |

## 3. Независимая браузерная проба (Playwright, Chromium)

`zz-h06-verifier.probe.spec.ts` (собственный seed отчёта/профиля/инвентаря/агентов/треда/H1-run, свои ассерты; в worktree не коммитится, SHA-256 в §6): **exit 0, `10 passed (49.5s)`** на свежей БД (`prepare` → прогон). Логи `probe-run3.log`, артефакты `pw-probe\h06-verify\*.json`, скриншоты `pw-probe\screenshots\h06-verify-*.png`.

| # | Проба | Факт |
| --- | --- | --- |
| T1 | Sidebar/маршруты/края списка | Пунктов **15**; первый — `Copilot` (`/copilot`, активен), второй — `Разведка` (`/intelligence`); единственный disabled — «Обзор работы». `/copilot/<random uuid>` → `copilot-session-missing` «Сессия не найдена», 0 сообщений. Пустой список (mock `{items:[]}`) → «Диалогов пока нет» + `copilot-empty`. 500 на `GET /sessions` → `error-banner` виден; после `copilot-refresh` баннер исчезает, список грузится. `pageerror=[]` |
| T2 | Composer + NOTE-turn | `maxlength="4000"`, счётчик `0 / 4000`; пусто/пробелы → `copilot-send` disabled; ввод 4500 символов → значение **4000**, счётчик `4000 / 4000`; `copilot-agent-select`: `copilot` (выбран) + 4 APPROVED-роли `hypothesis_generator/hunt_planner/field_onboarding/field_mapper` с подписями `Probe … · <роль> · v1`; нет `intel_ingest_triager`, `log_parser`, PROPOSED-«Probe Planner Draft». Отправка «заметка: …» → URL `/copilot/<uuid>`, 2 сообщения, `data-role=assistant`, автор `Copilot`; карточка `NOTE PROPOSED` с `copilot-apply`+`copilot-discard`; `copilot-context-chip` «Без объекта»; `copilot-retention-hint` «180 дней»; digest `title` = 64 hex. `copilot-tool-calls` — `<details>` (закрыт по умолчанию, summary «Инструменты (1)»), после раскрытия: `draft_note / PROPOSE / ALLOW / 0 ms / args e6e06950… / result 303e8b97…` — без текста заметки и без `{`. Apply → `APPLIED`, «Применено · … · Записано в журнал от вашего имени (human)», ссылок нет, кнопки исчезли, notice «… применено». `localStorage+sessionStorage = "{}"` |
| T3 | Фильтр/архив | Сессия «Probe arch <tag>»: `open` → видна, `archived` → 0, `all` → видна; клик → `/copilot/<id>`, `aria-current="page"`, `copilot-thread-title` = заголовок; после «В архив»: notice «Сессия перемещена в архив.», `copilot-archived-hint` виден, `copilot-input`/`copilot-send`/`copilot-agent-select`/`copilot-archive-session` — `disabled`; после reload — то же; фильтр `archived` показывает, `open` скрывает |
| T4 | REPORT → HUNT_HYPOTHESIS → гонка 409 | `/intelligence/<reportId>`: `detail-drawer`, `copilot-ask-report > copilot-ask[data-context=REPORT]` enabled; клик → `/copilot/<uuid>`, chip «Отчёт · rev … · digest …». Агент `hypothesis_generator`, «сгенерируй гипотезу по отчёту» → `HUNT_HYPOTHESIS PROPOSED`, автор `Probe Generator <tag> · Генератор гипотез · v1`, обе кнопки. Второй клиент (тот же analyst, API) делает Discard → 200 `DISCARDED`; UI-карточка ещё `PROPOSED` с Apply. Клик Apply → ответ **409** `{"code":"COPILOT_SUGGESTION_CONFLICT",...}`; баннер: «Ошибка: Предложение уже обработано или устарело / Код обращения: c7680fff-…», notice отсутствует; после инвалидации карточка **`data-status="DISCARDED"`**, «Отклонено · …», кнопок 0; `copilot-refresh` убирает баннер. Не-владелец reviewer на PROPOSED-предложение analyst: **404** `COPILOT_SUGGESTION_NOT_FOUND` (owner-isolation, как в `backend/tests/test_m12_suggestions.py:1798-1809`) |
| T5 | 403-баннер + retry `clientMessageId` | Replay валидного `ErrorEnvelope` (`COPILOT_ROLE_DENIED`, `correlation_id=a453d5b8-…`) на первый Apply: баннер «Ошибка: Недостаточно роли для применения · a453d5b8-… / Код обращения: a453d5b8-…», карточка остаётся `PROPOSED` с Apply; второй клик (реальный backend) → `APPLIED`, баннер исчез, notice «применено». Retry: 1-й `POST …/sessions/<id>/messages` оборван (`route.abort`); баннер «Ошибка: Failed to fetch», input сохранён, сообщений 0, `copilot-empty`; 2-й клик: `copilot-send` disabled + «Отправка…» + `copilot-pending`; затем 2 сообщения, input очищен, баннер исчез. Тела запросов: `clientMessageId` **совпадает** (`4226974c-5d4d-44a0-827f-9b9c2a0d024f`) в обоих, `content` одинаков |
| T6 | Plain-text/XSS (реальный backend) | `<script>window.__h06xss=1</script>` → **422** `…unsafe…`, input очищен, баннер виден, сообщений 0, `window.__h06xss === undefined`, `<script>` в ленте 0. `<img src=x onerror="window.__h06xss=7">` → принят (201): сообщение содержит **дословный текст** payload, `children.length === 0`, `img` внутри сообщений 0, `window.__h06xss === null`. `body.innerHTML`+inputs без `vault://`/`sk-live`/`sk-proj`; storage пуст |
| T7 | 7 `target_kind` (reviewer, crafted session через route-intercept) | 12 карточек в порядке: `HUNT_HYPOTHESIS:PROPOSED`, `HUNT_PLAN:PROPOSED`, `QUERY_DRAFT:PROPOSED`, `FIELD_MAPPING:DISCARDED`, `REPORT_DRAFT:APPLIED`, `MEMORY_CANDIDATE:SUPERSEDED`, `NOTE:APPLIED`×3 (AUDIT_NOTE / ONBOARDING / …), `HUNT_HYPOTHESIS:APPLIED`, `NOTE:PROPOSED`×2. `availableActions=[]` → кнопок 0 + hint «Применить может ANALYST»; `["DISCARD"]` → только «Отклонить» + hint ANALYST; `["APPLY","DISCARD"]` → обе; `["APPLY"]` → только «Применить». APPLIED-ссылки: `H3_QUEUE`→`/hunt-reviews` («Очередь H3»), `HARNESS_ARTIFACT`→`/run?run=<runId>`, `ONBOARDING_FIELD_SUGGESTION`→`/onboarding`, `H1_QUEUE`→`/hunt-reviews` («Очередь H1»), `AUDIT_NOTE`→ текст «Записано в журнал от вашего имени (human)» без ссылки. `DISCARDED` → «Отклонено · …»; `SUPERSEDED` → «Заменено новым предложением». HTML в телах/сообщениях (`<img onerror>`, `<script>`, `<svg onload>`, `<em>/<i>/<mark>/<u>/<b>/<span>`) — дословный текст, в DOM 0 таких элементов, `window.__h06xss === null`. Tool-calls: 2 шт., `explain_relevance READ ALLOW 12 ms args aaaaaaaa… result bbbbbbbb…` и `siem_execute EXTERNAL_EXECUTE DENY 3 ms args cccccccc… error forbidden_class`; лишние поля `args/result/rawArgs` из ответа в DOM не попали (`SENSITIVE_RAW` отсутствует в `body.innerHTML`) |
| T8 | 4 точки входа | `hunt-sheet__actions` → `copilot-ask[data-context=HUNT_HYPOTHESIS]` enabled → `/copilot/<id>`, chip «Гипотеза H-…», title «Гипотеза: …». `.harness-run-actions` → `copilot-ask[data-context=HARNESS_RUN]` enabled → chip «Run · …», title «Run: …». `onboarding-thread` (h1 «Онбординг логов») → `copilot-ask[data-context=FIELD_ONBOARDING]` enabled → chip «Онбординг · …». Список сессий показывает контексты `HUNT_HYPOTHESIS`, `HARNESS_RUN`, `FIELD_ONBOARDING`. REPORT — см. P1-1 (без approved-контура кнопка disabled, `data-context="CLIENT"`) |
| T9 | Badge matrix (реальный runtime) | APPROVED+включённые `hypothesis_generator`, `hunt_planner`, `field_onboarding`, `field_mapper` → `agent-copilot-badge-<id>` «Доступен в Copilot» виден; `intel_ingest_triager`, `log_parser` (включены) → 0; PROPOSED `hunt_planner` (включён) → 0. Reviewer через UI: toggle `field_mapper` → `выключен`, бейдж исчез, в `copilot-agent-select` на `/copilot` остались `["copilot","hypothesis_generator","hunt_planner","field_onboarding"]` (без `field_mapper`); повторное включение → `включён`, бейдж снова виден. Существующие testid (`agent-registry-list`, `agent-registry-row`, `agent-enabled-*`, `agent-toggle-*`, `agent-new-version-*`) на месте |
| T10 | Адаптив 360/720/1000 | `scrollWidth == body.scrollWidth == innerWidth == clientWidth` на `/copilot` и `/copilot/:sessionId` (с карточкой `HUNT_HYPOTHESIS PROPOSED`) при 360, 720, 1000px (все 6 замеров: 360/720/1000). На 360: `copilot-new-session`, все 3 фильтра, `copilot-input`, `copilot-send` (306px = ширина composer 306), `copilot-apply`, `copilot-discard`, `copilot-archive-session`, `copilot-agent-select` и карточка (x=38, width=284) внутри viewport. Длинный неразрывный заголовок (120 симв.) в списке — без overflow. Скриншоты `h06-verify-360-list.png`, `h06-verify-360-session.png` |

## 4. Сводка по пунктам задания

1. **Гейты:** G1–G13 — `lint 0`, `vitest 0 (136)`, `build 0`, dedicated e2e `0`, denylist `0`, `generated.ts`/`client.ts`/backend/contracts/`0043–0047` без diff, `git diff --check 0`. **Полный Playwright — exit 1** (P1-1, P1-2/P1-3).
2. **Реальный браузер:** sidebar/маршруты/фильтры/архив/composer/селектор/turn/карточки/tool-calls/plain-text/DOM/storage/сеть — подтверждены пробой T1–T7, T10. (Сеть: все Copilot-запросы same-origin `/api/analyst/v1/customers/{id}/copilot/*`; внешних запросов нет; это же подтверждает `m12-ui/network.json` из dedicated-прогона.)
3. **4 точки входа:** все 4 присутствуют; 3 (HUNT_HYPOTHESIS, HARNESS_RUN, FIELD_ONBOARDING) ведут в Copilot с контекстом; REPORT ведёт с контекстом при approved profile/inventory, но при их отсутствии/без match кнопка disabled навсегда (P1-1/P3-2), а сам безусловный запрос ломает M1-07 и M2-07.
4. **Badge matrix:** подтверждена реальным runtime (T9), все 8 строк матрицы.
5. **Адаптив:** 360/720/1000 без горизонтального скролла, ключевые контролы в viewport (T10).
6. **Края:** гонка Apply/Discard → 409-баннер + карточка честно становится `DISCARDED` (T4); 403-баннер — replay `COPILOT_ROLE_DENIED` + восстановление (T5); `availableActions=[]` у reviewer (crafted) — кнопок нет, hint есть (T7); retry с тем же `clientMessageId` (T5); пустой список и 500 на список (T1); ARCHIVED (T3); 422 secret/unsafe (T6, dedicated e2e).

## 5. Ограничения и что не проверялось

- **Живой контур (P-4/H-08):** QRadar-логи, Threadlinqs, LLM-ключ, Vault, PII-правила не использовались; все данные синтетические.
- **403 в UI:** реальный серверный `403 COPILOT_ROLE_DENIED` на Apply через UI недостижим: `availableActions` не отдаёт `APPLY` роли без прав, а не-владелец получает `404 COPILOT_SUGGESTION_NOT_FOUND` (подтверждено T4; соответствует `backend/tests/test_m12_suggestions.py:1798-1831`). Баннер проверен replay'ем валидного `ErrorEnvelope` (`COPILOT_ROLE_DENIED`, `correlation_id`); сам серверный 403 покрыт бэкенд-тестом и H-05 receipt.
- **P1-2** в полном fresh-прогоне маскируется P1-3 (первым в очереди drain оказывается утёкший `API 422`); изолированный прогон m2 показывает собственный `API 403`.
- Полный набор запускался один раз на свежей БД; P1-1/P1-2/P1-3 воспроизведены в полном прогоне и изолированно; P2-1 воспроизведён 1 раз из 3 прогонов m12-copilot (флейк по таймингу).
- При падении теста пробы Playwright перезапускает worker и `beforeAll` пробы создаёт второй набор определений в той же БД (наблюдение пробы; в финальном чистом прогоне 10/10 — один набор).
- Скриншоты и JSON пробы лежат вне repo (`m12-06-verify\pw-probe\...`), в evidence-коммит не входят.

## 6. Артефакты (вне repo) и SHA-256

Каталог: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-06-verify\`

| Файл | SHA-256 (полный) / примечание |
| --- | --- |
| `zz-h06-verifier.probe.spec.ts` | `E37A7A891C4AE2BF4985AA9CB3979A098DA6D410D2B857DB7DF9A4A705B2F3C8` (73 237 байт; из worktree удалён после прогона) |
| `probe-run3.log` | `10 passed (49.5s)`, exit 0 |
| `g1-lint.exit` / `g2-vitest.log` / `g3-build.log` / `g4-pw-spec.log` / `g5-denylist.log` | exit 0 (см. §1) |
| `g4c-pw-full-fresh.log`, `pw-full-fresh\playwright-report.json` | канонический полный прогон: exit 1, `2 failed, 18 passed (3.1m)` |
| `iso-m1.log`, `iso-m1\summary.json`, `iso-m1\network.log` | P1-1: exit 1, `API 409 ...report-run-context` ×3 |
| `iso-m2.log`, `iso-m2\summary.json`, `iso-m2\network.log` | P1-2: exit 1, `API 403 ...report-run-context` + console 403 |
| `iso-pair.log`, `iso-pair\playwright-report.json` | P2-1: m12 FAIL `:588`; m2 FAIL `:547` (свой 403) |
| `pw-probe\h06-verify\{setup,t2-note-session,t4-race-403,t5-403-retry,t7-crafted,t8-entry-points,t9-badge-matrix,t10-responsive}.json`, `pw-probe\screenshots\h06-verify-*.png` (11 шт.) | факты пробы T1–T10 |

## 7. Границы коммита

- В коммит входит **только** `docs/evidence/M12-UI-verify.md`; `git diff --exit-code 5d69446..HEAD -- apps backend contracts scripts` → **0**; код, стили, тесты и `support/evidence.ts` не изменялись; `main`/`m12-integration` не тронуты; push — только `origin/m12-06-ui`.
- **До исправления P1-1, P1-2, P1-3 (и желательно P2-1) ветка H-06 не готова к merge: полный Playwright-гейт красный.**
