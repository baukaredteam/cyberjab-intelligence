# M12 H-06 — rework round 1 (P1-1…P2-1): evidence

- **Дата:** 2026-12-25
- **Ветка:** `m12-06-ui` (worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-06`)
- **База rework:** `46aaaf1` (`docs(M12-H-06): add independent Verifier evidence (BLOCKED: P1 x3, P2 x1)`), история не переписывалась
- **Коммит исправлений:** `b6fb16a45b727febc7e84599408fdd2d8d83ca1e` `fix(M12-H-06): lazy REPORT context and isolated e2e watcher`
- **Evidence-коммит:** верхушка `m12-06-ui` (`docs(M12-H-06): add rework round 1 evidence`)
- **main / m12-integration:** не тронуты; merge не выполнялся.

## Что исправлено

| Пункт | Причина | Исправление | Файлы |
|---|---|---|---|
| **P1-1** (блокер) | `DetailDrawer` безусловно вызывал `useReportRunContext`; для отчёта Northwind без approved profile/inventory `GET /harness/report-run-context` → 409 на открытии drawer, `watchPage` писал `API 409` | `useReportRunContext` убран с mount; `DetailDrawerHead` получает `resolveContext` и `contextReady`; запрос `fetchReportRunContext` выполняется **только по клику** на `copilot-ask` (lazy) | `pages/IntelligencePage.tsx` |
| **P1-2** (блокер) | тот же безусловный запрос под `CUSTOMER_STEWARD` → 403 + console.error | тот же lazy-запрос по клику; на открытии drawer запроса нет, ошибка клика ловится в `CopilotEntryButton` и показывается локальным `ErrorBanner` | `pages/IntelligencePage.tsx`, `features/copilot/CopilotEntryButton.tsx` |
| **P1-3** (блокер) | `m12-copilot.spec.ts` использовал общий `watchPage(page)`, намеренный 422 оставался в модульном `unexpected` и ронял следующий `m2` spec | `watchPage` импорт/вызов удалён; в spec собственные page/console/request слушатели; ожидаемый 422 остаётся только в локальном состоянии spec, не в общем `unexpected`; добавлен локальный ассерт `pageErrors`/`consoleErrors` (422 исключён) | `e2e/m12-copilot.spec.ts` |
| **P2-1** (флейк) | `copilot-ask` включался по `reportRunContext.data`, не дожидаясь `detail.data`; сессия могла получить title «Отчёт: …» вместо `REPORT_TITLE` | `contextReady={detail.data != null}`: кнопка disabled до загрузки данных отчёта; title строится из `detail.data.title`; e2e ждёт заголовок `REPORT_TITLE`, enabled-кнопку и `data-context="REPORT"` перед кликом | `pages/IntelligencePage.tsx`, `features/copilot/CopilotEntryButton.tsx`, `e2e/m12-copilot.spec.ts` |
| **P3-1** (advisory) | `hunt-sheet__actions` и «решение принимает REVIEWER» показывались и для решённых карточек | блок действий снова рендерится только для `PROPOSED`/`IN_REVIEW`; для `ACCEPTED`/`REJECTED` его нет | `pages/HuntHypothesisPage.tsx` |
| **P3-2** (advisory) | при `context=null` кнопка помечалась `data-context="CLIENT"`; title навсегда «Контекст объекта загружается…» | добавлены `contextKind`, `resolveContext`, `contextReady`; `data-context` берётся из контекста/`contextKind` и опускается, если тип неизвестен; title различает загрузку, недоступность и готовность | `features/copilot/CopilotEntryButton.tsx` |

Дополнительно в `CopilotViews.test.tsx` добавлены 3 unit-теста (итого 29 → 32 в файле, 136 → 139 всего): честный `REPORT`/disabled пока грузится `detail`, отсутствие `data-context` без контекста/типа, скрытие действий и Copilot-входа у решённой гипотезы.

## Проверки (фактические exit codes)

Все Playwright-прогоны — на свежей БД после `node scripts/m3-e2e-prepare.mjs` (`alembic current 0047 (head)`), серверы через `e2e/support/servers.ts`.

| # | Команда | Exit | Фактический результат |
|---|---|---:|---|
| R1 | `node scripts/m3-e2e-prepare.mjs` → `pnpm --dir apps/analyst-web exec playwright test e2e/m1-runtime.spec.ts` | **0** / **0** | `1 passed (24.4s)` — `M1-07 runtime release gate`; P1-1 закрыт |
| R2 | `node scripts/m3-e2e-prepare.mjs` → `pnpm --dir apps/analyst-web exec playwright test e2e/m2-customer-knowledge.spec.ts` | **0** / **0** | `1 passed (29.0s)` — `M2-07 customer knowledge runtime release gate`; P1-2 закрыт |
| R3 | `node scripts/m3-e2e-prepare.mjs` → `pnpm --dir apps/analyst-web exec playwright test e2e/m12-copilot.spec.ts e2e/m2-customer-knowledge.spec.ts` | **0** / **0** | `2 passed (44.8s)`: `m12-copilot.spec.ts` (8.1s) + `m2-customer-knowledge.spec.ts` (19.1s); P1-3 и P2-1 закрыты |
| R4 | dedicated `m12-copilot.spec.ts`, свежая БД, прогон 1 | **0** / **0** | prepare 0; `1 passed (17.2s)` (test 8.3s) |
| R5 | dedicated `m12-copilot.spec.ts`, свежая БД, прогон 2 | **0** / **0** | prepare 0; `1 passed (17.4s)` (test 8.2s) |
| R6 | **полный Playwright**, свежая БД, прогон 1 | **0** / **0** | prepare 0; `20 passed (3.1m)` — все спеки: m1, m10 ×4, m10-hunt-ui ×5, m11 ×2, m11-runtime ×2, **m12-copilot**, m2, m6-r4, m7-d ×3, m9-06 |
| R7 | **полный Playwright**, свежая БД, прогон 2 | **0** / **0** | prepare 0; `20 passed (3.1m)` — повтор полного набора, включая m11-runtime.probe (оба теста) и m12-copilot (8.0s) |
| G1 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без замечаний |
| G2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 22 passed (22)`, `Tests 139 passed (139)` |
| G3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`: `206 modules transformed`, `dist/index.html 0.47 kB`, `dist/assets/index-D_ddYMkB.css 41.27 kB`, `dist/assets/index-BIyfaZu0.js 544.91 kB`; только существующее предупреждение о чанке >500 kB |
| G4 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)`; `missing_targets: []`, `total_hits: 0` |
| G5 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** | пустой diff (byte-stable) |
| G6 | `git diff --exit-code -- apps/analyst-web/src/api/client.ts` | **0** | пустой diff |
| G7 | `git diff --exit-code b9bdc58 -- backend contracts apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/client.ts` | **0** | backend/контракты/`0043–0047`/generated/client без diff |
| G8 | `git diff --check` | **0** | whitespace OK |
| G9 | `rg -n "import.*watchPage\|watchPage\\(page\\)" apps/analyst-web/e2e/m12-copilot.spec.ts` | **1** (нет совпадений) | общий `watchPage` в spec не импортируется и не вызывается |

## Итог по пунктам Verifier

- **P1-1 — закрыт:** при открытии отчёта запрос `report-run-context` не выполняется; `m1-runtime.spec.ts` exit 0 на свежей БД.
- **P1-2 — закрыт:** под `CUSTOMER_STEWARD` запрос на mount не выполняется; `m2-customer-knowledge.spec.ts` exit 0 на свежей БД.
- **P1-3 — закрыт:** общий `unexpected` не загрязняется намеренным 422; связка `m12 → m2` exit 0; полный набор ×2 exit 0.
- **P2-1 — закрыт:** `copilot-ask` disabled до `detail.data`, title «Отчёт: <title>» строится из загруженного отчёта; e2e ждёт заголовок и enabled; dedicated `m12` ×2, связка с `m2`, полный набор ×2 — все PASS.
- **P3-1 — закрыт:** `hunt-sheet__actions` и «решение принимает REVIEWER» скрыты для `ACCEPTED`/`REJECTED`.
- **P3-2 — закрыт:** `data-context="REPORT"` для отчёта (включая loading), `data-context` отсутствует, если тип неизвестен; title отражает состояние.

## Что остаётся не проверенным

- Живой контур P-4 / H-08 (QRadar, Threadlinqs, LLM-ключ, PII-правила) не проверялся — e2e только на синтетике; это не блокер H-06.
- Гонка 409 conflict / отказ 403 при Apply и сетевой retry `clientMessageId` по-прежнему покрыты кодом и unit-тестами частично, но не отдельным e2e-сценарием (как и в исходном H-06 evidence).
- Изменения только в 5 файлах: `e2e/m12-copilot.spec.ts`, `features/copilot/CopilotEntryButton.tsx`, `features/copilot/CopilotViews.test.tsx`, `pages/HuntHypothesisPage.tsx`, `pages/IntelligencePage.tsx`; backend/контракты/замороженные файлы не тронуты.

## Rollback

- Откат `b6fb16a` + evidence-коммита возвращает ветку к `46aaaf1` (состояние после Verifier round 1); контракты/backend/`generated.ts` не затрагиваются.
- Локальные логи прогонов (не коммитятся): `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-06-rw1-*.log`.
