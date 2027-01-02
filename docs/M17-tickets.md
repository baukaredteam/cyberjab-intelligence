# M17 — Вертикальные tracer-bullet тикеты (/to-tickets)

- **База:** `origin/m15-multiagent @ 65363af` (аддендум владельца 2027-01-02 уточняет базу частей 1–5: было `82aa7e7`). `main = 4f02d38` не трогать.
- **Спецификация:** пакет Harith 01.01.2027 (5 частей + аддендум 2027-01-02). Этот документ — 19 тикетов M17. Смежные: `docs/UI-tickets.md` (33 UI + 7 BE-UI), `docs/ASST-tickets.md` (17 ASST, QC Shield), `docs/SRC-amendments.md` (SRC-P01…P14), `docs/KB-LEARN-tickets.md` (KB/LEARN фаза 1), `docs/M16-tickets.md` (§6 поправки, §7 ссылка).
- **Статус:** **APPROVED-BY-OWNER (объём утверждён Harith 01.01.2027); реализация не начата.** Реализация — только после merge M15 в `main` и отдельного письменного GO. Код, `main`, ветки, БД этим документом не меняются.
- **Формат каждого тикета:** Severity · Owner (role) · Scope · Depends on · Files touched · Type contracts · AC · TDD RED→GREEN · Verification command · Rollback condition · Collision owner.
- **Роли:** спека/тикеты — Architect; реализация — Engineer; schema/RLS/миграции — Engineer (db-delegation); runtime/E2E — Verifier; ревью — Reviewer; deslop — Comment Cleaner; PR — Refactor Specialist.

---

## 0. Жёсткие правила (входят в контракт КАЖДОГО тикета)

1. **Tenant только из session/job/token** — никогда из аргументов, MCP или LLM. RLS ENABLE+FORCE, definer-проекции. Межклиентские виды — **только** M16-12 (k-anon N ≥ 5) и M16-14 (`CROSS_TENANT_ANALYST`).
2. **Без сети и исполнения в домене.** Сервис не подключается к SIEM; AQL аналитик запускает вручную. `EXTERNAL_EXECUTE = DENY`; 0 `subprocess/eval/exec/socket` в новых модулях; 0 новых runtime-зависимостей.
3. **Без LLM на критическом пути.** Любой LLM-путь — за флагом, default off; детерминированный код — единственный владелец score/coverage/novelty/цитат. Решения H1–H3 принимает только человек; агенты создают черновики «Оставить / Отменить».
4. **Frozen-файлы не трогать:** `harness/contracts.py`, сигнатуры `hypothesis_evaluation.py`, правило `contentDigest`, `hypothesis_v2.py`, `gates.py`, `human_gates.py`, `cloud_model_adapter.py`, `cloud_model_config.py`, `vault_writer.py`, `multiagent/*`, `hunting/aql_static_check.py`, `intel/admiralty.py`. Расширять аддитивно; исключение — только ★ amendment на отдельный GO.
5. **Секреты** — только `SecretStr → VaultWriter → vault://` + маска; аудит без производных; ключ не возвращается API и не виден в UI.
6. **Облачные модели** — только после явного включения у клиента «разрешить облачные модели для данных этого клиента» (**по умолчанию выключено**; отсутствие записи = запрет); проверка на сервере перед каждым вызовом; облако выключено → модель внутри контура.
7. **OpenAPI только аддитивно;** golden-subset против базы = 0 изменений существующих путей/схем; `generated.ts` — только additive.
8. **Миграции** — линейная аддитивная цепочка **0063+** (M17/BE-UI; ASST — далее; SRC/KB — в той же цепочке), один держатель (Engineer db-delegation), `ENABLE+FORCE RLS`, definer-проекции, SQL-пробы. `0001–0062` не редактировать.
9. **Стек сохраняется:** React 19, Vite, TS, Tailwind 4, shadcn/Radix, TanStack Query, react-router.
10. **Не входит:** ежемесячный отчёт клиенту о ценности охоты; лаборатория валидации правил; новый стек OpenCTI/MISP; FlowViz (встраивание); KB-05 (экспорт в Obsidian).

---

## 1. Граф зависимостей, параллельность и карта коллизий

```text
merge M15 в main (0049…0051, M15-06a, M15-AUTH-01, M15-SVC-01*)
  │
  ├─ M17-REL-01 [профиль релевантности клиента + настройка облака/скрытия IOC]  [DDL 0063]
  │    ├─ M17-REL-02 [версионированные веса/пороги]              [DDL 0064]
  │    │    └─ M17-REL-03 [детерминированный движок R = Σ w·f] ← M16-02/05/06
  │    │         ├─ M17-REL-04 [множитель C из Admiralty]  (admiralty.py diff 0)
  │    │         └─ M17-REL-06 [объяснение «почему релевантно»]
  │    │              └─ M17-REL-07 [калибровка] ← M14-08
  │    └─ M17-REL-05 [уровни + шлюз кредитов] ← REL-03/04, M15-02a    [DDL 0066]
  │         └─ M17-R1 [утренняя сводка] ← REL-05/06, M16-09           [DDL 0068]
  ├─ M17-R2 [тепловая карта ATT&CK] ← M16-02/05/09                    [DDL 0069]
  ├─ M17-R4 [MCP-сервер, read-only] ← M16-04                          [DDL 0070]
  └─ M17-HUNT-01 [модель обоснования гипотезы для клиента] ← M16-01/02/06, REL-06
       ├─ M17-HUNT-02 [шаги охоты по этапам] ← HUNT-01
       │    ├─ M17-HUNT-03 [приём результатов QRadar по шагу] ← HUNT-02, M15-06a
       │    └─ M17-HUNT-04 [список охот и счётчики «нужно вам»] ← HUNT-02
       │         └─ M17-HUNT-05 [чат по охоте + @mention] ← HUNT-02, HUNT-07
       ├─ M17-HUNT-06 [граф атаки MITRE Attack Flow] ← HUNT-01, M16-05
       ├─ M17-HUNT-07 [конструктор агентов аналитика] ← M15-03, M15-OPS-01, HUNT-09
       ├─ M17-HUNT-08 [модель происхождения источников] ← M15 threadlinqs adapter
       └─ M17-HUNT-09 [реестр провайдеров и моделей] ← M15-03, REL-01   [DDL 0071+]
```

**Параллельность:** `REL-01 → REL-02 → REL-03 → {REL-04, REL-06}`; `REL-05` после `REL-03/04`; `HUNT-01` после `REL-06`; внутри HUNT — `HUNT-02 → {HUNT-03, HUNT-04}`, `HUNT-05` после `HUNT-02/07`; `HUNT-06/08/09` независимы после своих зависимостей. BE-UI — перед зависимым UI (см. `UI-tickets.md`).

**Карта коллизий (один Engineer на файл):**

| Общий ресурс | Владелец / порядок |
|---|---|
| `backend/alembic/versions/0063…0071+*` | **один держатель цепочки** (Engineer db-delegation), строго линейно: 0063 REL-01, 0064 REL-02, 0065 REL-03, 0066 REL-05, 0067 REL-07, 0068 R1, 0069 R2, 0070 R4, 0071+ HUNT и BE-UI; далее ASST; далее SRC и KB/LEARN фазы 1 |
| `backend/app/modules/relevance/**` (new) | `REL-01` задаёт контракты; `REL-02/03/04/05/06/07` — по одному файлу каждый |
| `backend/app/modules/hunting/**` (кроме `aql_static_check.py` — frozen M15-04a) | `HUNT-01/02/06` — по одному новому файлу; `M16-09` уже владеет `qradar_rule_export.py`/`telemetry_gaps.py` — строгая очередь |
| `backend/app/modules/assistant/**` (new) | ASST-01 задаёт точки расширения; HUNT-05/07, QC Shield — через них |
| `backend/app/modules/multiagent/**` | **frozen (M15)**; M17 только импортирует/аддитивно расширяет через новые модули; `model_gateway.py`/`skills_context.py`/`memory.py` — импорт, не правка |
| `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts` | аддитивно; владелец — тикет, добавляющий роут (BE-UI-01/02/03/05/06/07, HUNT-04/05) |
| `docs/evidence/M17-*.md`, `backend/tests/test_m17_*.py`, `fixtures/m17/*` | каждый тикет — свои новые файлы |

**Переиспользование реализованного M15 (не дублировать код):**
- **M15-06a** `backend/app/modules/multiagent/qradar_csv_import.py`, `closure_mapping.py` → M17-HUNT-03, UI-M17-15, UI-M17-26, BE-UI-06, SRC-P04.
- **M15-05** `backend/app/modules/multiagent/memory.py` → память QC Shield и KB/LEARN, с сохранением разделения личной памяти (ASST-07) и общего профиля клиента (LEARN-01).
- **M15-03** `backend/app/modules/multiagent/model_gateway.py`, `skills_context.py` → M17-HUNT-07, M17-HUNT-09, QC Shield. Облачные модели — по-прежнему только после явного включения для клиента.
- **M15-SVC-01** `backend/app/modules/feed_sync/**` и миграция `0050` → M17-REL-05, M17-HUNT-08.

---

## 2. Тикеты

### M17-REL-01 — Профиль релевантности клиента
- **Severity:** HIGH · **Owner (role):** Engineer (db-delegation)
- **Scope:** новые tenant-scoped таблицы рядом с профилем клиента (страна, сектор, стек, экспозиция, критичные активы, поставщики, PIR), справочник **ISIC Rev.4** + короткий список MSSP на русском; в профиле клиента — настройка «разрешить облачные модели для данных этого клиента» (**default off**) и необязательное скрытие IOC/имён хостов в **отдельной аддитивной таблице** профиля. RLS ENABLE+FORCE, definer-проекции, append-only. **DDL `0063`.**
- **Depends on:** merge M15; ★ GO на DDL `0063`/`EXPECTED_HEAD`. Поправка **SRC-P01** (паспорт PIR + общие требования MSSP отдельно).
- **Files touched:** `backend/app/modules/relevance/profile_models.py` (new), `backend/app/modules/relevance/profile_service.py` (new), `backend/alembic/versions/0063_relevance_profile.py` (new), `backend/tests/sql/0063_*.sql` (new), `backend/tests/test_m17_relevance_profile.py` (new), `fixtures/m17/isic/*` (new), `docs/evidence/M17-REL-01.md` (new). `0001–0062` не трогать.
- **Type contracts:** `CustomerRelevanceProfile {customerId, country, sectorIsic, stack, exposure, criticalAssets, suppliers, pirs}`; `CloudDataPolicy {customerId, cloudAllowed: bool = False, hideIoc: bool = False, hideHostnames: bool = False}` — `extra="forbid"`, frozen; отсутствие записи = запрет.
- **AC:**
  1. RLS; черновик не участвует в расчёте; новый и существующий клиент без настройки → облако запрещено.
  2. Профиль утверждает REVIEWER, автор ≠ ревьюер.
  3. Настройку облака/скрытия меняет ADMIN с аудитом; отключение действует сразу.
  4. Паспорт PIR (SRC-P01): решение, потребитель, уровень, срок пересмотра; общие требования MSSP — отдельно, без клиентских данных.
  5. `git diff --exit-code <base> -- backend/alembic/versions/00{01..62}*` = 0.
- **TDD RED→GREEN:** RED: SQL-проба падает на отсутствии таблиц + тест «нет записи → облако запрещено» → GREEN: `0063` + сервис.
- **Verification command:** `uv run --directory backend alembic upgrade head`; `psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0063_relevance_profile_probe.sql`; `uv run --directory backend pytest -q tests/test_m17_relevance_profile.py`.
- **Rollback condition:** любая ошибка RLS/definer, облако разрешено без записи или правка `0001–0062` → `git revert`, `alembic downgrade -1` (waiver `app.allow_m17_drop`), вернуть прежний `EXPECTED_HEAD`.
- **Collision owner:** Engineer (db-delegation); `relevance/**` — задаёт контракты для REL-02…07.

### M17-REL-02 — Версионированные веса и пороги
- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** версионированная конфигурация весов (гео .20, сектор .15, технологии .15, история актора .10, PIR .10, пригодность для охоты .10, критичность .05, экспозиция .05, sightings .05, поставщики .05) и порогов уровней; активация версии — человеком. **DDL `0064`.**
- **Depends on:** REL-01. Изменения действующих весов после запуска самообучения — по **LEARN-05** (золотой набор → TEAM_LEAD + REVIEWER).
- **Files touched:** `backend/app/modules/relevance/weights.py` (new), `0064_*` (new), тесты, evidence.
- **Type contracts:** `RelevanceWeights {version, weights: Mapping[str, float], thresholds}`; сумма весов = 1 (проверка схемой).
- **AC:** сумма весов = 1; версия активируется только человеком; неактивная версия не участвует в расчёте; `admiralty.py` diff 0.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_relevance_weights.py`.
- **Rollback condition:** активна версия с суммой ≠ 1 или автоактивация → revert REL-02.

### M17-REL-03 — Детерминированный движок оценки
- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** оценка «угроза × клиент»: `R = Σ w·f`; вклады сохраняются по признаку; изоляция клиентов. **DDL `0065`.**
- **Depends on:** REL-01/02, M16-02/05/06. Поправка **SRC-P01** (фактор PIR учитывает PIR клиента и общие требования MSSP с показом вклада).
- **Files touched:** `backend/app/modules/relevance/engine.py` (new), `0065_*`, тесты, evidence.
- **Type contracts:** `RelevanceScore {customerId, threatId, r: float, contributions: Mapping[str, float], weightsVersion}`; `extra="forbid"`, frozen.
- **AC:** воспроизводимо (одинаковые входы → одинаковый R); изоляция клиентов; 0 LLM; вклад каждого фактора сохранён.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_relevance_engine.py`.
- **Rollback condition:** невоспроизводимость, кросс-tenant утечка или LLM в расчёте → revert REL-03.

### M17-REL-04 — Множитель C из Admiralty
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** таблица C по метке Admiralty (HIGH 1.00, MODERATE 0.85, LOW 0.70; не подтверждено человеком — MODERATE с пометкой); **без арифметики над кодами** (ADR-009).
- **Depends on:** REL-02/03.
- **Files touched:** `backend/app/modules/relevance/admiralty_factor.py` (new), тесты, evidence.
- **AC:** `intel/admiralty.py` diff 0; C берётся из таблицы, не арифметикой над кодами.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_relevance_admiralty.py`; `git diff --exit-code <base> -- backend/app/modules/intel/admiralty.py`.
- **Rollback condition:** арифметика над кодами или правка `admiralty.py` → revert REL-04.

### M17-REL-05 — Уровни и шлюз кредитов
- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** уровни (≥70 «Охотиться», 50–69 «Уведомить», 30–49 «Наблюдать», <30 «Игнорировать»); открытие кредитов при «Охотиться»; в конце суток остаток дневного бюджета Threadlinqs — на «Уведомить» по убыванию релевантности, причина `END_OF_DAY_NOTIFY`, кредиты не переносятся. Переиспользует `feed_sync/**` и `0050`. **DDL `0066`.**
- **Depends on:** REL-03/04, M15-02a, M15-SVC-01. Поправка **SRC-P02** (уровень — рекомендация; решение человека записывается отдельно; журнал решений).
- **Files touched:** `backend/app/modules/relevance/credit_gate.py` (new), `0066_*`, тесты, evidence.
- **Type contracts:** `RelevanceLevel = Literal["HUNT","NOTIFY","WATCH","IGNORE"]`; журнал решений по паре «угроза × клиент» (SRC-P02).
- **AC:** бюджет ≤ 150/сутки; порядок трат записан; уровень — рекомендация, решение человека — отдельно; кредиты не переносятся.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_credit_gate.py`.
- **Rollback condition:** превышение бюджета, перенос кредитов или смешение рекомендации и решения → revert REL-05.

### M17-REL-06 — Объяснение «почему релевантно»
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** таблица вкладов по признаку, по-русски; сумма вкладов = R.
- **Depends on:** REL-03/05.
- **Files touched:** `backend/app/modules/relevance/explain.py` (new), тесты, evidence.
- **AC:** сумма вкладов = R; детерминировано; 0 LLM.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_relevance_explain.py`.
- **Rollback condition:** сумма вкладов ≠ R → revert REL-06.

### M17-REL-07 — Калибровка
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** обратная связь (решения SRC-P02, исходы SRC-P04, подсказка надёжности источников SRC-P08) и отчёт; калибровка на исходах — LEARN-05 (после пилота). **DDL `0067`.**
- **Depends on:** REL-05/06, M14-08. Новые веса после LEARN-05 утверждают **TEAM_LEAD + REVIEWER** после золотого набора.
- **Files touched:** `backend/app/modules/relevance/calibration.py` (new), `0067_*`, тесты, evidence.
- **AC:** без автоактивации; автор ≠ утверждающие; digest версии привязан к утверждению.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_relevance_calibration.py`.
- **Rollback condition:** автоактивация весов → revert REL-07.

### M17-R1 — Утренняя сводка
- **Severity:** MED · **Owner (role):** Engineer (+ Verifier для расписания)
- **Scope:** детерминированный снимок за сутки; шаблон задачи по расписанию QC Shield (ASST-14). **DDL `0068`.**
- **Depends on:** REL-05/06, M16-09. Поправки **SRC-P02, SRC-P11, SRC-P14**: в сводке — квартальная гипотеза, элементы без решения и зависшие, список «Уведомить клиента»; внутреннее уведомление аналитику — сразу; клиенту — только существующим порядком `products/`.
- **Files touched:** `backend/app/modules/relevance/daily_digest.py` (new), `0068_*`, тесты, evidence.
- **AC:** идемпотентно; без LLM; данные только текущего клиента; клиенту ничего не отправляется автоматически.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_daily_digest.py`.
- **Rollback condition:** неидемпотентность, LLM или автоматическая отправка клиенту → revert R1.

### M17-R2 — Тепловая карта ATT&CK
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** матрица покрытия по утверждённому инвентарю; `payload_only` не считается покрытием; разделение «наличие телеметрии / написанное правило / проверенное правило» (SRC-P06, SRC-P10). **DDL `0069`.**
- **Depends on:** M16-02/05/09.
- **Files touched:** `backend/app/modules/hunting/attack_heatmap.py` (new), `0069_*`, тесты, evidence.
- **AC:** `payload_only` ≠ покрытие; состояние не только цветом (см. UI-M17-14); детерминировано.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_attack_heatmap.py`.
- **Rollback condition:** `payload_only` засчитан как покрытие → revert R2.

### M17-R4 — MCP-сервер (read-only)
- **Severity:** LOW · **Owner (role):** Engineer
- **Scope:** фаза 1 — только чтение; tenant из токена; OIDC. **DDL `0070`.**
- **Depends on:** M16-04 (OIDC).
- **Files touched:** `backend/app/modules/mcp_server/**` (new), `0070_*`, тесты, evidence.
- **AC:** OIDC; tenant только из токена; read-only; без записи и исполнения.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_mcp_server.py`.
- **Rollback condition:** запись/исполнение или tenant из аргумента → revert R4.

### M17-HUNT-01 — Модель обоснования гипотезы для клиента
- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** аддитивное обоснование применимости к клиенту: этапы, покрытие, слепые зоны, опровержение; первоисточник `original_source {publisher, title, url, published_at}`, `quote`, `via_aggregator`.
- **Depends on:** M16-01/02/06, REL-06. Поправки **SRC-P03** (готовность телеметрии), **SRC-P13**, **SRC-P14** (квартальная гипотеза).
- **Files touched:** `backend/app/modules/hunting/hypothesis_justification.py` (new), тесты, evidence. `harness/**` — импорт, не правка.
- **Type contracts:** `OriginalSource {publisher, title, url, publishedAt}`; `viaAggregator` (внутренний ID только для аудита).
- **AC:** frozen diff 0; каждое утверждение с источником; внутренний ID агрегатора не отдаётся в API аналитика; нет первоисточника → бейдж «первоисточник не указан агрегатором», уверенность ≤ LOW; профиль/инвентарь подписаны датой обновления.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_hypothesis_justification.py`; `git diff --exit-code <base> -- backend/app/modules/harness`.
- **Rollback condition:** правка frozen, ID агрегатора в ответе аналитику или утверждение без источника → revert HUNT-01.

### M17-HUNT-02 — Шаги охоты по этапам
- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** шаги охоты (роли, ожидаемое, безобидное, пустой результат); контрольные точки только человеком. Поправки **SRC-P03, SRC-P05** (ADE), **SRC-P13** (перевод AQL Sysmon ↔ 4688 ↔ EDR без LLM).
- **Depends on:** HUNT-01.
- **Files touched:** `backend/app/modules/hunting/hunt_steps.py` (new), `backend/app/modules/hunting/telemetry_equivalence.py` (new, SRC-P13 — версионируемая карта YAML/JSON), тесты, evidence.
- **AC:** контрольные точки только человеком; перевод телеметрии декларативный, 0 LLM, 0 подключений к SIEM; условие не удаляется молча; поля одного клиента не попадают в AQL другого.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_hunt_steps.py`.
- **Rollback condition:** автоматическое решение H1–H3, LLM-перевод или слепая замена строк AQL → revert HUNT-02.

### M17-HUNT-03 — Приём результатов QRadar по шагу
- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** привязка CSV/вставки к шагу; переиспользует **M15-06a** `qradar_csv_import.py`/`closure_mapping.py`. Поправки **SRC-P04** (закрытие охоты, находки с адресатом), **SRC-P13** (вариант телеметрии в результате); закрытие запускает **KB-02**.
- **Depends on:** HUNT-02, M15-06a.
- **Files touched:** `backend/app/modules/hunting/hunt_result_import.py` (new), тесты, evidence.
- **AC:** CSV другого клиента отклонён; 0 подключений к SIEM; закрыть охоту может только человек; находка без адресата не сохраняется.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_hunt_result_import.py`.
- **Rollback condition:** кросс-tenant CSV принят или закрытие без человека → revert HUNT-03.

### M17-HUNT-04 — Список охот и счётчики «нужно вам»
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** read-API статусов охот и счётчиков; данные только текущего клиента.
- **Depends on:** HUNT-02. Поправка **SRC-P14** (аддитивный объект «квартальная гипотеза клиента» под RLS).
- **Files touched:** `backend/app/interfaces/analyst_api/hunt_routes.py` (new), `contracts/analyst/openapi.json` (аддитивно), тесты, evidence.
- **AC:** только текущий клиент; OpenAPI аддитивно (golden-subset 0 diff).
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_hunt_list_api.py`; `node scripts/check-openapi-additive.mjs`.
- **Rollback condition:** кросс-tenant данные или неаддитивный контракт → revert HUNT-04.

### M17-HUNT-05 — Чат по охоте и вызов агентов через @mention
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** чат QC Shield по охоте поверх существующих модулей `copilot/*`; @mention, черновики «Оставить/Отменить», аудит; цикл с вызовом инструментов — ASST-02. Общий API с ASST-02/ASST-05, без второго API.
- **Depends on:** HUNT-02, HUNT-07; цикл LLM — ASST-02.
- **Files touched:** `backend/app/interfaces/analyst_api/hunt_chat_routes.py` (new), тесты, evidence.
- **AC:** агент не решает H1–H3; tenant из сессии; аудит; ограничения системы.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_hunt_chat.py`.
- **Rollback condition:** агент меняет H1–H3 или tenant из текста → revert HUNT-05.

### M17-HUNT-06 — Граф атаки из отчёта (MITRE Attack Flow)
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** построение attack-flow из этапов отчёта; хранение в формате MITRE Attack Flow; проверка кодом; отрисовка — UI-M17-31 (React Flow/xyflow, MIT).
- **Depends on:** HUNT-01, M16-05.
- **Files touched:** `backend/app/modules/hunting/attack_flow.py` (new), тесты, evidence.
- **AC:** без внешних LLM; каждая техника с цитатой; узлы подписаны ATT&CK ID.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_attack_flow.py`.
- **Rollback condition:** техника без цитаты или внешний LLM → revert HUNT-06.

### M17-HUNT-07 — Конструктор агентов аналитика
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** имя, роль, инструкции, инструменты из реестра инструментов QC Shield (**ASST-01**), включая чтение ASST-03 и MCP-инструменты ASST-10, в пределах системного allowlist; модель из включённых в реестре провайдеров (облачная или внутри контура); утверждение REVIEWER (роль, инструкции) + ADMIN (модель, провайдер, инструменты); журнал облачных вызовов. Переиспользует **M15-03** `model_gateway.py`/`skills_context.py`.
- **Depends on:** M15-03, M15-OPS-01, HUNT-09.
- **Files touched:** `backend/app/modules/assistant/agents.py` (new), тесты, evidence.
- **AC:** инструмент вне списка или выключенная модель → отказ; allowlist и провайдеры меняет ADMIN; каждый облачный вызов в журнале (провайдер, модель, клиент, токены); автор не утверждает своего агента.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_agent_builder.py`.
- **Rollback condition:** выбор вне allowlist/выключенной модели или облако без включения клиента → revert HUNT-07.

### M17-HUNT-08 — Модель происхождения источников
- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** `original_source {publisher, title, url, published_at}` из `references[]` Threadlinqs (`title, url, type, date`), `quote`, `via_aggregator` (внутренний ID только для аудита); издатель выводится из домена ссылки и помечается как выведенный; поддержать обе формы `references` (объект и строка). Основная ссылка: сначала vendor/advisory/cisa/research, затем остальные; при равенстве — самая ранняя. Переиспользует `feed_sync/**`, `0050`.
- **Depends on:** M15 threadlinqs adapter (`threadlinqs_feed_port/v9_mapping.py`). Поправки **SRC-P08** (надёжность источника как подсказка), **SRC-P12**.
- **Files touched:** `backend/app/modules/intel/original_source.py` (new), тесты, evidence.
- **AC:** API аналитика не содержит ID агрегатора; `references` пуст → `original_source_missing`; нет даты → «дата не указана»; цитаты проверяет код.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_original_source.py`.
- **Rollback condition:** ID агрегатора в ответе аналитику или ссылка без проверки → revert HUNT-08.

### M17-HUNT-09 — Реестр провайдеров и моделей
- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** провайдеры (OpenAI, Anthropic, OpenRouter, OpenCode, внутри контура), ключи в хранилище секретов (`SecretStr → VaultWriter → vault://`), включённые модели, бейдж «облачная / внутри контура», журнал облачных вызовов; настройка клиента «разрешить облачные модели для данных этого клиента» (default off) + скрытие IOC/имён хостов. Реестр обслуживает QC Shield, память, чистку и расписание (ASST-02, 07, 08, 13). Переиспользует **M15-03** `model_gateway.py`. **DDL `0071+`.**
- **Depends on:** M15-03, REL-01. Поправка **SRC-P09** (перед сменой модели/провайдера — обязательный прогон тестового набора).
- **Files touched:** `backend/app/modules/assistant/provider_registry.py` (new), `backend/app/modules/assistant/model_audit.py` (new), `0071_*` (new), тесты, evidence.
- **AC:** ключ не читается через API; вызов выключенной модели → отказ; каждый облачный вызов записан (без содержимого и ключей); облако у клиента выключено → 0 облачных вызовов; без успешного прогона тестового набора новая модель не становится рабочей.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m17_provider_registry.py`.
- **Rollback condition:** ключ читается через API, облачный вызов без разрешения клиента или смена модели без прогона → revert HUNT-09.

---

## 3. Сводка AC и оценок

| Тикет | Severity | Слой | Depends on | DDL | Ключевой AC | ★ GO |
|---|---|---|---|---|---|---|
| REL-01 | HIGH | Relevance/DDL | merge M15 | 0063 | профиль клиента + политика облака default off; RLS | DDL 0063 |
| REL-02 | HIGH | Relevance/DDL | 01 | 0064 | веса версионированы; сумма = 1 | DDL 0064 |
| REL-03 | HIGH | Relevance/DDL | 01/02, M16-02/05/06 | 0065 | R = Σ w·f воспроизводимо; изоляция | DDL 0065 |
| REL-04 | MED | Relevance | 02/03 | — | C из таблицы Admiralty; `admiralty.py` diff 0 | — |
| REL-05 | HIGH | Relevance/DDL | 03/04, M15-02a | 0066 | уровни; бюджет ≤150/сутки; решение человека отдельно | DDL 0066 |
| REL-06 | MED | Relevance | 03/05 | — | сумма вкладов = R | — |
| REL-07 | MED | Relevance/DDL | 05/06, M14-08 | 0067 | без автоактивации; TEAM_LEAD+REVIEWER | DDL 0067 |
| R1 | MED | Digest/DDL | REL-05/06, M16-09 | 0068 | идемпотентно; без LLM | DDL 0068 |
| R2 | MED | Hunting/DDL | M16-02/05/09 | 0069 | `payload_only` ≠ покрытие | DDL 0069 |
| R4 | LOW | MCP/DDL | M16-04 | 0070 | read-only; tenant из токена | DDL 0070 |
| HUNT-01 | HIGH | Hunting | M16-01/02/06, REL-06 | — | первоисточник; frozen diff 0 | — |
| HUNT-02 | HIGH | Hunting | 01 | — | шаги; перевод телеметрии без LLM | — |
| HUNT-03 | HIGH | Hunting | 02, M15-06a | — | CSV клиента; закрытие человеком | — |
| HUNT-04 | MED | Hunting/API | 02 | — | только текущий клиент; OpenAPI аддитивно | — |
| HUNT-05 | MED | Hunting/API | 02/07, ASST-02 | — | агент не решает H1–H3 | — |
| HUNT-06 | MED | Hunting | 01, M16-05 | — | без внешних LLM; цитата на технику | — |
| HUNT-07 | MED | Assistant | M15-03, M15-OPS-01, HUNT-09 | — | allowlist; REVIEWER+ADMIN | — |
| HUNT-08 | HIGH | Intel | M15 adapter | — | без ID агрегатора в API | — |
| HUNT-09 | HIGH | Assistant/DDL | M15-03, REL-01 | 0071+ | ключ не читается; облако по клиенту | DDL 0071+ |

**Оценка (ориентир, дни одного Engineer):** REL-01 3–4 · REL-02 1–2 · REL-03 4–5 · REL-04 1 · REL-05 2–3 · REL-06 1–2 · REL-07 2–3 · R1 3–4 · R2 3–4 · R4 4–6 · HUNT-01 4–5 · HUNT-02 3–4 · HUNT-03 2–3 · HUNT-04 2 · HUNT-05 3–4 · HUNT-06 3 · HUNT-07 3–4 · HUNT-08 2–3 · HUNT-09 3–4.

---

## 4. Универсальные команды проверки (после GO на реализацию; сейчас НЕ запускались)

```powershell
uv run --directory backend pytest -q tests/test_m17_*.py
uv run --directory backend ruff check . ; uv run --directory backend mypy app ; uv run --directory backend lint-imports
node scripts/check-openapi-additive.mjs
git diff --exit-code <base> -- backend/alembic/versions/00{01..62}*
git diff --exit-code <base> -- backend/app/modules/harness/contracts.py backend/app/modules/harness/gates.py backend/app/modules/harness/human_gates.py backend/app/modules/intel/admiralty.py backend/app/modules/hunting/aql_static_check.py
```

---

## 5. Scope amendments и ★ GO

| Тикет | ★ | Граница |
|---|---|---|
| REL-01 | DDL `0063` + `EXPECTED_HEAD` | новые tenant-scoped таблицы профиля; `0001–0062` diff 0 |
| REL-02…07, R1, R2, R4, HUNT-09 | DDL `0064…0071+` | линейная аддитивная цепочка, один держатель |
| HUNT-01/02/06 | аддитивные модули `hunting/**` | `aql_static_check.py` (frozen M15-04a) и `hunting/contracts.py` — 0 diff |
| HUNT-04/05, BE-UI-* | additive OpenAPI | golden-subset 0 diff |

---

## 6. Открытые вопросы (OQ)

- **OQ-M17-01:** точная последовательность миграций `0063+` (HUNT/BE-UI/ASST/SRC/KB) фиксируется Architect по фактической последовательности реализации; развилок не создавать.
- **OQ-M17-02 (закрыт):** `LOGSOURCENAME`/`UTF8`/функции в `WHERE` и обязательный `LIMIT` для агрегатных запросов — **★ amendment AQL** (`docs/M16-tickets.md` §6/§6A) **реализован и влит** (`M15-04a-fix` @ `49da806`, merge `d30d753` в `m15-multiagent` → `main @ b84ef3c`); канонические L1-запросы учтены как PASS в `backend/tests/test_m15_aql_checker.py`.
