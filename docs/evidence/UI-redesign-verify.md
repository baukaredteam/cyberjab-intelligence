# UI-redesign — независимая runtime/API/denylist-верификация (Verifier)

## R2 — подтверждение rework-дельты (актуальный отчёт)

- **Вердикт: READY** — P0 = 0, P1 = 0, **P2 = 0**, P3 = 5 advisory (не блокируют). Rework закрывает все R1-замечания и найденные Reviewer P2; поведение/API/tenant/self-review/Apply не изменились.
- **Кандидат:** `origin/ui-redesign @ b0bf5112648089abb1c111dfcf06f7525d36bc2e` (свежий `git fetch origin`, сверено `origin/ui-redesign = b0bf511…`); предыдущий подтверждённый кандидат — `b15199e1c5e82524bd32faf206179ffe317078ff`; база — `72c513f12421b1b8f4923a829ffe9cf9a2f91dae`; `main` = `2c2edf5` (не тронут).
- **Дельта:** `b15199e..b0bf511` = 3 коммита: `1fd62f0` fix (locked shell, mobile nav, AA contrast, compact hypothesis card), `1d7ab28` test (locked shell/mobile nav/AA/P2-4 disclosures), `b0bf511` docs (rework evidence + manifest).
- **Мой worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-redesign-verify-r2`, ветка `ui-redesign-verify-r2` (от `origin/ui-redesign @ b0bf511`). Production-код, тесты, спеки и чужие evidence не редактировались; evidence-коммит (этот отчёт + `docs/evidence/ui-redesign-verify-r2/**` и R1-отчёт ниже) — только в `ui-redesign-verify-r2`; push только в `origin/ui-redesign-verify-r2`.
- **Окружение:** Windows, Node v22.23.1, pnpm 12.26.0, uv 0.11.26, PostgreSQL 18 (disposable `cyberjab_test`), Playwright 1.57.0 Chromium; зависимости из lockfile: `pnpm install --frozen-lockfile --offline` exit 0, `uv sync --frozen --offline` exit 0.
- **Логи/артефакты R2:** `docs/evidence/ui-redesign-verify-r2/` (`verify-summary-r2.json`, `results.txt`, `pw-*.log`, `prepare-*.log`, `playwright-report-*.json`, `m11-demo-summary-run{1,2}.json`, `m11-demo-sql/`, `m11-runtime-probe.json`, `compare-result-run{1,2}.json`, `contrast-independent.json`, `denylist-report.json`, `screenshot-dimensions.json`, `screenshots/r2-verify-*.png`).

### R2.1 Дельта `b15199e..b0bf511`

| Проверка | Факт |
| --- | --- |
| Файлы дельты | Только `apps/analyst-web/**` + `docs/evidence/**`; вне `apps/analyst-web` и `docs` — **0 файлов** (`delta-name-status.txt`) |
| Production `src` | `App.tsx`, `components/ThemeToggle.tsx`, `components/contrast.test.ts` (new), `features/copilot/CopilotThread.tsx`, `copilot.css`, `features/harness/harness.css`, `features/hunt-hypotheses/HuntHypothesisCardView.tsx`, `pages/IntelligencePage.tsx`, `styles.css` (`delta-numstat.txt`) |
| E2E | только `m10-hunt-ui`, `m11-demo`, `m12-copilot`, `ui-pass`; изменения — добавления проверок/адаптация под disclosure и mobile, инъекции CSS удалены (`e2e-delta-full.patch`) |
| Contracts / API | `git diff 72c513f..b0bf511 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/hooks.ts apps/analyst-web/src/api/client.ts` → **0 байт**; `git diff b15199e..b0bf511 -- …те же…` → **0 байт** |
| Backend/scripts/fixtures/db/пакеты | `git diff --name-only 72c513f..b0bf511 -- backend contracts scripts fixtures db .github package.json pnpm-lock.yaml pnpm-workspace.yaml apps/analyst-web/package.json` → **0 файлов** |
| Новые API/fetch | `+`-строки `src` по `fetch(\|axios\|XMLHttpRequest\|sendBeacon\|/api/\|useQuery\|useMutation\|request(` → **0** |

### R2.2 Rework-находки — подтверждены независимо

| Находка | Как проверено | Факт |
| --- | --- | --- |
| **P2-1 locked window / только внутренний скролл** | `ui-pass.spec` (9 маршрутов), `m12-copilot` (`assertWindowLocked`), независимый smoke | 1440×900 на `/copilot`, `/intelligence`, `/run`, `/hunt-reviews`, `/agents`, `/agents-registry`, `/organizations`, `/sessions`, `/reports`: `documentElement.scrollHeight <= innerHeight+1`, `body.scrollHeight <= innerHeight+1`, `window.scrollTo(0,500) → scrollY=0`, `.topbar` y=0, `.sidebar` видим; `body overflow: hidden`; в Copilot `.copilot-messages`: `scrollHeight 747 > clientHeight 461`, после центрирования карточки `scrollTop=286`, при этом `window.scrollY=0` и `topbarTop=0` — скроллится только список сообщений (`copilot-inner-scroll.json`, `inner-scroll.json`) |
| **P2-2 mobile nav + 360 default first screen, без инъекций** | `ui-pass.spec`, `m11-demo` 360-шаги, `m12-copilot` 360, независимый smoke | 360: toggle видим, `aria-expanded=false`, `aria-label="Открыть меню"`, `aria-controls="mobile-nav"`, nav скрыт; клик → `aria-expanded=true`, «Закрыть меню», 4 группы / 14 ссылок, цели ≥43.5px, backdrop видим; `Escape` закрывает, клик по backdrop закрывает, клик по ссылке «Отчёты» ведёт на `/reports` и закрывает меню. Topbar 360 компактный (≤130px, одна строка + DEV-ряд). Home default: h1 «Разведка» y∈[80,200] (на кадрах ~118), первая карточка целиком в первом экране; Run H1: сводка + «Перейти к ревью» целиком в первых 800px, `scrollY=0`, `page.scrollTop=0`; Review: sheet-first, заголовок + meta + «Принять» в первом экране после выбора карточки, `scrollY=0`, `page.scrollTop=0`. **Инъекций нет:** `hideSidebarForMobileFold`/`style.display` в e2e — 0 совпадений; `inlineStyles: []`, `.sidebar` display `none` (реальный mobile shell) в `run-360-state.json` / `review-360-state.json`; скрины после прогонов не пишутся в tracked docs |
| **P2-3 contrast AA** | `vitest` + собственная независимая формула WCAG (парсинг токенов `styles.css`, `contrast-independent.json`) | Light: muted min **5.01** (на accent-soft), control-border min **3.30**, neutral dot min **3.79**, white/primary **7.10**, accent min 6.35, text min 15.82, status fg min 5.10. Dark: muted **5.65**, control-border **3.45**, neutral dot **3.71**, primary **5.70**, accent 5.03, text 14.31, status fg 6.14. Все пороги (≥4.5 текст, ≥3.0 границы/точки) выполнены; `contrast.test.ts` входит в 31/286 passed |
| **P2-4 `/hunt-hypotheses` disclosure** | `m10-hunt-ui.spec` (5 passed) + независимый smoke | До раскрытия видимый `card.innerText`: нет UUID, нет 32+ hex, нет `static-check`/`queryDigest`/`pinned approved inventory`/`SELECT *`; `hunt-card-status` высотой <30px (одна строка); цитата и «Проверено кодом» видимы; `hunt-card-aql-details` закрыт, `hunt-aql-query` не видим; `hunt-card-technical` закрыт отдельно. После открытия: `hunt-aql-query` видим (`SELECT …`), `static-check: PASS`, таблица маппинга с `CommandLine` (строк ≥1), note с pinned inventory/queryDigest — всё внутри раскрытого блока. 360: h1 «Карточка гипотезы» и statement в первом экране, окно залочено |
| **P2-5 composer/Apply/Discard на 1440/360** | `m12-copilot.spec` (passed) + независимый smoke | 1440: composer, suggestion card, Apply, Discard целиком в 1440×900; topbar/sidebar/thread header видимы; окно залочено; один видимый primary «Применить», «Отправить» не primary. 360: **только `setViewportSize`** (без reload/scrollIntoView/CSS): composer целиком в 360×800, Apply и Discard `toBeInViewport({ratio:1})` и внутри 360×800, topbar и thread title видимы, окно залочено. `/copilot/:id` 360: composer целиком в 800. Apply → `APPLIED`, «Применено», ссылка `/hunt-reviews`, notice «применено» |
| **P3-1 ThemeToggle aria-label** | независимый smoke + `ui-pass.spec` | Light: `aria-label="Тёмная тема"`, `aria-pressed=false`, `title="Переключить на тёмную тему"`; клик → dark: `aria-label="Светлая тема"`, `aria-pressed=true`, `title="Переключить на светлую тему"`, `localStorage["cyberjab.theme"]="dark"`; reload сохраняет dark и «Светлая тема»; обратно → light/«Тёмная тема»/`light` |

### R2.3 S-сценарии и регрессия (без изменений)

- **Copilot:** независимый smoke подтвердил вход из отчёта → pinned `/copilot/:id`, `relevance`, закрытый `copilot-tool-calls` с `explain_relevance`/`ALLOW` после раскрытия, точный полный текст (`textContent === server content` до и после «Показать полностью»), PROPOSED→APPLY→APPLIED/«Применено»/ссылка, 422-canary без утечки в DOM/inputs/storage, same-origin (`externalRequests=[]`, все copilot-вызовы под `/api/analyst/v1/customers/{id}/copilot/`), 0 page/console errors. `m12-copilot.spec` (включая архив/изоляцию reviewer 404, 360, сеть `m12-ui/network.json`) — **1 passed (19.9s)**.
- **Run/H1/H2/H3:** `m11-demo.spec` — **2 passed (37.2s)**, `verdict PASS`, **14/14 steps passed** (cancel → `CANCELLED`, S0→S4→H1 `WAITING_HUMAN`, H1 accept+reject, outcome, H2 ACCEPT, S7 draft, H3 ACCEPT → `COMPLETED`), `network {total:134, failed:0, http_4xx:0, http_5xx:0}`, `console {total:33, errors:0}`, `sql.ok true`; SQL: `demo_runs=1, cancelled_runs=1, hunt_products=1, deliveries=0, exports=0, memory_records=2, h1_accepts=1, h1_rejects=1, invalid_gates=0`; gates `g5_escalate=1, h3_accepted=1, report_artifacts=1, candidate_artifacts=1, match_rows=1`; audit содержит `HARNESS_RUN_CANCELLED`, `H3 ACCEPT`, `product.hunt_report.draft_created`.
- **`m11-runtime.probe.spec`:** **2 passed (25.3s)**, `verdict PASS`, **11/11 steps**, `issues []` (H3 deferred `DRAFT`, 0 deliveries).
- **`m1-runtime.spec` (1 passed, 27.2s):** включает self-review `403` (selfApproval=403), review flow, роли/tenant; **`m10-hunt-ui` 5 passed**, **`m10-demo` 3 passed**, **`m13-cti-loop` 2 passed** (CTI loop, author 403, tenant 404, 360/DOM hygiene).
- **Независимый smoke Run/review:** Run H1 1440/360 — «Ждёт ревью» + `WAITING_HUMAN` в `textContent`, stage «H1 · Ревью гипотез», один видимый primary «Перейти к ревью», `harness-details`/`harness-terminology` закрыты, summary без run id/UUID/hex32/idempotency; origin `harness-origin-note` закрыт по умолчанию (в `innerText` нет analystId/reviewerId/32+hex), после открытия — author/reviewer видимы, IDs и `/self-review|403/`; note через открытый disclosure; accept → notice «принят…», очередь пуста; SQL: `h1_accept=1`, `audit_accept=1` (`HUNT_HYPOTHESIS_ACCEPTED` с заметкой и `reviewer@cyberjab.local`), `status_accepted=1` (`ACCEPTED`).
- **Тема:** light default `rgb(247,247,248)`; dark `rgb(16,17,20)` + localStorage + reload persist; toggle aria-label/title/pressed меняются.

### R2.4 Команды, exit-коды, результаты

Перед каждой спекой: `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` → exit **0**, `M3 test database prepared at head 0048.` После каждого чистого прогона `git status --short` — **пусто**; `frontend.err.log`/`backend.err.log` — без ошибок старта.

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| U1 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 31 passed (31)`, `Tests 286 passed (286)` |
| U2 | `pnpm --dir apps/analyst-web lint` | **0** | чисто |
| U3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`, `✓ built in 431ms` |
| P1 | prepare → `e2e/ui-pass.spec.ts` | **0 / 0** | `1 passed (44.1s)`; worktree чист |
| P2 | prepare → `e2e/m12-copilot.spec.ts` | **0 / 0** | `1 passed (19.9s)` (чистый повтор; 1-я попытка — коллизия порта 5173 с посторонним процессом на общем хосте, см. ниже) |
| P3 | prepare → `e2e/m11-demo.spec.ts` (run 1) | **0 / 0** | `2 passed (37.2s)`; сеть 132 (timeline GET 30 vs 32 — тайминг) |
| P3b | prepare → `e2e/m11-demo.spec.ts` (run 2) | **0 / 0** | `2 passed (37.2s)`; сеть **134 = база**, PASS 14/14 |
| P4 | prepare → `e2e/m11-runtime.probe.spec.ts` | **0 / 0** | `2 passed (25.3s)` |
| P5 | prepare → `e2e/m1-runtime.spec.ts` | **0 / 0** | `1 passed (27.2s)` |
| P6 | prepare → `e2e/m10-hunt-ui.spec.ts` | **0 / 0** | `5 passed (28.2s)` |
| P7 | prepare → `e2e/m10-demo.spec.ts` | **0 / 0** | `3 passed (23.7s)` |
| P8 | prepare → `e2e/m13-cti-loop.spec.ts` | **0 / 0** | `2 passed (20.3s)` |
| V1 | prepare → собственный независимый smoke (временный `e2e/zz-verify-r2.spec.ts`, удалён) | **0 / 0** | `3 passed (42.6s)` |

Итого на кандидате: **8/8 спеков, 17/17 тестов passed + 3/3 независимого smoke**, 0 failed/flaky/skipped; prepare exit 0 на каждом прогоне; worktree чист.

### R2.5 API/JSON-инвариант vs `72c513f` — **ДА** (как в R1)

- База: свежие артефакты `72c513f`, снятые в R1 в отдельном worktree `wt-ui-redesign-verify-base` (база не менялась), сравнение тем же `compare-artifacts.mjs` (нормализация только UUID/ISO-время/hex + volatile-заголовки `date`, `x-request-id`, `content-length`).
- **m12-copilot (R2):** `m12-ui/network.json` **идентичен** (`apiRequestCount 31/31`, `copilotPaths 5/5`, `externalRequests 0/0`); `api-json` **17/17 идентичны**.
- **m11-demo run 2 (канон):** `network.log` **134 = 134**, нормализованное мультимножество **идентично** (15/15 паттернов, включая 32 GET timeline, все POST advance/decisions/outcome/cancel — те же количества); `api-json` **4/5 идентичны**; `m11-08-own-timeline.json` отличается **только порядком** artifacts верхнего уровня (`S4 QUERY_DRAFT` vs два `S4_VIEW HUNT_HYPOTHESIS_CARD_VIEW` с одинаковым `createdAt`); после сортировки нормализованные `artifacts` **идентичны полностью**, `events`/`gateResults`/`run` идентичны.
- **m11-demo run 1 (подтверждение недетерминизма порядка, backend не менялся):** `network.log` 132 vs 134 — единственное отличие `GET .../timeline` 30 vs 32 (тайминг поллинга; остальные 14 паттернов и все мутации совпадают); `own-timeline`: тот же порядок artifacts + в `HUNT_REPORT_DRAFT` тело секции перечислило `REJECTED`/`ACCEPTED` в обратном порядке; run 2 совпал с базой по телу — значит это order-only вариативность бэкенда, не изменение контракта/поведения.
- OpenAPI byte-stable тест в `m11-demo.spec` (test 2) — **passed**.

### R2.6 Denylist — **PASS**

`DENYLIST_FILE=<main repo>\.denylist-terms node scripts/denylist-scan.mjs --require-all --out denylist-report.json apps/analyst-web/src apps/analyst-web/e2e` → **exit 0**, `terms_loaded: 5`, `files_scanned: 128`, `total_hits: 0`, `hits: []`, `missing_targets: []`; термины не печатались. E2E-проверки не ослаблены: `m10-demo` без изменений в R2; в `m10-hunt-ui` добавлены проверки P2-4; `ui-pass`/`m11-demo`/`m12-copilot` — только усиление (locked window, default-top 360, composer/Apply/Discard in viewport, aria-label); ни один SQL/audit/network/functional ассерт не удалён (см. `e2e-delta-full.patch`).

### R2.7 Скриншоты/evidence — **PASS**

- **Размеры:** PNG IHDR всех **52** кадров (before 4, after 12, `ui-pass/after-*` 21, мои verify 15) — **0 несоответствий**: `*-1440` = 1440×900, `*-360` = 360×800, `before/*` = 1440×900 (`screenshot-dimensions.json`); байтовые размеры after-кадров совпадают с манифестом (`home-1440` 58874B, `home-360` 26321B, `copilot-1440` 100802B, `copilot-360` 43293B, `run-360` 42018B, `review-360` 51888B и т.д.). Все 21 `ui-pass/after-*.png` обновлены относительно `72c513f` (и относительно `b15199e`).
- **Визуально проверено (read-only просмотр кадров):** `after/home-1440` (h1 «Разведка», светлая, спокойная), `after/home-360` (реальный mobile shell: menu/org/theme + DEV-ряд, h1 и первая карточка в первом экране), `after/home-dark-1440` (dark после toggle), `after/copilot-1440` (полный шелл, topbar/sidebar/thread header, suggestion + pinned composer видны), `after/copilot-360` (default top после resize: topbar, h1, sessions strip, Apply/Discard и composer в кадре), `after/review-360` (sheet-first, «Принять» в первом экране, очередь ниже), `after/run-360` (сводка + primary + ghosts в первом экране, «Запуск» ниже), `after/run-1440`, `ui-pass/after-sidebar-360` (реальное off-canvas меню через кнопку, backdrop, без инъекций), `after-run-empty-360`, `after-hunt-review-empty-360` (default top, h1 в первом экране); мои `r2-verify-*` (light home 1440/360, dark home, mobile nav open, copilot suggestion 1440/360, copilot light 360, run/review 1440/360, origin-open, hunt-card closed/open 1440 и 360).
- **Мои verify-кадры:** `docs/evidence/ui-redesign-verify-r2/screenshots/r2-verify-*.png` (15 шт.), снятые независимым smoke без инъекций и без скриптового скролла на 360.

### R2.8 P3 advisory (не блокируют)

- **P3-1 (360 Copilot suggestion):** при pinned composer и sessions strip список сообщений на 360 ~177px высотой; в дефолтной bottom-pinned позиции верхняя meta-строка и начало заголовка карточки suggestion прокручены выше области списка (в кадре виден текст с «windows_sysmon: …»), но заголовок/суть, **Apply/Discard и composer видимы и целиком внутри 360×800** (проверено). Engineer задокументировал это как P3 в манифесте.
- **P3-2:** `m11-demo` network poll count может колебаться 132↔134 (GET timeline 30↔32) между прогонами — тайминг поллинга, не изменение API; мультимножество на run 2 идентично базе.
- **P3-3:** `m11-08-own-timeline.json` — order-only отличия бэкенда (порядок artifacts при равном `createdAt`; в run 1 также порядок двух строк в теле секции отчёта); backend/contracts не менялись, run 2 по множествам идентичен базе.
- **P3-4:** CSS cascade-override слой остаётся большим (accepted engineering debt, P3-2 из манифеста; все новые правила на токенах, тесты зелёные).
- **P3-5:** dark-тема проверена токенами (unit + независимый расчёт) и точечными кадрами, не на каждом маршруте; на ≤720px подзаголовки страниц скрыты (документировано).

**Harness-заметки (не дефекты кандидата):** (1) первая попытка `m12-copilot` упала в `beforeAll` (0ms, 404 на `report-run-context`): в `frontend.err.log` — «Port 5173 is already in use» (параллельный процесс на общем хосте занял порт при старте Vite; наш backend не получил запросов); чистый повтор после prepare прошёл, `frontend.err.log` пуст, Vite ready на 5173. (2) Независимый smoke: первая попытка — моё неверное ожидание, что sheet на `/hunt-reviews` выбран без клика по очереди (исправлено: клик по `hunt-review-item`); вторая — неверное имя h1 на детальной странице (фактически «Карточка гипотезы»); финальный чистый прогон — 3/3 passed, prepare 0, frontend.err пуст.

**R2 — не проверено:** полный all-spec прогон одним процессом, pixel-diff/axe в браузере, живой QRadar/внешние MCP/LLM/Vault/PII, dark на всех маршрутах; merge в `main` / push в `ui-redesign` / deploy — не выполнялись (нужен отдельный письменный GO владельца).

---

## R1 (b15199e) — исходный отчёт

- **Вердикт: READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 5 advisory (не блокируют).
- **Кандидат:** `origin/ui-redesign @ b15199e1c5e82524bd32faf206179ffe317078ff` (свежий `git fetch origin`, сверено `origin/ui-redesign = b15199e…`); база — `72c513f12421b1b8f4923a829ffe9cf9a2f91dae` (`ui-pass`), `main` остаётся `2c2edf5`.
- **Мой worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-redesign-verify`, ветка `ui-redesign-verify` (создана от `origin/ui-redesign @ b15199e`). Production-код, тесты, спеки, контракты и чужие evidence не редактировались. Evidence-коммит — только `docs/evidence/UI-redesign-verify.md` + `docs/evidence/ui-redesign-verify/**`; push только в `origin/ui-redesign-verify`, в `ui-redesign`/`main` — нет.
- **Окружение:** Windows, Node v22.23.1, pnpm 12.26.0, uv 0.11.26, PostgreSQL 18 (disposable `cyberjab_test`), Playwright 1.57.0 Chromium, `uvicorn` :8000 + Vite :5173 (тесты поднимают/останавливают сами), зависимости из lockfile: `pnpm install --frozen-lockfile --offline` exit 0, `uv sync --frozen --offline` exit 0.
- **Логи/артефакты:** `docs/evidence/ui-redesign-verify/` (`verify-summary.json`, `playwright-summary.json`, `pw-*.log`, `prepare-*.log`, `playwright-report-*.json`, `m11-demo-summary.json`, `m11-demo-sql/`, `m11-runtime-probe.json`, `compare-result.json`, `compare-artifacts.mjs`, `denylist-report.json`, `screenshot-dimensions.json`, `screenshots/verify-*.png`).

---

## 1. Команды, exit-коды, результаты

Перед **каждой** спекой заново пересоздавалась disposable-БД: `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` → каждый раз exit 0, `0048 (head)`, `M3 test database prepared at head 0048.` Перед/после каждого прогона порты 8000/5173 свободны; `frontend.err.log`/`backend.err.log` каждого официального прогона — без ошибок старта.

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 30 passed (30)`, `Tests 279 passed (279)` (`web-test.log`) |
| S2 | `pnpm --dir apps/analyst-web lint` | **0** | eslint без замечаний (`web-lint.log`) |
| S3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`, `✓ built in 1.26s`; только pre-existing chunk-size advisory (`web-build.log`) |
| P1 | prepare → `pnpm --dir apps/analyst-web exec playwright test e2e/ui-pass.spec.ts` | **0 / 0** | `1 passed (24.8s)`; `git status --short` после — **пусто** |
| P2 | prepare → `... e2e/m11-demo.spec.ts` | **0 / 0** | `2 passed (38.7s)`: M11-08 E2E + `OpenAPI is additive and generated.ts is byte-stable` |
| P3 | prepare → `... e2e/m11-runtime.probe.spec.ts` | **0 / 0** | `2 passed (25.0s)` |
| P4 | prepare → `... e2e/m12-copilot.spec.ts` | **0 / 0** | `1 passed (19.9s)` |
| P5 | prepare → `... e2e/m1-runtime.spec.ts` | **0 / 0** | `1 passed (27.9s)` |
| P6 | prepare → `... e2e/m10-hunt-ui.spec.ts` | **0 / 0** | `5 passed (27.5s)` |
| P7 | prepare → `... e2e/m10-demo.spec.ts` | **0 / 0** | `3 passed (23.3s)` |
| P8 | prepare → `... e2e/m13-cti-loop.spec.ts` | **0 / 0** | `2 passed (21.7s)` |
| V1 | prepare → **собственный независимый smoke** (временный `e2e/zz-verify-redesign.spec.ts`, не в коммите, удалён после прогона) | **0 / 0** | `2 passed (28.3s)` — light/dark, home, Copilot, точный текст/порог 200, Run H1, review/SQL |
| B1 | база `72c513f` (отдельный worktree `wt-ui-redesign-verify-base`): prepare → `e2e/m12-copilot.spec.ts` | **0 / 0** | 1-я попытка: `ECONNRESET` при API-seeding (транзиентный сетевой сбой на базе, артефакты отброшены); повтор после нового prepare → `1 passed (18.9s)` |
| B2 | база `72c513f`: prepare → `e2e/m11-demo.spec.ts` | **0 / 0** | `2 passed (40.4s)` |

Итого на кандидате: **8/8 спеков, 17/17 тестов passed, 0 failed/flaky/skipped**, плюс независимый smoke 2/2 passed. Prepare exit 0 на каждом прогоне. После **каждого** прогона `git status --short` пуст (`git-status-after-runs.txt`).

### Ключевые артефакты прогонов

- **m11-demo**: `verdict: PASS`, **14/14 steps passed**; `network {total:134, failed:0, http_4xx:0, http_5xx:0}`; `console {total:33, errors:0}`; `sql.ok: true`, `unexpected_errors: []`, `gate_failures: []`. SQL: `products=1, deliveries=0, exports=0, memory_records=2, h1_accepts=1, h1_rejects=1, invalid_gates=0`; gates `G5 ESCALATE=1`, `H3 ACCEPT HUNT_PUBLISHED=1`, `HUNT_REPORT_DRAFT=1`, `MEMORY_CANDIDATE=1`; в audit — `H3 ACCEPT`, `product.hunt_report.draft_created`, `HUNT_HYPOTHESIS_ACCEPTED` и `REJECTED` с заметками ревьюера.
- **m11-runtime.probe**: `verdict: PASS`, **11/11 steps passed**, `issues: []` (H3 deferred: `DRAFT`, 0 deliveries, MEMORY_CANDIDATE_DEFERRED).
- **m12-copilot**: `m12-ui/network.json`: 5 copilot-путей, `externalRequests: []`, `apiRequestCount: 31`.
- **ui-pass**: light default/dark toggle/persist, 4 группы/14 ссылок, empty-state чипы, скрытые UUID/digest, copy-on-click, 0 ошибок — passed.

---

## 2. S-сценарии после редизайна (независимый smoke + свежие спеки)

### 2.1 Copilot (`m12-copilot` passed; независимый smoke V1 passed)

| Требование | Факт (runtime) |
| --- | --- |
| Вход из отчёта → pinned-сессия | `/intelligence/<report>` → `copilot-ask-report` (`data-context=REPORT`) → URL `/copilot/<uuid>`; `copilot-context-chip` = «Отчёт · rev…»; после вопроса — 2 сообщения (user, assistant) |
| relevance + tool-calls details | ответ содержит `relevance`; `copilot-tool-calls` — `<details>` **закрыт** по умолчанию, summary «Инструменты · 1», содержимое (`explain_relevance`, `ALLOW`) появляется только после раскрытия |
| «Показать полностью»: полный текст без искажений, порог 200 | серверный `content` каждого сообщения сверен с DOM: в свёрнутом виде полный текст лежит в скрытом узле и `textContent === content` побайтно; хвост текста в `innerText` свёрнутого ответа отсутствует; после клика видимый узел `textContent === content` и `innerText` содержит `Источник:`; user-сообщение не сворачивается. Граница порога проверена через реальный рендер с подменённым ответом GET messages: **200 символов — без toggle, текст точный; 201 символ — toggle «Показать полностью», после раскрытия текст точный** (код: `CopilotThread.tsx` `COMPACT_CHAR_THRESHOLD = 200`, `content.length > 200 \|\| lines > 3`) |
| HUNT_HYPOTHESIS PROPOSED → APPLY | агент `M12 Generator` → `сгенерируй гипотезу по отчёту` → карточка `data-target-kind=HUNT_HYPOTHESIS`, `data-status=PROPOSED`; `copilot-suggestion-details` закрыт (внутри нет AQL/staticCheck); `Применить` primary, `Отправить` не primary, видимый primary на странице ровно один; клик → `data-status=APPLIED`, `copilot-suggestion-result` «Применено», ссылка `href=/hunt-reviews`, кнопка Apply исчезла, notice «применено» |
| Архив / изоляция | фильтр «Архив» скрывает сессию, «Все» возвращает; reviewer API GET чужой сессии → `404`; переключение на reviewer в UI → 0 сессий/0 сообщений, `body` без title; обратно analyst → 4 сообщения |
| 422-секрет | canary `sk-canary-…` + `vault://…` → `error-banner` `/secret/i`, число сообщений не изменилось, в DOM (включая значения textarea/input) и storage нет canary/vault |
| same-origin / hygiene | `externalRequests=[]`; все copilot-вызовы под `/api/analyst/v1/customers/{id}/copilot/`; 0 pageerror/console error (кроме ожидаемого 422); storage без текста запроса/секрета |
| 360px | `/copilot/<id>` и карточка suggestion: `scrollWidth <= innerWidth`, `Применить`/`Отклонить` в пределах 360×800, без overflow; theme-toggle виден |
| light default + dark toggle/persist | `data-theme` отсутствует, `body` bg `rgb(247, 247, 248)`, toggle `aria-pressed=false`, `aria-label="Тёмная тема"`; клик → `data-theme=dark`, bg `rgb(16, 17, 20)`, `localStorage["cyberjab.theme"]="dark"`, reload сохраняет dark; обратно → light, bg светлый, storage `light` |

### 2.2 Run / H1 review (`m11-demo` 14/14 + `m11-runtime.probe` 11/11 + V1)

| Требование | Факт |
| --- | --- |
| Cancel | m11-demo step 2 passed: второй run отменён из Run sheet → `CANCELLED`; SQL `cancelled_runs=1`; audit `HARNESS_RUN_CANCELLED` |
| S0→S4→H1 `WAITING_HUMAN` | m11-demo steps 3–5 passed; runtime: `harness-run-status.innerText` содержит «Ждёт ревью», `textContent` содержит код `WAITING_HUMAN`; `harness-run-stage` = «H1 · Ревью гипотез»; `harness-open-review` — единственный видимый `.primary` на `hunt-run-page` («Перейти к ревью»); «Отменить run» — прозрачный ghost (bg `rgba(0,0,0,0)`); `harness-details` без `open`, `harness-timeline` не видим; `harness-terminology` без `open`, «Термины и правила»; `harness-run-summary.innerText` без run id, UUID, 32+ hex, `idempotency` |
| H1 review accept/reject, заметка через открытый disclosure | `hunt-review-note-details` по умолчанию закрыт, `hunt-review-note` скрыт; после открытия disclosure note виден и принимается; accept → notice «принят…», очередь пуста, «Очередь пуста»; m11-demo step 6 passed: accept одной карточки и reject второй с заметкой через открытый disclosure → notice «отклон…», обе карточки ушли из очереди |
| Origin скрыт по умолчанию | `harness-origin-note` видим, но его `<details>` закрыт: `innerText` не содержит analystId/reviewerId и 32+ hex; после открытия — `harness-origin-author`/`harness-origin-reviewer` видимы, текст содержит analystId, reviewerId и `self-review\|403` |
| SQL/audit после независимого accept | `verify-independent-run-sql.txt`: `h1_accept=1`, `audit_accept=1` (событие `HUNT_HYPOTHESIS_ACCEPTED` с note «VERIFY independent: accepted at H1.» и actor `reviewer@cyberjab.local`), `status_accepted=1` (`hunting.hunt_hypotheses.status=ACCEPTED`) |
| Outcome→H2→S7→H3 ACCEPT→COMPLETED | m11-demo steps 8–11 passed: outcome `SUPPORTED`/escalation, H2 ACCEPT, S7 `DRAFT · 0 доставок`, H3 ACCEPT с manual memory revision → `harness-run-status` `COMPLETED`, stage `DONE`, `H3 ACCEPT HUNT_PUBLISHED`; SQL `products=1 (HUNT_REPORT), deliveries=0, exports=0, memory_records=2` |
| 360px | Run H1 (V1 и m11-demo step 12) и review queue/sheet: без горизонтального overflow, один primary, дефолтные disclosure закрыты |

**Наблюдение по theme-toggle (P3):** `aria-label` всегда «Тёмная тема» (в light и dark), состояние передаётся через `aria-pressed` (false/true), а действие — через `title` («Переключить на светлую тему» / «Переключить на тёмную тему»). Это валидный toggle-паттерн, но spec §2 допускает чтение «`aria-label` = Тёмная тема/Светлая тема» как меняющейся подписи; не блокирует.

---

## 3. API/JSON-инвариант относительно `72c513f` — **ДА**

| Доказательство | Команда/артефакт | Факт |
| --- | --- | --- |
| Код API/контрактов не тронут | `git diff 72c513f..b15199e -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/hooks.ts apps/analyst-web/src/api/client.ts` | **0 байт** (пусто) |
| Backend/contracts/scripts/fixtures/db/пакеты не тронуты | `git diff --name-only 72c513f..HEAD -- backend contracts scripts fixtures db .github package.json pnpm-lock.yaml pnpm-workspace.yaml apps/analyst-web/package.json` | **0 файлов** |
| Новых сетевых вызовов в `src` нет | `git diff 72c513f..HEAD -- apps/analyst-web/src` по `+`-строкам: `fetch(\|axios\|XMLHttpRequest\|sendBeacon\|/api/\|useQuery\|useMutation\|request(` | **0 совпадений** |
| OpenAPI-тест | `e2e/m11-demo.spec.ts` test 2 | passed: `M11-08: OpenAPI is additive and generated.ts is byte-stable` (2.5s) |
| Наблюдаемая сеть Copilot | свежие base/candidate артефакты `m12-ui/network.json` (база снята в этот раз в отдельном worktree `72c513f`, не переиспользована) | after нормализации UUID: **идентично**; `apiRequestCount 31/31`, `copilotPaths 5/5`, `externalRequests []/[]` |
| Тела/статусы Copilot | `api-json/*` base vs candidate, `compare-artifacts.mjs` | **17/17 идентичны** после нормализации UUID, ISO-дат, HTTP-date, 32+ hex и volatile-заголовков (`date`, `x-request-id`, `content-length`) |
| Наблюдаемая сеть Run (`m11-demo`) | `network.log` base vs candidate, мультимножество `METHOD STATUS URL` после нормализации UUID | **134 = 134 вызова**, нормализованное мультимножество **идентично** (15/15 паттернов), non-`/api` запросы идентичны, external/vs failed/4xx/5xx = 0 |
| Тела/статусы Run | `api-json/*` (5 файлов base/candidate) | **4/5 идентичны**; `m11-08-own-timeline.json` отличается **только порядком** трёх artifacts верхнего уровня: `S4 QUERY_DRAFT` vs два `S4_VIEW HUNT_HYPOTHESIS_CARD_VIEW` (у всех троих одинаковый `createdAt` — tie-break порядка). После сортировки нормализованные `artifacts` идентичны; `events`, `gateResults`, `run` — идентичны (с точностью до случайных UUID/времени); счётчики событий/гейтов совпадают (`RUN_CREATED 1, ARTIFACT_APPENDED 10, GATE_RESULT 10, HUMAN_DECISION 4, TOOL_DECISION 20, RUN_FINISHED 1`; `G0 PASS, G1 PASS, G2 PASS, G3 GO, G4 PASS, H1 ACCEPT, H1 REJECT, G5 ESCALATE, H2 ACCEPT, H3 ACCEPT`), `run.status=COMPLETED`, `currentStage=DONE`, `budgetSpent {maxToolCalls:18,maxStages:10}` — одинаковы. Backend не менялся, это не-детерминизм порядка выдачи при равном timestamp, не изменение поведения |

Лог сравнения — `ui-redesign-verify/compare-result.log` (+ `compare-result.json`, скрипт `compare-artifacts.mjs`). Сырые base/candidate `m11-08-own-timeline*.json` и `m12-ui-network*.json` — в той же папке.

---

## 4. Denylist — **PASS**

- Команда: `DENYLIST_FILE=<main repo>\.denylist-terms node scripts/denylist-scan.mjs --require-all --out denylist-report.json apps/analyst-web/src apps/analyst-web/e2e`
- **Exit 0**, `terms_loaded: 5`, `files_scanned: 127`, `total_hits: 0`, `missing_targets: []`, `hits: []`; термины не печатались (`denylist.log`, `denylist-report.json`).
- **Проверки не ослаблены:** в `e2e/m10-demo.spec.ts` относительно `72c513f` изменены только (1) комментарий — название внешнего MCP-токена заменено нейтральным «external MCP token», (2) синтетический URL `https://intel.<old>.example/...` → `https://intel.synthetic.example/...`; ни одно утверждение/SQL/audit не удалено (`e2e-full.patch`). В `ui-pass.spec.ts` из ожидаемых видимых чипов empty-state убран 4-й чип «гипотеза» (стало 3 — соответствует spec §5.2 «2–3 чипа»); sr-only `copilot-composer-hint` по-прежнему проверяет все 5 пунктов, включая «гипотеза». Остальные e2e-изменения — только добавления (`openReviewNoteDetails`, раскрытие disclosure, проверки light/dark).

---

## 5. Скриншоты и evidence

- **Размеры:** проверены PNG IHDR всех 52 изображений (before 4, after 12, обновлённые `ui-pass/after-*` 21, мои verify-кадры 15) — **0 несоответствий**: все `*-1440` = 1440×900, все `*-360` = 360×800, `before/*` = 1440×900 (`screenshot-dimensions.json`).
- **before/after для home/copilot/review:** `before/before-{home,copilot,review}.png` (тёмный `72c513f`) и `after/{home,copilot,review}-{1440,360}.png` присутствуют; `after/home-dark-1440.png` — dark после toggle; дополнительно `run`, `copilot-answer-expanded`, `copilot-empty`, `review-origin-open`.
- **21 `docs/evidence/ui-pass/after-*.png`:** все 21 изменены относительно `72c513f` (light-тема), размеры соответствуют суффиксам; `before-*.png` не тронуты; в `UI-pass-implement.md` добавлена пометка о refresh.
- **Мои verify-кадры (light, полный шелл по умолчанию):** `screenshots/verify-home-light-1440.png`, `verify-home-light-360.png`, `verify-home-dark-1440.png`, `verify-copilot-answer-collapsed-1440.png` (дефолтное состояние, шапка видна), `verify-copilot-answer-expanded-1440.png`, `verify-copilot-suggestion-1440.png` / `-360.png`, `verify-copilot-light-360.png`, `verify-review-h1-light-1440.png` / `-360.png`, `verify-review-origin-open-light-1440.png`, `verify-run-h1-light-1440.png` / `-360.png`.

**Замечания к кадрам Engineer (P3, не блокируют):**
1. `after/copilot-1440.png` (и дубль `ui-pass/after-copilot-suggestion-1440.png`) и `after/copilot-360.png` — прокрученные кадры области suggestion: topbar, brand и h1 «Copilot» в кадр не попадают. Дефолтное состояние Copilot 1440 подтверждено моим `verify-copilot-answer-collapsed-1440.png`; 360-кадр с suggestion по природе прокручен (карточка + composer в кадре, overflow нет).
2. `after/review-360.png` и `after/run-360.png` начинаются ниже topbar (верх оболочки обрезан прокруткой); содержимое и один primary в кадре, overflow нет.
3. `after/home-360.png` (и 360-кадры пустых состояний в `ui-pass/after-*`) сняты после `hideSidebarForMobileFold` — это staged evidence-кадр; истинный дефолтный 360-вид (sidebar развёрнут в горизонтальные группы) — в `verify-home-light-360.png` / `verify-run-h1-light-360.png`. Функциональные проверки overflow/навигации в тестах идут до скрытия sidebar и проходят.
4. Визуально light-тема спокойная, один accent, статусы точкой+текстом, без «badge soup»; dark-тема включается и сохраняется, выглядит согласованно.

---

## 6. Чистота worktree и P3

- После всех прогонов и до добавления evidence: `git status --short` — пусто; `zz-verify-redesign.spec.ts` удалён. Evidence-коммит содержит только `docs/evidence/UI-redesign-verify.md` и `docs/evidence/ui-redesign-verify/**`.
- **P3-1:** `ThemeToggle aria-label` статичен «Тёмная тема» в обоих состояниях (`aria-pressed` и `title` меняются) — см. §2.2.
- **P3-2:** прокрученные/обрезающие оболочку кадры `after/copilot-1440`, `after/copilot-360`, `after/review-360`, `after/run-360` (и дубли в `ui-pass/after-*`); дефолтные кадры добавлены в `screenshots/verify-*`.
- **P3-3:** `after/home-360.png` и 360-кадры пустых состояний используют staged скрытие sidebar; истинный default 360 — в моих verify-кадрах.
- **P3-4:** `m11-08-own-timeline.json` — порядок artifacts при одинаковом `createdAt` (order-only, см. §3).
- **P3-5:** ожидание чипов Copilot empty-state в `ui-pass.spec.ts` сокращено с 4 до 3 (spec §5.2), composer sr-only hint по-прежнему 5; функциональные/SQL/audit-проверки не тронуты.

**Harness-заметки (не дефекты кандидата):** независимый smoke в промежуточных попытках падал из-за (a) отсутствующих в моём seed двух rating-записей (404 на `report-run-context`), (b) коллизии порта 5173 с посторонним процессом на общем хосте (`frontend.err.log`: «Port 5173 is already in use», `Failed to fetch` на accept, при этом в backend-логе не было POST), (c) неверной таблицы в моём SQL-ассерте (`review.review_decisions` vs `hunting.hunt_hypotheses`). После исправлений финальный чистый прогон: prepare exit 0, Playwright exit 0, `frontend.err.log` пуст, 2 passed. Первая попытка базового `m12-copilot` дала транзиентный `ECONNRESET` на seeding; повтор на свежей БД — passed.

**Не проверено:** полный all-spec прогон одним процессом; авто-аудит контраста WCAG в dark (только визуальный/токенный); живые QRadar/внешние MCP/LLM/Vault/PII; merge в `main`, push в `ui-redesign`, deploy/release — не выполнялись (нужен отдельный GO владельца).
