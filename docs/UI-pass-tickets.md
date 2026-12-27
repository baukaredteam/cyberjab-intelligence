# UI-pass — tickets (UI-01…UI-06)

- **База:** `ui-pass` от `main @ 2c2edf5` (M13 CTI Loop Closure)
- **Спека:** `docs/UI-pass-spec.md` · **Grill:** `docs/UI-pass-grill.md`
- **Основание:** письменный GO владельца от 2026-12-26 на тикеты и реализацию UI-pass
- **Исполнитель:** Engineer (`bfb7074c-20cb-4619-ae4a-3680e5518017`) — один worktree `wt-ui-pass`, ветка `ui-pass`; skills `design-taste-frontend` + `ui-ux-pro-max` включены
- **Порядок реализации:** `UI-01 → UI-05 → UI-03 → UI-02 → UI-04 → UI-06` (не по номерам; UI-05 и UI-03 дают общие примитивы)
- **Review:** Reviewer — только UX/regression, без «перепиши harness»; **Verify:** Verifier — smoke тех же Copilot/Run S-сценариев, API-поведение то же

## Общие инварианты (все тикеты)

- Только `apps/analyst-web` + `docs/evidence` (и тесты в `apps/analyst-web`). `backend/`, `contracts/`, миграции, seeds, API-вызовы и ответы не меняются.
- Не менять логику gates/tenant/RBAC, H1/H2/H3, `advance`/`outcome`, `Apply≠approve`, статусы, idempotency, 422 Copilot, self-review 403/409. Меняется только представление.
- Без D-02/D-03, OIDC, Vault, LLM, SIEM-execute; staging PARKED; работа в dev.
- Без новых npm-зависимостей. React + TypeScript + существующие CSS-файлы.
- Сохранять test-id/data-атрибуты и содержательные e2e-проверки. Скрытие = `<details>`/`hidden`, не удаление из DOM. Допустимая правка e2e — открыть disclosure перед проверкой видимости; поведенческие/SQL/audit проверки не ослаблять.
- Тёмная тема; фиолетовый — только primary CTA, активный nav, focus. Один primary CTA и один primary status badge на сущность.
- Каждый тикет — атомарный коммит (или серия мелких коммитов с одним смыслом) + evidence; перед началом `git fetch origin && git reset --hard origin/ui-pass`.

## Глобальный Definition of Done (UI-pass)

- [ ] UI-01…UI-06 реализованы в порядке выше; scope не расширен.
- [ ] `backend/`, `contracts/`, миграции, seeds не изменены; новые API-запросы не добавлены.
- [ ] Sidebar: 4 группы, 14 ссылок, `/ops` отсутствует в DOM.
- [ ] Run: отчёт-заголовок, один человеческий статус + код, один primary CTA, детали/термины/UUID в disclosure.
- [ ] Copilot: компактная шапка, сворачиваемый длинный ответ, suggestion в два слоя, primary Apply, 422/DOM/network без изменений.
- [ ] Очереди ревью: origin-summary + disclosure, один badge, решение визуально первично; `/reviews` = «Ревью анализа», `/hunt-reviews` = «Ревью охоты».
- [ ] Empty states: заголовок + одна строка + 2–4 коротких чипа; без стен текста.
- [ ] Токены/семантика: ожидание amber, успех green, ошибка/отказ red, нейтраль neutral/info; контраст ≥ 4.5:1 текста / ≥ 3:1 границ; focus-visible; reduced-motion; 360/390/720/768/1024/1440 без горизонтального overflow.
- [ ] `pnpm --dir apps/analyst-web test` (vitest) — зелёный; `pnpm --dir apps/analyst-web build` — exit 0; `pnpm --dir apps/analyst-web lint` — 0 ошибок.
- [ ] Playwright: обновлённые `m1-runtime`, `m11-demo`, `m11-runtime.probe`, `m12-copilot` (+ при необходимости `m13-cti-loop`) зелёные; новые проверки disclosure/copy/one primary/UUID hidden added.
- [ ] Evidence до/после (1440 и 360): Sidebar, Run H1, Hunt review, Copilot session+suggestion, пустые состояния; `docs/evidence/UI-pass-*.md` + скриншоты/JSON.
- [ ] Reviewer PASS (UX/regression; P0/P1/P2=0) и Verifier READY (Copilot/Run S-smoke; API unchanged; P0/P1/P2=0).

## Test-ID contract (сохранить в DOM)

- **App:** `auth-switch-analyst/reviewer/limited/steward`, `org-selector`, навигация `aria-label="Основная навигация"`.
- **Run:** `hunt-run-page`, `harness-report-select`, `harness-start-run`, `harness-run-summary[data-run-id]`, `harness-run-status`, `harness-run-stage`, `harness-cancel-run`, `harness-advance-run`, `harness-open-review`, `harness-terminology`, `harness-timeline`, `harness-stage-item[data-stage][data-state]`, `harness-gate-item[data-gate][data-outcome]`, `harness-artifact-item[data-artifact-type]`, `harness-event-item`, `harness-run-notice`, `harness-context-pins`.
- **Review:** `hunt-review-queue-page`, `harness-review-tab-h1/h2/h3`, `hunt-review-queue`, `hunt-review-item`, `hunt-review-open-card`, `harness-origin-note`, `harness-origin-run-link`, `harness-origin-author`, `harness-origin-reviewer`, `hunt-review-note`, `hunt-review-accept`, `hunt-review-request-changes` (если есть), `hunt-review-reject`, `hunt-review-notice`, `review-queue-item`, `review-drawer`, `review-rationale`, `review-approve`, `review-reject`, `review-request_changes`.
- **Copilot:** `copilot-page`, `copilot-session-item`, `copilot-filter-all/archived`, `copilot-thread`, `copilot-thread-title`, `copilot-context-chip`, `copilot-retention-hint`, `copilot-message`, `copilot-msg-author`, `copilot-msg-time`, `copilot-tool-calls`, `copilot-tool-call`, `copilot-suggestion`, `data-target-kind`, `data-status`, `copilot-apply`, `copilot-discard`, `copilot-suggestion-result`, `copilot-suggestion-digest`, `copilot-notice`, `copilot-input`, `copilot-agent-select`, `copilot-send`, `copilot-refresh`, `copilot-archive-session`.
- **Прочие:** существующие `data-testid` страниц/карточек/форм не переименовывать; новые обёртки не должны их прятать от `getByTestId`.

---

## UI-01 — Sidebar groups + hide NOT IN M1

- **Зависимости:** нет. **Первый тикет.**
- **Файлы:** `src/App.tsx` (NAV_ITEMS/NAV_GROUPS, Sidebar), `src/styles.css`, `src/App.test.tsx`, `e2e/m1-runtime.spec.ts` (только селектор переименованной ссылки).
- **Цель:** навигация читается как рабочие области, а не плоский технический список; убрать disabled-шум `/ops`.

### Требования
1. `NAV_GROUPS` (4 группы, 14 пунктов, маршруты не меняются):
   - **Работа:** Copilot (`/copilot`), Разведка (`/intelligence`), Лента фидов (`/feed`)
   - **Расследование:** Гипотезы (`/hypotheses`), Ревью анализа (`/reviews`), Гипотезы охоты (`/hunt-hypotheses`), Ревью охоты (`/hunt-reviews`), Run охоты (`/run`)
   - **Клиенты:** Организации (`/organizations`), Онбординг логов (`/onboarding`), Отчёты (`/reports`)
   - **Агенты:** Agent Studio (`/agents`), Агенты (`/agents-registry`), Сессии (`/sessions`)
2. «Обзор работы» (`/ops`) и `not in M1` полностью отсутствуют в DOM (не disabled-кнопка).
3. Групповые подписи — `<section aria-labelledby>` (или эквивалент) с `<ul>`; `aria-label="Основная навигация"` сохранить. Активный пункт: нейтральный фон + акцентная полоска/бордер; без фиолетовой заливки.
4. Без счётчиков/бейджей на пунктах. Телефон ≤720: группы/ссылки переносятся, горизонтального overflow нет; `sidebar-footer` можно скрыть как раньше.
5. Обновить `App.test.tsx`: 14 пунктов, 4 группы, `/ops`/`not in M1`/`nav-badge` отсутствуют, первый пункт Copilot, все маршруты на месте. В e2e поправить только имя ссылки `На ревью` → `Ревью анализа`.

### Проверки / evidence
- vitest: `src/App.test.tsx`; рендер всех 14 ссылок и 4 групп; отсутствие `ops`-пункта.
- Playwright: навигация по затронутым ссылкам (m1-runtime), 360/1440 smoke.
- Скриншот сайдбара 1440 и 360 (до/после) в `docs/evidence/`.

### Вне scope
Маршруты, права, счётчики, новые разделы, скрытые маршруты (`/work` остаётся вне меню).

### Done when
На 1440 и 360 сайдбар показывает 4 группы и 14 ссылок, `/ops` и `not in M1` не встречаются в DOM, все маршруты открываются, unit/e2e зелёные.

---

## UI-05 — Badge discipline + semantic colors (общие токены)

- **Зависимости:** UI-01. **Второй тикет** — даёт `StatusBadge`/`status.ts` и токены для UI-02/UI-03/UI-04/UI-06.
- **Файлы:** `src/styles.css`, `src/features/copilot/copilot.css`, `src/features/harness/harness.css`, новые `src/components/StatusBadge.tsx`, `src/components/status.ts` (+ unit-тесты рядом), точечно TSX-компоненты, отображающие статусы (Run summary, hunt review card/detail, hypotheses/reviews, reports, agents/sessions, feed); `src/features/harness/labels.ts` — только tone/label-хелперы.
- **Цель:** бейджи перестают быть цветным шумом; статус считывается по тексту и смыслу, код вторичен.

### Требования
1. В `:root` (styles.css) ввести семантические токены из спеки §3.1: поверхности, границы, текст, `--accent` (только CTA/active/focus), статусные пары neutral/info/wait/success/danger. Убрать фиолетовые градиенты/ореолы в панелях Copilot/review (нейтральный фон).
2. `StatusBadge` (`tone: neutral|info|wait|success|danger`) + `status.ts` с чистыми маппингами из спеки §3.2:
   - Run: RUNNING→Выполняется/info; WAITING_HUMAN (H1/H2/H3)→Ждёт ревью/wait, иначе Ждёт решения/wait; COMPLETED→Завершён/success; CANCELLED→Отменён/neutral; FAILED→Ошибка/danger; NO_GO→NO_GO/danger.
   - Hunt: PROPOSED→Предложена/neutral; IN_REVIEW→На ревью/wait; ACCEPTED→Принята к охоте/success; REJECTED→Отклонена/danger.
   - Copilot suggestion: APPLIED→Применено/success; DISCARDED/SUPERSEDED→neutral; PROPOSED→neutral/wait.
   - Gates: PASS/GO/ACCEPT success; FAIL/NO_GO/REJECT/ESCALATE danger; CONDITIONAL/NEEDS_CONTEXT/REQUEST_CHANGES/INCONCLUSIVE wait/neutral; SKIP neutral.
3. Один primary status badge на сущность (Run, карточка ревью, гипотеза, suggestion, агент/сессия). Второй статус — обычный текст. Человеческий статус первичен; код (`WAITING_HUMAN`, `PROPOSED`, `H1`, `PASS`…) остаётся в `textContent` профильного контейнера/`data-testid` как мелкий `status-code` (не цветной pill) — существующие `toContainText` не ломать.
4. Убрать практику «`.pill--unknown` = фиолетовый для всего»: старые классы допустимы как совместимая обёртка, но визуально маппятся на семантический tone; фиолетовый не означает неизвестность/ожидание.
5. Чипы/бейджи переносятся (`flex-wrap`), не сжимаются; длинная подпись не вылезает за контейнер (полный текст доступен через title/раскрытие). Цвет не единственный носитель смысла.
6. Контраст: текст ≥ 4.5:1, границы/иконки ≥ 3:1 на тёмном фоне; focus-visible; `prefers-reduced-motion: reduce` отключает переходы; минимальная высота интерактивных элементов ≥ 44px на мобильном.
7. Не менять данные/условия/статусы API; менять только отображение. `data-testid` и `data-*` сохранить.

### Проверки / evidence
- vitest: `status.ts` — полная матрица Run/Hunt/Copilot/Gates (человеческий label + tone + code); render-тест: один status badge на карточку; `StatusBadge` snapshot/ARIA.
- Grep/static (или unit-скан): в изменённых CSS нет новых hex вне `:root` (кроме допустимых прозрачностей); нет фиолетового в status-*.
- Playwright: существующие текстовые ассерты статусов проходят; smoke Run/Copilot/Review на 360/1440.
- Evidence: таблица статусов + скриншоты Run H1, Hunt review, Copilot suggestion, пустых/заполненных карточек.

### Вне scope
Новые статусы, изменения API-кодов, переписывание логики статусов, светлая тема.

### Done when
Токены и `StatusBadge`/`status.ts` внедрены; на ключевых экранах один основной badge; ожидание amber, успех green, ошибка red; фиолетовый только CTA/active/focus; контраст/фокус/reduced-motion проверены.

---

## UI-03 — Hide digests/UUID behind details; copy-on-click

- **Зависимости:** UI-05. **Третий тикет** — создаёт общие примитивы и применяет их везде, кроме Run и Copilot (их интеграция — в UI-02/UI-04).
- **Файлы:** новые `src/components/TechnicalDetails.tsx`, `src/components/CopyValue.tsx` (+ unit-тесты, CSS в styles.css); `HuntReviewQueuePage.tsx`, `HuntReviewDetail.tsx`, `HarnessReviewPanels.tsx`, `HarnessReportDraftPanel.tsx` (технические поля), `ReviewsPage.tsx`, `ReportsPage.tsx`/`features/products/*`, `OrganizationsPage.tsx`, `AgentsPage.tsx`, `AgentStudio*`, `SessionsPage.tsx`, `HuntHypothesisPage.tsx`/`HuntHypothesisCardView.tsx`, `MemoryPanel.tsx` — по необходимости; `HarnessTimeline.tsx`/`HarnessRunSummary` только в части передачи примитивов, если нужно для UI-02 (не дублировать).
- **Цель:** в основном потоке — человеческие названия и подписи; UUID/digest/idempotency/actor id скрыты, доступны по раскрытию и копируются в один клик.

### Требования
1. `TechnicalDetails`: `<details>` с `<summary>` («Технические детали», «Автор, ревьюер и digest», «Источники и digest»); закрыт по умолчанию; доступен с клавиатуры (Enter/Space), видимый focus-visible; внутри сохраняются нужные `data-testid` и полные значения. Не использовать `display:none` для содержимого так, чтобы его не читали тесты; нативный `<details>`.
2. `CopyValue`: компактное значение/кнопка копирования с полным значением; `type="button"`, `aria-label="Скопировать …"`; копирует полное значение через `navigator.clipboard.writeText`; fallback (textarea + `execCommand('copy')` или `setSelectionRange`) при недоступном clipboard; статус «Скопировано» через `role="status"`/`aria-live="polite"` на ~1.5–2 с; при ошибке «Не удалось скопировать»; без исключений в консоль; фокус не теряется.
3. **Hunt review origin:** видимая сводка «Источник: Run охоты · H1 · гипотеза» + ссылка `harness-origin-run-link`; `harness-origin-note` остаётся видимым; `harness-origin-author`, `harness-origin-reviewer`, artifact id/digest и текст с `self-review`/`403` — внутри закрытого `TechnicalDetails` (текст в DOM для `toContainText`). В основном потоке — «Автор не может ревьюировать свою гипотезу.»
4. **Reports:** вместо строк source-ref с UUID/digest в основном потоке — «Источники: отчёт · матч» (человеческие подписи) + `TechnicalDetails` с полными source refs; копирование для digest.
5. **Organizations:** UUID организации в шапке карточки не в основном потоке — в disclosure/CopyValue. **Hunt hypothesis:** `id/digest` из мета-строк — в disclosure. **Agents/Sessions/Agent Studio:** user/agent/output digest, definition id, run id — в disclosure; видимые подписи (имя, версия, статус, токены).
6. **Reviews (analysis):** digest в drawer — в `TechnicalDetails`; кнопка решения остаётся заметной.
7. Правило для всего UI: ни один полный UUID (36 символов) и ни один digest (≥ 32 hex) не виден в primary-потоке этих экранов до раскрытия. Короткие названия/«Ревизия 2» — можно.
8. Не менять API-запросы, данные и логику принятия решений; только обёртки/отображение.

### Проверки / evidence
- unit: `CopyValue` (clipboard успех, fallback, ошибка, aria-live, повторное копирование), `TechnicalDetails` (закрыт по умолчанию, открывается, summary/aria, содержимое в DOM).
- e2e/Playwright: на `/hunt-reviews` (выбранная карточка), `/reports`, `/sessions`, `/organizations`, `/hunt-hypotheses/:id` до раскрытия нет видимых полных UUID/digest; после открытия/копирования значения доступны; существующие проверки origin note (analystId/reviewerId/self-review|403) проходят после открытия disclosure (или `toContainText`).
- Скриншоты до/после Hunt review, Reports, Sessions, Organizations.

### Вне scope
Run summary/timeline и Copilot suggestion (интегрируются в UI-02/UI-04); удаление данных из DOM; изменение состава source refs.

### Done when
Примитивы работают с клавиатуры и мышью; на перечисленных экранах полные UUID/digest скрыты в disclosure, копирование даёт исходное значение и обратную связь; поведение/тесты не ослаблены.

---

## UI-02 — Run: primary status + next action; stages/artifacts collapsed

- **Зависимости:** UI-05, UI-03. **Четвёртый тикет.**
- **Файлы:** `src/pages/HuntRunPage.tsx`, `src/features/harness/HarnessTimeline.tsx`, `src/features/harness/labels.ts` (чистые label/tone/CTA-хелперы и тесты), `src/features/harness/harness.css`, presentation-части `HarnessReviewPanels.tsx`/`HarnessReportDraftPanel.tsx` (если входят в hit-list), unit `src/features/harness/*.test.tsx`, Playwright `e2e/m11-demo.spec.ts`, `e2e/m11-runtime.probe.spec.ts`, при необходимости `src/features/copilot/CopilotViews.test.tsx` (разметка Run).
- **Цель:** Run — рабочее место аналитика: что за отчёт, что происходит, что делать; стадии/гейты/артефакты — по запросу.

### Требования
1. **Шапка:** h1 «Run охоты»; убрать `M11 · Threat-Intelligence / …` из основного потока; заголовок run = название отчёта (или «Run без отчёта»); eyebrow — короткий, без harness-жаргона.
2. **Статус:** один `StatusBadge` из UI-05 (WAITING_HUMAN на H1/H2/H3 → «Ждёт ревью», amber; RUNNING → «Выполняется»; COMPLETED → «Завершён»; CANCELLED → «Отменён»; FAILED → «Ошибка»; NO_GO → NO_GO). Внутри/рядом `harness-run-status` содержит и человеческий статус, и код (напр. `Ждёт ревью` + `WAITING_HUMAN`) — e2e на код проходят. `harness-run-stage` = `H1 · Ревью гипотез` (код + человеческая подпись), для DONE — `DONE · Готово`. Убрать дублирующий жёлтый `harness-human-banner`; одна строка «Что дальше» под статусом.
3. **Один primary CTA на состояние** (таблица §5.4 спеки):
   - WAITING_HUMAN (H1/H2/H3): primary — `harness-open-review` («Перейти к ревью» → `/hunt-reviews`); `harness-advance-run` не показывать primary (скрыть или secondary disabled); «Отменить run» — secondary/danger-text, `harness-cancel-run` остаётся; «Спросить Copilot» — secondary/ghost.
   - RUNNING S0–S4/S7: primary — `harness-advance-run` с понятным глаголом («Зафиксировать контекст», «Следующий этап», «Сформировать черновик отчёта»); отмена и Copilot — secondary; disabled primary не выглядит активным.
   - S6 RUNNING: primary — submit в `HarnessOutcomeForm`; `harness-advance-run` не второй primary.
   - COMPLETED/CANCELLED/FAILED/NO_GO: primary нет; Copilot secondary; отмена скрыта/disabled.
   - Кнопка «Спросить Copilot» остаётся с `CopilotEntryButton` и context HARNESS_RUN.
4. **Сводка:** название отчёта, короткая строка «Этап … · Бюджет: этапов 5/20 · инструментов 13/60» (человеческие подписи; точные числа из данных). Trigger/report UUID/rev UUID/idempotency key/raw budget — в `TechnicalDetails` «Технические детали» с `CopyValue`. Никакого UUID в h2 и мета-сетке по умолчанию.
5. **Детали:** всё `HarnessTimeline` (стадии/гейты/артефакты/события) — внутри закрытого `<details data-testid="harness-details">` с summary «Детали выполнения · N этапов · M артефактов». Внутри:
   - стадии — компактный вертикальный stepper/rail, не 10 разноцветных плиток; текущая/пройденные/ожидающие различимы текстом и формой; сохранить `harness-stage-item[data-stage][data-state]`; H-гейты визуально отделены от S-стадий;
   - гейты — простые строки/чипы с `G0 PASS` и т.п. (не фиолетовые unknown);
   - артефакты — название, одна строка сути, статус; `id`/`digest` — внутри вложенного `TechnicalDetails`; `harness-artifact-item[data-artifact-type]` сохранить;
   - события — свёрнуты (вложенный `<details>` или отдельный disclosure), сохранить `harness-event-item`.
6. **Список run’ов:** элемент = название отчёта + «Ждёт ревью · H1 · Ревью гипотез» (человеческий статус + стадия); короткий id — в `title`/внутри disclosure; активный — нейтральная рамка/полоса, не фиолетовая заливка. Пустой список — UI-06-совместимый компактный вид.
7. **Термины:** `harness-terminology` перенести в закрытый `<details>` («Термины и правила») в шапке/боковой зоне; сохранить фразы «аналитическая гипотеза», «хант-гипотеза», «Принята к охоте», `ACCEPTED` в DOM. Никакого жёлтого/фиолетового баннера терминов на первом экране.
8. **Уведомления/ошибки:** одна строка notice/error под статусом; не дублировать сообщение об успехе и статус.
9. **S0-пины:** если блок S0 остаётся отдельно, его технические ID/digest — в disclosure; не выводить profile/inventory/report digest в основной поток.
10. **H2/H3-панели** (в пределах presentation): те же принципы — один основной статус, технические ID в disclosure; ссылки/кнопки/логика решений без изменений.
11. **Адаптация e2e:** в `m11-demo`/`m11-runtime.probe` перед проверкой видимости `harness-stage-item`/`harness-gate-item`/`harness-artifact-item` открывать `harness-details` (например `page.getByTestId("harness-details").locator("summary").click()`); `harness-terminology` проверять после открытия его details или по textContent; не удалять ни один шаг, SQL/audit-проверки и проверки H1/H2/H3.
12. **Новые проверки:** unit на `runPrimaryStatus`/`runPrimaryAction` (WAITING_HUMAN H1/H2/H3, RUNNING на S0/S1/S4/S7, S6, COMPLETED, CANCELLED, FAILED, NO_GO); Playwright: до открытия `harness-details` `harness-timeline` не виден; полный UUID/digest не виден в summary; `WAITING_HUMAN` текст содержит «Ждёт ревью» и код; на каждом состоянии ровно одна видимая `.primary` (или ноль для терминальных).

### Проверки / evidence
- vitest: хелперы статуса/CTA; обновлённые unit Run (если есть).
- Playwright: `m11-demo.spec.ts`, `m11-runtime.probe.spec.ts` — все шаги; `m12-copilot.spec.ts` (точка входа HARNESS_RUN) — без регрессии; 360px.
- Скриншоты Run H1 (1440×900 и 360) до/после; фрагмент открытых деталей.

### Вне scope
Изменение harness-логики, API, переходов стадий, гейтов, состава артефактов, добавление новых CTA-действий.

### Done when
На Run при `WAITING_HUMAN · H1` первый экран показывает отчёт, «Ждёт ревью» + `WAITING_HUMAN`, `H1 · Ревью гипотез`, одну primary «Перейти к ревью», вторичную отмену; детали и термины закрыты; все прежние Run-сценарии и SQL/audit проверки зелёные.

---

## UI-04 — Copilot: compact replies, collapse tool/generator noise

- **Зависимости:** UI-05, UI-03. **Пятый тикет.**
- **Файлы:** `src/pages/CopilotPage.tsx`, `src/features/copilot/CopilotThread.tsx`, `CopilotSuggestionCard.tsx`, `CopilotComposer.tsx`, `CopilotSessionList.tsx`, `copilot.css`, `CopilotViews.test.tsx`, `e2e/m12-copilot.spec.ts`.
- **Цель:** диалог читается как ответы ассистента, а не как лог генератора; предложение — компактная карточка решения.

### Требования
1. **Шапка:** h1 «Copilot»; короткий подзаголовок «Детерминированный ассистент по данным CyberJab. Без облачной LLM.» Убрать `M12 · AI Analyst Copilot` и два pill’а (`детерминированно`, `0 LLM`) из основного потока; при необходимости — sr-only/`title` или один нейтральный chip «без LLM». (Обновить unit-ожидания, если они проверяют старые pill’ы.)
2. **Тред:** eyebrow «Диалог» (без «детерминированный роутер»); H2 — название сессии; `copilot-context-chip` — один нейтральный chip; `copilot-retention-hint` — коротко («180 дней · до 23.07.2027»), можно в `title`/details; кнопки «В архив»/«Обновить» — secondary/ghost, не спорить с primary.
3. **Компактные ответы:** для assistant-сообщения длиннее ~280 символов или 4 строк по умолчанию показывать сжатый вид (1–2 абзаца/первая смысловая часть, CSS line-clamp или обрезка по предложению) + кнопку-ссылку «Показать полностью» (`aria-expanded`, `data-testid="copilot-message-toggle"`); по клику раскрывается **полный исходный текст без изменений**; короткие сообщения целиком. Текст из API не переписывать; новых запросов нет. Юзер-сообщения не сворачивать. В свёрнутом виде в `copilot-message` остаётся начало ответа (для e2e `/relevance/i`), полный текст в DOM (скрыт CSS/атрибутом) или появляется после раскрытия — тесты обновить только на клик, не на ослабление.
4. **Автор/генератор:** компактно: «M12 Generator · Генератор гипотез» + `v1` мелким muted внутри `copilot-msg-author` (сохранить все три текста для m12 e2e); без цветных pill’ов и повторяющегося акцента; время — muted.
5. **Tool calls:** один `<details data-testid="copilot-tool-calls">` с summary «Инструменты · 1»; `copilot-tool-call` внутри: имя инструмента, вердикт текстом (`ALLOW`), длительность; класс/вердикт-пилюли заменить на нейтральный текст; digest args/result — во вложенном disclosure/`title`; сохранить в DOM `explain_relevance`, `ALLOW`, `duration` (m12).
6. **Suggestion (два слоя):**
   - слой 1: человеческий тип («Гипотеза охоты H1», «План охоты», «Черновик AQL»…), короткая суть/заголовок (в видимой части — «PowerShell» для HUNT_HYPOTHESIS), один `StatusBadge`, primary «Применить» (когда `availableActions` позволяет), secondary/ghost «Отклонить»; после применения — `copilot-suggestion-result` («Применено …» + ссылка в очередь), без Apply;
   - слой 2: `<details>` «Детали предложения» (поля, AQL, таблица, статическая проверка); digest — внутри `details` (сохранить `copilot-suggestion-digest` в DOM; unit-тест `html` содержит его);
   - сохранить `data-testid="copilot-suggestion"`, `data-target-kind`, `data-status`, `copilot-apply`, `copilot-discard`, `copilot-suggestion-result`; если `availableActions` не включает apply — кнопки нет; discard-состояние и SUPERSEDED без изменений;
   - на экране с предложением primary в карточке — «Применить»; «Отправить» в композере не должен быть второй фиолетовой primary (сделать standard/secondary, когда карточка активна).
7. **Композер:** placeholder «Спросите Copilot…»; helper-стена «Что умеет» → одна строка или `<details>` «Возможности» с 3–5 короткими чипами; сохранить `copilot-input`, `copilot-agent-select`, `copilot-send`, счётчик `0 / 4000`, селектор агентов.
8. **Сессии:** элемент списка = название (например, «Отчёт: M12 H-06…»), тип/дата/число сообщений; digest убрать из основной строки (в `title`/details); фильтры «Все/Открытые/Архив» компактные; «Новый диалог» secondary; активная сессия — нейтральная рамка/полоса.
9. **Empty state:** компактный (UI-06), заголовок + одна строка + 3–4 чипа возможностей вместо стены.
10. **Адаптация e2e/unit:** обновить ожидания шапки/раскрытия; сохранить все проверки m12: 4 сообщения, relevance, tool-calls `explain_relevance`/`ALLOW`, author `M12 Generator`/`Генератор гипотез`/`v1`, suggestion `data-target-kind`/`data-status`, Apply→APPLIED→«Применено»+ссылка, reviewer isolation, 422 secret (DOM/сообщения), session filters/archive, same-origin network, 360px.
11. **Новые unit-тесты:** длинный ответ сворачивается и раскрывается до полного текста; короткий — без toggle; tool-calls summary и digest в details; suggestion summary/details/digest; сессия без digest в видимой строке.

### Проверки / evidence
- vitest: `CopilotViews.test.tsx` + новые тесты; `pnpm --dir apps/analyst-web test`.
- Playwright: `e2e/m12-copilot.spec.ts` (полностью; при необходимости первым шагом открыть/раскрыть нужные details), 360px; проверить, что сеть только same-origin `/copilot/*`.
- Скриншоты Copilot session+suggestion (1440 и 360) до/после.

### Вне scope
Бэкенд-тексты и роутер, новые интенты, изменение `Apply/Discard`, 422, сессий, API, истории. Не менять порядок сообщений и счётчики.

### Done when
На 1440×900 сессия с ответом и suggestion читается компактно: видны суть/статус/«Применить», длинный текст и техника раскрываются по запросу; все S1–S7 проверки Copilot и DOM/network hygiene зелёные.

---

## UI-06 — Empty states: short chips, not walls of text

- **Зависимости:** UI-02, UI-04 (чтобы не конфликтовать по текстам в тех же файлах); **последний тикет.**
- **Файлы:** `src/components/states.tsx` (+ unit-тесты), `src/styles.css`, вызовы `EmptyState` в `CopilotPage`/`CopilotThread`, `HuntRunPage`, `HuntReviewQueuePage`, `ReviewsPage`, `ReportsPage`, `Hypotheses`/`HypothesisPanel`, `FeedTriagePanel`, `AgentsPage`, `AgentStudioPanel`, `SessionsPage`, онбординг/hunt-очереди (где пустые состояния), соответствующие unit/Playwright-ожидания.
- **Цель:** пустой экран объясняет следующий шаг за 2 секунды, а не читается как документация.

### Требования
1. `EmptyState` API: `title`, `hint` (≤120 символов, одна строка/короткое предложение), опциональные `chips?: readonly string[]` (2–4 коротких чипа, **не кнопки**, перенос строк), опциональный один `action` (ссылка/кнопка, не больше одной). Компактная вёрстка: без огромной пустоты, ширина ≤560px, визуально спокойный блок; заголовок читается, hint muted, чипы нейтральные, переносятся.
2. Переписать пустые состояния hit-list (смысл из спеки §4.6, можно чуть отшлифовать, лимиты сохранить):
   - Copilot без сессии: «Начните диалог» + «Опишите вопрос или откройте объект и нажмите „Спросить Copilot“.» + чипы `relevance`, `поля`, `AQL`, `гипотеза`.
   - Run без запусков: «Запусков пока нет» + короткий шаг + чипы `выберите отчёт`, `запустите run`, `ревью H1`.
   - Hunt review пусто / Analysis review пусто / Reports пусто / Hypotheses / Feed / Agents / Agent Studio / Sessions / Onboarding — один заголовок + одна строка + 1–3 чипа (где уместно) или одна ссылка.
3. Убрать длинные абзацы-подсказки, дублирующие заголовок, стены «Что умеет» (в Copilot — в UI-04), повторение длинных вводных в пустом состоянии; коды/жаргон — только если без них нельзя (и вторично).
4. Все существующие `data-testid` пустых состояний и списков сохранить (`copilot-empty`, `hunt-review-empty`, `harness-run-list` и др.).
5. Обновить unit/Playwright, которые проверяли старые длинные тексты: новые ожидания — заголовок/строка/чипы/наличие testid; не удалять проверки поведения.
6. Новые unit-тесты: `EmptyState` рендерит title/hint/chips/action; hint-лимит в фикстурах; чипы не кликабельны (нет button/role=button); 360px без overflow.

### Проверки / evidence
- vitest: `states`/`EmptyState` + затронутые страницы.
- Playwright: существующие сценарии с пустыми состояниями (m11-demo run-empty, m12-copilot пустой/новая сессия, очереди) + 360px.
- Скриншоты пустых состояний Run, Copilot, Hunt review, Reports (1440 и 360) до/после.

### Вне scope
Новые иллюстрации/иконки-эмодзи, маркетинговые тексты, изменение логики загрузки/ошибок.

### Done when
Все пустые состояния hit-list экранов — заголовок + одна строка + 2–4 коротких чипа (или одна ссылка); стен текста нет; unit/Playwright зелёные.

---

## Передача после реализации

1. **Engineer** коммитит каждый тикет в `ui-pass`, пушит `origin/ui-pass`, прикладывает evidence (vitest/build/Playwright, скриншоты до/после) и отчёт с SHA коммитов.
2. **Reviewer** (`cc73495e-…`): только UX/regression — проверить принципы UI-pass, отсутствие «переписывания harness», сохранение test-id/поведения, контраст/фокус/мобильную ширину; P0/P1/P2=0 → PASS; evidence в `docs/evidence/UI-pass-review.md`.
3. **Verifier** (`38a7b193-…`): smoke тех же Copilot/Run S-сценариев (см. `UI-pass-spec.md` §8), подтвердить неизменность API-путей/ответов; P0/P1/P2=0 → READY; evidence в `docs/evidence/UI-pass-verify.md`.
4. **Chief of Staff**: собрать итог владельцу; merge `ui-pass` → `main` только отдельным письменным GO; деплой/релиз — отдельным GO.
