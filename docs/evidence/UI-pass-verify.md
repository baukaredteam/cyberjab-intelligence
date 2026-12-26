# UI-pass — независимая runtime-верификация (Verifier)

## R2 — подтверждение rework-дельты (актуальный отчёт)

- **Вердикт: READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 4 advisory (не блокируют).
- **Проверенный кандидат:** `origin/ui-pass @ d27bc34ff3149e4c6a5f32e9d911aaf5b86d0043` (свежий `git fetch origin`, сверено `origin/ui-pass = d27bc34…`); предыдущий подтверждённый кандидат — `dfafbe9b8404c20337f4a8cb679e67f2bf2a0859` (= `origin/ui-pass` в R1).
- **Дельта:** `dfafbe9..d27bc34` = 2 коммита (`71284ba` test(ui-pass): capture default-state evidence without writing tracked docs; `d27bc34` docs(ui-pass): refresh evidence manifest after rework), 24 файла: `apps/analyst-web/e2e/**` (4 файла) + `docs/evidence/**` (docs/UI-pass-implement.md + PNG). **production-код не менялся:** `git diff --name-only dfafbe9..d27bc34 -- apps/analyst-web/src backend contracts scripts fixtures db package.json pnpm-lock.yaml apps/analyst-web/package.json` → **пусто**.
- **Мой worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-pass-verify-r2`, ветка `ui-pass-verify-r2` (создана от `origin/ui-pass @ d27bc34`). В ветку cherry-picked'ы два R1-evidence коммита (`2b9c086`, `f81b82a`) и добавлен R2-отчёт + `docs/evidence/ui-pass-verify-r2/`. Исходный код/тесты/чужие evidence не изменялись; push только в `origin/ui-pass-verify-r2`; `origin/ui-pass` остался `d27bc34`, `main` — `2c2edf5`.
- **Окружение R2:** Windows, Node v22.23.1, pnpm 12.26.0, PostgreSQL 18 (disposable `cyberjab_test`), Playwright Chromium, `uvicorn` :8000 + Vite :5173; зависимости установлены из lockfile (`pnpm install --frozen-lockfile --offline` exit 0; `uv sync --frozen --offline` exit 0).
- **Логи/артефакты R2:** `docs/evidence/ui-pass-verify-r2/` (`verify-summary-r2.json`, `pw-*.log`, `playwright-report-*.json`, `m11-demo-summary.json` (14 шагов), `m11-runtime-probe.json`, `m12-ui-network.json`, `delta-e2e.patch`, `delta-stat.txt`, `git-status-after-runs.txt`, `prepare-ui-pass.log`, свежие скриншоты `screenshots/`).

### R2.1 Ревью дельты e2e (dfafbe9..d27bc34)

| Файл | Изменение | Оценка |
| --- | --- | --- |
| `e2e/m11-demo.spec.ts` (+80/−1) | Новый шаг `H1 default after clean reload: details closed, no identifiers, one primary CTA`: `page.goto(/run?run=<id>)` (полный reload) на 1440 и 360; проверяет `data-run-id`, `WAITING_HUMAN` + «Ждёт ревью», stage `H1`, `harness-details` без `open`, `harness-timeline` not visible, `harness-terminology` без `open`, `harness-run-notice` count 0, `harness-run-summary.innerText` без run id / 32-hex / `idempotency`, `harness-open-review` текст «Перейти к ревью» + класс `primary`, `.primary:visible` count 1; на 360 — те же проверки + `scrollWidth <= clientWidth+1`; затем раскрывает детали и проверяет visible timeline + stage `H1`. Плюс viewport-скриншоты дефолтных состояний H1 и Hunt review (1440/360), origin-open, hunt-review-empty 360 (empty-state в пределах 800px, `loading-state` count 0). | Старые шаги не изменены: единственная удалённая строка — строка импорта (добавлен UTF-8 BOM). SQL/audit/outcome/H2/H3/cancel/tenant-проверки на месте; все 14 шагов `passed` в `m11-demo-summary.json`. Проверки не ослаблены — только добавлены |
| `e2e/m12-copilot.spec.ts` (+32/−4) | `viewportScreenshot` для compact/expanded ответа и suggestion (1440/360); bounded-проверки: boundingBox `copilot-suggestion`/`copilot-apply`/`copilot-discard` в пределах 1440×900 (после `scrollIntoView({block:"center"})`), `copilot-apply`/`copilot-discard` в пределах 360×800; viewport после 360 возвращается к 1440 (было 1280). | Старые проверки сохранены (4 сообщения, relevance, tool-calls, toggle, Apply→APPLIED, isolation, 422, DOM/storage, same-origin, 360 overflow). Две удалённые строки `expect(applyBox.x…)` заменены более строгим циклом по `copilot-apply` и `copilot-discard` (4 границы, включая y в пределах 800.5); старые `assertNoHorizontalOverflow` и `applyBox != null` остались. Не ослаблено |
| `e2e/ui-pass.spec.ts` (+52/−16) | `SHOTS = path.join(artifactsDir, "ui-pass-shots")` вместо tracked `docs/evidence/ui-pass`; 360-скриншоты — viewport (не fullPage) после `scrollTo(0,0)`/`scrollIntoViewIfNeeded`; добавлены `copilot-empty-360`, проверки `loading-state` count 0, `assertLocatorInViewport`; `hideSidebarForMobileFold` скрывает `.sidebar` inline `display:none`. | Скриншоты больше не пишутся в tracked docs; worktree после прогона чистый (см. R2.2). Все прежние проверки (4 группы/14 ссылок, чипы, UUID/digest до раскрытия, keyboard+copy, 0 ошибок) сохранены и дополнены |
| `e2e/support/evidence.ts` (+6/−0) | Новая `viewportScreenshot(page, name)` → `artifactsDir/screenshots/<name>.png`. | Только тестовый артефакт; tracked файлы не затрагивает |

**`hideSidebarForMobileFold` — проверка порядка:** вызывается ровно в 4 местах (строки 126, 152, 173, 191 `ui-pass.spec.ts`) и **всегда после** `page.reload()` + `expect(empty).toBeVisible()`/`toContainText` и **после** `assertNoHorizontalOverflow(...)` (строки 125, 151, 172, 190), которые выполняются с видимым sidebar (никакой стилизации до них нет). После вызова — только `assertLocatorInViewport` (empty-state помещается в 360×800 в кадре без stacked-навигации) и скриншот. Следующий шаг возвращает viewport 1440 и делает `page.goto(...)` — новый документ, inline-стиль не переносится. Функциональные проверки overflow/видимости навигации не маскируются; это только оформление evidence-кадра. Штатный 360 overflow sidebar-check (строка 105) также идёт без скрытия.

### R2.2 Независимые прогоны на свежей disposable-БД

Перед каждой спекой заново: `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` → exit 0, `0048 (head)`, `M3 test database prepared at head 0048.`

| # | Команда | Prepare exit | Playwright exit | Результат |
| --- | --- | --- | --- | --- |
| R2-1 | `pnpm --dir apps/analyst-web exec playwright test e2e/ui-pass.spec.ts` | 0 | **0** | `1 passed (21.3s)`; `git status --short` до прогона — пусто, после — **пусто**; 11 PNG в `artifactsDir/ui-pass-shots` (не в `docs/`) |
| R2-2 | `... e2e/m11-demo.spec.ts` | 0 | **0** | `2 passed (36.9s)`; `summary.json`: `verdict PASS`, 14/14 шагов passed, `sql.ok true`, `network {total:134, failed:0, http_4xx:0, http_5xx:0}`, `console {total:33, errors:0}`, `unexpected_errors []`, `gate_failures []`; свежие скриншоты `ui-pass-run-h1-default-1440/360`, `ui-pass-hunt-review-default-1440/360` |
| R2-3 | `... e2e/m12-copilot.spec.ts` | 0 | **0** | `1 passed (19.4s)`; `m12-ui/network.json`: те же 5 copilot-путей, `externalRequests: []`, `apiRequestCount: 31`; новые `ui-pass-copilot-answer-compact-1440`, `-expanded-1440`, `-suggestion-1440`, `-suggestion-360` |
| R2-4 | `... e2e/m11-runtime.probe.spec.ts` | 0 | **0** | `2 passed (23.7s)`; `m11-runtime-probe.json`: `verdict PASS`, 11/11 steps passed, `issues []`, SQL `hunt_products=1, deliveries=0, exports=0, memory_records=0, deferred_gate=1`, `legacy_products_status 200` |

**Чистый worktree:** после R2-1 (ui-pass.spec) `git status --short` пуст; после R2-2…R2-4 — тоже пуст (лог `git-status-after-runs.txt`). Tracked evidence больше не перезаписывается тестом.

### R2.3 API-поведение и production-код

- **Production-код не изменён относительно dfafbe9:** `apps/analyst-web/src`, `backend`, `contracts`, `scripts`, `fixtures`, `db`, `package.json`, `pnpm-lock.yaml` — diff пуст; R1-доказательства (src diff пуст, `api.ts`/`hooks.ts`/`src/api` не тронуты, 0 новых fetch/api-путей, network/api-json сравнения dfafbe9 vs база 2c2edf5) остаются в силе для d27bc34, т.к. src байт-в-байт тот же.
- **Наблюдаемая сеть R2:** `m12-ui/network.json` идентичен R1/base (5 путей, 31 вызов, 0 внешних); m11-demo R2: 134 запроса (18 дополнительных — новые `page.goto` шага H1 default), 0 failed/4xx/5xx, 0 console errors.
- **Новые проверки — только тестовые/evidence:** H1 clean-reload, bounded bounding-box проверки и viewport-скриншоты не меняют runtime-логику; `viewportScreenshot` пишет в `artifactsDir`.

### R2.4 P3 advisory (не блокируют) и закрытые R1-P3

- **Закрыто в R2:** (1) `after-run-h1-1440.png` теперь переснят в дефолтном состоянии (детали свёрнуты); (2) в m11-demo добавлен явный H1 clean-reload шаг с проверкой закрытых деталей; (3) `ui-pass.spec.ts` больше не пишет в tracked `docs/evidence/ui-pass/*.png` — worktree чистый.
- **P3-1 — порог компактного ответа Copilot:** 240 символов вместо ~280 (задокументировано Engineer, без изменений).
- **P3-2 — скрытые техданные в DOM внутри закрытых `<details>`:** не видны (`innerText` чист), присутствуют в `innerHTML` для сохранности test-id.
- **P3-3 — `assertLocatorInViewport` для 360-пустых состояний** выполняется после `hideSidebarForMobileFold`, т.е. «empty-state в первом экране 360×800» проверяется в кадре без stacked-навигации; функциональные проверки overflow и видимости nav идут до скрытия sidebar и проходят с ним. Это осознанный evidence-кадр, не маскировка.
- **P3-4 — UTF-8 BOM** в начале `m11-demo.spec.ts` и `m12-copilot.spec.ts` (косметика, на поведение не влияет).

**R2 — не проверено:** merge в `main`/push в `ui-pass`/deploy (нужен отдельный GO), живые QRadar/Threadlinqs/LLM/Vault/PII, полный all-spec прогон одним процессом, Reviewer UX-review.

---

## R1 (dfafbe9) — исходный отчёт

- **Вердикт: READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 5 advisory (не блокируют). Те же Copilot/Run S-сценарии, что и до UI-pass, проходят на кандидате в реальном Playwright (Chromium + `uvicorn` + Vite dev) на свежей disposable-БД; API-поведение не изменилось ни по диффу, ни по наблюдаемой сети/ответам.
- **Проверенный кандидат:** `origin/ui-pass @ dfafbe9b8404c20337f4a8cb679e67f2bf2a0859` (свежий `git fetch origin`, сверено `origin/ui-pass = dfafbe9…`).
- **База:** `main @ 2c2edf5ca00b99db6f2963102bcc1f576e0a8971`; merge-base = `2c2edf5…` (9 коммитов поверх базы: docs, UI-01, UI-05, UI-03, UI-02, UI-04, UI-06, tests/screenshots, implement evidence, screenshot refresh).
- **Мой worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-pass-verify`, ветка `ui-pass-verify` (создана от `origin/ui-pass`). Мой коммит поверх `dfafbe9` содержит только `docs/evidence/UI-pass-verify.md` и `docs/evidence/ui-pass-verify/`. Исходный код, тесты, спеки, контракты и чужие evidence не менялись; push только в `origin/ui-pass-verify` (`HEAD:refs/heads/ui-pass-verify`), в `ui-pass`/`main` — нет.
- **Окружение:** Windows, Node v22.23.1, pnpm 12.26.0, PostgreSQL 18 (disposable `cyberjab_test`), Playwright Chromium, `uvicorn app.main:create_app --factory` :8000, Vite :5173 (порты перед прогонами свободны). Зависимости установлены заново из lockfile (`pnpm install --frozen-lockfile --offline`, exit 0; `uv sync --frozen --offline`, exit 0); `pnpm-lock.yaml`/`package.json` не изменялись.
- **Логи/артефакты:** `docs/evidence/ui-pass-verify/` (полные логи команд, Playwright JSON-отчёты, `summary.json` m11-demo, SQL-снимки, сетевые логи, JSON независимого smoke, скриншоты).

---

## 1. Дифф и границы

| # | Команда | Exit | Факт |
| --- | --- | --- | --- |
| D1 | `git fetch origin; git rev-parse origin/ui-pass` | **0** | `origin/ui-pass = dfafbe9b8404c20337f4a8cb679e67f2bf2a0859`; worktree на candidates clean |
| D2 | `git diff --name-only 2c2edf5..dfafbe9 \| grep -v '^apps/analyst-web/' \| grep -v '^docs/'` | **0** | пусто — только `apps/analyst-web/**` и `docs/**` (81 файл: 4352 insertions, 850 deletions) |
| D3 | `git diff --name-only 2c2edf5..dfafbe9 -- backend contracts scripts fixtures db .github package.json pnpm-lock.yaml pnpm-workspace.yaml apps/analyst-web/package.json apps/analyst-web/src/api` | **0** | пусто — backend/contracts/scripts/fixtures/db/CI/package.json/pnpm-lock/`src/api`/`generated.ts` не тронуты |
| D4 | `git diff --name-only 2c2edf5..dfafbe9 -- 'apps/analyst-web/src/api' 'apps/analyst-web/src/**/api.ts' 'apps/analyst-web/src/**/hooks.ts' 'apps/analyst-web/src/lib'` | **0** | пусто — API-клиенты и hooks не изменены |
| D5 | `git diff 2c2edf5..dfafbe9 -- apps/analyst-web/src \| Select-String '^\+.*(fetch\(\|axios\|XMLHttpRequest\|navigator\.sendBeacon)'` и `'^\+.*/api/'` | **0** | 0 совпадений — новых сетевых вызовов/путей в `src` не добавлено |
| D6 | `git diff --numstat 2c2edf5..dfafbe9 -- apps/analyst-web/e2e` | **0** | `m1-runtime` 1/1 (nav label), `m10-demo` 1/1, `m10-hunt-ui` 2/2 (labels), `m11-demo` **+27/−0**, `m11-runtime.probe` **+11/−0**, `m12-copilot` **+30/−0**, `m13-cti-loop` **+14/−0**, `ui-pass.spec.ts` +200/−0. Ни одна поведенческая/SQL/audit-проверка не удалена и не ослаблена; правки в m11/m12/m13 — только добавленные проверки раскрытия/primary/скрытых id |

Полный numstat — `ui-pass-verify/git-diff-numstat.txt`.

---

## 2. API-behavior unchanged — **ДА**

| Доказательство | Команда/артефакт | Факт |
| --- | --- | --- |
| Код | D3–D5 | `src/api`, `api.ts`/`hooks.ts` фич, `generated.ts` не изменены; в диффе `src` нет новых `fetch()`/`/api/` строк |
| Наблюдаемая сеть Copilot | `m12-copilot.spec.ts` (guard на `page.on("request")`) + `m12-ui-network.json` | Кандидат и база `2c2edf5` дали **идентичный** `network.json`: те же 5 путей `/api/analyst/v1/customers/{uuid}/copilot/{agents,sessions,sessions/{id},sessions/{id}/messages,suggestions/{id}/apply}`, `externalRequests: []`, `apiRequestCount: 31` (== база) |
| Наблюдаемая сеть Run | `e2e/support/evidence.ts` пишет `network.log` в m11-demo; я прогнал m11-demo на базе `2c2edf5` в отдельном worktree `wt-ui-pass-base` | База: **116** вызовов; кандидат: **116** вызовов; мультимножество `METHOD STATUS /api/analyst/v1/...` (UUID нормализованы) — **различий 0**; внешних запросов 0; `failed/4xx/5xx = 0`; отличается только порядок 4 пар параллельных bootstrap-запросов (`/me` ↔ `/customers` ↔ `/runs`, `runs` ↔ `timeline`) — гонка независимых запросов, не изменение набора |
| Тела/статусы ответов | `api-json/` обоих прогонов (m12: 17 файлов, m11: 5 файлов), сравнение `compare-network.mjs` | Все 22 артефакта канонически **SAME** после нормализации случайных UUID/hex/времени и заголовков `date`/`x-request-id`/`content-length` (gzip-длина плавает на ±2 байта от случайных UUID в теле); статусы и структура тел совпадают, ошибки 404/`COPILOT_SESSION_NOT_FOUND` и `NOT_FOUND` — те же |
| Сеть в m11-demo (`summary.json`) | `m11-demo-summary.json` | `network: {total: 116, failed: 0, http_4xx: 0, http_5xx: 0}`, `console: {total: 24, errors: 0}`, `unexpected_errors: []`, `verdict: "PASS"` |

Лог сравнения — `ui-pass-verify/compare-network.log` (+ скрипт `compare-network.mjs`, сырые `m11-demo-network.log` / `m11-demo-network-base.log`).

---

## 3. Команды, exit-коды и результаты

Все Playwright-прогоны — на свежем HEAD `dfafbe9`; перед **каждой** спекой заново пересоздавалась disposable-БД: `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` (каждый раз `0048 (head)`, `M3 test database prepared at head 0048.`, exit 0; лог `prepare-1.log`, exit-коды в `verify-summary.json`).

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 29 passed (29)`, `Tests 272 passed (272)` (`web-test.log`) |
| S2 | `pnpm --dir apps/analyst-web lint` | **0** | eslint: без замечаний (`web-lint.log`) |
| S3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`, `✓ built in 416ms` (только pre-existing chunk-size advisory) (`web-build.log`) |
| S4 | prepare → `pnpm --dir apps/analyst-web exec playwright test e2e/m12-copilot.spec.ts` | **0 / 0** | `1 passed (24.4s)` — `M12 H-06: Copilot UI, suggestions, entry points, badge, 360px and DOM hygiene` |
| S5 | prepare → `... e2e/m11-demo.spec.ts` | **0 / 0** | `2 passed (33.9s)` — M11-08 Run/H1/H2/H3/outcome/report + OpenAPI additive/byte-stable |
| S6 | prepare → `... e2e/m11-runtime.probe.spec.ts` | **0 / 0** | `2 passed (23.7s)` — M11-H-09 hygiene/gates/360 + deferred H3 |
| S7 | prepare → `... e2e/ui-pass.spec.ts` | **0 / 0** | `1 passed (16.3s)` — sidebar 4 groups/14 links/no `/ops`, empty states/chips, Organizations/Sessions hidden UUID, keyboard+copied UUID, 0 console/page errors |
| S8 | prepare → `... e2e/m1-runtime.spec.ts` | **0 / 0** | `1 passed (25.3s)` |
| S9 | prepare → `... e2e/m13-cti-loop.spec.ts` | **0 / 0** | `2 passed (19.8s)` — обе CTI-спеки (D-02, HUNT_REPORT) с раскрытием `deliverable-refs-details` |
| S10 | prepare → `... e2e/m10-hunt-ui.spec.ts` | **0 / 0** | `5 passed (26.0s)` |
| S11 | prepare → `... e2e/m10-demo.spec.ts` | **0 / 0** | `3 passed (22.0s)` |
| S12 | prepare → независимый smoke (копия `m11-demo` + доп. проверки H1 reload и review default, временный файл вне коммита, удалён после прогона) | **0 / 0** | `1 passed (33.2s)` — см. §6 |
| B1 | (база `2c2edf5` в `wt-ui-pass-base`) prepare → `m12-copilot.spec.ts` | **0 / 0** | `1 passed (20.8s)` — эталон сети |
| B2 | (база `2c2edf5`) prepare → `m11-demo.spec.ts` | **0 / 0** | `2 passed (31.2s)` — эталон сети |

Логи: `pw-*.log`, Playwright JSON — `playwright-report-*.json`. Все 9 прогонов Playwright на кандидате: **19 passed, 0 failed, 0 flaky, 0 skipped**.

---

## 4. Copilot S-сценарии (m12-copilot.spec.ts, 1 passed)

| Требование §8 / брифа | Проверка в спеке (строки) | Статус |
| --- | --- | --- |
| Вход из отчёта → pinned-сессия `/copilot/:id`, контекст `REPORT`, 2 сообщения после первого вопроса | `detail-drawer` → `copilot-ask-report` → URL `/copilot/<uuid>`, `copilot-context-chip` «Отчёт · rev», `copilot-message` count 2, user text и `/relevance/i` (520–551) | ✅ |
| Ответ relevance `MATCH`, tool-calls `explain_relevance`/`ALLOW` | `copilot-tool-calls` visible + содержит `explain_relevance`, `ALLOW` (552–554); раскрытый ответ содержит «Источник:» (562); скриншот `m12-copilot-report-session.png` визуально: `Relevance = **MATCH** (правило relevance-v1)`, факторы MATCH, `Источник: PROFILE_EVALUATION` | ✅ |
| Компактный вид и «Показать полностью» раскрывает исходный текст | первый ответ: `copilot-message-toggle` visible, `aria-expanded=false`, текст «Показать полностью» → клик → `aria-expanded=true` + «Источник:» (555–562); ответ генератора: до раскрытия `innerText` не содержит `idempotency`/`WAITING_HUMAN`, после — содержит оба, повторный клик снова сворачивает (588–602). Код `CopilotThread.tsx:80–109`: при expand показывается полный `content` без правок | ✅ |
| Агент `M12 Generator` → `HUNT_HYPOTHESIS` `PROPOSED` → summary «PowerShell» → Apply → `APPLIED`/«Применено»/ссылка `/hunt-reviews`; Discard доступен до применения | `selectOption("hypothesis_generator")` (567), карточка `data-target-kind=HUNT_HYPOTHESIS`, `data-status=PROPOSED`, author `M12 Generator`/`Генератор гипотез`/`v1`, `copilot-apply` и `copilot-discard` visible, текст «PowerShell» (566–582); details «Детали предложения» закрыт (583–584); Apply primary, send — не primary (585–586); клик Apply → `data-status=APPLIED`, `copilot-suggestion-result` «Применено», link `href=/hunt-reviews`, `copilot-apply` исчез, notice «применено» (614–621) | ✅ |
| Фильтры/архив, reviewer isolation | `/copilot` → фильтр «Архив» скрывает сессию, «Все» возвращает (624–635); reviewer API GET чужой сессии → `404 COPILOT_SESSION_NOT_FOUND` (637–643, `m12-reviewer-cannot-read-analyst-session.json`); переключение на reviewer в UI → 0 сессий/0 сообщений, `body` не содержит title; обратно analyst → 4 сообщения (645–659) | ✅ |
| 422 на секрет: нет секрета в DOM/сообщении, баннер ошибки | canary `sk-canary-m12-ui-do-not-render` + `vault://…` → `error-banner` visible `/secret/i`, число сообщений не изменилось, `body.innerHTML + input.value` не содержит canary/vault (662–681) | ✅ |
| Только same-origin запросы, DOM/storage hygiene, 0 page/console errors | `pageerror=[]`, `consoleErrors=[]`, `externalRequests=[]`; все `copilot*` пути под `/api/analyst/v1/customers/{id}/copilot/`; `body` без `sk-`/`vault://`; localStorage/sessionStorage без текста запроса/секрета (683–715); `m12-ui-network.json`: `externalRequests: []`, 5 путей, 31 API-вызов | ✅ |
| 360px без overflow | `assertNoHorizontalOverflow` на 360×800 с карточкой и suggestion, `copilot-apply` boundingBox внутри [0,360.5], скриншот `m12-copilot-360px.png` (605–612, 717–724) | ✅ |

---

## 5. Run S-сценарии (m11-demo 2 passed, m11-runtime.probe 2 passed)

| Требование | Проверка (спек/строки/артефакт) | Статус |
| --- | --- | --- |
| Запуск/отмена run; повторный запуск идемпотентен; список run'ов с человеческим статусом | m11-demo шаги 564–573 (cancel → `CANCELLED`, notice), 575–594 (запуск, `RUNNING`, S0, `MATCH`), 841–894 (повторный запуск → тот же run, SQL без дублей); SQL `m11-demo-sql/` (counts, products, audit, review_decisions) | ✅ |
| S0→S1→S2→S3→S4→H1 `WAITING_HUMAN` | m11-demo 586–623: advance ×5, `WAITING_HUMAN` + «Ждёт ревью», stage `H1`, gates G0–G4 PASS/GO, 7 артефактов, `QUERY_DRAFT`/`HUNT_PLAN`; m11-runtime.probe 386–420 аналогично (11/11 шагов passed) | ✅ |
| Один primary «Перейти к ревью», `harness-open-review` primary, детали/термины закрыты по умолчанию, до раскрытия нет UUID/digest | m11-demo 581–585: `harness-details` без `open`, `harness-timeline` not visible; `.primary:visible` count 1 (583, 611–612, 725–726); `harness-run-summary.innerText` без run id и без `[0-9a-f]{32,}` (608–610); m11-runtime.probe 389–420; независимый reload-smoke на H1 — §6 | ✅ |
| H1 review accept/reject, self-review/403, origin disclosure | m11-demo 625–674: reviewer выбирает карточку → `harness-origin-note` visible, `innerText` без analystId/reviewerId/32-hex, `details` без `open`; после раскрытия видны `harness-origin-author`, `harness-origin-reviewer`, `analystId`, `reviewerId`, `/self-review\|403/i`, ссылка `href=/run?run=<id>`; accept с заметкой → «принят», карточка исчезает; reject второй → «отклонён»; переключение роли на reviewer и принятие карточки — реальные UI-клики; текст про self-review/403 в origin disclosure проверяется в m11-demo:647 и m11-runtime.probe:470; в шагах 675–690 проверяются гейты H1 ACCEPT/REJECT и терминология «Принята к охоте» | ✅ |
| S6 → outcome → H2 → S7 → H3 ACCEPT → `COMPLETED`/`DONE` | m11-demo 691–840: outcome form (первая строка escalation, hits/dispositions, `UNDETERMINED`), H2 accept другим ревьюером, `WAITING_HUMAN` H2 + один primary (722–727), S7 DRAFT + artifactRefs/disclaimer/memory candidates, H3 ACCEPT → `harness-run-status` `COMPLETED`, stage `DONE`, 0 deliveries; SQL `m11-demo-final.txt`: runs 1, cancelled 1, hunt_products 1, deliveries 0, exports 0, memory 2, h1_accepts 1, h1_rejects 1, invalid_gates 0; SQL/audit проверки в спеке сохранены (diff: только добавления) | ✅ |
| 360px Run и очередь ревью без overflow; tenant isolation | m11-demo 812–840 (`m11-08-run-360.png`, `m11-08-review-360.png`), 895–917 (чужой customer timeline 404); probe: `mobile_360 {doc:360, body:360, client:360}` | ✅ |
| JSON/SQL/итог probe | `m11-runtime-probe.json`: `verdict: PASS`, 11/11 steps passed, `issues: []`, SQL `hunt_products=1, deliveries=0, exports=0, memory_records=0, deferred_gate=1` | ✅ |

---

## 6. Независимый ключевой smoke на дефолтных состояниях (реальный Playwright)

Автотесты уже проверяют большую часть (см. §4–5), но два «дефолтных» состояния в коммитнутых спеках проверяются лишь косвенно (закрытые детали Run — только на S0; на H1 детали в m11-demo уже открыты предыдущим кликом). Поэтому я прогнал **собственную расширенную проверку** (временная копия `m11-demo.spec.ts` с добавленными ассертами, прогнана на свежей БД, затем файл удалён; лог `pw-independent-smoke.log`, JSON `verify-h1-default.json`, `verify-review-default.json`, скриншоты `verify-h1-default-reload.png`, `verify-review-default.png`, отчёт `playwright-report-independent-smoke.json`):

| Состояние | Что проверено в браузере | Результат (`verify-*.json`) |
| --- | --- | --- |
| **Run H1 после полной перезагрузки страницы** (`page.reload()` на `/run?run=<id>`) — чистый дефолт | `harness-details` без `open`, `harness-timeline` не виден, `harness-terminology` без `open`; статус «Ждёт ревью» + `WAITING_HUMAN`; stage `H1 · Ревью гипотез`; ровно один видимый `.primary` и это `harness-open-review` «Перейти к ревью»; `hunt-run-page.innerText` не содержит run id, analyst id, UUID и 32-hex digest | `detailsOpen: null`, `timelineVisible: false`, `visiblePrimaryCount: 1`, `statusText: "Ждёт ревью\nWAITING_HUMAN"`, `stageText: "H1 · Ревью гипотез"`, `ctaText: "Перейти к ревью"`, `visibleHasUuid: false`, `visibleHasDigest: false` — PASS. Скриншот `verify-h1-default-reload.png`: «Детали выполнения · 6 этапов · 7 артефактов» свёрнуты, одна фиолетовая кнопка «Перейти к ревью», «Отменить run» и «Спросить Copilot» вторичны |
| **Hunt review: выбранная карточка H1 до раскрытия** | `main.innerText` не содержит analystId/reviewerId/32-hex digest; `harness-origin-note > details` без `open`; ровно один видимый `.primary` — `hunt-review-accept` с классом `primary` | `originOpen: null`, `visiblePrimaryCount: 1`, `visibleHasAnalystId: false`, `visibleHasReviewerId: false`, `visibleHasDigest: false` — PASS. Скриншот `verify-review-default.png` |
| **Copilot: свёрнутый ответ и один primary CTA** | m12-copilot.spec.ts 555–562 (toggle `aria-expanded=false` → «Показать полностью» → `true` + «Источник:»), 588–603 (свёрнутый ответ генератора без `idempotency`/`WAITING_HUMAN`, после раскрытия — оба), 585–586 (`copilot-apply` primary, `copilot-send` не primary) | PASS (m12-copilot `1 passed`); свежие скриншоты `m12-copilot-report-session.png`, `m12-copilot-suggestion-1440.png` визуально подтверждают компактный ответ, «Показать полностью»/«Свернуть», «Инструменты · 1» в `<details>` и карточку предложения |

---

## 7. Остаточные риски и P3 advisory (не блокируют)

1. **P3 — evidence-скриншот Run H1:** `docs/evidence/ui-pass/after-run-h1-1440.png` (от Engineer) снят после раскрытия деталей в m11-demo-потоке, поэтому визуально показывает открытый «Детали выполнения», а не дефолт. Дефолтное свёрнутое состояние H1 доказано моим `verify-h1-default-reload.png` и ассертами m11-demo (S0) / независимого smoke (H1 reload).
2. **P3 — закрытость деталей на H1 в коммитнутом спеке:** m11-demo проверяет `harness-details` без `open` только на S0 (до клика), а на H1 детали уже открыты. Поведение корректно (подтверждено reload-проверкой), но в спеку стоит добавить `reload`/повторную проверку `not.toHaveAttribute("open","")` на H1 — advisory.
3. **P3 — `ui-pass.spec.ts` пишет скриншоты в tracked `docs/evidence/ui-pass/*.png`:** мой прогон изменил 4 tracked PNG (`after-hunt-review-empty-360`, `after-run-empty-1440`, `after-sidebar-1440`, `after-sidebar-360`); я откатил их (`git checkout -- docs/evidence/ui-pass`), в коммит они не попали. Повторный запуск спеки будет пачкать worktree — advisory для CI.
4. **P3 — порог компактного ответа Copilot:** 240 символов вместо ~280 в спеке (задокументировано Engineer); однострочный ответ генератора (~260 символов с idempotency key) сворачивается, короткие сообщения — нет. Функционально соответствует цели.
5. **P3 — скрытые техданные остаются в DOM внутри закрытых `<details>`:** не видны (`innerText` чист, проверки до раскрытия проходят), но присутствуют в `innerHTML`; это требование сохранности `data-testid`/`toContainText`.

Наблюдение вне scope: после `page.reload()` на `/run?run=<id>` выбранный run сохраняется, а селект отчёта сбрасывается на «Выберите отчёт…» — поведение презентационное, не влияет на сценарий и не является регрессией UI-pass.

---

## 8. Что осталось непроверенным

- Merge в `main`, push в `ui-pass`, deploy/release — Verifier не выполнял (нужен отдельный письменный GO владельца).
- Живые сервисы (QRadar/Threadlinqs/LLM/Vault/PII) — как и раньше, BLOCKED/вне dev-контура; UI-pass их не подключает.
- Полный прогон всех Playwright-спек в одном процессе — не запускал (8 спек + независимый smoke прогонялись по отдельности, каждый на свежей БД).
- Reviewer UX/regression review — отдельная роль; здесь только runtime/API-верификация.
