# UI — Вертикальные tracer-bullet тикеты (/to-tickets)

- **База:** `origin/m15-multiagent @ 65363af`. `main = 4f02d38` не трогать.
- **Спецификация:** пакет Harith 01.01.2027 (части 1–2 + аддендум 2027-01-02). Этот документ — 33 UI + 7 BE-UI. Смежные: `docs/M17-tickets.md`, `docs/ASST-tickets.md`, `docs/SRC-amendments.md`, `docs/KB-LEARN-tickets.md`.
- **Статус:** **APPROVED-BY-OWNER (объём утверждён 01.01.2027); реализация не начата.** Реализация — только после merge M15 в `main` и отдельного GO.
- **Формат:** Severity · Owner (role) · Scope · Depends on · Files touched · Type contracts · AC · Verification command · Rollback condition · Collision owner. UI-тикеты — фронтенд; изменения контрактов — BE-UI или M17, OpenAPI только аддитивно.
- **Стек:** React 19, Vite, TS, Tailwind 4, shadcn/Radix, TanStack Query, react-router.

---

## 0. Жёсткие правила

1. **Клиент (tenant) — только из сессии/URL;** slug не даёт прав, сервер проверяет членство. Никакие запросы не смешивают кэш разных клиентов.
2. **Черновики мастеров — на сервере внутри контура;** в браузере черновики не хранятся.
3. **Без LLM на критическом пути;** решения H1–H3 — только человек; бейдж провенанса (ИИ / код / человек).
4. **Русский словарь** статусов и ошибок; обе темы (светлая/тёмная, default «как в системе»); доступность WCAG 2.2 AA, 390 px, клавиатура.
5. **OpenAPI аддитивно;** `generated.ts` — только additive.
6. **Старые адреса редиректят** на новые (вкладки/маршруты).
7. **Не входит:** ежемесячный отчёт клиенту о ценности охоты; FlowViz (только идея/формат MITRE Attack Flow).

---

## 1. Граф зависимостей и порядок фаз

```text
Фаза 0 (после merge M15): UI-M17-01, UI-M17-02, UI-M17-03, UI-M17-04   (BE-UI-04 вместе с UI-M17-01)
  │
Фаза 1 (основа): UI-M17-05, UI-M17-06, UI-M17-07, UI-M17-20
  │
Фаза 2 (клиент и навигация): UI-M17-08 ← UI-M17-01+BE-UI-04 ; UI-M17-09 ← M16-14 ; UI-M17-10 ← UI-M17-08
  │
Фаза 3 (очереди): UI-M17-11 ← UI-M17-10 ; UI-M17-12 ← UI-M17-11
  │
Фаза 4 (мастера): UI-M17-19 ← BE-UI-01 ; UI-M17-17 ← UI-M17-19+BE-UI-01+REL-01 ; UI-M17-18 ← UI-M17-19+BE-UI-02+M16-01/03
  │
Фаза 5 (рабочая область охоты): UI-M17-23 ← UI-M17-08/10+BE-UI-05 ;
  UI-M17-24 ← UI-M17-23+BE-UI-05+HUNT-01/06 ; UI-M17-25 ← UI-M17-23+HUNT-02 ;
  UI-M17-26 ← HUNT-03+BE-UI-06 ; UI-M17-27 ← BE-UI-06 ; UI-M17-28 ← HUNT-05+BE-UI-07 ;
  UI-M17-29 ← BE-UI-05 (+KB-01, LEARN-01) ; UI-M17-32 ← UI-M17-24+HUNT-01/08 ;
  UI-M17-33 ← HUNT-09+REL-01+BE-UI-01 ; UI-M17-30 ← HUNT-07 ; UI-M17-31 ← HUNT-06
  │
Фаза 6 (после backend): UI-M17-13 ← R1 (+SRC-P02/P14) ; UI-M17-14 ← R2 ; UI-M17-15 ← M15-06a ;
  UI-M17-16 ← M16-09 (+SRC-P05/P06) ; UI-M17-21 ← REL-06 ; UI-M17-22 ← M16-05/08
```

**BE-UI — перед зависимым UI:** BE-UI-01 (REL-01), BE-UI-02 (M16-01/03), BE-UI-03, BE-UI-04, BE-UI-05 (HUNT-01/02/04), BE-UI-06 (HUNT-03), BE-UI-07 (HUNT-05/07).

**Карта коллизий:** `apps/analyst-web/src/features/**` — по одной фиче на тикет; `workspace.tsx`/`App.tsx` (навигация) — строгая очередь UI-M17-01 → UI-M17-08 → UI-M17-10; `src/api/generated.ts` — только тикет, добавляющий роут; `src/i18n/ru.ts` — владелец UI-M17-03, остальные добавляют ключи аддитивно.

---

## 2. Тикеты

### UI фаза 0 — Исправления

#### UI-M17-01 — Клиент в адресе и безопасная смена клиента
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** маршруты `/t/:slug/…`, запоминание клиента, combobox с поиском и цветной меткой, ⌘K; при смене клиента на детальной странице — переход к списку нового клиента; не выбирать автоматически другого клиента; старые адреса редиректят.
- **Depends on:** BE-UI-04.
- **Files touched:** `apps/analyst-web/src/features/workspace/**`, `src/App.tsx`, `src/i18n/ru.ts`, `e2e/**`.
- **AC:** перезагрузка сохраняет клиента; нет «Not found»; старые адреса редиректят; e2e на двух клиентов; кэш разных клиентов не смешивается.
- **Verification command:** `pnpm --dir apps/analyst-web test`; e2e на двух клиентов.
- **Rollback condition:** действие выполнено не у того клиента → revert UI-M17-01.

#### UI-M17-02 — Копирование AQL на карточке
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** `AqlBlock`: AQL открыт, кнопки «Копировать AQL», «Как запустить в QRadar».
- **Depends on:** —.
- **AC:** кнопка видна без раскрытия; копируется точный текст; позже переносится в шаги UI-M17-25.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** копируется не точный текст → revert UI-M17-02.

#### UI-M17-03 — Русские статусы и ошибки
- **Severity:** MED · **Owner:** Engineer
- **Scope:** единый словарь `src/i18n/ru.ts` (Forbidden/Not found/PASS/not executed → русские слова).
- **Depends on:** —.
- **AC:** английских кодов в видимом тексте нет.
- **Verification command:** `pnpm --dir apps/analyst-web lint`.
- **Rollback condition:** английские коды в видимом тексте → revert UI-M17-03.

#### UI-M17-04 — Онбординг: один заголовок
- **Severity:** LOW · **Owner:** Engineer
- **Scope:** один заголовок «Источники логов · клиент»; убрать «Загрузка тредов…».
- **AC:** один `h1`; нет слова «тредов».
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** два `h1` → revert UI-M17-04.

### UI фаза 1 — Основа

#### UI-M17-05 — Единый слой токенов, светлая и тёмная темы
- **Severity:** MED · **Owner:** Engineer
- **Scope:** один слой переменных (severity/TLP/провенанс/цвета клиентов), режим «как в системе» + переключатель; выбор сохраняется.
- **AC:** новые пары проходят AA в обеих темах.
- **Verification command:** `pnpm --dir apps/analyst-web lint`; проверка контраста.
- **Rollback condition:** провал AA в теме → revert UI-M17-05.

#### UI-M17-06 — Бейдж провенанса
- **Severity:** MED · **Owner:** Engineer
- **Scope:** `ProvenanceBadge` (ИИ / код / человек).
- **AC:** бейдж на разведке, карточке/охоте и H1.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** источник утверждения неразличим → revert UI-M17-06.

#### UI-M17-07 — Ленивая загрузка маршрутов
- **Severity:** MED · **Owner:** Engineer
- **Scope:** `React.lazy` по маршрутам.
- **AC:** стартовый JS ≤ 300 КБ.
- **Verification command:** `pnpm --dir apps/analyst-web build`.
- **Rollback condition:** стартовый JS > 300 КБ → revert UI-M17-07.

#### UI-M17-20 — Доступность и 390 px
- **Severity:** LOW · **Owner:** Engineer
- **Scope:** правки адаптива, фокус 2 px, `aria-live`; обрезанные DEV-переключатель и вкладка H3.
- **Depends on:** UI-M17-05.
- **AC:** WCAG 2.2 AA на ключевых экранах.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** регресс доступности → revert UI-M17-20.

### UI фаза 2 — Клиент и навигация

#### UI-M17-08 — Переключатель клиента с меткой
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** combobox с поиском, цветная полоса клиента, slug в адресе.
- **Depends on:** UI-M17-01, BE-UI-04.
- **AC:** клиент виден на каждом экране и на 390 px.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** клиент неразличим → revert UI-M17-08.

#### UI-M17-09 — «Все клиенты»
- **Severity:** MED · **Owner:** Engineer
- **Scope:** режим только чтения для `CROSS_TENANT_ANALYST`.
- **Depends on:** M16-14.
- **AC:** без роли пункта нет; действия изменения недоступны.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** доступ к изменению без роли → revert UI-M17-09.

#### UI-M17-10 — Навигация по задачам и вкладки старых разделов
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** группы Сегодня / Охота / Разведка / Клиенты / Настройка; «Охота»: Гипотезы / Гипотезы анализа / Запуски / Ревью; «Очередь ревью»: H1 / H2 / H3 / Ревью анализа; «Copilot» → «QC Shield», маршрут `/t/:slug/qc-shield`, редирект с `/copilot`; внутренние модули `copilot/*` не переименовывать; раздел «База знаний» — KB-01.
- **Depends on:** UI-M17-08.
- **AC:** дублей нет; старые адреса открывают нужную вкладку.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** дубли/битые редиректы → revert UI-M17-10.

### UI фаза 3 — Очереди

#### UI-M17-11 — Очередь H1 с фильтрами
- **Severity:** MED · **Owner:** Engineer
- **Scope:** TanStack Table, фильтры в адресе, поиск.
- **Depends on:** UI-M17-10.
- **AC:** массовое действие только внутри одного клиента.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** массовое действие между клиентами → revert UI-M17-11.

#### UI-M17-12 — Горячие клавиши и ⌘K
- **Severity:** LOW · **Owner:** Engineer
- **Scope:** J/K, Enter, C, ⌘K, ?.
- **Depends on:** UI-M17-11.
- **AC:** список по «?»; в полях ввода не срабатывают.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** клавиши срабатывают в полях ввода → revert UI-M17-12.

### UI фаза 4 — Мастера

#### UI-M17-19 — Каркас мастеров
- **Severity:** MED · **Owner:** Engineer
- **Scope:** Stepper, серверный черновик, ошибки под полями.
- **Depends on:** BE-UI-01.
- **AC:** черновик хранится только на сервере внутри контура.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** черновик в браузере → revert UI-M17-19.

#### UI-M17-17 — Мастер новой организации
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** 9 шагов (данные, география, сектор ISIC, технологии и экспозиция, критичные активы, PIR, поставщики, логи, проверка); настройка облачных моделей клиента (default off). Поправка **SRC-P01** (паспорт PIR).
- **Depends on:** UI-M17-19, BE-UI-01, REL-01.
- **AC:** черновик на сервере; отправка PROPOSED; утверждает REVIEWER.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** отправка без REVIEWER или черновик в браузере → revert UI-M17-17.

#### UI-M17-18 — Мастер загрузки логов
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** копируемые AQL (версия L1), drag-and-drop с автоопределением режима (также Windows XML/JSON, сырой лог), предпросмотр, источники, QID, маппинг (normalized / custom_property / payload_only), неизвестный формат, diff. Поправки **SRC-P13** (вариант телеметрии).
- **Depends on:** UI-M17-19, BE-UI-02, M16-01/03.
- **AC:** режим определяется верно; лимит 1 МиБ; EVTX отклонён с подсказкой; сырые образцы удаляются после разбора.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** неверный режим или приём EVTX → revert UI-M17-18.

### UI фаза 5 — Рабочая область охоты (одобрена как замена карточки)

#### UI-M17-23 — Каркас рабочей области охоты
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** левое дерево охот клиента со счётчиками «нужно вам», шапка, вкладки Сводка / Работа / Доказательства / Контекст, место под чат (панель QC Shield в рамках охоты). Поправка **SRC-P14** (квартальная гипотеза клиента).
- **Depends on:** UI-M17-08, UI-M17-10, BE-UI-05.
- **AC:** счётчики верные; данные только текущего клиента.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** данные другого клиента → revert UI-M17-23.

#### UI-M17-24 — Вкладка «Сводка»: почему гипотеза сработает у этого клиента
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** контекст угрозы, граф атаки (MITRE Attack Flow), подверженность, телеметрия, слепые зоны, этапы и покрытие, разбивка релевантности, что опровергнет. Поправки **SRC-P03** (готовность телеметрии), **SRC-P13**.
- **Depends on:** UI-M17-23, BE-UI-05, HUNT-01, HUNT-06.
- **AC:** каждое утверждение о клиенте со ссылкой на источник; sightings только своего клиента + обезличенная строка при N ≥ 5.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** утверждение без источника или sightings чужого клиента → revert UI-M17-24.

#### UI-M17-25 — Вкладка «Работа»: шаги по этапам
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** список шагов: контрольные точки H1/H2/H3, AQL этапа с копированием, попадание/безобидно/если пусто, черновики агентов «Оставить / Отменить». Поправки **SRC-P05** (ADE), **SRC-P13**.
- **Depends on:** UI-M17-23, HUNT-02.
- **AC:** решения только человеком; AQL копируется на каждом шаге.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** автоматическое решение H1–H3 → revert UI-M17-25.

#### UI-M17-26 — Загрузка результатов QRadar по шагу
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** CSV или вставка таблицы к шагу. Поправка **SRC-P04** (закрытие охоты).
- **Depends on:** HUNT-03, BE-UI-06.
- **AC:** CSV другого клиента отклоняется.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** приём CSV чужого клиента → revert UI-M17-26.

#### UI-M17-27 — Вкладка «Доказательства»
- **Severity:** MED · **Owner:** Engineer
- **Scope:** таблица, лента времени, граф, панель сущности.
- **Depends on:** BE-UI-06.
- **AC:** данные только из загруженных результатов.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** данные вне загруженных результатов → revert UI-M17-27.

#### UI-M17-28 — Правая панель чата по охоте с @mention
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** боковая панель QC Shield, ограниченная текущей охотой; общий компонент с ASST-05, отдельный чат не делать; @mention своих агентов, черновики «Оставить / Отменить», журнал. Поправка **SRC-P07** (проверка цитат).
- **Depends on:** HUNT-05, BE-UI-07.
- **AC:** агент не меняет H1–H3; tenant из сессии.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** агент меняет H1–H3 → revert UI-M17-28.

#### UI-M17-29 — Вкладка «Контекст» и журнал
- **Severity:** MED · **Owner:** Engineer
- **Scope:** профиль, инвентарь, источники и доверие, похожие охоты, журнал. Поправки **KB-01** (обратные ссылки), **LEARN-01** (профиль памяти клиента).
- **Depends on:** BE-UI-05.
- **AC:** журнал неизменяем.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** изменяемый журнал → revert UI-M17-29.

#### UI-M17-32 — Первоисточники и понятная релевантность
- **Severity:** MED · **Owner:** Engineer
- **Scope:** блок источника: издатель, название, дата, ссылка на оригинал, цитата; «получено через агрегатор» мелко; «Релевантность NN / 100 · уровень» с подсказкой и разбивкой. Поправки **SRC-P07**, **SRC-P08**.
- **Depends on:** UI-M17-24, HUNT-01, HUNT-08.
- **AC:** ID агрегатора нет в видимом тексте; оценка подписана словом и цветом.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** ID агрегатора виден → revert UI-M17-32.

#### UI-M17-33 — «Провайдеры моделей» (администратор)
- **Severity:** MED · **Owner:** Engineer
- **Scope:** администратор добавляет провайдера и API-ключ (ключ в хранилище, не показывается), включает модели; журнал облачных вызовов (включая QC Shield, память, расписание); управление по клиентам: «разрешить облачные модели для данных этого клиента» (default off) и скрытие IOC/имён хостов. Поправка **SRC-P09** (тестовый набор).
- **Depends on:** HUNT-09, REL-01, BE-UI-01.
- **AC:** ключ не возвращается API и не виден в UI; аналитик видит только включённые модели; видно, у каких клиентов разрешено облако.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** ключ виден/возвращается API → revert UI-M17-33.

#### UI-M17-30 — Настройка «Агенты»: конструктор агентов аналитика
- **Severity:** MED · **Owner:** Engineer
- **Scope:** имя, роль, инструкции, инструменты из реестра QC Shield (ASST-01), включая чтение ASST-03 и MCP-инструменты ASST-10, в пределах системного allowlist; выбор модели из включённых (облачные/внутри контура) с бейджем, предупреждение «что покинет контур».
- **Depends on:** HUNT-07.
- **AC:** нельзя выбрать инструмент вне списка или выключенную модель; перед облачным вызовом показано, что уходит; утверждают ревьюер и администратор.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** выбор вне allowlist/выключенной модели → revert UI-M17-30.

#### UI-M17-31 — Граф атаки из отчёта
- **Severity:** MED · **Owner:** Engineer
- **Scope:** блок в «Сводке», отрисовка React Flow (MIT), данные в формате MITRE Attack Flow; FlowViz не встраивается.
- **Depends on:** HUNT-06.
- **AC:** граф строится без внешних LLM; узлы подписаны ATT&CK ID.
- **Verification command:** `pnpm --dir apps/analyst-web build`.
- **Rollback condition:** внешний LLM или отсутствие ATT&CK ID → revert UI-M17-31.

### UI фаза 6 — Новые экраны после backend

#### UI-M17-13 — Экран «Сегодня» (R1)
- **Severity:** MED · **Owner:** Engineer
- **Scope:** сводка релевантности за сутки. Поправки **SRC-P02**, **SRC-P14**.
- **Depends on:** R1.
- **AC:** данные только текущего клиента.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** данные другого клиента → revert UI-M17-13.

#### UI-M17-14 — Покрытие ATT&CK (R2)
- **Severity:** MED · **Owner:** Engineer
- **Scope:** тепловая карта и пробелы. Поправка **SRC-P10** (метрики; покрытие разделяет телеметрию/написанное/проверенное правило).
- **Depends on:** R2.
- **AC:** состояние не только цветом.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** состояние только цветом → revert UI-M17-14.

#### UI-M17-15 — Результаты охоты
- **Severity:** MED · **Owner:** Engineer
- **Scope:** AQL охоты, контрольный AQL, CSV. Поправка **SRC-P04**.
- **Depends on:** M15-06a.
- **AC:** CSV проверяется на клиента.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** CSV без проверки клиента → revert UI-M17-15.

#### UI-M17-16 — Черновик правила QRadar (R3)
- **Severity:** MED · **Owner:** Engineer
- **Scope:** черновик PROPOSED. Поправки **SRC-P05** (ADE), **SRC-P06** (V0–V2).
- **Depends on:** M16-09.
- **AC:** виден провенанс; виден уровень проверки.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** отсутствие провенанса → revert UI-M17-16.

#### UI-M17-21 — Объяснение релевантности
- **Severity:** LOW · **Owner:** Engineer
- **Scope:** таблица вкладов.
- **Depends on:** REL-06.
- **AC:** сумма вкладов = R.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** сумма ≠ R → revert UI-M17-21.

#### UI-M17-22 — Страницы акторов и IOC
- **Severity:** LOW · **Owner:** Engineer
- **Scope:** актор, IOC, связи, sightings клиента.
- **Depends on:** M16-05/08.
- **AC:** только данные своего клиента.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** данные чужого клиента → revert UI-M17-22.

### BE-UI — перед зависимым UI

#### BE-UI-01 — Создание организации, поля профиля, серверный черновик
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** POST организации, поля REL-01, черновик на сервере; API чтения/изменения настройки облачных моделей и скрытия данных клиента.
- **Depends on:** REL-01.
- **AC:** RLS; черновик не в расчёте; изменение настройки аудируется; tenant из сессии.
- **Verification command:** `uv run --directory backend pytest -q tests/test_be_ui_01_org.py`; `node scripts/check-openapi-additive.mjs`.
- **Rollback condition:** черновик в расчёте или tenant из аргумента → revert BE-UI-01.

#### BE-UI-02 — Загрузка файлов CSV/XML, определение режима, diff
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** приём файла, определение режима, diff инвентаря; переиспользует M16-01/03.
- **Depends on:** M16-01/03.
- **AC:** обе формы AQL-выгрузок распознаются.
- **Verification command:** `uv run --directory backend pytest -q tests/test_be_ui_02_upload.py`.
- **Rollback condition:** нераспознанная форма или приём EVTX → revert BE-UI-02.

#### BE-UI-03 — Признак «объект другого клиента» в 404
- **Severity:** LOW · **Owner:** Engineer
- **Scope:** аддитивное поле в ошибке.
- **AC:** не раскрывает недоступного клиента.
- **Verification command:** `uv run --directory backend pytest -q tests/test_be_ui_03_404.py`.
- **Rollback condition:** раскрытие существования клиента → revert BE-UI-03.

#### BE-UI-04 — Slug, цвет и сектор в списке клиентов
- **Severity:** MED · **Owner:** Engineer
- **Scope:** поля slug/цвет/сектор, редирект старого slug.
- **AC:** slug уникален и неизменяем до переименования; доступ по членству в сессии.
- **Verification command:** `uv run --directory backend pytest -q tests/test_be_ui_04_slug.py`.
- **Rollback condition:** slug даёт права или не редиректит → revert BE-UI-04.

#### BE-UI-05 — Read-API обоснования, шагов и контекста охоты
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** аддитивные эндпоинты.
- **Depends on:** HUNT-01/02/04.
- **AC:** RLS; frozen diff 0.
- **Verification command:** `uv run --directory backend pytest -q tests/test_be_ui_05_hunt_read.py`.
- **Rollback condition:** кросс-tenant чтение → revert BE-UI-05.

#### BE-UI-06 — Результаты по шагу и сущности
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** загрузка к шагу, сущности; переиспользует M15-06a.
- **Depends on:** HUNT-03.
- **AC:** проверка клиента.
- **Verification command:** `uv run --directory backend pytest -q tests/test_be_ui_06_results.py`.
- **Rollback condition:** CSV чужого клиента принят → revert BE-UI-06.

#### BE-UI-07 — API чата охоты и @mention агентов
- **Severity:** MED · **Owner:** Engineer
- **Scope:** сессии чата, вызов агента, черновики; общий API чата QC Shield, сессия ограничена охотой (ASST-02, ASST-05), без второго API.
- **Depends on:** HUNT-05/07.
- **AC:** аудит; ограничения системы.
- **Verification command:** `uv run --directory backend pytest -q tests/test_be_ui_07_chat.py`.
- **Rollback condition:** второй API или обход ограничений → revert BE-UI-07.

---

## 3. Сводка и оценки

| Группа | Тикеты | Оценка (дни) |
|---|---|---|
| Фаза 0 | UI-M17-01, 02, 03, 04 | 2–3, 1, 1–2, 0.5 |
| Фаза 1 | UI-M17-05, 06, 07, 20 | 2, 1, 1, 1–2 |
| Фаза 2 | UI-M17-08, 09, 10 | 2, 2, 2–3 |
| Фаза 3 | UI-M17-11, 12 | 2–3, 1–2 |
| Фаза 4 | UI-M17-19, 17, 18 | 2, 4–5, 4–5 |
| Фаза 5 | UI-M17-23…33 | по тикету |
| Фаза 6 | UI-M17-13…22 | по тикету |
| BE-UI | 01…07 | 3, 2–3, 1, 1–2, 2, 2, 2 |

---

## 4. Универсальные команды проверки

```powershell
pnpm --dir apps/analyst-web lint
pnpm --dir apps/analyst-web test
pnpm --dir apps/analyst-web build
node scripts/check-openapi-additive.mjs
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts
```

---

## 5. Открытые вопросы (OQ)

- **OQ-UI-01:** порядок фаз 4–5 зависит от готовности backend (BE-UI-*, M16, REL-01, HUNT-*); фазы 0–3 идут после merge M15 без ожидания.
- **OQ-UI-02:** UI-M17-18 (мастер логов) согласуется с M16-01/03 по одному контракту выгрузки (3 режима, канонические L1 AQL, маппинг полей).
