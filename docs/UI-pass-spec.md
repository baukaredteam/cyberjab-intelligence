# UI-pass — CyberJab Analyst Web: спецификация презентации и IA

- **Статус:** DRAFT · grill завершён · ожидает письменного GO владельца на тикеты и реализацию
- **Дата:** 2026-12-26
- **База:** `main @ 2c2edf5` (M13 CTI Loop Closure), фронтенд `apps/analyst-web`
- **Тип работы:** UI/UX-pass без новой функциональности; не M13-продукт, не D-02/D-03
- **Владелец:** владелец продукта (GO на тикеты после этого документа)
- **Исполнение (после GO):** Architect — `/to-tickets`; Engineer — реализация; Reviewer — UX/regression review; Verifier — smoke тех же Copilot/Run S-сценариев
- **Основание:** `UI-pass-grill.md`, `design-taste-frontend` 2.5.1, `ui-ux-pro-max` (`quick-reference.md`, `pro-rules.md`), `grill-with-docs`

---

## 1. Цель и не-цели

### Цель

Убрать из интерфейса аналитика/хантера ощущение инженерной консоли и «нейрослопа»: вернуть на первый план **что произошло, что это значит и что мне сделать дальше**. Сделать это только презентацией, информационной архитектурой и progressive disclosure.

Пользователь должен за первый экран каждого рабочего места понимать:
1. **Где я и с каким объектом работаю** (человеческое название, не UUID).
2. **Что сейчас происходит** (один человеческий статус, машиночитаемый код — рядом вторично).
3. **Что мне сделать дальше** (одно primary-действие или явное «ничего не требуется»).
4. **Где технические доказательства** (свёрнуто, раскрывается по запросу, копируется по клику).

### Не-цели / границы

- Не менять **логику гейтов, статусы, переходы и права**: H1/H2/H3, `advance`, `outcome`, `H3 ACCEPT → HUNT_REPORT`, self-review `403`, `409` на повтор, `Apply≠approve`.
- Не менять **tenant-scope, RBAC, очереди** `/reviews` и `/hunt-reviews`, их API, ответы и SQL.
- Не менять **детерминированный Copilot**: роутер, сессии, `Apply/Discard`, `APPLIED`/`DISCARDED`, 422 на секреты, изоляцию сессий.
- Не менять `backend/`, `contracts/`, миграции, seeds, API-контракты, worker/run логику.
- Не реализовывать **D-02/D-03** («Обзор работы» `/ops`, Operator Console); в UI-pass только скрыть отключённый пункт меню.
- Не подключать OIDC, Vault, LLM, QRadar/Threadlinqs, SIEM-execute; staging PARKED — всё в dev, как сейчас.
- Не редизайнить весь продукт; не менять светлую/тёмную тему; не добавлять новые фичи, фильтры, аналитику, «умные» подсказки или новые запросы к API.

---

## 2. Принципы UI-pass (обязательны для всех тикетов)

| # | Принцип | Как проверяется |
|---|---|---|
| P1 | **Один экран — один главный ответ.** Сначала название объекта, статус и следующее действие; доказательства — ниже или в disclosure. | На первом экране Run/Copilot/Review видно название, 1 primary status, 1 primary CTA без скролла при 1440×900. |
| P2 | **Одно primary-действие на состояние view.** Только один `.primary`/фиолетовая заливка в пределах рабочего места. Недоступное действие не выглядит главным. | Визуальный подсчёт primary-кнопок на Run, Copilot, очередях ревью, пустых состояниях; `WAITING_HUMAN`: primary = «Перейти к ревью». |
| P3 | **Сначала человек, потом код.** Русский статус первичен; `WAITING_HUMAN`, `S0…S7`, `H1…H3`, `G0…G5`, `PROPOSED`, `TENANT`, `idempotency` — вторичны (мелкий код рядом или в `<details>`). | Все статусы на экране читаются без знания кодов; тесты `toContainText("WAITING_HUMAN")` продолжают проходить. |
| P4 | **Прогрессивное раскрытие.** Стадии/гейты/артефакты/события, UUID, digest, idempotency key, author/reviewer ID, полные ответы генератора и поля предложения — в закрытых `<details>`/поповерах. | В primary-потоке Run, Copilot, Hunt review нет полных UUID/digest/idempotency key; `<details>` доступны с клавиатуры. |
| P5 | **Дисциплина бейджей.** У сущности один основной статус; остальное — обычный текст/чипы без цветной заливки. Цвет — семантический, не декоративный. | Не более одного primary status badge на карточку/строку; фиолетовый не используется для «неизвестно/ожидания». |
| P6 | **Меньше purple-noise и больше воздуха.** Тёмная тема остаётся; убираются фиолетовые градиенты/свечения на панелях, лишние pill’ы, рамки и дублирующие подписи. | Визуальный smoke 1440/1024/390: акцент только на CTA, активном пункте, фокусе, ссылках. |
| P7 | **Короткий пустой экран.** Empty state = заголовок + одно короткое предложение + 2–4 коротких чипа-подсказки (или одна ссылка). Без абзацев-стен. | Текст пустого состояния ≤ 2 строк; hint ≤ 120 символов; нет повторного вводного абзаца. |
| P8 | **Доступность и адаптивность как часть Definition of Done.** Контраст текста ≥ 4.5:1, границ/иконок ≥ 3:1; фокус видим; навигация с клавиатуры; `prefers-reduced-motion`; нет горизонтального скролла на 360/390 px; тач-цели ≥ 44 px на мобильном. | Ручной проход клавиатурой + автоматические width-проверки 360/720/768/1024/1440; скриншоты до/после. |

### Правила из скиллов, которые нельзя нарушить

- **design-taste-frontend:** продуктовый UI должен показывать реальный продукт, а не абстрактный дашборд; никаких декоративных эффектов ради эффекта; ритм и равные края; заголовки и CTA ясные; текст без «AI-slop»-воды.
- **ui-ux-pro-max:** `progressive-disclosure`, `visual-hierarchy`, `compact-label-overflow`, `chip-collection-reflow`, `empty-data-state`, `color-guidance`, `map-not-color-alone`, `loading-states`, contrast/focus/reduced-motion. Бейджи и чипы переносятся, а не сжимаются; обрезание значения раскрывается через `<details>`/tooltip; ошибки и пустые состояния — по месту, без общих полотен.
- **grill-with-docs:** выводы и ограничения из `UI-pass-grill.md`; не менять инварианты, перечисленные в §5.

---

## 3. Визуальная система: токены, статусы, бейджи

### 3.1 Семантические токены

В `styles.css` (и только в трёх существующих CSS-файлах) вводятся семантические CSS-переменные; захардкоженные hex в изменяемых компонентах заменяются токенами. Ориентир (точные значения может подобрать Engineer, но оттенки и роли фиксированы):

```css
:root {
  --surface-base: #12141a;   /* фон приложения */
  --surface-panel: #181b22;  /* панели/карточки */
  --surface-raised: #1f232d;
  --border-subtle: #2a2f3a;
  --border-strong: #3a4050;
  --text-primary: #eef0f5;
  --text-secondary: #aeb4c4;
  --text-muted: #7d8598;     /* только для вспомогательного текста, контраст проверить */

  --accent: #7c5cff;         /* ТОЛЬКО primary CTA, active nav, focus */
  --status-neutral-bg: #2a2f3a;
  --status-neutral-fg: #c7ccda;
  --status-info-bg: #1d2b3f;
  --status-info-fg: #9bc4ff;
  --status-wait-bg: #33281a; /* ожидание человека/ревью */
  --status-wait-fg: #f0c27a;
  --status-success-bg: #1c2e28;
  --status-success-fg: #8fe0c1;
  --status-danger-bg: #3a2024;
  --status-danger-fg: #ff9aa4;
  --focus-ring: #9b85ff;
}
```

Требования:
- Фиолетовый `--accent` — только primary CTA, активный nav-индикатор, focus-ring и ссылки-акценты. Не использовать фиолетовый как фон ожидания/неизвестности.
- Градиенты и большие цветные ореолы в панелях Copilot/Review убрать или свести к едва заметному нейтральному фону.
- Все интерактивные элементы имеют `:hover`, `:focus-visible`, `:active`, `:disabled`; фокус не удаляется.
- `@media (prefers-reduced-motion: reduce)` отключает/минимизирует переходы (≤ 0.01ms или `none`).
- Мобильная ширина: тач-цели ≥ 44×44 px; на десктопе допустимо 36–40 px, если элемент не является основной кнопкой.

### 3.2 Модель статуса

Один визуальный примитив `StatusBadge` (или эквивалент) с `tone: neutral | info | wait | success | danger` и текстом. Обязательно:
- человеческий статус — основной текст;
- машиночитаемый код — **не внутри цветного pill**, а рядом/внутри контейнера как `span.status-code` (мелкий mono, `text-muted`) или в `<details>`; для e2e-стабильности код остаётся в `textContent` соответствующего `data-testid`;
- цвет не единственный носитель: текст + (опционально) точка/иконка, форма не обязательна.

| Домен | Код | Человеческий статус | Tone |
|---|---|---|---|
| Run | `RUNNING` | Выполняется | info |
| Run | `WAITING_HUMAN` (H1/H2/H3) | Ждёт ревью | wait (amber) |
| Run | `WAITING_HUMAN` (вне H-стадий) | Ждёт решения | wait |
| Run | `COMPLETED` | Завершён | success |
| Run | `CANCELLED` | Отменён | neutral/muted |
| Run | `FAILED` | Ошибка | danger |
| Run | `NO_GO` | NO-GO | danger |
| Стадия Run | `S0...S7`, `H1...H3`, `DONE` | `STAGE_LABELS` + код (напр. `H1 · Ревью гипотез`) | нейтральный текст, не badge |
| Хант-гипотеза | `PROPOSED` | Предложена | neutral |
| Хант-гипотеза | `IN_REVIEW` | На ревью | wait |
| Хант-гипотеза | `ACCEPTED` | Принята к охоте | success |
| Хант-гипотеза | `REJECTED` | Отклонена | danger |
| Copilot suggestion | `PROPOSED` | Предложение | neutral/wait |
| Copilot suggestion | `APPLIED` | Применено | success |
| Copilot suggestion | `DISCARDED` | Отклонено | neutral/muted |
| Copilot suggestion | `SUPERSEDED` | Заменено | neutral/muted |
| Гейты (внутри деталей) | `PASS`/`GO`/`ACCEPT` | PASS / GO / ACCEPT | success |
| Гейты | `FAIL`/`NO_GO`/`REJECT`/`ESCALATE` | без изменений | danger |
| Гейты | `CONDITIONAL`/`NEEDS_CONTEXT`/`REQUEST_CHANGES`/`INCONCLUSIVE` | без изменений | wait/neutral |
| Гейты | `SKIP` | SKIP | neutral |
| Доставка/фидбэк | `TRIAGED · Полезно`, `DRAFT`, `HUMAN_RECORDED` | человеческие подписи + код вторично | success / wait / neutral |

Правила:
- **1 primary status badge на сущность:** Run — один badge в шапке; карточка ревью — один badge; гипотеза — один; предложение Copilot — один; сессия/агент — один. Второй статус (например, «H1») — текст, не badge.
- **Совместимость:** существующие классы/пилюли можно оставить как обёртку, но визуально они должны маппиться на семантические тона; тесты, проверяющие `toContainText` кодов, не ломаются.
- Новый маппинг — чистая функция в `src/components/status.ts` (или рядом с `StatusBadge`), без обращения к API. Бэкенд-коды не переименовываются.

### 3.3 Технические детали и копирование

Новые презентационные примитивы в `src/components/`:
- `TechnicalDetails` — `<details class="tech-details">` с `<summary>` («Технические детали», «ID и digest», «Автор и ревьюер»); закрыт по умолчанию; доступен с клавиатуры; внутри — текущие `data-testid` и полные значения.
- `CopyValue` — компактное отображаемое значение (короткий ID/подпись) + кнопка копирования (или клик по значению), `aria-label="Скопировать <что>"`; копирует полное значение через `navigator.clipboard.writeText` с fallback; обратная связь «Скопировано» (role=status/aria-live) на 1.5–2 с; при ошибке — «Не удалось скопировать»; без исключений в консоль.
- В основном потоке не показывать полные UUID, digest, idempotency key, sourceRefs. Допустимы человеческие подписи: «Отчёт M12 H-06…», «Ревизия 2», «Источник: отчёт + матч». Полные значения — только в `TechnicalDetails`/`CopyValue`.

**Правило видимости:** «скрыто» = не видно в primary-потоке без раскрытия. Элементы остаются в DOM (внутри `<details>` или с `hidden`/sr-only только там, где это нужно для тестов). Запрещено удалять существующие `data-testid` и `data-*`-контракты, перечисленные в §5.

---

## 4. Информационная архитектура и hit-list экранов

### 4.1 Сайдбар (UI-01)

14 активных маршрутов в четырёх смысловых группах; «Обзор работы» (`/ops`, disabled, `not in M1`) **не рендерится в DOM**.

| Группа | Пункт | Маршрут |
|---|---|---|
| Работа | Copilot | `/copilot` |
| Работа | Разведка | `/intelligence` |
| Работа | Лента фидов | `/feed` |
| Расследование | Гипотезы | `/hypotheses` |
| Расследование | Ревью анализа | `/reviews` |
| Расследование | Гипотезы охоты | `/hunt-hypotheses` |
| Расследование | Ревью охоты | `/hunt-reviews` |
| Расследование | Run охоты | `/run` |
| Клиенты | Организации | `/organizations` |
| Клиенты | Онбординг логов | `/onboarding` |
| Клиенты | Отчёты | `/reports` |
| Агенты | Agent Studio | `/agents` |
| Агенты | Агенты | `/agents-registry` |
| Агенты | Сессии | `/sessions` |

Требования:
- Групповые подписи — мелкий uppercase muted, не кликабельны; между группами — воздух/разделитель.
- Активный пункт: фон `--surface-raised` + 3px акцентная полоска слева/бордер; без фиолетовой заливки всей строки.
- Маршруты не меняются; URL прямые остаются рабочими; `/work` и остальные скрытые маршруты не добавляются в меню.
- Без счётчиков и бейджей на пунктах, пока нет реального UX-повода (не выдумывать).
- `aria-label="Основная навигация"` сохранить; группы — `<section aria-labelledby>` или `<ul>` с подписями; на мобильной ширине — перенос/скролл без горизонтального overflow.

### 4.2 Hit-list экранов

| Экран | Текущая проблема | Тикеты | Целевое состояние |
|---|---|---|---|
| Sidebar (все экраны) | 15 плоских пунктов, disabled `not in M1`, неясные «На ревью»/«Хант: ревью» | UI-01 | 4 группы, 14 ссылок, без `/ops`; понятные названия |
| Run (`/run?run=…`) | Термины, UUID, 3+ действия, 10 плиток + гейты + артефакты сразу | UI-02, UI-03, UI-05, UI-06 | Заголовок = отчёт; один статус «Ждёт ревью · H1»; primary «Перейти к ревью»; детали свёрнуты; UUID в disclosure |
| Run: H2/H3-панели, outcome form, report draft | Наследуют badge soup и шум | UI-05, UI-03 (точечно) | Семантические статусы, без изменения логики; технические поля — в disclosure |
| Copilot (`/copilot`, `/copilot/:id`) | M12/0 LLM/роутер-пилюли, длинные ответы, карточка-простыня, стена «Что умеет» | UI-04, UI-03, UI-05, UI-06 | Чистая шапка, компактный ответ + «Показать полностью», suggestion в 2 слоя, tool/generator noise свёрнут |
| Hunt review (`/hunt-reviews`) | Вводный абзац, code/UUID origin-блок, badge soup, решение внизу | UI-03, UI-05, UI-06 | Короткая подсказка, origin-summary + disclosure, один primary статус, решение заметнее |
| Hunt hypothesis card (`/hunt-hypotheses/:id`) | Полные id/digest в мета-строках, много mono-кода | UI-03, UI-05 | Человеческие метаданные; id/digest в «Технические детали» |
| Analysis review (`/reviews`) | Пустое состояние-абзац; технический digest в drawer | UI-03, UI-05, UI-06 | Короткий empty state; digest в disclosure; статусные тона |
| Reports (`/reports`) | Source refs с UUID/digest в основном потоке, badge soup | UI-03, UI-05, UI-06 | «Источники: отчёт · матч» + disclosure; один статус на карточку; копирование |
| Hypotheses (`/hypotheses`), Feed (`/feed`) | Длинные вводные, badge noise | UI-05, UI-06 | Короткий lead, один badge, семантика |
| Organizations (`/organizations`) | UUID в шапке карточки, обилие mono | UI-03 (UUID в disclosure/copy) | UUID скрыт/копируется; читаемая сводка |
| Onboarding (`/onboarding`), Agent Studio, Агенты, Сессии | Badge/mono-шум, digest/ID, пустые состояния | UI-03, UI-05, UI-06 | Семантические статусы, ID/digest в disclosure, компактные empty states |

### 4.3 Run — целевой первый экран (UI-02)

Сверху вниз, без обязательного скролла при 1440×900:
1. **H1 / название:** «Run охоты» (мелкий eyebrow можно оставить как «Run охоты», но без `M11 · Threat-Intelligence / Harness`). Primary heading run = **название отчёта** (или «Run без отчёта»), не UUID.
2. **Статус-строка:** один `StatusBadge` (напр. «Ждёт ревью» amber) + `data-testid="harness-run-status"` с кодом `WAITING_HUMAN`; рядом `data-testid="harness-run-stage"` = «H1 · Ревью гипотез» (код H1 + человеческая подпись). Никаких дублирующих жёлтых баннеров и пилюль.
3. **Primary CTA (один):**
   - `WAITING_HUMAN` (H1/H2/H3): ссылка-кнопка `data-testid="harness-open-review"` → `/hunt-reviews` с текстом «Перейти к ревью» — **primary**.
   - `RUNNING` на S0–S4/S7: кнопка `data-testid="harness-advance-run"` — **primary**; «Отменить run» — secondary/danger-text (кнопка остаётся доступной, `data-testid="harness-cancel-run"`); «Спросить Copilot» — ghost/secondary.
   - S6 RUNNING: primary — submit в форме итогов; `harness-advance-run` не должен быть вторым primary (disabled secondary или скрыт).
   - Завершённые (`COMPLETED`, `CANCELLED`, `FAILED`, `NO_GO`): primary нет; «Спросить Copilot» — secondary; отмена скрыта/неактивна.
4. **Короткая суть:** отчёт (название), этап/что ждёт, бюджет в человеческом виде («Этапов: 5 из 20 · инструментов: 13 из 60») — без idempotency key. Технические поля (trigger, report UUID, revision UUID, idempotency key, полный бюджет/лимиты) — в `TechnicalDetails` «Технические детали».
5. **«Детали выполнения»** — `<details data-testid="harness-details">` (или обёртка вокруг `harness-timeline`), **закрыт по умолчанию**. Summary: «Детали выполнения · 5 этапов · 7 артефактов» (числа из данных). Внутри — существующий `harness-timeline`: стадии/гейты (вертикальный/компактный stepper, без 10 разноцветных плиток), артефакты (название + статус + короткая суть; id/digest в `TechnicalDetails`), события (свёрнуты по умолчанию). В закрытом состоянии ни один `harness-stage-item`/`harness-gate-item` не виден, но присутствует в DOM.
6. **Список Run’ов слева:** элемент = название отчёта, человеческий статус + стадия («Ждёт ревью · H1 · Ревью гипотез»), без `shortId` в основной строке (короткий id — в `title`/details). Активный run — аккуратная рамка/полоса, не фиолетовая заливка.
7. **Термины:** строку `harness-terminology` перенести в `<details>` с summary «Термины» (или в правый help-блок), сохранив в тексте фразы «аналитическая гипотеза», «хант-гипотеза», «Принята к охоте» и `ACCEPTED` (нужны e2e). В основном потоке никакого жёлтого/фиолетового баннера терминов.
8. **Ошибки/уведомления:** одна строка `notice`/`error-banner` под статусом; без стены кодов.

### 4.4 Очереди ревью (UI-03, UI-05, UI-06)

- **`/reviews`** — «Ревью анализа» (analysis.hypotheses): заголовок «Ревью анализа», короткая подсказка в одну строку; пустое состояние «Очередь пуста» + короткий чип «Ждёт решения ревьюера». В drawer — формулировка/обоснование; digest — в `TechnicalDetails` с копированием. Кнопки решения — один primary «Утвердить» (доступен только после комментария).
- **`/hunt-reviews`** — «Ревью охоты»: заголовок «Ревью охоты», короткая подсказка (1–2 строки). Вкладки: «Гипотезы · H1», «Итоги охоты · H2», «Отчёт · H3» (коды оставить, но без лишних badge-обёрток). В левой очереди карточка: техника, человеческий статус, одна строка сути; без `PROPOSED / IN_REVIEW` в заголовке.
- **Origin-блок H1:** видимая строка-сводка: «Источник: Run охоты · H1 · гипотеза» + ссылка на run (`data-testid="harness-origin-run-link"`). Всё техническое (artifact id, digest, author id, reviewer id) — в `TechnicalDetails` «Автор, ревьюер и digest»; там же оставить фразу про self-review/403 для тестов. В основном потоке — человеческая фраза «Автор не может ревьюировать свою гипотезу».
- **Один primary status** на карточку/выбранную деталь; не дублировать статус в pill, подписи и заголовке.
- **Primary action:** «Принять» (или «Принять к охоте» в H1) — primary, если доступно; «На доработку»/«Отклонить» — secondary/danger-text. Сохранить `data-testid` (`hunt-review-accept`, `hunt-review-request-changes`/`hunt-review-reject`, `hunt-review-note`, `hunt-review-notice`).
- **H2/H3-панели** (`HarnessReviewPanels`, `HarnessReportDraftPanel`) — те же правила: один статус, технические поля в disclosure, primary — одно решение; логику не трогать.

### 4.5 Copilot (UI-03, UI-04, UI-05, UI-06)

- **Шапка:** H1 «Copilot»; одна строка подзаголовка: «Детерминированный ассистент по данным CyberJab. Без облачной LLM.» Убрать `M12 · AI Analyst Copilot` из глаз и два pill’а `детерминированно`/`0 LLM` (перенести смысл в подзаголовок/`title`; при необходимости оставить один нейтральный chip «без LLM»). Если тесты требуют — текст «0 LLM» может остаться в sr-only/`title`; лучше поправить unit-тесты, т.к. это презентация.
- **Заголовок треда:** «Диалог» (убрать «детерминированный роутер» из eyebrow). Название сессии (отчёт) — H2. Контекст — один нейтральный chip (`data-testid="copilot-context-chip"`), срок хранения — коротко «180 дней · до ДД.ММ.ГГГГ» (`data-testid="copilot-retention-hint"`), не отдельной строкой-шумом.
- **Ответы:** сообщение assistant по умолчанию компактное:
  - если текст длиннее ~280 символов или 4 строк — показать первые 1–2 абзаца/абзац-суть (CSS `line-clamp`/обрезка по границе предложения), кнопка-ссылка «Показать полностью» (`aria-expanded`) раскрывает **весь исходный текст без изменений**;
  - короткие ответы (< порога) показываются целиком;
  - текст из API не редактируется и не переписывается; никаких новых запросов;
  - для длинного ответа генератора технические `idempotency key`/`WAITING_HUMAN` остаются в раскрытом тексте, а не в summar-части (в summary — суть: «Гипотеза H1 предложена и отправлена в очередь» — если она есть в исходном тексте; иначе первые строки).
- **Агент/генератор:** строка автора компактная: «M12 Generator · Генератор гипотез» + `v1` мелким muted внутри `copilot-msg-author` (сохранить для тестов); без цветных pill’ов. Повторяющийся заголовок агента у каждого сообщения — muted, не акцент.
- **Tool calls:** остаются одним `<details data-testid="copilot-tool-calls">` с summary «Инструменты · 1»; внутри — строки без badge-ковбоя: имя инструмента, verdict текстом (`ALLOW`), `duration`; digest args/result — в вложенном disclosure или в `title`; для e2e сохранить в DOM `explain_relevance`, `ALLOW`, `duration ms`.
- **Предложение (suggestion):** двухслойная карточка:
  - слой 1 (виден сразу): человеческий тип («Гипотеза охоты H1» / «План охоты» / «Черновик AQL» и т.д.), короткий заголовок/суть, один status badge, primary «Применить» (если доступно), secondary «Отклонить»; после применения — строка «Применено» + ссылка в очередь (сохранить `copilot-suggestion-result`).
  - слой 2: `<details>` «Детали предложения» с полями/AQL/таблицей/статической проверкой; digest — внутри `details` (сохранить `copilot-suggestion-digest` в DOM).
  - Сохранить `data-testid="copilot-suggestion"`, `data-target-kind`, `data-status`, `copilot-apply`, `copilot-discard`, `copilot-suggestion-result`; текст «PowerShell» должен быть в видимой части (в summary/сути).
- **Композер:** placeholder короткий: «Спросите Copilot…»; helper «Что умеет» заменить на одну строку или disclosure «Возможности» с 3–5 короткими чипами; сохранить счётчик `0 / 4000`, селектор агента (`copilot-agent-select`), кнопку `copilot-send`, input `copilot-input`.
- **Список сессий:** элемент = название (например, «Отчёт: M12 H-06…»), тип/дата/число сообщений; digest убрать из основной строки (в `title`/details). Фильтры «Все / Открытые / Архив» оставить компактными chip-кнопками; «Новый диалог» — primary/заметная, но не фиолетовая заливка на весь блок (одна primary на страницу — «Новый диалог» или «Отправить»? В пустом состоянии primary — «Новый диалог»/«Отправить»; не дублировать две яркие заливки: «Новый диалог» — secondary, primary в композере «Отправить»; в пустом состоянии без сессии primary — «Отправить» после ввода или «Новый диалог» — выбрать одно; см. §5.4).
- **360 px:** без горизонтального overflow; карточка предложения и сообщения переносятся.

### 4.6 Пустые состояния и микрокопирайт (UI-06)

- Обновить общий `EmptyState` (`src/components/states.tsx`): опциональные `chips?: string[]` (2–4 коротких чипа-подсказки, не кнопки), `action?: {label, href/onClick}` (не более одной); вёрстка компактная, левосторонняя или центрированная, без огромных пустых полей; `title` ≤ 35 символов, `hint` ≤ 120 символов.
- Примеры (текст можно уточнить по месту, смысл и длина обязательны):
  - Copilot без сессии: «Начните диалог» + «Опишите вопрос или откройте объект и нажмите „Спросить Copilot“.» + чипы: `relevance`, `поля`, `AQL`, `гипотеза`.
  - Run без запусков: «Запусков пока нет» + «Выберите MATCH-отчёт и запустите проверку.» + чипы: `выберите отчёт`, `запустите run`, `ревью H1`.
  - Hunt review пусто: «Очередь пуста» + «Новые гипотезы появятся после генерации и проверки цитат.» + чип: `проверка цитат` / `ревью H1`.
  - Reports пусто: «Отчётов пока нет» + «Утвердите гипотезу, создайте уведомление или завершите хант с H3 ACCEPT.» (сократить до ≤ 120 симв.) + чипы: `гипотеза`, `уведомление`, `HUNT_REPORT`.
  - Analysis review пусто: «Очередь пуста» + «Переданные на ревью ревизии появятся здесь.»
  - Agents/Agent Studio/Sessions/Onboarding — один заголовок + одна строка + 1–3 чипа.
- Убрать из пустых состояний длинные вводные абзацы, повторяющие заголовок, и стены «Что умеет».

---

## 5. Контракт с существующими тестами и логикой

### 5.1 Что нельзя менять

- Все API-вызовы: методы, пути, тела, заголовки `X-Dev-User`, query-параметры, порядок запросов при загрузке (кроме отсутствия лишних — новых не добавлять).
- Состояния/переходы: `RUNNING → WAITING_HUMAN → COMPLETED/CANCELLED/FAILED/NO_GO`; `S0…S4 ↔ H1`; `S6 ↔ H2`; `S7 ↔ H3`; `ACCEPT/REJECT/REQUEST_CHANGES`; `APPLIED/DISCARDED/SUPERSEDED`; self-review 403; stale 409; H3 ACCEPT → HUNT_REPORT.
- Server-side тексты, idempotency, audit, outbox; никаких миграций/контрактов.
- Маршруты и query-параметры (`/run?run=…`, `/copilot/:id`, `/intelligence/:reportId`).

### 5.2 Test-ID и data-атрибуты (сохранить в DOM)

- Sidebar: `Основная навигация` (aria-label), `auth-switch-*`, `org-selector`.
- Run: `hunt-run-page`, `harness-report-select`, `harness-start-run`, `harness-run-summary[data-run-id]`, `harness-run-status`, `harness-run-stage`, `harness-cancel-run`, `harness-advance-run`, `harness-open-review`, `harness-terminology`, `harness-timeline`, `harness-stage-item[data-stage][data-state]`, `harness-gate-item[data-gate][data-outcome]`, `harness-artifact-item[data-artifact-type]`, `harness-event-item`, `harness-run-notice`, `harness-details` (новый), `harness-context-pins`.
- Review: `hunt-review-queue-page`, `harness-review-tab-h1/h2/h3`, `hunt-review-queue`, `hunt-review-item`, `hunt-review-open-card`, `harness-origin-note`, `harness-origin-run-link`, `harness-origin-author`, `harness-origin-reviewer`, `hunt-review-note`, `hunt-review-accept`, `hunt-review-request-changes`/`hunt-review-reject`, `hunt-review-notice`, `review-queue-item`, `review-drawer`, `review-rationale`, `review-approve/reject/request_changes`.
- Copilot: `copilot-page`, `copilot-session-item`, `copilot-filter-all/archived`, `copilot-new-session` (если есть), `copilot-thread`, `copilot-thread-title`, `copilot-context-chip`, `copilot-retention-hint`, `copilot-message`, `copilot-msg-author`, `copilot-msg-time`, `copilot-tool-calls`, `copilot-tool-call`, `copilot-suggestion`, `data-target-kind`, `data-status`, `copilot-apply`, `copilot-discard`, `copilot-suggestion-result`, `copilot-suggestion-digest`, `copilot-notice`, `copilot-input`, `copilot-agent-select`, `copilot-send`, `copilot-refresh`, `copilot-archive-session`.
- Reports/Agents/etc.: существующие testid не переименовывать; новые обёртки не должны перекрывать существующие.

### 5.3 Допустимая адаптация тестов

- Только там, где презентация меняет видимость/текст:
  - `App.test.tsx`: 15 → 14 пунктов, группы, отсутствие `nav-badge`/`/ops`; новые unit-проверки.
  - `m1-runtime.spec.ts`: ссылка «На ревью» → «Ревью анализа»; при необходимости открыть изменения навигации.
  - `m11-demo.spec.ts`, `m11-runtime.probe.spec.ts`: перед проверкой видимых `harness-stage-item`/`harness-gate-item`/`harness-artifact-item` открывать `harness-details` (или проверять `toContainText` без видимости); `harness-terminology` остаётся в DOM с теми же фразами. Все переходы, статусы, SQL-проверки, audit-проверки, H1/H2/H3, outcome — без удаления и ослабления.
  - `m12-copilot.spec.ts`: при необходимости обновить ожидания видимости/текста заголовков (шапка, «Показать полностью»), но сохранить все проверки: 4 сообщения, relevance, tool-calls `explain_relevance`/`ALLOW`, author `M12 Generator`/`Генератор гипотез`/`v1`, `copilot-apply` → `APPLIED` → `Применено`, 403/404-изоляцию, 422-секрет без DOM, отсутствие внешних запросов, 360px.
  - `m13-cti-loop.spec.ts` — не ослаблять; если меняются только подписи/видимость, тест должен сначала раскрыть disclosure.
- Запрещено: удалять проверки поведения, заменять реальные клики на `evaluate`, отключать наблюдение за console/page errors/network, ослаблять DOM-hygiene и SQL-проверки.

### 5.4 Primary CTA по экранам (эталон)

| Экран / состояние | Primary CTA |
|---|---|
| Copilot пустой диалог | «Отправить» после ввода (или «Новый диалог» — одна из двух; не обе фиолетовые). Рекомендация: «Отправить» primary, «Новый диалог» secondary. |
| Copilot сессия с PROPOSED-предложением | «Применить» в карточке (primary в карточке); «Отправить» — стандартная кнопка, не фиолетовая, чтобы не спорила; «Отклонить» — ghost/outline. |
| Run RUNNING (S0–S4/S7) | «Следующий этап / Зафиксировать контекст» (`harness-advance-run`) |
| Run WAITING_HUMAN (H1/H2/H3) | «Перейти к ревью» (`harness-open-review`) |
| Run S6 RUNNING | submit формы итогов; `harness-advance-run` — не primary (secondary/disabled) |
| Run COMPLETED/CANCELLED/FAILED/NO_GO | primary нет; «Спросить Copilot» secondary |
| Hunt review выбранная карточка | «Принять» (если доступно); остальные решения — secondary/danger-text |
| Analysis review выбранная ревизия | «Утвердить» (доступно после комментария) |

---

## 6. Тикеты (состав для Architect → `UI-pass-tickets.md` после GO)

> Ниже — атомарные рамки. Детальные чек-листы и доказательства Architect оформляет в `UI-pass-tickets.md` после письменного GO. Реализация — строго после GO.

### Порядок исполнения (важно)

`UI-01 → UI-05 (токены + StatusBadge) → UI-03 (общие TechnicalDetails/CopyValue + не-Run/Copilot экраны) → UI-02 (Run) → UI-04 (Copilot) → UI-06 (empty states по всему hit-list)`.
Каждый тикет — атомарный коммит/серия коммитов с тестами; один Engineer, один worktree/ветка `ui-pass`; никаких параллельных Engineer’ов на одном worktree.

### UI-01 — Sidebar groups + hide NOT IN M1

- **Файлы:** `src/App.tsx` (+ `NAV_GROUPS`/`NAV_ITEMS`), `src/styles.css`, `src/App.test.tsx`, `e2e/m1-runtime.spec.ts` (только селектор ссылки при переименовании).
- **Требования:** 4 группы из §4.1; 14 ссылок; `/ops` отсутствует в DOM; подписи и маршруты из таблицы; без `nav-badge`; активный пункт без фиолетовой заливки; мобильный перенос без overflow; `aria-label` сохранён.
- **Тесты:** unit на `NAV_GROUPS`/14/отсутствие ops/no `not in M1`; render-проверка групп; Playwright smoke навигации по всем 14 маршрутам (или обновлённый m1-runtime).
- **Done when:** на 1440 и 360 навигация читаема, все 14 маршрутов открываются, `not in M1` не встречается в DOM.

### UI-05 — Badge discipline + semantic colors (выполняется первым после UI-01)

- **Файлы:** `styles.css`, `copilot.css`, `harness.css`, новый `src/components/StatusBadge.tsx` + `src/components/status.ts`, точечно компоненты, где статусы отображаются (Run summary, Hunt review card/detail, hypotheses/reviews, reports, agents/sessions, feed); unit-тесты маппинга; e2e-ассерты текста при необходимости.
- **Требования:** семантические токены (§3.1); один primary status badge на сущность; маппинг из §3.2; машиночитаемый код остаётся в textContent контейнеров и в `<details>`; фиолетовый — только акцент CTA/nav/focus; убрать фиолетовые градиентные ореолы в панелях; контраст ≥ 4.5:1 / 3:1; `prefers-reduced-motion`; чипы переносятся (`flex-wrap`), не сжимаются; `compact-label-overflow` — длинные подписи переносятся/обрезаются с доступным полным текстом.
- **Не трогать:** логику статусов/условий, тексты API-кодов (только отображение), data-testid.
- **Тесты:** unit на `status.ts` (все значения Run/Hunt/Copilot/Gate); render-тест «на карточке один primary badge»; визуальный smoke ключевых экранов; grep-тест/скрипт на отсутствие новых hardcoded hex вне `:root` (если возможно — минимум в изменённых файлах).
- **Done when:** нет `.pill--unknown` как единственного индикатора ожидания; на Run/Hunt review/Copilot один основной badge; фиолетовый не используется для «неизвестно/ожидания»; токены внедрены.

### UI-03 — Hide digests/UUID behind details; copy-on-click

- **Файлы:** новые `src/components/TechnicalDetails.tsx`, `src/components/CopyValue.tsx` (+ CSS), применение: `HuntReviewQueuePage.tsx`, `HuntHypothesisPage.tsx`/`HuntReviewDetail.tsx`/`HarnessReviewPanels.tsx` (origin, H2/H3), `ReviewsPage.tsx`, `ReportsPage.tsx` + `features/products/*`, `OrganizationsPage.tsx` (UUID), `AgentsPage.tsx`, `AgentStudioPanel`/`SessionsPage.tsx`, `HarnessTimeline.tsx`/`HarnessRunSummary` (в части примитивов; интеграция Run — в UI-02), `CopilotSuggestionCard.tsx` (digest — в UI-04).
- **Требования:** примитивы из §3.3; полные UUID/digest/idempotency key/author/reviewer/artifact id не видны в primary-потоке, находятся в закрытом `TechnicalDetails`; `CopyValue` копирует полное значение, доступна с клавиатуры, есть `aria-label`, статус «Скопировано»/ошибка, fallback; существующие `data-testid` сохраняются внутри; в `harness-origin-note` остаётся видимой короткая сводка и ссылка на run, а author/reviewer/digest/self-review-пояснение — в disclosure; в `ReportsPage` — «Источники: отчёт · матч» + disclosure; в Organizations UUID скрыт/копируется.
- **Тесты:** unit для `CopyValue` (clipboard mock, fallback, aria-live), `TechnicalDetails` (закрыт по умолчанию, открывается, доступен с клавиатуры); e2e-проверка, что полный UUID/digest не виден до раскрытия, но доступен после/копируется; правки существующих e2e — только через открытие disclosure.
- **Done when:** на Run (после UI-02), Hunt review, Hunt hypothesis, Reports, Sessions, Organizations в первом экране нет полных UUID/digest; копирование работает с клавиатуры и мышью; все существующие содержательные проверки проходят.

### UI-02 — Run: primary status + next action; stages/artifacts collapsed

- **Зависимости:** после UI-05 и UI-03 (использует `StatusBadge`, `TechnicalDetails`, `CopyValue`).
- **Файлы:** `HuntRunPage.tsx`, `HarnessTimeline.tsx`, при необходимости `labels.ts` (чистые label/tone-хелперы), `harness.css`, `HarnessReviewPanels.tsx`/`HarnessReportDraftPanel.tsx` — только presentation-слой, unit/Playwright-тесты `m11-demo`, `m11-runtime.probe`, `CopilotViews.test.tsx` (разметка Run при необходимости).
- **Требования:** §4.3 целиком: заголовок = отчёт; один статус + код; primary CTA по состоянию; убрать жёлтый дублирующий баннер, заменить на строку статуса/ожидания; терминология в `<details data-testid="harness-terminology">`; `harness-details` закрыт по умолчанию; внутри — стадии/гейты/артефакты/события; idempotency/report UUID/rev UUID/artifact id/digest — в disclosure/copy; список run’ов — человеческие статусы; ровно один primary CTA на состояние; S6 — без двух primary.
- **Тесты:** unit-хелперы primary CTA/статуса; Playwright `m11-demo` и `m11-runtime.probe`: открывать `harness-details` перед проверкой видимости стадий/гейтов; все шаги S0→H1, H1 review, S6/H2, S7/H3, outcome, SQL/audit проверки сохраняются; новые проверки: до раскрытия `harness-details` нет видимого полного UUID/digest; `WAITING_HUMAN` показывает «Ждёт ревью» и код; на Run только одна `.primary` кнопка (по состояниям); 360px без overflow.
- **Done when:** на 1440×900 при `WAITING_HUMAN · H1` видны название отчёта, «Ждёт ревью», «H1 · Ревью гипотез», primary «Перейти к ревью», кнопка «Отменить run» второстепенна, детали закрыты; все прежние Run-сценарии проходят.

### UI-04 — Copilot: compact replies, collapse tool/generator noise

- **Зависимости:** после UI-05 и UI-03 (использует примитивы/токены).
- **Файлы:** `CopilotPage.tsx`, `CopilotThread.tsx`, `CopilotSuggestionCard.tsx`, `CopilotComposer.tsx`, `CopilotSessionList.tsx`, `copilot.css`, `CopilotViews.test.tsx`, `e2e/m12-copilot.spec.ts`.
- **Требования:** §4.5 целиком: чистая шапка без M12/0 LLM пилюль (смысл в подзаголовке), тред без eyebrow-роутера, компактный длинный ответ с «Показать полностью» (исходный текст без изменений), компактный автор/версия, tool-calls в одном `<details>` с digest внутри, suggestion-карточка в два слоя (сводка + `details` «Детали предложения»), digest в details, один primary CTA, composer с коротким helper/чипами, сессии без digest в основной строке, список/пустое состояние компактнее.
- **Инварианты:** не менять ответы/запросы/хуки; не менять `clientMessageId`, `Apply/Discard`, 422; не менять тексты, приходящие с сервера (только обрезка/скрытие в UI).
- **Тесты:** unit: длинный ответ сворачивается, «Показать полностью» раскрывает полный текст; tool-calls details; suggestion summary/details; сессия без digest в видимой строке; e2e m12 — обновить ожидания шапки/раскрытия, но сохранить все проверки S1–S7 (4 сообщения, relevance, tool-calls, author/v1, suggestion APPLY→APPLIED→ссылка, role isolation, 422 secret, DOM/network hygiene, 360px).
- **Done when:** на 1440×900 Copilot-сессия с ответом и suggestion не выглядит простынёй: видны суть, статус и «Применить»/«Отклонить», технические детали закрыты; все S-проверки Copilot проходят.

### UI-06 — Empty states: short chips, not walls of text

- **Зависимости:** может идти после UI-02/UI-04 (чтобы не конфликтовать по тексту в тех же файлах) — выполняется последним.
- **Файлы:** `src/components/states.tsx`, `styles.css`, вызовы `EmptyState` в hit-list экранах (`CopilotPage/Thread`, `HuntRunPage`, `HuntReviewQueuePage`, `ReviewsPage`, `ReportsPage`, `Hypotheses`/`HypothesisPanel`, `FeedTriagePanel`, `AgentsPage`, `AgentStudioPanel`, `SessionsPage`, `Onboarding`), точечно тесты/скриншоты.
- **Требования:** обновлённый `EmptyState` с `chips` (не кнопки) и максимум одной ссылкой/действием; короткие тексты из §4.6; убрать дублирующие абзацы и стены «Что умеет»; единый вид на всех пустых состояниях (компактный блок, максимум 560px, без огромной пустоты); тексты без инженерного сленга, коды только если нужны и вторичны.
- **Тесты:** unit: рендер заголовка/строки/чипов, лимит длины hint в фикстурах; e2e: существующие `copilot-empty`, `hunt-review-empty`, `harness-run-list` и т.п. остаются; проверить, что старые длинные подсказки отсутствуют; 360px без overflow.
- **Done when:** все пустые состояния hit-list экранов — заголовок + одна строка + 2–4 чипа (или 1 ссылка); ни одно пустое состояние не содержит абзаца-стены.

---

## 7. Definition of Done (из сообщения владельца + проверяемые критерии)

Работа считается завершённой, только когда выполнены **все** пункты:

### Объём и инварианты
- [ ] Реализованы ровно UI-01…UI-06; новых фич/экранов/маршрутов/API нет.
- [ ] `backend/`, `contracts/`, миграции, seeds, worker-логика не изменены; diff ограничен `apps/analyst-web` (+ docs/evidence).
- [ ] Логика гейтов, tenant, RBAC, детерминированного Copilot, H1/H2/H3, `Apply≠approve` не изменена; все существующие поведенческие проверки зелёные.
- [ ] D-02/D-03 не открыты; `/ops` не появился в DOM; OIDC/LLM/SIEM-execute не добавлялись; staging PARKED; работа в dev.
- [ ] Ветка `ui-pass` создана от `main @ 2c2edf5` после GO; merge в `main` — отдельным письменным GO; деплой не выполняется.

### Визуал и UX
- [ ] Sidebar: 4 группы, 14 пунктов, без `not in M1` и disabled-пункта; активный пункт читается без фиолетовой заливки; 360/390 без overflow.
- [ ] Run: первый экран = отчёт + один человеческий статус (+ код вторично) + один primary CTA; термины и pipeline — в disclosure; полные UUID/digest не видны до раскрытия; «Детали выполнения» закрыты по умолчанию.
- [ ] Очереди ревью: короткая подсказка, один primary status на карточку, origin-summary + disclosure, решения визуально первичны; `/reviews` = «Ревью анализа», `/hunt-reviews` = «Ревью охоты».
- [ ] Copilot: компактная шапка, свёрнутые длинные ответы с «Показать полностью», tool/generator noise и детали предложения в `<details>`, compact suggestion с одним primary действием.
- [ ] Меньше purple-noise и badge soup: фиолетовый только CTA/active/focus; у сущности один primary badge; смысловые тона ожидание=amber, успех=green, ошибка=red, нейтраль=muted/info.
- [ ] Русский UI: человекочитаемые статусы рядом с кодами (`Ждёт ревью`, а не только `WAITING_HUMAN`); тексты без инженерных стен.
- [ ] Empty states: заголовок + одна строка + короткие чипы; без стен текста.

### Доступность и адаптивность
- [ ] Контраст текста ≥ 4.5:1, границ/иконок ≥ 3:1 (проверено на изменённых экранах).
- [ ] Focus-visible на всех интерактивных элементах; `<details>/<summary>` и `CopyValue` работают с клавиатуры; есть aria-label/aria-live для копирования.
- [ ] `prefers-reduced-motion` уважается; нет горизонтального overflow на 360/390/720/768/1024/1440.
- [ ] Копирование: успешное и fallback-поведение; статус «Скопировано» объявляется без перемещения фокуса.

### Тесты и доказательства
- [ ] Unit/component: `pnpm --dir apps/analyst-web test` (vitest) — зелёный, включая новые тесты примитивов/маппинга/компактного ответа/empty states.
- [ ] Type/build: `pnpm --dir apps/analyst-web build` (`tsc --noEmit && vite build`) — exit 0; eslint — 0 ошибок.
- [ ] Playwright: обновлённые `m1-runtime`, `m11-demo`, `m11-runtime.probe`, `m12-copilot`, при необходимости `m13-cti-loop`; все содержательные проверки сохранены; новые проверки на disclosure/copy/один primary CTA/отсутствие UUID до раскрытия.
- [ ] Скриншоты до/после (1440 и 360): Sidebar, Run (H1), Hunt review, Copilot с предложением, пустые состояния; сохраняются в `docs/evidence/` (или рабочей папке UI-pass) с датой и коммитом.
- [ ] Reviewer: только UX/regression review; проверяет отсутствие «переписывания harness», сохранение test-id и логики; замечания P0/P1/P2 закрыты.
- [ ] Verifier: smoke тех же S-сценариев Copilot/Run после UI (см. §8), подтверждает неизменность API-путей/ответов; P0/P1/P2 = 0; evidence приложено.
- [ ] Повторный показ UI-тура владельцу (обновлённые скриншоты) после приёмки — как финальный отчёт.

---

## 8. Верификация: те же S-сценарии после UI

### Copilot (на базе M12 H-06, без изменения API)
1. Вход из отчёта → новая pinned-сессия `/copilot/:id`, контекст `REPORT`; в сессии 2 сообщения после первого вопроса.
2. Ответ объясняет `relevance = MATCH`; длинный ответ компактен, «Показать полностью» раскрывает исходный текст; tool-calls доступны в `<details>` (`explain_relevance`, `ALLOW`).
3. Выбор агента `M12 Generator`, запрос «сгенерируй гипотезу по отчёту» → карточка `HUNT_HYPOTHESIS` `PROPOSED`; summary содержит «PowerShell»; `Применить` → `APPLIED`, «Применено», ссылка в `/hunt-reviews`; `Отклонить` доступен до применения.
4. Фильтры/архив и изоляция ролей: reviewer не видит сессию аналитика; счётчики сообщений и URL не меняются.
5. 422 на секрет: ни сообщения, ни секрета в DOM; баннер ошибки.
6. Нет внешних запросов; все запросы same-origin под `/api/analyst/v1/customers/{id}/copilot/*`; DOM/storage clean.
7. 360px: нет горизонтального overflow; карточка и композер помещаются.

### Run (на базе M11-08, без изменения API)
1. `/run`: выбор MATCH-отчёта → «Запустить run»; список run’ов показывает человеческий статус; создаётся run; idempotency key/повторный запуск возвращает тот же run.
2. `RUNNING` S0→S1→S2→S3→S4: на каждом шаге один primary CTA; статус-код и человеческая подпись; бюджет/шаги меняются как раньше.
3. На S4→H1: `WAITING_HUMAN` отображается как «Ждёт ревью», stage `H1 · Ревью гипотез`; primary CTA — «Перейти к ревью»; стадии/гейты/артефакты доступны после открытия `harness-details`; `harness-run-stage` содержит `H1`.
4. `/hunt-reviews`: ревьюер принимает/отклоняет карточки H1; origin содержит ссылку на run; author/reviewer/digest доступны в disclosure; self-review и роли работают как раньше.
5. S6: форма итогов, primary — submit формы; H2 accept; S7: черновик отчёта; H3 ACCEPT → `COMPLETED`; статус/этап `DONE`; всё как в m11/m13.
6. Cancel-путь: отдельный run отменяется, статус `CANCELLED`; отмена не меняет остальные run’ы.
7. 360px: нет горизонтального overflow на Run и очереди ревью.

### Регрессия и доказательства
- Сеть: сравнить список API-вызовов и payload’ы до/после UI-pass на сценариях Copilot/Run (должны совпадать; допускаются только изменения, связанные с отсутствием лишних запросов, но не новые вызовы).
- SQL/audit-проверки из m11/m12/m13 не меняются и остаются зелёными.
- Evidence: `capture-report`/скриншоты, Playwright JSON, результаты `vitest`, `build`, краткий `UI-pass-verify.md` от Verifier.

---

## 9. Исполнители, скиллы и порядок делегирования (подтверждение)

Проверено в состоянии скиллов OpenMausBot на 2026-12-26 (`skill-state/<bot-id>/skills.json`):

| Роль | Кто | Скиллы (enabled=true) | Зона ответственности после GO |
|---|---|---|---|
| Тикеты | **Architect** — System Architect `40bd5ec9-d41b-4cff-bf3f-5cdeca4ce1ff` | `to-tickets`, `grill-with-docs`, `design-taste-frontend`, `ui-ux-pro-max`, `poteto-mode`, `swarm` | `/to-tickets` → `UI-pass-tickets.md` (UI-01…UI-06) строго по этой спеке; без расширения объёма |
| Реализация | **Engineer** — Lead Implementation Engineer `bfb7074c-20cb-4619-ae4a-3680e5518017` | `design-taste-frontend`, `ui-ux-pro-max`, `implement`, `correct`, `tdd`, `poteto-mode`, `swarm`, `unslop` | Читает `SKILL.md` обоих design-скиллов до кода; реализует тикеты атомарно в `ui-pass`; только presentation/IA; тесты и evidence |
| UX/regression review | **Reviewer** — `cc73495e-9113-4de7-b28c-1939634b00cc` | `code-review`, `interrogate`, `design-taste-frontend`, `ui-ux-pro-max`, `diagnosing-bugs`, `poteto-mode`, `swarm` | Проверяет UX-результат, сохранность test-id/логики и отсутствие «переписывания harness»; двухосевой ревью диффа, но без расширения scope |
| Приёмка | **Verifier** — `38a7b193-a3da-483d-a5eb-98fa7bfe5a2e` | `diagnosing-bugs`, `tdd`, `design-taste-frontend`, `ui-ux-pro-max`, `poteto-mode`, `swarm` | Smoke тех же Copilot/Run S-сценариев после UI; API-поведение то же; 360/1440; evidence |

Примечания:
- У Engineer оба обязательных design-скилла **включены** (`enabled=true`), лежат в `workspaces/bfb7074c-…/skills/design-taste-frontend/SKILL.md` и `…/ui-ux-pro-max/SKILL.md`; `/implement`, `/tdd`, `/correct`, `/poteto-mode` также включены. `/grill-with-docs` у Engineer выключен и не требуется — grill выполнен Chief of Staff.
- Никаких установок и импортов скиллов не требуется.
- После письменного GO: Chief of Staff передаёт спеку Architect → тикеты; затем Engineer; после его отчёта — Reviewer; затем Verifier; финальный отчёт владельцу. До GO никаких запусков Engineer/Reviewer/Verifier нет.

---

## 10. Открытые вопросы к владельцу

Открытых дизайн-вопросов нет: все спорные места зафиксированы как решения в §4 и §5.4 (их можно отклонить на этапе GO).

Нужно только одно: **письменное GO на тикеты и реализацию UI-pass по этой спеке** (или правки к спеке).

После GO порядок: Architect режет `UI-pass-tickets.md` → Engineer реализует `UI-01 → UI-05 → UI-03 → UI-02 → UI-04 → UI-06` в `ui-pass` от `main @ 2c2edf5` → Reviewer (UX/regression) → Verifier (Copilot/Run S-smoke) → отчёт и скриншоты владельцу. Merge в `main` — отдельным письменным GO.
