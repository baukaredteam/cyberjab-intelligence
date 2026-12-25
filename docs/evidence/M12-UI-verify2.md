# M12 H-06 — независимая verify, round 2 (rework round 1): READY

- **Вердикт:** **READY** — **P0 = 0, P1 = 0, P2 = 0, P3 = 1 (advisory, новый UX-остаток)**. Все находки round 1 (**P1-1, P1-2, P1-3, P2-1, P3-1, P3-2**) закрыты и подтверждены независимо: гейты зелёные, полный Playwright на свежей БД **дважды `20 passed` (exit 0)**, неизменённая проба round 1 (SHA-256 совпадает) — **10/10 PASS**, собственная проба round 2 — **3/3 PASS**.
- **Проверенный HEAD:** `79ceb6abce6bbf34c2c6273fff370edd0744c700` (`docs(M12-H-06): add CLEAN round 2 evidence (no comment changes)`) = `origin/m12-06-ui`; код `b6fb16a45b727febc7e84599408fdd2d8d83ca1e` (`fix(M12-H-06): lazy REPORT context and isolated e2e watcher`), rework evidence `107eb90`, CLEAN2 `79ceb6a` (код не менял: `git diff --exit-code 107eb90..79ceb6a -- apps backend contracts scripts` → **0**, добавлен только `docs/evidence/M12-UI-clean2.md`); база дельты — прошлый evidence `46aaaf1`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`, `m12-integration = b9bdc58a6d76ced6902efd5b8bd91b989b3aa38b` не тронуты; merge/push в `main` не выполнялись; код не правился.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-06`.
- **БД:** disposable `cyberjab_test` (PostgreSQL 18, `localhost:5432`), head `0047`; каждый Playwright-прогон round 2 (кроме проб на остатках свежего `m12-copilot`) стартовал после `node scripts/m3-e2e-prepare.mjs` (**exit 0**).
- **Дата:** 2026-12-25.
- **Артефакты round 2 (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-06-verify2\` (логи `g*`, `r2-*`, `prepare-*`, `reverify-probe2.log`; артефакты Playwright `pw-probe`, `pw-reverify2`, `r2-m1`, `r2-m2`, `r2-pair`, `r2-m12-1`, `r2-m12-2`, `r2-full-1`, `r2-full-2`).

## 1. Закрытие находок round 1

| ID | Статус | Независимое доказательство |
| --- | --- | --- |
| **P1-1** (M1-07, 409 report-run-context) | **ЗАКРЫТ** | Код: `useReportRunContext` убран с mount, контекст разрешается только по клику (`IntelligencePage.tsx:610-622`, `:701-705`; `CopilotEntryButton.tsx:54-74`). Fresh DB → `playwright test e2e/m1-runtime.spec.ts`: **exit 0**, `1 passed (25.5s)`; `summary.json`: `verdict=PASS`, `unexpected=[]`, `gate_failures=[]`, `network={total:49, failed:2 (deliberate restart), http_4xx:0, http_5xx:0}`; в `network.log` **0** запросов `report-run-context`/`copilot`. Полный набор ×2 — `m1-runtime` ok. Проба R1: при удержанном (gated) detail-запросе — **0** обращений к `report-run-context`, `apiErrors=[]`; после загрузки detail и клика — ровно **1** запрос `report-run-context` → **200**. |
| **P1-2** (M2-07, 403 под CUSTOMER_STEWARD) | **ЗАКРЫТ** | Fresh DB → `playwright test e2e/m2-customer-knowledge.spec.ts`: **exit 0**, `1 passed (30.7s)`; `summary.json`: `verdict=PASS`, `unexpected=[]`, `expected_transition_events=[]`, `network={total:113, failed:0, http_4xx:0, http_5xx:0}`; **0** запросов `report-run-context`. Полный набор ×2 — `m2` ok. Проба R2 (Northwind, нет approved profile/inventory): на открытии drawer — 0 запросов; после клика — ровно **1** `GET report-run-context?report_id=5e9bb900…` → **409**, локальный `error-banner` внутри `copilot-ask-report` («Ошибка: Conflict / КОД ОБРАЩЕНИЯ: …»), URL остаётся `/intelligence/5e9bb900…`, сессий 0→0, кнопка снова enabled, `data-context="REPORT"`. |
| **P1-3** (утечка `unexpected` из m12 в m2) | **ЗАКРЫТ** | `watchPage` удалён из `e2e/m12-copilot.spec.ts` (grep: только комментарий на `:496`); свои слушатели `pageErrors`/`consoleErrors` (422 исключён), `:498-505`, `:671`. Fresh DB → `playwright test e2e/m12-copilot.spec.ts e2e/m2-customer-knowledge.spec.ts`: **exit 0**, `2 passed (44.5s)`; `m2 summary.json`: `verdict=PASS`, `unexpected=[]`, `expected_transition_events=[]`. Полный набор ×2: m12 → m2 подряд, `20 passed` оба раза. |
| **P2-1** (гонка заголовка REPORT-сессии) | **ЗАКРЫТ** | Код: `contextReady={detail.data != null}` (`IntelligencePage.tsx:704`), `blocked = pending \|\| !contextReady \|\| unavailable` (`CopilotEntryButton.tsx:43-52`), title строится из `detail.data?.title ?? "…"` (`IntelligencePage.tsx:701`), e2e ждёт heading `REPORT_TITLE` + `toBeEnabled()` + `data-context="REPORT"` перед кликом (`m12-copilot.spec.ts:523-529`). Проба R1: detail-запрос удержан вручную (гонка воспроизведена детерминированно) → кнопка `disabled`, `data-context="REPORT"`, title «Данные объекта загружаются…»; принудительный клик в disabled — без эффекта; после release → `enabled`, title «Открыть Copilot с запиненным контекстом объекта»; клик → сессия с title **`Отчёт: M12 H-06 synthetic copilot report ae8040b4`** == `Отчёт: ${detail.title}`, не «Отчёт: …»; на экране `copilot-thread-title` совпадает. Dedicated `m12-copilot.spec.ts` на свежей БД **×2**: **exit 0** (`1 passed (17.0s)` и `1 passed (17.5s)`); в БД после каждого — `Отчёт: M12 H-06 synthetic copilot report f467ee80` / `…ae8040b4`; после полного прогона #2 — `…bb8ef940`; заголовка «Отчёт: …» нет ни в одном прогоне. |
| **P3-1** (`hunt-sheet__actions` у решённых карточек) | **ЗАКРЫТ** | Код: блок снова только для `PROPOSED`/`IN_REVIEW` (`HuntHypothesisPage.tsx:105-121`). Проба R3 (runtime): у `PROPOSED`-карточки `.hunt-sheet__actions` виден, `copilot-ask` c `data-context="HUNT_HYPOTHESIS"` enabled, текст «решение принимает REVIEWER»; reviewer принимает карточку через реальный UI `/hunt-reviews` (`hunt-review-accept`, notice «принят») → статус `ACCEPTED`; после перезагрузки: `.hunt-sheet__actions` = **0**, `[data-testid="copilot-ask"]` = **0**, `hunt-card-open-review` = 0, текста «решение принимает REVIEWER» нет, карточка содержит «Принята» и statement. Unit-тест добавлен (`CopilotViews.test.tsx`, 139 passed). |
| **P3-2** (`data-context="CLIENT"` при `context=null`) | **ЗАКРЫТ** | Код: `kind = context?.kind ?? contextKind`; `data-context={kind}` (React опускает атрибут при `undefined`); title различает загрузку/недоступность/готовность (`CopilotEntryButton.tsx:43-52,82-85`). Runtime: R1 (loading, ready), R2 (после 409) → `data-context="REPORT"`, `[data-context="CLIENT"]` на странице отчёта = 0; неизменённая проба T8: `HUNT_HYPOTHESIS` / `HARNESS_RUN` / `FIELD_ONBOARDING`; на Northwind (`detail` 404) — `disabled=true`, `data-context="REPORT"`, title «Данные объекта загружаются…» (не CLIENT). Unit-тест «omits data-context when neither context nor context kind is known» проходит. |

## 2. Гейты round 2 (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| G1 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без замечаний |
| G2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 22 passed (22)`, **`Tests 139 passed (139)`** (было 136: +3 unit-теста rework), `Duration 1.57s` |
| G3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`: `206 modules transformed`, `dist/index.html 0.47 kB`, `dist/assets/index-D_ddYMkB.css 41.27 kB`, `dist/assets/index-BIyfaZu0.js 544.91 kB`, `built in 364ms`; только pre-existing warning chunk >500 kB |
| G4 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)`; `missing_targets: []`, `total_hits: 0` |
| G5 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** | пусто |
| G6 | `git diff --exit-code -- apps/analyst-web/src/api/client.ts` | **0** | пусто |
| G7 | `git diff --exit-code b9bdc58 -- backend contracts apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/client.ts` | **0** | `git diff --name-only b9bdc58..HEAD -- backend contracts apps/analyst-web/src/api` — пусто; backend/контракты/`0043–0047` не затронуты |
| G8 | `git diff --check` | **0** | whitespace OK |
| G9 | `git diff --exit-code 107eb90..79ceb6a -- apps backend contracts scripts` | **0** | CLEAN2 код не менял (только `docs/evidence/M12-UI-clean2.md`) |
| G10 | `rg -n "watchPage\|drainUnexpected" apps/analyst-web/e2e/m12-copilot.spec.ts` | 0 матчей кода | единственное вхождение — комментарий `:496`; вызова общего `watchPage` нет |
| G11 | `rg -n "dangerouslySetInnerHTML\|localStorage\|sessionStorage\|console\.(log\|debug)" apps/analyst-web/src/features/copilot apps/analyst-web/src/pages/CopilotPage.tsx` | **1** (0 матчей) | запрещённых API/хранилищ в Copilot-коде нет |
| G12 | `node scripts/m3-e2e-prepare.mjs` (EXPECTED_HEAD=0047) — перед каждым прогоном | **0** | `alembic current 0047 (head)`, `M3 test database prepared at head 0047.` |

## 3. Playwright round 2 (все — на свежей БД после `m3-e2e-prepare`, Chromium, workers=1)

| # | Прогон | Exit | Результат |
| --- | --- | ---: | --- |
| W1 | **Неизменённая проба round 1** `zz-h06-verifier.probe.spec.ts` (SHA-256 `E37A7A89…B2F3C8`, совпадает) | **0** | **`10 passed (48.5s)`** — T1–T10 PASS, функциональный скоуп без регресса |
| W2 | `e2e/m1-runtime.spec.ts` (изолированно) | **0** | `1 passed (25.5s)` — P1-1 закрыт |
| W3 | `e2e/m2-customer-knowledge.spec.ts` (изолированно) | **0** | `1 passed (30.7s)` — P1-2 закрыт |
| W4 | `e2e/m12-copilot.spec.ts e2e/m2-customer-knowledge.spec.ts` | **0** | `2 passed (44.5s)` (m12 8.2s, m2 19.7s) — P1-3/P2-1 закрыты |
| W5 | `e2e/m12-copilot.spec.ts`, dedicated run 1 | **0** | `1 passed (17.0s)`; сессия в БД: `Отчёт: M12 H-06 synthetic copilot report f467ee80` |
| W6 | `e2e/m12-copilot.spec.ts`, dedicated run 2 | **0** | `1 passed (17.5s)`; сессия в БД: `Отчёт: M12 H-06 synthetic copilot report ae8040b4` |
| W7 | **Полный набор, прогон 1** (`playwright test`, все 20 тестов) | **0** | **`20 passed (3.1m)`** — m1, m10-demo×3, m10-hunt-ui×5, m11-demo×2, m11-runtime.probe×2 (включая `:442` — ok, 9.0s), m12-copilot (8.0s), m2 (19.3s), m6-r4, m7-d×3, m9-06 |
| W8 | **Полный набор, прогон 2** (повтор на свежей БД) | **0** | **`20 passed (3.0m)`** — m11-runtime.probe `:442` — ok, 9.0s; m12-copilot 8.0s; m2 19.2s |
| W9 | Целевая проба round 2 `zz-h06-reverify.probe.spec.ts` (на остатках свежего `m12-copilot`, без prepare) | **0** | `3 passed (15.7s)` — R1, R2, R3 (см. §4) |

**Известный pre-existing флейк `m11-runtime.probe.spec.ts:442`:** в обоих полных прогонах round 2 прошёл (`ok 13`, 9.0s); в round 1 (после `m3-e2e-prepare`) тоже прошёл. Отдельного проявления не наблюдалось; к H-06 не относится.

## 4. Независимые пробы round 2

### 4.1 Неизменённая проба round 1 (SHA-256 `E37A7A891C4AE2BF4985AA9CB3979A098DA6D410D2B857DB7DF9A4A705B2F3C8`)

`10 passed (48.5s)`, exit 0; файл побайтно совпадает с round 1 (SHA-256 сверен до копирования в worktree; после прогона удалён из worktree). Подтверждено повторно: T1 sidebar 15 / Copilot первый / missing session / пустой список / 500-баннер; T2 composer 4000+счётчик, селектор агентов, NOTE-turn + `<details>` tool-calls только дигесты/вердикты, Apply→AUDIT_NOTE; T3 фильтры/архив/disabled; T4 REPORT→HUNT_HYPOTHESIS, гонка 409 → карточка `DISCARDED`, не-владелец 404; T5 403-баннер (replay `COPILOT_ROLE_DENIED`) + retry с тем же `clientMessageId`; T6 plain-text `<script>` 422 / `<img onerror>` текстом; T7 7 видов карточек, availableActions, ссылки, HTML текстом, raw-поля tool-call не в DOM; T8 три точки входа с контекстом (+ Northwind REPORT: `disabled=true`, `data-context="REPORT"`, title «Данные объекта загружаются…»); T9 badge matrix и toggle; T10 360/720/1000 без overflow. Артефакты: `pw-probe\h06-verify\*.json`.

### 4.2 Целевая проба round 2 (`zz-h06-reverify.probe.spec.ts`, SHA-256 `4AA6B2EF7A645691B08BFF7C37C2D67B08EE729C619B224BA44DA3E68495AB1E`, вне repo)

`3 passed (15.7s)`, exit 0; артефакты `pw-reverify2\h06-r2\{setup,r1-lazy-report,r2-northwind-409-local,r3-accepted-hypothesis}.json`, скриншоты `pw-reverify2\screenshots\h06-r2-*.png`.

| # | Проба | Факт |
| --- | --- | --- |
| R1 | REPORT drawer: ленивый контекст, удержанный detail (гонка) | Detail-запросы удержаны вручную (`detailRequests=1`): кнопка `disabled=true`, `data-context="REPORT"`, `title="Данные объекта загружаются…"`; `report-run-context` запросов **0**; `[data-context="CLIENT"]` = 0; `error-banner` = 0; принудительный клик — URL не меняется, запросов 0. После release: heading `M12 H-06 synthetic copilot report …` виден, кнопка `enabled`, title «Открыть Copilot с запиненным контекстом объекта», `report-run-context` всё ещё **0**, `apiErrors=[]`. Клик → `/copilot/<uuid>`, chip «Отчёт»; ровно **1** запрос `report-run-context` → **200**; `GET` сессии: `title = "Отчёт: M12 H-06 synthetic copilot report ae8040b4"` == `Отчёт: ${detail.title}`, `context.kind=REPORT`; `copilot-thread-title` совпадает; `pageErrors=[]` |
| R2 | Northwind REPORT без approved-контекста | До клика: heading отчёта виден, кнопка `enabled`, `data-context="REPORT"`, запросов 0, `apiErrors=[]`. Клик → ровно **1** `report-run-context?report_id=5e9bb900…` → **409**; локальный баннер «Ошибка: Conflict / КОД ОБРАЩЕНИЯ: …»; URL остался `/intelligence/5e9bb900…` (не `/copilot/`); кнопка снова `enabled`, `data-context="REPORT"`; сессий Northwind 0→0; `pageErrors=[]` |
| R3 | Решённая H1-гипотеза | До: `.hunt-sheet__actions` виден, `copilot-ask[data-context="HUNT_HYPOTHESIS"]` enabled, «решение принимает REVIEWER», `hunt-card-open-review` виден. Reviewer принимает через UI `/hunt-reviews` → API `status=ACCEPTED`. После перезагрузки (analyst): sheet содержит «Принята» и statement; `.hunt-sheet__actions`=**0**, `[data-testid="copilot-ask"]`=**0**, `hunt-card-open-review`=0, «решение принимает REVIEWER» отсутствует |

## 5. Остаточные замечания (P3, advisory) и ограничения

- **P3-1 (новый, advisory, UX):** для отчёта без approved profile/inventory клик по «Спросить Copilot» даёт локальный баннер «Ошибка: Conflict / КОД ОБРАЩЕНИЯ: <uuid>» — бэкенд `ConflictError` отдаёт класс-сообщение `Conflict` (детали только в лог, `backend/app/core/errors.py:27-70`), поэтому причина («нужен одобренный профиль и инвентарь») пользователю не показана. Навигации/сессии/утечек нет, кнопка снова активна; целевую функциональность H-06 не блокирует (в целевом сценарии контекст есть). Не регресс: до rework кнопка была `disabled` навсегда.
- **Наблюдение (не дефект):** если `detail` отчёта недоступен (404 для выбранного клиента), drawer в состоянии ошибки, кнопка остаётся `disabled` с title «Данные объекта загружаются…»; `data-context="REPORT"` корректен.
- **Живой контур P-4 / H-08** (QRadar, Threadlinqs, LLM-ключ, Vault, PII-правила) не использовался — только синтетика.
- **Серверный 403 на Apply через UI** по-прежнему недостижим (availableActions не отдаёт APPLY роли без прав; не-владелец получает 404); баннер проверен replay'ем валидного `ErrorEnvelope` в неизменённой пробе T5, сам 403 — бэкенд-тестом `test_m12_suggestions.py:1811-1831` и H-05 receipt.
- Прогоны round 2 — на одном стенде (Windows, Chromium 1.57.0, `workers: 1`); полный набор ×2; артефакты и скриншоты — вне repo.

## 6. Артефакты round 2 (вне repo) и SHA-256

Каталог: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-06-verify2\`

| Файл | SHA-256 / примечание |
| --- | --- |
| `zz-h06-verifier.probe.spec.ts` | `E37A7A891C4AE2BF4985AA9CB3979A098DA6D410D2B857DB7DF9A4A705B2F3C8` (73 237 байт — идентичен round 1) |
| `zz-h06-reverify.probe.spec.ts` | `4AA6B2EF7A645691B08BFF7C37C2D67B08EE729C619B224BA44DA3E68495AB1E` (13 487 байт; из worktree удалён) |
| `probe-run.log` / `reverify-probe2.log` | `10 passed (48.5s)` exit 0 / `3 passed (15.7s)` exit 0 |
| `r2-m1.log`, `r2-m1\summary.json`, `r2-m1\network.log` | exit 0; `verdict=PASS`, `unexpected=[]`, `http_4xx:0`, 0 `report-run-context` |
| `r2-m2.log`, `r2-m2\summary.json`, `r2-m2\network.log` | exit 0; `verdict=PASS`, `unexpected=[]`, `expected=[]`, `http_4xx:0`, 0 `report-run-context` |
| `r2-pair.log`, `r2-pair\summary.json` | exit 0, `2 passed (44.5s)`; m2: `unexpected=[]`, `expected=[]` |
| `r2-m12-1.log`, `r2-m12-2.log` | exit 0, `1 passed (17.0s)` / `1 passed (17.5s)` |
| `r2-full-1.log`, `r2-full-1\playwright-report.json` | exit 0, `20 passed (3.1m)` |
| `r2-full-2.log`, `r2-full-2\playwright-report.json` | exit 0, `20 passed (3.0m)` |
| `g1..g5` логи | exit 0 (см. §2) |
| `pw-reverify2\h06-r2\*.json`, `pw-reverify2\screenshots\h06-r2-*.png` (4 шт.) | факты R1–R3 |

## 7. Границы коммита

- В коммит входит **только** `docs/evidence/M12-UI-verify2.md`; `git diff --exit-code 79ceb6a..HEAD -- apps backend contracts scripts` → **0**; код, тесты, стили и `support/evidence.ts` не изменялись; `main`/`m12-integration` не тронуты; push — fast-forward в `origin/m12-06-ui`.
- **Итог:** H-06 после rework round 1 — **READY** (P0–P2 = 0, P3 = 1 advisory); блокеров для merge в `m12-integration`/`main` со стороны UI-верификации нет (решение о merge — за владельцем/Chief of Staff; push в `main` не выполнялся).
