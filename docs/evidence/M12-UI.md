# M12 H-06 — UI Copilot: evidence

- **Дата:** 2026-12-25
- **Ветка:** `m12-06-ui`
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-06`
- **База:** `m12-integration` @ `b9bdc58a6d76ced6902efd5b8bd91b989b3aa38b` (H-02/H-03/H-04/H-05 уже в интеграции)
- **Коммит реализации:** `9e2bec85a2e7ecda24b07b68786da7ab5e63c682` `feat(M12-H-06): add Copilot UI, entry points and agent badge`
- **Evidence-коммит:** верхушка `m12-06-ui` (`docs(M12-H-06): add H-06 UI evidence`)
- **main / m12-integration:** не тронуты; merge в `main`/`m12-integration` не выполнялся; ветка запушена в `origin/m12-06-ui`.

## Что вошло

| Файл | Содержимое |
|---|---|
| `apps/analyst-web/src/pages/CopilotPage.tsx` (new) | Экран `/copilot` и `/copilot/:sessionId`: список своих сессий + фильтр `all/open/archived`, новый диалог, тред, composer, архив/refresh, Apply/Discard по серверному `availableActions`, баннеры 409/403/404/422/503, `clientMessageId` в памяти на retry |
| `apps/analyst-web/src/features/copilot/api.ts` (new) | Типы из `generated.ts`; same-origin вызовы `request`/`postJson`/`patchJson` только к `/api/analyst/v1/customers/{customerId}/copilot/*`; канонический SHA-256 context digest для 4 типов контекста и CLIENT |
| `apps/analyst-web/src/features/copilot/hooks.ts` (new) | React Query ключи с `identity`/`customerId`, запросы agents/sessions/session/messages, мутации create/patch/send/apply/discard, обновление кэша сообщений без дублирования |
| `apps/analyst-web/src/features/copilot/labels.ts` (new) | `COPILOT_CAPABLE_ROLES` (4 роли), `COPILOT_CHAT_ROLES`, русские подписи ролей/типов/контекста, статусы, подсказка роли Apply, форматирование дат/коротких id |
| `apps/analyst-web/src/features/copilot/CopilotSessionList.tsx` (new) | `copilot-sessions`, `copilot-new-session`, `copilot-filter-all/open/archived`, `copilot-session-list`, `copilot-session-item`, активный `aria-current="page"` |
| `apps/analyst-web/src/features/copilot/CopilotThread.tsx` (new) | Заголовок, `copilot-context-chip`, `copilot-retention-hint` (180 дней), архив/refresh, `copilot-messages` (`role="log"`, `aria-live="polite"`), plain-text сообщения, `<details>` `copilot-tool-calls` только с дигестами/вердиктами, карточки предложений, pending, composer |
| `apps/analyst-web/src/features/copilot/CopilotSuggestionCard.tsx` (new) | 7 `target_kind`, 4 статуса, `data-testid="copilot-suggestion"`/`data-target-kind`/`data-status`, digest, тело каждого типа plain React-текстом, Apply/Discard только по `availableActions`, `availableActions=[]` → подсказка «Применить может …», APPLIED-ссылки на `/hunt-reviews`, `/run?run=…`, `/onboarding`, AUDIT_NOTE → «Записано в журнал от вашего имени (human)» |
| `apps/analyst-web/src/features/copilot/CopilotComposer.tsx` (new) | `copilot-input` `maxLength=4000`, счётчик `N / 4000`, `copilot-agent-select` из `GET /agents` с фильтром allowlist, `copilot-send`, disabled для пустого/отправки/`ARCHIVED`, подсказка «Что умеет» |
| `apps/analyst-web/src/features/copilot/CopilotEntryButton.tsx` (new) | `CopilotEntryButton`: контекст → digest → `POST /copilot/sessions` → переход на `/copilot/:sessionId`; кнопка скрыта без `customerId`/роли из `COPILOT_CHAT_ROLES`; ошибка → `ErrorBanner` без ухода со страницы |
| `apps/analyst-web/src/features/copilot/copilot.css` (new) | Токены analyst-web, ARTEX-влияние (тёмный violet, hairline-карточки, mono-метаданные), адаптив ≤1000/≤720/360px, plain-text `pre-wrap`/`overflow-wrap:anywhere` |
| `apps/analyst-web/src/App.tsx` | `NAV_ITEMS` 15: `{label:"Copilot", path:"/copilot"}` первым до «Разведка»; маршруты `/copilot`, `/copilot/:sessionId` |
| `apps/analyst-web/src/pages/AgentsPage.tsx` | `AgentRegistryCard` + бейдж `agent-copilot-badge-${group.id}` «Доступен в Copilot» только для `APPROVED` + включён + роль из `COPILOT_CAPABLE_ROLES` |
| `apps/analyst-web/src/pages/IntelligencePage.tsx` | `DetailDrawerHead`: точка входа `copilot-ask-report` (обёртка) + `copilot-ask` с `data-context="REPORT"`; контекст отчёта из `report-run-context` (`reportId`, `reportRevisionId`, `reportDigest`) |
| `apps/analyst-web/src/pages/HuntHypothesisPage.tsx` | Точка входа в `hunt-sheet__actions`: `copilot-ask` + `data-context="HUNT_HYPOTHESIS"` |
| `apps/analyst-web/src/pages/HuntRunPage.tsx` | Точка входа в `harness-run-actions`: `copilot-ask` + `data-context="HARNESS_RUN"` |
| `apps/analyst-web/src/features/customers/FieldOnboardingPanel.tsx` | `FieldOnboardingHeader` (`onboarding-thread`): `copilot-ask` + `data-context="FIELD_ONBOARDING"` при наличии thread |
| `apps/analyst-web/src/App.test.tsx` | 14 → 15, `Copilot` первый до `/intelligence`, маршруты `/copilot` и `/copilot/:sessionId` |
| `apps/analyst-web/src/pages/AgentsPage.test.tsx` (new) | Матрица бейджа: 4 capable-роли APPROVED+enabled → есть; `intel_ingest_triager`/`log_parser`, PROPOSED, disabled → нет; существующие testid сохранены |
| `apps/analyst-web/src/features/copilot/CopilotViews.test.tsx` (new) | 29 тестов: 7 карточек и их payload, `availableActions=[]` скрывает кнопки, только серверные actions, APPLIED-ссылки, DISCARDED/SUPERSEDED, `<script>` экранируется, tool-calls только дигесты/вердикты, composer/счётчик/archived/allowlist, фильтр сессий, `buildCopilotContext` SHA-256, 4 entry points |
| `apps/analyst-web/e2e/m12-copilot.spec.ts` (new) | Playwright: синтетический seed (2 организации в seeded DB, профиль/inventory/report/match/feed/Admiralty, агенты через API, onboarding thread, H1 run через harness API), реальный UI-сценарий H-06 |

`generated.ts`/`openapi.json`/`client.ts`/backend/`0043–0047`/замороженные файлы не изменялись.

## TDD RED → GREEN

- **RED (исходный прогон до реализации):**
  `pnpm --dir apps/analyst-web exec vitest run src/App.test.tsx src/pages/AgentsPage.test.tsx src/features/copilot/CopilotViews.test.tsx`
  → **exit 1**, `Test Files 3 failed (3)`, `Tests 11 failed | 10 passed (21)`: `App.test` падал на `NAV_ITEMS` 14 вместо 15 и отсутствующих маршрутах `/copilot`; `AgentsPage.test` — `AgentRegistryCard` ещё не экспортирован; `CopilotViews.test` — новые модули `features/copilot/*` отсутствуют.
- **GREEN (целевой прогон после реализации):**
  те же 4 файла (включая `FieldOnboardingPanel.test.tsx`) → **exit 0**, `Test Files 4 passed (4)`, `Tests 55 passed (55)`.
- **GREEN (полный frontend unit):** `pnpm --dir apps/analyst-web test` → **exit 0**, `Test Files 22 passed (22)`, `Tests 136 passed (136)`.

## Финальные проверки (фактические exit codes)

| # | Команда | Exit | Вывод |
|---|---|---|---|
| G1 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без замечаний |
| G2 | `pnpm --dir apps/analyst-web test` | **0** | `22` test files passed, `136` tests passed (из них `CopilotViews.test.tsx` — 29, `AgentsPage.test.tsx` — 8) |
| G3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit` + `vite build`: `206 modules transformed`, `dist/index.html 0.47 kB`, `dist/assets/index-D_ddYMkB.css 41.27 kB`, `dist/assets/index-D4X7KHM1.js 544.60 kB`; только существующее предупреждение о чанке >500 kB |
| G4 | `pnpm --dir apps/analyst-web exec playwright test e2e/m12-copilot.spec.ts` | **0** | `1 passed (18.2s)`; серверы подняты через `e2e/support/servers.ts`, backend/frontend остановлены в `afterAll` |
| G5 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)`; `missing_targets: []`, `total_hits: 0` (использован gitignored `.denylist-terms` из корня проекта) |
| G6 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** | diff пустой (byte-stable; файл не редактировался) |
| G7 | `git diff --exit-code -- apps/analyst-web/src/api/client.ts` | **0** | diff пустой |
| G8 | `git diff --exit-code b9bdc58 -- backend contracts apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/client.ts` | **0** | backend/контракты/`0043–0047`/замороженные файлы без diff |
| G9 | `git diff --check` | **0** | пробелы/whitespace OK |
| G10 | `rg -n "dangerouslySetInnerHTML\|localStorage\|sessionStorage\|console\.(log\|debug)" apps/analyst-web/src/features/copilot apps/analyst-web/src/pages/CopilotPage.tsx` | **1** (нет совпадений) | 0 запрещённых API/хранилищ в Copilot-коде |
| G11 | `rg -n "fetch\(\|axios\|XMLHttpRequest" apps/analyst-web/src/features/copilot apps/analyst-web/src/pages/CopilotPage.tsx` | **1** (нет совпадений) | сеть только через `api/client.ts`, пути same-origin Copilot |

## Что проверено в UI (unit + Playwright)

### 7 типов карточек, статусы и действия

- `HUNT_HYPOTHESIS`, `HUNT_PLAN`, `QUERY_DRAFT`, `FIELD_MAPPING`, `REPORT_DRAFT`, `MEMORY_CANDIDATE`, `NOTE` — unit-тесты на `CopilotSuggestionCard` подтверждают `data-target-kind`, `data-status`, digest с `title`, payload каждого типа (AQL, таблицы, `DRAFT · 0 доставок`, retention, заметка).
- `PROPOSED` + `availableActions=["APPLY","DISCARD"]` → обе кнопки; только `["DISCARD"]`/`["APPLY"]` → только соответствующая; `availableActions=[]` → кнопок нет, показана подсказка роли (`REVIEWER` для `REPORT_DRAFT`/`MEMORY_CANDIDATE`, `CUSTOMER_STEWARD` для `FIELD_MAPPING`).
- `APPLIED` — строка «Применено · дата · shortId → …» и ссылки: `H1_QUEUE`/`H3_QUEUE` → `/hunt-reviews`, `HARNESS_ARTIFACT` → `/run?run=<runId>`, `ONBOARDING_FIELD_SUGGESTION` → `/onboarding`, `AUDIT_NOTE` → «Записано в журнал от вашего имени (human)». `DISCARDED` → «Отклонено · дата», `SUPERSEDED` → «Заменено новым предложением».
- E2E: сообщение «сгенерируй гипотезу по отчёту» с выбранным агентом `hypothesis_generator` → `copilot-suggestion[data-target-kind="HUNT_HYPOTHESIS"][data-status="PROPOSED"]`; Apply → `data-status="APPLIED"`, `copilot-suggestion-result` содержит «Применено», ссылка `href="/hunt-reviews"`, кнопка Apply исчезла, `copilot-notice` содержит «применено».

### 360px / адаптив

- E2E на ширине `360×800` на `/copilot/:sessionId` с карточкой `HUNT_HYPOTHESIS`: `document.documentElement.scrollWidth <= window.innerWidth`; bounding box кнопки `copilot-apply` внутри viewport (`x >= 0`, `x + width <= 360.5`).
- Отдельный e2e-шаг: `/copilot/:sessionId` на 360px без горизонтального скролла.
- CSS: `@media (max-width:1000px)` одна колонка + горизонтальная лента сессий; `@media (max-width:720px)` `.copilot-sessions { max-height:180px; overflow:auto }`, composer-строка переносится, кнопки/поля `width:100%`, длинные digest/AQL `overflow-wrap:anywhere`.
- Скриншоты e2e: `test-results/2026-12-25T11-22-55-889Z/screenshots/m12-copilot-360px.png`, `m12-copilot-report-session.png`, `m12-copilot-applied.png`, `m12-copilot-agents-badge.png` (локальный artifacts-каталог worktree, не коммитятся).

### DOM-чистота, секреты, storage, сеть

- E2E 422: ввод canary-секрета (формат `sk-…`) → `error-banner` с текстом про secret; число `copilot-message` не изменилось; input очищен; в `body.innerHTML` + значениях `textarea/input` нет canary, нет `sk-` и нет `vault://`.
- E2E после всех действий: `localStorage`/`sessionStorage` не содержат `relevance`, названия сессии и canary-секрета; сообщения/тела карточек нигде не персистятся.
- Все тексты сообщений и тела предложений рендерятся только React-текстом; unit-тесты подтверждают экранирование `<script>` (`&lt;script&gt;`, без raw `<script>`).
- `copilot-tool-calls` — `<details>` со summary «Инструменты (N)»; в строке только `tool`, `toolClass`, `verdict` pill (`ALLOW`/`DENY`/`STOP`), `durationMs`, короткие `argsDigest`/`resultDigest` с полным `title`, `errorCode`; сырых аргументов/результатов нет.
- E2E network: `externalRequests: []`; все Copilot API-вызовы same-origin и начинаются с `/api/analyst/v1/customers/<customerId>/copilot/`: `agents`, `sessions`, `sessions/{id}`, `sessions/{id}/messages`, `suggestions/{id}/apply` (см. `test-results/2026-12-25T11-22-55-889Z/m12-ui/network.json`).

### Badge matrix

| Роль | APPROVED + enabled | Бейдж «Доступен в Copilot» |
|---|---|---|
| `hypothesis_generator` | да | **да** (unit + e2e) |
| `hunt_planner` | да | **да** (unit) |
| `field_onboarding` | да | **да** (unit) |
| `field_mapper` | да | **да** (unit) |
| `intel_ingest_triager` | да | **нет** (unit + e2e) |
| `log_parser` | да | **нет** (unit) |
| любая capable-роль | PROPOSED | **нет** (unit) |
| любая capable-роль | APPROVED + disabled | **нет** (unit) |

### 4 точки входа «Спросить Copilot»

| Объект | Где | Контекст | Проверка |
|---|---|---|---|
| Отчёт | `IntelligencePage` → `DetailDrawerHead` (`drawer__head`) | `copilot-ask-report` (обёртка) + `copilot-ask` `data-context="REPORT"` | unit `DetailDrawerHead` + e2e `/intelligence/<reportId>` → клик → `/copilot/:id` с `copilot-context-chip` «Отчёт · rev … · digest …» |
| Хант-гипотеза | `HuntHypothesisPage` → `hunt-sheet__actions` | `copilot-ask` `data-context="HUNT_HYPOTHESIS"` | unit с seed QueryClient + e2e `/hunt-hypotheses/<hypothesisId>` |
| Run harness | `HuntRunPage` → `harness-run-actions` | `copilot-ask` `data-context="HARNESS_RUN"` | unit с seed QueryClient + e2e `/run?run=<runId>` |
| Онбординг полей | `FieldOnboardingPanel` → `FieldOnboardingHeader.onboarding-thread` | `copilot-ask` `data-context="FIELD_ONBOARDING"` (только при thread) | unit `FieldOnboardingHeader` + e2e `/onboarding` |

Дополнительно e2e проверил изоляцию: `GET` чужой сессии под reviewer → `404`; переключатель identity reviewer не показывает сессию analyst, после возврата analyst сессия снова доступна и содержит 4 сообщения.

### Агент-селектор и атрибуция

- E2E: options `copilot-agent-select` содержат `Copilot` и `M12 Generator · Генератор гипотез · v1`; definition-агент с ролью `intel_ingest_triager` в селектор не попадает.
- E2E: ответ с выбранным агентом имеет `copilot-msg-author` = `M12 Generator · Генератор гипотез · v1`; при `COPILOT_AGENT_NOT_AVAILABLE` код сбрасывает `agentKey` на `copilot` и показывает notice (реализовано в `CopilotPage`; отдельный e2e не имитировал отзыв агента в момент отправки).

## Открытые вопросы / что не проверено в H-06

- **Живой контур (P-4 / H-08):** QRadar-логи, Threadlinqs-токен, LLM-ключ и PII-правила не использовались; e2e использует только синтетические данные. Живой e2e — не блокер H-06.
- **409 conflict / 403 denial / ARCHIVED-баннеры:** маппинг ошибок реализован в `CopilotPage` (`mapCopilotError`), unit-тесты проверяют отображение статусов, но e2e напрямую не воспроизводил гонку Apply/Discard (409 conflict) и 403 по роли.
- **`clientMessageId` retry:** UUID хранится в `useRef` и переиспользуется при повторе того же текста после сетевой ошибки; отдельный e2e с искусственным сетевым сбоем не запускался.
- **REPORT entry point:** `IntelligencePage` получает `reportRevisionId`/`reportDigest` через `/harness/report-run-context`; если у организации нет approved profile/inventory, эндпоинт вернёт 409 и кнопка останется disabled (`context=null`). В целевом сценарии H-06 профиль/inventory одобрены; вопрос совместимости с отчётами без approved-контура — на решение Reviewer/Architect.
- **Опциональный `HuntLogOnboardingPanel`:** отдельная точка входа в hunt-log панели не добавлялась; минимально требуемая точка в `FieldOnboardingPanel` (при наличии thread) реализована и покрыта тестами.
- **Backend-дефекты:** для e2e не потребовалось менять backend. Первый синтетический seed с пустыми `factors` давал 500 в `prepare_card`; это была неполнота тестовой фикстуры, исправлена в seed (заполнены `sector/geography/platform`).

## Rollback

- Откат evidence-коммита и коммита `9e2bec8` возвращает UI к состоянию M11 (`NAV_ITEMS` 14, без `/copilot` и Copilot-компонентов); `generated.ts`/`openapi.json`/backend не затрагиваются.
- Внешних миграций/данных H-06 не создаёт.
