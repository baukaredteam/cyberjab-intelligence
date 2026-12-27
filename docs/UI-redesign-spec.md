# UI-redesign — Monocode-inspired light pass

- **Статус:** spec addendum; выполняется в `ui-redesign` от `ui-pass @ 72c513f`; `main` не трогать до отдельного письменного GO
- **Основание:** сообщение владельца от 2026-12-26: «тёмный SOC-консоль не тот дизайн; новое направление — Monocode; GO на merge ui-pass НЕ дан»
- **Reference:** https://github.com/hardbeat920/monocode (локальный read-only clone: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\monocode-ref`, MIT). Берём только принципы композиции/токены/ритм; код и ассеты не копировать.
- **База:** `origin/ui-pass @ 72c513f` (UI-01…UI-06, Reviewer PASS, Verifier READY). UI-pass функциональность и test-id сохраняются.
- **Ветка:** `ui-redesign`, worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-redesign`, push в `origin/ui-redesign`.

## 1. Направление

CyberJab должен выглядеть как **спокойный светлый рабочий инструмент** в духе Monocode: много воздуха, нейтральные серые/белые поверхности, крупная спокойная типографика, один фиолетовый акцент, минимум границ и почти нет цветных pill’ов. В карточке — только решение: заголовок, 1–2 мета-строки, 1 primary + 1 ghost. Всё техническое — за `Подробности` / `Технические детали`.

Тёмная тема остаётся **опциональной** (toggle в topbar), но по умолчанию — light. Никаких фиолетовых градиентов/ореолов, «badge soup», красных заливок, моноширинных стен в теле карточек.

## 2. Токены (light default, dark override)

Обязательно через семантические CSS-переменные в `styles.css`; `copilot.css`/`harness.css` переводятся на них. Значения можно слегка откалибровать под контраст, но роли фиксированы.

```css
:root {
  color-scheme: light;
  --bg: #F7F7F8;            /* canvas */
  --side: #FAFAFA;          /* sidebar / topbar */
  --panel: #FFFFFF;         /* cards, panels */
  --card: #FFFFFF;
  --line: #E7E7EC;
  --line-strong: #D4D4DC;
  --text: #18181B;
  --text-secondary: #52525B;
  --muted: #71717A;         /* ≥4.5:1 на #FFF для 12.5px+ */
  --accent: #6D28D9;        /* единственный акцент */
  --accent-hover: #5B21B6;
  --accent-active: #4C1D95;
  --accent-soft: #F4F0FF;
  --accent-border: #D9CDF7;
  --focus-ring: #6D28D9;
  --shadow-card: 0 1px 2px rgb(24 24 27 / 4%), 0 8px 24px rgb(24 24 27 / 4%);
  --status-wait-fg: #B45309;
  --status-success-fg: #15803D;
  --status-danger-fg: #B91C1C;
  --status-info-fg: #4B5563;
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --bg: #101114; --side: #131418; --panel: #181A1F; --card: #181A1F;
  --line: #2A2D35; --line-strong: #3B3F4A;
  --text: #F4F4F5; --text-secondary: #C4C4CC; --muted: #9A9AA6;
  --accent: #9B7CFF; --accent-hover: #AC93FF; --accent-active: #8B6AF5;
  --accent-soft: #211A38; --accent-border: #44356E;
  --focus-ring: #B9A3FF;
  --status-wait-fg: #F0C27A; --status-success-fg: #7DD3A8; --status-danger-fg: #FF9AA4; --status-info-fg: #A1A1AA;
}
```

- **Один акцент:** `#6D28D9` только primary CTA, active nav-индикатор/фокус, ссылки-акценты, выбранная строка (через `--accent-soft`). Никаких других фиолетовых заливок; статусные цвета — только маленькая точка/текст, не pill.
- **Статусы без «конфетти»:** `StatusBadge` визуально — прозрачный inline-текст 12px с точкой 6px; без фона/рамки/заливки. Цвет точки/текста: wait=amber, danger=red, success=green (можно нейтральный текст + зелёная точка), neutral/info=серый. Один статус на сущность; в карточках статус может быть просто частью meta-строки, не отдельным badge. Сохранить `data-testid`, `data-tone` и семантические маппинги; e2e-тексты кодов не ломать.
- **Тёмная тема:** `data-theme="dark"` на `<html>`; по умолчанию атрибут отсутствует/`light`. Toggle в topbar (иконка sun/moon inline SVG, `data-testid="theme-toggle"`, `aria-label` «Тёмная тема»/«Светлая тема», `aria-pressed`), сохранять выбор в `localStorage` (ключ `cyberjab.theme`), не обращаться к `document` на SSR/в тестах без guard. В light-теме toggle тоже виден.

## 3. Типографика и ритм

- `font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif`; без внешних шрифтов. Заголовки 600, body 14px/1.55, meta 12.5px, h1 30–32px, h2 20–22px, letter-spacing заголовков −0.02em…−0.03em.
- Убрать все-caps eyebrow’ы из шапок страниц (`M11…`, `M12…`, «RUN ОХОТЫ» над h2 и т.п.), кроме коротких групповых подписей sidebar (11px, medium, не жирные).
- Отступы: `.page` 28–36px, gap 18–24px; карточки padding 20–24px, radius 14px, 1px border + `--shadow-card`; никаких вложенных «коробок в коробках» без нужды. Основной скролл — страница/`main`, не тесные панели.
- Кнопки: height 36–38px, radius 9–10px, font 13.5/500. `.primary` — accent fill/white text; `.secondary` — white surface + 1px border; ghost — прозрачная, text-secondary. Destructive действия — **ghost/text** (без красной рамки и красной заливки; danger-цвет только при hover/ошибке). Disabled — нейтральный muted. Один `.primary` на view/карточку.
- Фокус: 2px ring `--focus-ring` + offset; reduced-motion сохранить. Контраст текста ≥4.5:1, границ/иконок ≥3:1 в обеих темах.

## 4. Оболочка

- **Sidebar** 232–240px, `--side`, тонкая правая граница. Brand mark — квадрат 34px accent bg + белый glyph; подпись «Intelligence Center» спокойная. 4 группы сохранить; активный пункт — `--accent-soft` фон + 3px accent-полоса, текст `--text`/accent; inactive `--text-secondary`; hover нейтральный. Никаких фиолетовых плашек и счётчиков.
- **Topbar** 58–60px, `--side`/white, нижняя граница. Org select — компактный select с border-radius 8; DEV-переключатель — тихие ghost-кнопки, активная — `--accent-soft` + accent text; theme-toggle справа; всё в одну строку на 1440, переносится на 360 без overflow.
- **EmptyState:** короткий заголовок, одна строка, 2–3 чипа-подсказки (не кнопки), опционально одна ссылка; без иллюстраций/больших пустот. Светлая карточка/плоский блок, максимум 560px.

## 5. Hit-list экранов

### 5.1 Главная `/` (redirect → `/intelligence`)

- Светлый airy экран: заголовок/поиск без тяжёлых панелей; карточки отчётов — flat white rows/cards: название (16–17px, 600), **1 мета-строка** (напр. `MATCH · 3 фактора` или дата/источник) серым 12.5px, без filled-пилюли «СООТВЕТСТВИЕ». Статус можно показать маленькой точкой/словом в meta.
- Клик открывает drawer: тот же светлый паттерн; объяснение релевантности — аккуратные строки, не цветные pills; технические ID/digest — в disclosure (уже есть).
- Блок «Требует контекста» — quiet text-row, не отдельная тяжёлая карточка. Поиск/кнопка «Найти» — primary accent; на странице один primary.

### 5.2 Copilot `/copilot`, `/copilot/:id`

- **Шапка:** h1 «Copilot» + одна короткая подпись (14px muted); никаких pill’ов/eyebrow’ов.
- **Layout:** слева список сессий 232–250px (white/side, без тяжёлой рамки; фильтры — тихие ghost/tabs; active — accent-soft + accent bar; «Новый диалог» — secondary/ghost, не фиолетовая плитка); справа тред на белом/фоне без карточных обёрток.
- **Сообщения:** user — компактный пузырь справа (в light — `#1F2026`/white text или accent-soft; спокойный, не ярко-фиолетовый), радиус 12; assistant — **открытый текст на canvas** без рамки/карточки, author-mark/timestamp мелким muted (без badge, без v1-акцента). Длинный ответ → 2–3 строки (line-clamp) + ссылка «Показать полностью» (`aria-expanded`), порог **~200 символов**; полный текст без изменений, короткие/user сообщения не сворачивать. В свёрнутом виде начало текста остаётся в DOM (e2e `/relevance/i`).
- **Tool calls:** одна тихая строка `<details data-testid="copilot-tool-calls">` → «Инструменты · 1»; внутри — простой текст/таблица без цветных badge; digest — во вложенном disclosure.
- **Suggestion:** белая карточка 16–18px radius, padding 18–20: тип (muted 12.5), заголовок/суть 15–16px 550, **одна мета-строка** (статус + техника/лог-источник без pill’ов), primary «Применить», ghost «Отклонить». Поля/AQL/таблица/static-check/digest — в `<details>` «Детали предложения». «Применить» — единственный primary в треде, пока карточка активна; «Отправить» в композере в этот момент secondary.
- **Composer:** компактный как в Monocode: белая rounded-панель (border + мягкая тень), textarea в верхней части, нижняя строка — select агента (quiet) + icon/compact кнопка отправки; placeholder «Спросите Copilot…». Убрать «Что умеет: …» и счётчик `0 / 4000` из основной строки (счётчик — `sr-only`/`title` или показывать только при >90% лимита; `maxlength=4000` сохранить). На 360 — одна колонка/стек, без overflow.
- **Empty state:** коротко + 2–3 чипа возможностей (`relevance`, `поля`, `AQL`), без стены.

### 5.3 Очередь ревью `/hunt-reviews` (и `/reviews`)

- Заголовок «Ревью охоты» + одна короткая подпись; вкладки H1/H2/H3 — тихие text-tabs с тонким underline accent, без pill-обёрток; счётчики — spare text.
- Layout: слева queue 300–340px; список — плоские rows с разделителями, без карточек-коробок; active row — accent-soft фон + 2–3px accent bar; item: название/суть (14–15px, 2–3 строки max), **1 meta-строка** (`T1059.001 · windows_sysmon · Ждёт ревью` или `… · уверенность низкая`), без filled-badge и без `PROPOSED` рядом с человеком-статусом.
- Справа sheet: белая карточка/полотно; заголовок, **1 meta-строка**, затем **primary «Принять» + ghost «На доработку» + ghost/danger-text «Отклонить»**. Никаких красных заливок. Всё остальное (заметка, привязка к клиенту/активу, поля, доказательства, author/reviewer/digest/self-review, origin) — в `<details>` «Подробности» / «Комментарий и привязка». «Открыть карточку» — quiet link справа сверху. Дубль статуса (в списке + на sheet) не делать: статус только в queue meta или в sheet meta, не в двух badge одновременно.
- Сохранить test-id (`hunt-review-item`, `hunt-review-note`, `hunt-review-accept`, `hunt-review-request-changes`, `hunt-review-reject`, `harness-origin-note` и т.д.); e2e, которые заполняют note, сначала открывают disclosure. `/reviews` — тот же светлый паттерн (очередь слева, drawer справа, digest в disclosure).
- Пусто: «Очередь пуста» + 1 строка + 2 чипа, белый/плоский блок.

### 5.4 Run `/run`

- Двухколоночный светлый layout: слева «Запуск» (select отчёта + кнопка) и «Запуски клиента» (простые rows, active accent-soft+bar, статус человеческим текстом, без pill); справа — основной run.
- Summary: h2 = название отчёта, **одна meta-строка** `H1 · Ждёт ревью · 5 из 20 этапов` (статус+этап+бюджет в одну строку; `harness-run-status`/`harness-run-stage` остаются в DOM с кодами; без двух badge). Кнопки: primary «Перейти к ревью» (WAITING_HUMAN), ghost «Отменить run» (без красной рамки), ghost «Спросить Copilot». Когда run выбран, «Запустить run» слева — secondary/disabled, чтобы на экране был **один** primary; когда run не выбран — primary только «Запустить run».
- «Что дальше» — одна muted-строка; ниже две тихие disclosure-строки: «Детали выполнения» (стадии/гейты/артефакты/события, закрыто по умолчанию) и «Технические детали» (ID/digest/idempotency/trigger, закрыто). Термины — quiet `<details>` «Термины и правила».
- Внутри деталей — те же данные, но спокойно: вертикальный stepper, gate-строки текстом, артефакты строками; без цветных пилюль и моноширинных стен.

### 5.5 Остальные 14 экранов

- Глобальные токены + переработка `styles.css`/`copilot.css`/`harness.css` переводят все страницы (Разведка, Лента, Гипотезы, На ревью, Хант-гипотезы, Организации, Онбординг, Отчёты, Agent Studio, Агенты, Сессии) в light-тему: белые карточки, серые границы, один accent, статусы — точка+текст, без pill-рядов; таблицы/формы — простые, с воздухом; технические блоки — в disclosure. Не оставлять тёмные пятна и hardcoded dark-hex в изменённых местах.
- Карточки: 1–2 мета-строки + 1 primary/ghost действие; вторичные действия — ghost/меню. Не менять логику/запросы/данные.
- Пустые состояния — единый компактный светлый `EmptyState` с 2–3 чипами (не кнопками).

## 6. Инварианты и тесты

- **Не трогать:** `backend/`, `contracts/`, `apps/analyst-web/src/api/generated.ts` (байт-стабилен), API-вызовы/хуки, routes (14 + скрытые), permissions/roles, логику H1/H2/H3, Apply≠approve, self-review/409/422, tenant-scope.
- **Сохранить:** все существующие `data-testid`/`data-*`; при необходимости добавлять новые. `harness-run-status` содержит человеческий статус и код; `harness-run-stage` — `H1 · Ревью гипотез`; `harness-terminology` с фразами про аналитическую/хант-гипотезу/ACCEPTED; `harness-origin-note` с analystId/reviewerId/self-review|403 внутри disclosure; `copilot-*`, `hunt-review-*`, `review-*`.
- **Адаптация тестов:** только по видимости/тексту/порогу/теме; сохранять все функциональные, SQL/audit, DOM/network проверки. Если note/ссылки ушли в disclosure — адаптированные e2e сначала открывают `<details>`. Если порог компактного Copilot стал 200 — обновить unit-фикстуру/порог. Vitest/build/lint/e2e должны быть зелёными.
- **API-инвариант:** сеть и JSON на `m11-demo`/`m12-copilot` идентичны базе `72c513f` (как в Verifier R1/R2); `git diff 72c513f..HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/hooks.ts apps/analyst-web/src/api/client.ts` пуст.
- **Denylist:** `node scripts/denylist-scan.mjs --require-all` по `apps/analyst-web/src` и `apps/analyst-web/e2e` (использовать существующий `.denylist-terms` из main repo через `DENYLIST_FILE`, не печатать термины) → exit 0, 0 hits.

## 7. Definition of Done / проверки

- [ ] Ветка `ui-redesign` от `ui-pass @ 72c513f`; merge в `main` — отдельным письменным GO после скринов.
- [ ] Light default, dark toggle работает и сохраняется; контраст WCAG AA (текст ≥4.5:1, границы/иконки ≥3:1).
- [ ] Один accent `#6D28D9`; нет разноцветных filled pill; статусы — точка+текст, один статус на сущность.
- [ ] Карточки: заголовок + 1–2 meta-строки + 1 primary + ghost; всё техническое — в `<details>`.
- [ ] Copilot: компактная шапка/сообщения/composer; ответы 2–3 строки (~200 символов) + «Показать полностью»; tool-calls в details; Apply primary, Discard ghost.
- [ ] Run: один статус + один primary CTA, детали/термины/UUID в disclosure.
- [ ] Очереди ревью: карточка = заголовок + 1 meta + 1 primary + ghost; без дубля badge; `/review`-смысл покрыт `/hunt-reviews` (+ `/reviews` тот же паттерн).
- [ ] Все 14 маршрутов работают и выглядят в light-теме; скрытые маршруты (`/work`) не сломаны.
- [ ] Vitest, build, lint — exit 0.
- [ ] Playwright: `ui-pass.spec.ts`, `m11-demo.spec.ts`, `m11-runtime.probe.spec.ts`, `m12-copilot.spec.ts` — exit 0; плюс `m1-runtime`, `m10-hunt-ui`, `m10-demo`, `m13-cti-loop` (если затронуты селекторы/видимость).
- [ ] API network/JSON идентичны базе `72c513f`; `contracts/analyst/openapi.json` и `generated.ts` байт-стабильны.
- [ ] Denylist — exit 0, 0 hits.
- [ ] Скриншоты:
  - **before** (тёмный `72c513f`): `docs/evidence/ui-redesign/before/{home,copilot,review}.png` (1440×900/оригинал; для before можно взять существующие `ui-tour` или снять с base);
  - **after** light: 1440×900 и 360×800 для `home` (`/` → `/intelligence`), `copilot` (`/copilot`), `review` (`/hunt-reviews`; при желании также `/reviews`);
  - обновить `docs/evidence/ui-pass/after-*.png` на light-тему в 1440×900/360×800, манифест `docs/evidence/UI-redesign.md` с before/after, командами/exit-кодами и denylist.
- [ ] Reviewer — UX/regression review (визуал, контраст, отсутствие logic/API изменений, evidence); Verifier — независимый runtime smoke Copilot/Run + API/JSON vs `72c513f`, denylist, проверка скриншотов.
- [ ] После PASS/READY — отчёт владельцу со скриншотами до/после для 3 экранов; merge в `main` только после его письменного GO.
