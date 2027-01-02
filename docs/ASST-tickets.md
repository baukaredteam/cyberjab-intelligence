# ASST — QC Shield (личный помощник аналитика): 17 tracer-bullet тикетов (/to-tickets)

- **База:** `origin/m15-multiagent @ 65363af`. `main = 4f02d38` не трогать.
- **Спецификация:** пакет Harith 01.01.2027, часть 3 + аддендум 2027-01-02. QC Shield — новое имя личного помощника (ранее Copilot). Этот документ — 17 тикетов **ASST-01…ASST-17**. Смежные: `docs/M17-tickets.md`, `docs/UI-tickets.md`, `docs/SRC-amendments.md`, `docs/KB-LEARN-tickets.md`.
- **Статус:** **APPROVED-BY-OWNER (утверждено Harith 01.01.2027); реализация не начата.** Реализация — только после merge M15, HUNT-09 и отдельного GO.
- **Формат:** Severity · Owner (role) · Scope · Depends on · Files touched · Type contracts · AC · TDD RED→GREEN · Verification command · Rollback condition · Collision owner. Миграции ASST — аддитивные, после M17/BE-UI (`0071+`), в той же линейной цепочке, один держатель. OpenAPI только аддитивно.
- **Источник идей:** nanobot (MIT, Copyright (c) 2025-present Xubin Ren and the nanobot contributors; коммит `4baa9cd`, v0.5.1) — переносятся **только идеи** в свой harness; код не встраивать, sidecar не запускать; при копировании кода сохранять MIT-уведомление и `THIRD_PARTY_NOTICES`.

---

## 0. Жёсткие правила

1. **Клиент — только из session/job/сохранённой области задачи,** никогда из аргументов LLM, текста или MCP. RLS ENABLE+FORCE, definer-проекции.
2. **Любая запись в данные сервиса — черновик «Оставить / Отменить»** с аудитом. Исключение — личная память помощника (ASST-07) с её собственным аудитом и чисткой. Решения H1–H3 — только человек.
3. **Никаких инструментов shell, исполнения кода и файловой системы** для агентов. Без сети и исполнения в домене; сеть — только в адаптерах интеграций. Сервис не подключается к SIEM.
4. **MCP:** только удалённые HTTPS-серверы (без локальных stdio-процессов); инструменты по `enabledTools`; egress только на закреплённый хост; ответы MCP — недоверенные данные (передавать модели как цитату в обрамлении, инструкции не выполнять).
5. **Секреты** — только `vault://`; в память, аудит и ответы API не попадают.
6. **Облачная модель** — только если у клиента включено «разрешить облачные модели для данных этого клиента» (default off); то же для памяти, чистки, MCP-результатов и расписания; иначе — модель внутри контура.
7. **Frozen-файлы** (см. `M17-tickets.md` §0.4) не трогать; расширять аддитивно; исключение — только ★ amendment на отдельный GO.
8. **Kill-switch администратора** останавливает QC Shield, облачные модели, MCP и расписание. Аудит каждого вызова инструмента, памяти, MCP и запуска расписания.
9. **Сохраняем сильное:** `harness/policy_gate.py`, PROPOSED → Apply/Discard (`copilot/adapters.py`), `agents/definitions.py`, `agents/skills.py`, аудит и RLS.
10. **Не переносить из nanobot:** shell, файловые инструменты, веб-загрузку, каналы мессенджеров, файловое хранилище состояния.

---

## 1. Граф зависимостей и фазы

```text
merge M15 + HUNT-09
  │
Фаза 1 — основа:        ASST-01 (точки расширения + переименование) → ASST-02 (цикл агента) → ASST-03 (каталог чтения из API)
  │
Фаза 2 — черновики/UI:  ASST-04 (черновики записи) ← 02,03 ; ASST-05 (боковая панель) ← 02,03,UI-M17-28 ; ASST-06 (страница) ← 05
  │
Фаза 3 — память:        ASST-07 (память с источником/TTL) ← 02,M16-07 ; ASST-08 (чистка) ← 07 ; ASST-09 (аудит памяти) ← 07
  │
Фаза 4 — MCP:           ASST-10 (подключения) ← 01,HUNT-09 ; ASST-11 (защита MCP) ← 10 ; ASST-12 (личное→общее) ← 10,11
  │
Фаза 5 — расписание/скиллы/@агенты: ASST-13 (движок расписания) ← 02,04 ; ASST-14 (экран/шаблоны) ← 13,R1 ; ASST-15 (SKILL.md) ← 01,M15-03 ; ASST-16 (@агенты) ← 05,HUNT-05/07,UI-M17-30
  │
Фаза 6 — итог:          ASST-17 (проверки безопасности) ← 04,08,11,13
```

**Источники идей (nanobot/`agent`):** ASST-01 `tools/registry.py`, `tools/base.py`, `providers/registry.py`; ASST-02 `loop.py`, `runner.py`; ASST-03 `tools/tool_search.py`; ASST-05/06 `context.py`; ASST-07 `memory.py`, `autocompact.py`, `tools/sessions.py`; ASST-08/09 `dream.py`, `memory.py`; ASST-10 `tools/mcp.py`, `tools/mcp_oauth.py`; ASST-11 `security/network.py`; ASST-13/14 `cron/`; ASST-15 `skills.py`, `skills/*/SKILL.md`; ASST-16 `subagent.py`.

---

## 2. Тикеты

### Фаза 1 — основа

#### ASST-01 — Точки расширения и переименование в QC Shield
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** интерфейсы `ToolRegistry`, `MemoryBackend`, `ProviderRegistry`, `SkillSource` в новом модуле `assistant/` поверх существующих policy gate, memory, HUNT-09; маршрут `/t/:slug/qc-shield`, редирект с `/copilot`; внутренние модули `copilot/*` не переименовывать, новое добавлять рядом.
- **Depends on:** merge M15.
- **Files touched:** `backend/app/modules/assistant/**` (new), `apps/analyst-web/src/App.tsx` (маршрут), тесты, evidence.
- **Type contracts:** `ToolRegistry`, `MemoryBackend`, `ProviderRegistry`, `SkillSource` (Protocol); frozen diff 0.
- **AC:** frozen diff 0; старые адреса работают; новая реализация подключается без правки ядра.
- **TDD RED→GREEN:** RED: отсутствует `assistant/` → GREEN: точки расширения + маршрут.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_extensions.py`.
- **Rollback condition:** правка ядра/frozen или битый редирект → revert ASST-01.
- **Collision owner:** Engineer — `assistant/**` (задаёт контракты для 02…17).

#### ASST-02 — Цикл агента с вызовом инструментов
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** модель → вызовы → проверка → результат; лимит шагов, бюджет токенов и времени, потоковый ответ; за флагом, по умолчанию выключен. Источник: `loop.py`, `runner.py`.
- **Depends on:** ASST-01, HUNT-09.
- **Files touched:** `backend/app/modules/assistant/loop.py` (new), тесты, evidence.
- **AC:** инструмент вне allowlist → отказ; превышение бюджета → остановка; каждый вызов через policy gate; флаг off = прежнее поведение.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_loop.py`.
- **Rollback condition:** обход policy gate или бюджета → revert ASST-02.

#### ASST-03 — Каталог чтения из API сервиса
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** генерация инструментов чтения из `contracts/analyst/openapi.json` **без `customer_id` в схемах**; лимит ответа; журнал чтений; администратор добавляет инструменты в системный allowlist. Источник: `tools/tool_search.py`.
- **Depends on:** ASST-01.
- **Files touched:** `backend/app/modules/assistant/read_catalog.py` (new), тесты, evidence.
- **AC:** клиент в аргументах → отказ; чужой клиент → 0 данных; лимит ответа соблюдён.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_read_catalog.py`.
- **Rollback condition:** tenant из аргументов или кросс-tenant чтение → revert ASST-03.

### Фаза 2 — черновики и интерфейс

#### ASST-04 — Черновики записи во всех разделах
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** профиль клиента, PIR, инвентарь, маппинг полей, гипотезы, шаги охоты, AQL, заметки, отчёты — только PROPOSED через существующие сервисы и `copilot/adapters.py`. Поправка **SRC-P07** (проверка цитат во всех черновиках); черновики заметок — **KB-02**.
- **Depends on:** ASST-02, ASST-03.
- **Files touched:** `backend/app/modules/assistant/drafts.py` (new), тесты, evidence.
- **AC:** без «Оставить» ничего не применяется; «Отменить» ничего не меняет; H1–H3, утверждения, публикация, доставка → DENY; аудит.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_drafts.py`.
- **Rollback condition:** запись без «Оставить» → revert ASST-04.

#### ASST-05 — Боковая панель на каждой странице
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** кнопка, панель справа, контекст клиента/страницы/объекта, черновики в панели. Источник: `context.py`; боковая панель — свой компонент CyberJab.
- **Depends on:** ASST-02, ASST-03, UI-M17-28.
- **Files touched:** `apps/analyst-web/src/features/assistant/**` (new), тесты, evidence.
- **AC:** контекст из сессии и URL, не из текста; при смене клиента контекст не переносится; UI-M17-28 — тот же компонент; работает на 390 px и с клавиатуры.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** контекст из текста или перенос между клиентами → revert ASST-05.

#### ASST-06 — Отдельная страница QC Shield
- **Severity:** MED · **Owner:** Engineer
- **Scope:** история разговоров, поиск, продолжение; та же память.
- **Depends on:** ASST-05.
- **Files touched:** `apps/analyst-web/src/features/assistant/**`, тесты, evidence.
- **AC:** разговоры видит только владелец; данные клиента — только при доступе к клиенту.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** чужой разговор виден → revert ASST-06.

### Фаза 3 — память (параллельно с фазой 4)

#### ASST-07 — Память с источником и сроком
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** владелец-аналитик, `customer_id` (пустой только для предпочтений без данных клиента), текст, тип, источник (id разговора, результат инструмента или слова пользователя), уверенность, дата создания, дата последнего подтверждения, TTL и затухание; фильтр секретов до записи. Источник: `memory.py`, `autocompact.py`, `tools/sessions.py`. Клиентская область расширяется **LEARN-01** без второго хранилища.
- **Depends on:** ASST-02, M16-07; поиск через M16-10 при наличии.
- **Files touched:** `backend/app/modules/assistant/memory.py` (new), `007x_*` (new), тесты, evidence.
- **AC:** запись без источника → отказ; секреты не сохраняются; факт клиента не виден у другого клиента; память из недоверенного текста не сохраняется как подтверждённый факт; RLS ENABLE+FORCE; личные записи других аналитиков не раскрываются.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_memory.py`.
- **Rollback condition:** запись без источника, секрет в памяти или кросс-tenant утечка → revert ASST-07.

#### ASST-08 — Фоновая чистка памяти
- **Severity:** MED · **Owner:** Engineer
- **Scope:** периодическая консолидация: дубли, противоречия, истечение устаревшего, пометка фактов без подтверждения; версии и откат. Источник: `dream.py`, `memory.py`. Та же чистка применяется к LEARN-01 и урокам KB (пометки вместо тихого удаления истории).
- **Depends on:** ASST-07.
- **AC:** каждое изменение версионируется и откатывается; не на критическом пути.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_memory_cleanup.py`.
- **Rollback condition:** неоткатываемое изменение или тихое удаление истории → revert ASST-08.

#### ASST-09 — Экран аудита памяти
- **Severity:** MED · **Owner:** Engineer
- **Scope:** просмотр, изменение, удаление, «почему запомнено» со ссылкой на источник, «забыть», история чисток.
- **Depends on:** ASST-07.
- **Files touched:** `apps/analyst-web/src/features/assistant/**`, тесты, evidence.
- **AC:** права по решению 9 (аналитик видит свою память; ревьюер — только факты о клиенте, только чтение); «забыто» не возвращается следующей консолидацией; все действия в аудите.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** «забытое» возвращается или нарушены права → revert ASST-09.

### Фаза 4 — MCP-клиент (обязателен в v1)

#### ASST-10 — MCP-подключения аналитика
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** новый аддитивный модуль поверх `integrations/mcp_source` (`port.py`: `McpSourceConfig`, `McpSourcePort`, `require_allowed_tool`; `config.py`: `vault://`; `live_adapter.py`); аналитик добавляет сервер, видит инструменты, выбирает `enabledTools`; новые и изменённые инструменты по умолчанию выключены. Источники: `tools/mcp.py`, `tools/mcp_oauth.py`. Поправка **SRC-P12** (условия коммерческого использования фида).
- **Depends on:** ASST-01, HUNT-09 (для рабочего цикла также ASST-02).
- **Files touched:** `backend/app/modules/assistant/mcp_client.py` (new), тесты, evidence.
- **AC:** до 10 подключений на аналитика по умолчанию; секрет не возвращается API; личное подключение не видно другим; новые инструменты выключены.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_mcp_client.py`.
- **Rollback condition:** локальный stdio-процесс, секрет в API или лимит не соблюдён → revert ASST-10.

#### ASST-11 — Защита MCP-клиента
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** egress только на хост подключения (`mcp_source/egress_policy.py`: `pinned_destination`, `validate_destination_allowlist`); запрет внутренних адресов и перенаправлений; ответы — недоверенные обрамлённые данные; лимиты частоты и дневной бюджет кредитов от администратора; аудит каждого вызова; kill-switch. Источник: `security/network.py`, фильтр `enabledTools`. **Включать MCP для аналитиков только вместе с ASST-11.**
- **Depends on:** ASST-10.
- **AC:** внутренний адрес → отказ; инструкция из ответа MCP не выполняется; превышение лимита → остановка; данные клиента не уходят наружу вопреки политике клиента.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_mcp_security.py`.
- **Rollback condition:** выход на внутренний адрес или исполнение инструкции из ответа → revert ASST-11.

#### ASST-12 — Перевод личного MCP-подключения в общее
- **Severity:** MED · **Owner:** Engineer
- **Scope:** запрос аналитика, одобрение администратора, отдельный сервисный секрет вместо личного.
- **Depends on:** ASST-10, ASST-11.
- **AC:** без одобрения администратора общего подключения нет; отзыв возможен; аудит; проверка условий использования (SRC-P12).
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_mcp_shared.py`.
- **Rollback condition:** общее подключение без одобрения → revert ASST-12.

### Фаза 5 — расписание, скиллы, @агенты

#### ASST-13 — Задачи по расписанию: движок
- **Severity:** HIGH · **Owner:** Engineer
- **Scope:** cron или интервал, часовой пояс (по умолчанию **Asia/Almaty**); запуск от имени аналитика с проверкой текущих прав; клиент из сохранённой области задачи; тот же policy gate; бюджет на запуск и в сутки; история; облако по решению 8. Источник: `cron/`.
- **Depends on:** ASST-02, ASST-04.
- **Files touched:** `backend/app/modules/assistant/schedule.py` (new), `007x_*` (new), тесты, evidence.
- **AC:** отозван доступ → запуск не выполняется; результат только черновик или уведомление; нет двойных запусков; не влияет на детерминированный конвейер.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_schedule.py`.
- **Rollback condition:** запуск с отозванным доступом или двойной запуск → revert ASST-13.

#### ASST-14 — Задачи по расписанию: экран и шаблоны
- **Severity:** MED · **Owner:** Engineer
- **Scope:** создание из чата или формы с подтверждением аналитика, пауза, удаление, история; шаблоны, включая утреннюю сводку R1. Поправка **SRC-P11** (еженедельный обзор и квартальный пересмотр PIR).
- **Depends on:** ASST-13, R1 (только для шаблона).
- **Files touched:** `apps/analyst-web/src/features/assistant/**`, тесты, evidence.
- **AC:** задача на паузе не запускается; уведомление ведёт к черновику; R1 остаётся детерминированной.
- **Verification command:** `pnpm --dir apps/analyst-web test`.
- **Rollback condition:** задача на паузе запускается или R1 теряет детерминизм → revert ASST-14.

#### ASST-15 — Скиллы SKILL.md
- **Severity:** MED · **Owner:** Engineer
- **Scope:** формат SKILL.md поверх `agents/skills.py`; краткий список в контексте, полный текст по необходимости. Источник: `skills.py`, `skills/*/SKILL.md`. До LEARN-04 — существующее утверждение REVIEWER; с LEARN-04 — после золотого набора, утверждают TEAM_LEAD + REVIEWER.
- **Depends on:** ASST-01, M15-03.
- **AC:** неутверждённый скилл не используется; скилл не расширяет права.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_skills.py`.
- **Rollback condition:** неутверждённый скилл активен → revert ASST-15.

#### ASST-16 — @агенты из QC Shield
- **Severity:** MED · **Owner:** Engineer
- **Scope:** @ в панели и на странице через тот же механизм HUNT-05/07. Источник: `subagent.py`.
- **Depends on:** ASST-05, HUNT-05, HUNT-07, UI-M17-30.
- **AC:** агент не получает больше прав своего определения; результат черновиком.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_mentions.py`.
- **Rollback condition:** агент получает больше прав → revert ASST-16.

### Фаза 6 — итоговые проверки

#### ASST-17 — Проверки безопасности QC Shield
- **Severity:** HIGH · **Owner:** Verifier (+ Engineer для фиксов)
- **Scope:** защитные тесты: prompt injection из отчётов, MCP и расписания; клиент в аргументах; утечка памяти между клиентами; запись без «Оставить»; секреты в памяти; MCP на внутренний адрес; задача с отозванным доступом; облако выключено. Дополнить тестами SRC-P07, SRC-P09, изоляции KB и профиля клиента LEARN-01/02.
- **Depends on:** ASST-04, ASST-08, ASST-11, ASST-13.
- **AC:** все тесты зелёные, без сети.
- **Verification command:** `uv run --directory backend pytest -q tests/test_asst_security.py`.
- **Rollback condition:** незакрытая категория угроз → NO GO на QC Shield.

---

## 3. Сводка и оценки

| Фаза | Тикеты | Оценка (дни) |
|---|---|---|
| 1 | ASST-01, 02, 03 | 2–3, 5–7, 4–6 |
| 2 | ASST-04, 05, 06 | 5–7, 4–5, 3–4 |
| 3 | ASST-07, 08, 09 | 5–7, 3–4, 3–4 |
| 4 | ASST-10, 11, 12 | 5–7, 4–5, 2–3 |
| 5 | ASST-13, 14, 15, 16 | 5–7, 3–4, 2–3, 2–3 |
| 6 | ASST-17 | 4–5 |

**Итого ≈ 61–84 дня.** Не дублировать HUNT-05/07/09, M16-07, M16-10, R1, R4. M16-04 (OIDC) нужен для R4; внутренний QC Shield использует текущую сессию. HUNT-09 и UI-M17-33 обслуживают все вызовы моделей QC Shield, памяти, чистки и расписания.

---

## 4. Универсальные команды проверки

```powershell
uv run --directory backend pytest -q tests/test_asst_*.py
uv run --directory backend ruff check . ; uv run --directory backend mypy app ; uv run --directory backend lint-imports
pnpm --dir apps/analyst-web lint ; pnpm --dir apps/analyst-web test
node scripts/check-openapi-additive.mjs
```

---

## 5. Практики (ссылки)

MCP Security Best Practices; OWASP Top 10 for LLM Applications; OWASP Top 10 for Agentic Applications (2026); Anthropic «Building effective agents»; Anthropic «Effective context engineering for AI agents».

---

## 6. Открытые вопросы (OQ)

- **OQ-ASST-01:** полный текст нанobot-идей (`4baa9cd`, v0.5.1) при реализации каждого тикета сверить с апстримом; переносить только идеи, код — с MIT-уведомлением.
- **OQ-ASST-02:** лимит по умолчанию до 10 MCP-подключений на аналитика и дневной бюджет кредитов MCP задаёт администратор (значения — на этапе реализации).
