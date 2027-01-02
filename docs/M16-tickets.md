# M16 — Вертикальные tracer-bullet тикеты (/to-tickets)

- **База:** `main @ bbf618e` (merge M14-07) **+ merge M15** (`m15-multiagent`, миграции `0049…0051`, `M15-06a`, `M15-AUTH-01`). Пока M15 не влит, все пути/head в этом документе — целевые; реализация M16 начинается только после merge M15.
- **Спецификация:** этот документ; grill выполнен по `/grill-with-docs` против реального кода (`cyberjab-intelligence @ bbf618e`) и справочника ролей `docs/reference/agent-department.md` (ветка `m15-multiagent`, коммит `b73f145`). Отдельный grill-spec не создавался: все развилки и конфликты инвариантов закрыты в §5–§6 этого файла.
- **Статус:** PROPOSED, **ревизия 2027-01-01** (11 пунктов владельца + закрытие OQ-16-01/03/04/05 владельцем 2027-01-01). **GO на реализацию M16 не дан; порядок: M14-08 evidence → M15-02a receipt → merge M15 в `main` → затем отдельный GO на реализацию M16.** Код, `main`, ветки, worktree и БД этим документом **не меняются**; реализацию M16 не начинать.
- **Количество тикетов:** 14 (`M16-01…M16-13` + `M16-14` CROSS_TENANT_ANALYST) + раздел **M17 (Later)** в §7. Severity — из плана M16.
- **Роли (agent-department.md §4):** спека и тикеты — **Architect** (этот документ); реализация — **Engineer**; schema/RLS/миграции — **Engineer (db-delegation)**; runtime/E2E — **Verifier**; двухосевой ревью — **Reviewer**; deslop — **Comment Cleaner**; PR — **Refactor Specialist**. Пайплайн каждого тикета: `Engineer → CLEAN → VERIFY → REVIEW → PR` со своим `docs/evidence/M16-XX.md`.
- **Формат каждого тикета:** **Severity · Owner (role)** · Scope · Depends on · Files touched · Type contracts · AC · TDD RED→GREEN · Verification command · Rollback condition · Collision owner.

---

## 0. Жёсткие правила (входят в контракт КАЖДОГО тикета)

1. **Не удалять существующее.** 51 миграция `0001–0051`, RLS ENABLE+FORCE, definer-проекции, multi-tenant, H1–H3, G0–G5, `CloudModelAdapter` (4 поля ≤2048 B), `VaultWriter`, `socket_guard`, denylist, backend/frontend тесты сохраняются без изменений. ★ Изменения границы — только по отдельному GO (§6).
2. **Frozen v2 не трогать:** `backend/app/modules/harness/contracts.py`, сигнатуры `hypothesis_evaluation.py`, правило `contentDigest`, `hypothesis_v2.py`, `gates.py`, `human_gates.py`, `cloud_model_adapter.py`, `vault_writer.py` — `git diff --exit-code <base>` = 0. Любое исключение — только ★ amendment в §6.
3. **Frozen M15:** `multiagent/*` (0049) и `hunting/aql_static_check.py` (M15-04a) не переписывать; M16 только импортирует/расширяет аддитивно и по очереди (см. §1).
4. **Миграции:** `0001–0051` не редактировать; новые — только линейные аддитивные `0052+` (M16-01 → `0052`), с `ENABLE+FORCE RLS`, definer-проекциями и SQL-пробами. Синхронизация `EXPECTED_HEAD`/head-pin'ов — **отдельным механическим коммитом** по образцу `M15-01b`, владелец — держатель цепочки миграций M16; номер `M16-XX` не занимает.
5. **Tenant — только из session/job, никогда из аргументов.** Ни один публичный вход M16 не принимает `customer_id`/tenant (см. `get_tenant_inventory(technique)`, M16-02); все чтения — через definer + `app.current_customer_ids()`, все записи — с `customer_id` и составными FK.
6. **Никакого исполнения и сети в домене:** `EXTERNAL_EXECUTE = DENY`, AQL только static-check, 0 `subprocess/eval/exec/socket` в новых модулях, 0 реальных сокетов в тестах (`socket_guard`), 0 новых runtime-зависимостей. Windows-логи принимаются только как **XML/JSON-экспорт** (бинарный EVTX не парсится — решение M16-03, п.8).
7. **Без LLM на критическом пути.** Любой LLM-путь — за флагом, default off; детерминированный код — единственный владелец score/coverage/novelty/цитат.
8. **Секреты:** только `SecretStr → VaultWriter → vault:// ref + mask`; аудит без производных; нет server-side fallback.
9. **Один Engineer на общий файл.** Карта коллизий §1 обязательна; evidence `docs/evidence/M16-XX.md`.
10. **OpenAPI (аддитивно):** golden-subset против базы = 0 изменений существующих путей/схем; `generated.ts` — только additive; CI-проверка diff 0.
11. **STIX/TAXII — только в новой схеме `cti`.** Существующие инварианты «no STIX/TAXII surface» (пробы 0028/0030/0031/0033/0034/0036/0037, `test_analyst_contract_has_no_operator_surface.py`, `test_m4c_hypothesis_validation.py`, `test_m5c_search.py`, `test_m7d_contract.py`) остаются зелёными; STIX не попадает в существующие таблицы и в `contracts/analyst/openapi.json`.
12. **Межклиентские виды — только через M16-12 и M16-14.** M16-12 — k-anonymity definer (порог **N — открытый вопрос OQ-16-05**, одобрение CTI); M16-14 — именной вид для внутренних аналитиков MSSP (роль `CROSS_TENANT_ANALYST`, без k-anon, с полным аудитом). Оба — точечные ★-исключения из M15-инварианта «0 межклиентских агрегатов» и не распространяются на другие пути.
13. **Merge/push/deploy** — только по отдельному письменному GO.

---

## 1. Граф зависимостей, параллельность и карта коллизий

```text
Merge M15 в main (0049…0051, M15-06a, M15-AUTH-01)
  │
  ├─ M16-01 (HIGH, db-delegation)  QRadar CSV 3 режима + каталог log sources + field/sigma map   [DDL 0052]
  │     ├─ M16-02 (HIGH)           get_tenant_inventory(technique) без tenant; AQL approved-only
  │     ├─ M16-03 (MED)            parser profiles; Windows XML/JSON (без EVTX) + AI-профиль        [DDL 0053]
  │     └─ M16-09 (HIGH)           hunt → QRadar-правило через человека; telemetry gaps; TH-метрики [DDL 0058] ← + M15-06a
  │
  ├─ M16-05 (HIGH, db-delegation)  граф CTI STIX 2.1 (actor/campaign/malware/technique/IOC)       [DDL 0054]
  │     ├─ M16-06 (HIGH, db-deleg.) sightings во времени под RLS + корреляция «уже видели»          [DDL 0055]
  │     │     ├─ M16-12 (MED, db-deleg.) k-anon межклиентская сводка (N = 5 pinned) ★               [DDL 0060]
  │     │     ├─ M16-14 (MED, db-deleg.) именной вид CROSS_TENANT_ANALYST (без k-anon, аудит) ★     [DDL 0062]
  │     │     └─ M16-13 (MED)            Ashlar: circularity, gaps, blind H1, blast radius, SHA   [DDL 0061*] ← + M16-05
  │     ├─ M16-08 (HIGH, db-deleg.) IOC store: нормализация, TLP, IOC↔IOC, pivot, кэш обогащения    [DDL 0057]
  │     └─ M16-11 (MED)            сходство ATT&CK по technique ID (weighted Jaccard) для корреляции
  │
  ├─ M16-07 (HIGH, db-delegation)  память агентов: shared из глобального CTI + approval, эпизоды, retrieval [DDL 0056]
  ├─ M16-10 (MED, db-delegation)   pgvector + tsvector + RRF, amendment к 0032 (INV-M5-14) ★        [DDL 0059]
  └─ M16-04 (HIGH)                 production OIDC, группы→роли, customer_access, off dev-auth ← M15-AUTH-01 (до пилота)
```

**Параллельность:**
- Две независимые ветки после merge M15: **логи/инвентарь** (`M16-01 → 02/03/09`) и **CTI-граф** (`M16-05 → 06/08/11 → 12/13/14`); они не пересекаются по файлам.
- `M16-04`, `M16-07`, `M16-10` — независимы и параллельны обеим веткам.
- Внутри CTI-ветки: `M16-06 ∥ M16-08 ∥ M16-11` (разные файлы `cti/*`), затем `M16-12`, `M16-13`, `M16-14` (M16-14 также зависит от `M16-04`).
- `M16-02 ∥ M16-03` после `M16-01` (разные файлы; `log_parsers/__init__.py` — строгая очередь `01 → 03`).

**Карта коллизий (один Engineer на файл):**

| Общий ресурс | Владелец / порядок | Конфликт |
|---|---|---|
| `backend/alembic/versions/0052…0062*` | **один держатель цепочки миграций** (Engineer db-delegation), строго линейно 0052→0062 | один владелец цепочки (правило agent-department §2); M16-01 создаёт 0052 первым |
| `backend/app/modules/customers/log_parsers/__init__.py` | **M16-01** (dispatch qradar), затем **M16-03** | один файл — строгая очередь |
| `backend/app/modules/customers/log_parsers/qradar_csv.py` | **только M16-01** | новый файл |
| `backend/app/modules/customers/log_parsers/{windows_xml.py,windows_json.py,parser_profiles.py}` | **только M16-03** | новые файлы (бинарный EVTX не поддерживается) |
| `backend/app/modules/customers/{inventory_service.py,inventory_models.py,field_onboarding.py}` | **M16-01** (log sources/field map), затем **M16-02** (inventory view) | порядок 01 → 02 |
| `backend/app/modules/hunting/aql_static_check.py` | **M15-04a** (база), затем **M16-02** (payload_only-исключение) | строгая очередь после M15-04a |
| `backend/app/modules/cti/**` (new) | `M16-05` задаёт контракты; `06/08/11/12/13/14` — по одному файлу каждый (`cross_client_summary.py` ≠ `cross_tenant_view.py`) | новые файлы, один Engineer на файл |
| `backend/app/modules/memory/{service.py,models.py}` | **M15-05b** (retention), затем **M16-07** | строгая очередь |
| `backend/app/modules/search/{service.py,models.py}`, `backend/tests/sql/0032_fts_probe.sql` | **только M16-10** (★ amendment) | 0032 не редактировать; правится только probe |
| `backend/app/modules/harness/{hypothesis_evaluation.py,shape_lexicon.py}` | **frozen**; `M16-11` не меняет сигнатуры (иначе ★) | 0 diff обязателен |
| `backend/app/core/{auth.py,config.py}`, `backend/app/modules/identity/**`, `interfaces/analyst_api/deps.py` | **только M16-04** | новый код, кроме `identity.customer_access` (существует) |
| `backend/app/modules/hunting/{qradar_rule_export.py,telemetry_gaps.py,th_metrics.py}` | **только M16-09** | новые файлы |
| `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts` | аддитивно; владелец — тикет, добавляющий роут (в M16 — только если появится UI/API; сейчас 0) | golden-subset 0 diff |
| `docs/evidence/M16-*.md`, `backend/tests/test_m16_*.py`, `fixtures/m16/*` | каждый тикет — свои новые файлы | пересечений нет |

**Заморожено для всех тикетов M16:** `backend/alembic/versions/0001..0051*`, `backend/app/modules/harness/**` (кроме §6-amendment для M16-11), `backend/app/integrations/**`, `backend/app/modules/agents/**`, `backend/app/modules/copilot/**`, `backend/app/modules/products/**`, `contracts/operator/openapi.json`, `apps/analyst-web/src/api/generated.ts`.

---

## 2. Тикеты

### M16-01 — QRadar CSV: 3 режима (`sources`/`event_catalog`/`field_sample`), каталог log sources, field/sigma map ★

- **Severity:** HIGH · **Owner (role):** Engineer (db-delegation)
- **Scope:** новый `customers/log_parsers/qradar_csv.py` с тремя режимами, каждый — по одной канонической AQL-выборке (см. ниже): `sources` (источники: `GROUP BY devicetype, logsourceid`), `event_catalog` (`GROUP BY devicetype, qid` + counts), `field_sample` (`SELECT *, UTF8(payload) … LIMIT 100`). Тип источника берётся **только** из `LOGSOURCETYPENAME`. Нормализация в существующий контракт `ParsedLog`/`LogParseError` (`log_parsers/__init__.py`). Персистентность: новые tenant-scoped таблицы `tenant_log_sources`, `event_catalog`, `field_qradar_mapping`, `sigma_field_map` (`ENABLE+FORCE RLS`, definer-проекции, append-only, `forbid_mutation`). Онбординг — через существующий PROPOSED→REVIEWER (`approval_service._decide` требует роль `REVIEWER`; `field_onboarding` пишет `PROPOSED`). `sigma_field_map` засевается из pinned `KNOWN_SIGMA_TO_QRADAR_MAPPINGS` (`integrations/mcp_source/config.py`) с tenant-переопределением. **Удаление сырых образцов** (`field_sample`) после успешного разбора (структура/digest/аудит сохраняются).
- **Канонические AQL — версия L1 (исправление M16-01, 2027-01-02; дословно; static-check only, в QRadar не исполняются):** аналитик L1 копирует один понятный запрос и запускает его в QRadar вручную; две разные версии приводили к ошибкам при выгрузке. Тип источника выводится функцией `LOGSOURCETYPENAME(devicetype)` (по документации IBM QRadar аргумент — **`devicetype`**, не `logsourceid`), имя источника — `LOGSOURCENAME(logsourceid)`.
  ```sql
  -- режим sources: какие источники вообще пишут в QRadar
  SELECT LOGSOURCETYPENAME(devicetype), LOGSOURCENAME(logsourceid), COUNT(*) FROM events GROUP BY devicetype, logsourceid LAST 24 HOURS

  -- режим event_catalog: какие события (qid) и сколько раз
  SELECT LOGSOURCETYPENAME(devicetype), QIDNAME(qid), qid, COUNT(*) FROM events GROUP BY devicetype, qid LAST 24 HOURS

  -- режим field_sample: сырой образец payload (до 100 строк) для онбординга полей
  SELECT *, UTF8(payload) AS raw FROM events WHERE LOGSOURCETYPENAME(devicetype)='…' LAST 1 HOURS LIMIT 100
  ```
- **Обе формы выгрузки (критерий + план fixtures).** Парсер `qradar_csv.py` принимает и **выгрузки прежней записи M16-01** (`devicetype`, `logsourceid`, без `LAST`) — старые выгрузки продолжают загружаться. Критерий: режим определяется по заголовкам/типу колонок (наличие `qid`/`event_name` → `event_catalog`; `logsourceid`/`logsourcename` → `sources`; свободный набор полей + `payload`/`raw` → `field_sample`), при неоднозначности — fail-closed. План fixtures (обе формы: L1 и прежняя) с тестом определения режима — при реализации M16-01. **★ Конфликт (закрыт).** Расширенный static-check M15-04a (`hunting/aql_static_check.py::static_check_aql_extended`) отклонял все три канонических L1-запроса (требовал `LOGSOURCETYPENAME(logsourceid)`, не знал `LOGSOURCENAME`/`UTF8`/функции в `WHERE`, требовал `LIMIT` даже для агрегатных). **★ amendment AQL** (§6, строка `AQL-M15-04a`; §6A) **реализован и влит** (`M15-04a-fix` @ `49da806`, merge `d30d753` в `m15-multiagent` → `main @ b84ef3c`): static-check принимает канонические L1-запросы (PASS-таблица `backend/tests/test_m15_aql_checker.py`). Сами канонические запросы и прочие frozen-файлы не менялись.
- **Depends on:** merge M15 (`0049…0051`, `M15-06a`); ★ GO на DDL `0052`/`EXPECTED_HEAD`.
- **Files touched:** `backend/app/modules/customers/log_parsers/qradar_csv.py` (new), `backend/app/modules/customers/log_parsers/__init__.py` (dispatch), `backend/alembic/versions/0052_qradar_log_sources.py` (new), `backend/tests/sql/0052_*.sql` (new), `backend/tests/test_m16_qradar_csv.py` (new), `fixtures/m16/qradar/*.csv` (new), `docs/evidence/M16-01.md` (new). **`0001–0051` не трогать.**
- **Type contracts:**
  ```python
  QradarCsvMode = Literal["sources", "event_catalog", "field_sample"]
  FieldKind = Literal["normalized", "custom_property", "payload_only"]
  class QradarLogSource(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      logSourceTypeName: str; qradarLogSourceName: str; logSourceId: int
      deviceType: str | None; category: str | None; eps: float
  class QradarEventRow(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      devicetype: str; qid: int; eventName: str; count: int
  class QradarSampleRow(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      fields: Mapping[str, str]; payloadText: str
  class QradarFieldMapping(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      kind: FieldKind                 # normalized | custom_property | payload_only
      qradarField: str                # точное имя; custom property — в кавычках, напр. "Process Name"
      normalizedField: str | None
  ```
  Таблицы: `tenant_log_sources(customer_id, log_source_type_name, qradar_log_source_name, log_source_id, device_type, category, eps, status∈{PROPOSED,APPROVED,REJECTED}, digest)`; `event_catalog(customer_id, devicetype, qid, event_name, count)`; `field_qradar_mapping(customer_id, log_source_type_name, kind∈{normalized,custom_property,payload_only}, qradar_field, normalized_field nullable)`; `sigma_field_map(scope∈{pinned,tenant}, customer_id nullable, sigma_field, qradar_field)`.
- **AC:**
  1. 3 режима (`sources`/`event_catalog`/`field_sample`) дают детерминированный вывод на fixtures; AQL трёх режимов совпадают с каноническими дословно; неизвестный режим/колонка/кодировка → fail-closed, 0 строк.
  2. `LOGSOURCETYPENAME` — единственный источник типа источника; его отсутствие → `LogParseError`.
  3. `field_qradar_mapping.kind` ∈ {`normalized`,`custom_property`,`payload_only`}; `custom_property` хранит **точное** имя QRadar **в кавычках** (напр. `"Process Name"`); `payload_only` помечает поле как **не запрашиваемое** (контракт для M16-02).
  4. `event_catalog` хранит `qid`, `event_name` (`QIDNAME(qid)`), `count`; `tenant_log_sources` — qradar log source name/id и `eps`.
  5. Онбординг: `PROPOSED` пишет автор; `approve` требует `REVIEWER`, автор ≠ ревьюер.
  6. 0 кросс-tenant чтений; RLS ENABLE+FORCE; definer; `git diff --exit-code <base> -- backend/alembic/versions/00{01..51}*` = 0.
  7. Сырые образцы (`field_sample`) удаляются после разбора; структура/digest/аудит сохраняются.
  8. 0 `subprocess`/`eval`/`exec`/`socket`.
- **TDD RED→GREEN:** RED: SQL-проба падает на отсутствии таблиц + fixtures 3 режимов → GREEN: парсер + `0052` + онбординг.
- **Verification command:**
  ```powershell
  uv run --directory backend alembic upgrade head
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0052_qradar_log_sources_probe.sql
  uv run --directory backend pytest -q tests/test_m16_qradar_csv.py
  uv run --directory backend ruff check . ; uv run --directory backend mypy app
  ```
- **Rollback condition:** любая ошибка RLS/definer, невалидный CSV проходит, сырые образцы сохраняются или `0001–0051` отличаются → `git revert` M16-01, `alembic downgrade -1` с waiver `app.allow_m16_drop`, вернуть прежний `EXPECTED_HEAD`.
- **Collision owner:** Engineer (db-delegation); `log_parsers/__init__.py` — очередь M16-01 → M16-03.

---

### M16-02 — `get_tenant_inventory(technique)` без tenant в аргументах; AQL только по approved полям (не `payload_only`)

- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** tenant-scoped доступ к инвентарю по технике: `get_tenant_inventory(technique)` — tenant резолвится **только** из session/job, не из аргументов (нельзя передать чужой tenant даже намеренно). Возвращает approved-поля, требуемые техникой, и явно исключает `payload_only`-поля. AQL-checker (`aql_static_check.py`, база M15-04a) отклоняет `payload_only`-поля. Переиспользует `harness/stages/planner.py::inventory_field_schema` и `ClosedFieldSchema`.
- **Depends on:** M16-01.
- **Files touched:** `backend/app/modules/customers/inventory_service.py` (расширение) или новый `backend/app/modules/customers/tenant_inventory.py`, `backend/app/modules/hunting/aql_static_check.py` (payload_only-исключение), `backend/app/modules/hunting/sigma_aql.py`, `backend/tests/test_m16_tenant_inventory.py` (new), `docs/evidence/M16-02.md` (new).
- **Type contracts:**
  ```python
  class ApprovedField(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      normalizedField: str; qradarField: str; logSourceTypeName: str
  class TenantInventoryView(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      technique: str; approvedFields: tuple[ApprovedField, ...]
      payloadOnlyFields: tuple[str, ...]; inventoryRevisionId: uuid.UUID; digest: str

  def get_tenant_inventory(*, technique: str) -> TenantInventoryView: ...  # без customer_id
  ```
- **AC:**
  1. Сигнатура не принимает `customer_id`/tenant; tenant — из сессии (`app.current_customer_ids()`/definer).
  2. Инъекция чужого tenant невозможна конструктивно (нет параметра); попытка — `DENIED`.
  3. Поля с `payload_only=true` не попадают в `approvedFields` и отклоняются checker'ом (`FAIL`).
  4. 0 кросс-tenant чтений; все чтения через definer.
  5. `git diff --exit-code <base> -- backend/app/modules/harness/hypothesis_evaluation.py` = 0.
- **TDD RED→GREEN:** RED: тест с `payload_only`-полем в AQL проходит (баг) + попытка передать tenant → GREEN: параметр убран, payload_only отклоняется.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_tenant_inventory.py
  git diff --exit-code <base> -- backend/app/modules/harness/hypothesis_evaluation.py
  ```
- **Rollback condition:** поле вне approved inventory проходит checker или появляется tenant-параметр → revert M16-02.
- **Collision owner:** Engineer; `aql_static_check.py` — очередь после M15-04a.

---

### M16-03 — Кастомные source types → declarative parser profiles; Windows XML/JSON (без EVTX); AI-профиль за флагом

- **Severity:** MED · **Owner (role):** Engineer
- **Решение по EVTX (п.8 — выбрано и обосновано, не открытый вопрос):** бинарный EVTX **не парсится**; Windows-логи принимаются только как **XML или JSON-экспорт** (`wevtutil`/QRadar/forwarder). Обоснование: (a) сохраняет инвариант «0 новых runtime-зависимостей» и снижает supply-chain риск (Zenodo-категория 6); (b) бинарный EVTX-парсер — большая атак-поверхность (недоверенный бинарный ввод) и сложен для bounded-разбора в чистом Python; (c) QRadar и штатные средства Windows умеют отдавать XML/JSON. Вариант «★-исключение на EVTX-зависимость» **отклонён**; нативный EVTX при желании — отдельный ★-тикет.
- **Scope:** декларативные parser profiles (данные, не код) + безопасные парсеры Windows **XML/JSON** (чистые, bounded, без `subprocess`). Профиль описывает формат, карту полей, лимиты; неизвестный source type без профиля → fail-closed. XML-парсинг без разрешения внешних сущностей (anti-XXE). **AI-путь для неизвестного формата (за флагом, default off):** LLM (gateway M15-03) предлагает **декларативный** профиль (JSON) → детерминированный тест на образце (sample) → PROPOSED→REVIEWER; профиль версионируется; `scope ∈ {org, global}`.
- **Depends on:** M16-01 (+ `M15-03` только для AI-профиля, за флагом).
- **Files touched:** `backend/app/modules/customers/log_parsers/{windows_xml.py,windows_json.py,parser_profiles.py}` (new), `backend/app/modules/customers/log_parsers/__init__.py` (dispatch; после M16-01), `backend/alembic/versions/0053_parser_profiles.py` (new), `backend/tests/test_m16_parser_profiles.py` (new), `fixtures/m16/windows/*.xml`, `fixtures/m16/windows/*.json` (new), `docs/evidence/M16-03.md` (new).
- **Type contracts:**
  ```python
  ParserFormat = Literal["xml", "json", "csv", "syslog", "cef"]
  ProfileScope = Literal["org", "global"]
  class ParserProfile(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      id: str; version: int; logSourceTypeName: str; format: ParserFormat
      scope: ProfileScope; fieldMap: Mapping[str, str]
      maxBytes: int; maxEvents: int; maxDepth: int
      status: Literal["PROPOSED", "APPROVED", "REJECTED"]
  ```
- **AC:**
  1. Windows XML/JSON парсятся чисто и bounded; битый/oversize ввод → fail-closed; 0 `subprocess`/`eval`/`exec`; бинарный EVTX → `LogParseError` (не поддерживается by design).
  2. XML с внешней сущностью/DOCTYPE → отказ (0 сетевых/файловых резолвов).
  3. Профиль — данные (строка в `0053`/pinned JSON), не исполняемый код; версии монотонны; `scope ∈ {org, global}`; новый source type без профиля → `LogParseError`.
  4. **AI-профиль (за флагом):** LLM предлагает только декларативный JSON-профиль; детерминированный тест на образце должен пройти; PROPOSED→REVIEWER (автор ≠ ревьюер); при флаге off путь недоступен и LLM-вызовов 0; профиль никогда не содержит исполняемого кода.
  5. `0001–0052` diff 0; RLS/probes зелёные.
- **TDD RED→GREEN:** RED: XXE-fixture/EVTX-ввод проходят (баг) → GREEN: безопасный XML/JSON-парсер + профили + AI-профиль за флагом.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_parser_profiles.py
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0053_parser_profiles_probe.sql
  ```
- **Rollback condition:** XXE/oversize проходит, появляется `subprocess`/сеть/новая зависимость, AI-профиль обходит REVIEWER или правится `0001–0052` → revert M16-03 + downgrade с waiver.
- **Collision owner:** Engineer; `log_parsers/__init__.py` — очередь после M16-01.

---

### M16-04 — Production OIDC, IdP-группы→роли, `identity.customer_access`, выключение dev-auth (переиспользование M15-AUTH-01)

- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** production OIDC: детерминированный маппинг групп IdP → ролей; домен из `identity.customer_access` (существующая таблица, RLS-защищена); запрет `X-Dev-User` вне `development` (fail-closed); реюз `M15-AUTH-01`. Блокер пилота.
- **Depends on:** `M15-AUTH-01`; отдельный ★ GO.
- **Files touched:** `backend/app/core/auth.py`, `backend/app/core/config.py` (`AUTH_MODE`), `backend/app/modules/identity/{scope.py,models.py}`, `backend/app/interfaces/analyst_api/deps.py`, `backend/tests/test_m16_oidc.py` (new), `docs/evidence/M16-04.md` (new).
- **Type contracts:**
  ```python
  AuthMode = Literal["mock", "oidc"]
  class RoleMapping(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      idpGroup: str; role: Literal["ANALYST","REVIEWER","CUSTOMER_STEWARD","SECURITY_ADMIN"]
  ```
- **AC:**
  1. вне `development` заголовок `X-Dev-User` → 403, 0 обходов.
  2. группы → роли детерминированно, без эскалации; неизвестная группа → deny.
  3. домен ограничен `identity.customer_access`; RLS/definer не обходятся.
  4. `AUTH_MODE=mock` запрещён в production (существующая проверка `config.py:50` сохраняется).
- **TDD RED→GREEN:** RED: `X-Dev-User` принимается вне dev; неизвестная группа → роль (баг) → GREEN: fail-closed маппинг.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_oidc.py
  ```
- **Rollback condition:** любой обход аутентификации/tenant-scope → revert M16-04, пилот заблокирован.
- **Collision owner:** Engineer; `identity/**`/`core/auth.py` — только M16-04.

---

### M16-05 — Граф CTI STIX 2.1 (actor/campaign/malware/technique/IOC) ★

- **Severity:** HIGH · **Owner (role):** Engineer (db-delegation)
- **Scope:** новый **изолированный** граф CTI в НОВОЙ схеме `cti` (DDL `0054`): объекты STIX 2.1 (`threat-actor`, `campaign`, `malware`, `attack-pattern`, `indicator`) и типизированные связи. STIX **не выводится** в analyst-контракт/search и не добавляется в существующие таблицы — сохраняются все инварианты «no STIX/TAXII surface». Общий CTI — `customer_id IS NULL`, клиентский — `customer_id NOT NULL`. **Решение OQ-16-03 (закрыт 2027-01-01):** схема `cti`, STIX 2.1 хранится **реляционно в Postgres** (без отдельной graph DB); глобальная CTI без `customer_id`, sightings — под RLS.
- **Depends on:** merge M15.
- **Files touched:** `backend/app/modules/cti/**` (new: `contracts.py`, `graph.py`, `store.py`), `backend/alembic/versions/0054_cti_graph.py` (new), `backend/tests/sql/0054_cti_probe.sql` (new), `backend/tests/test_m16_cti_graph.py` (new), `docs/evidence/M16-05.md` (new).
- **Type contracts:**
  ```python
  StixObjectType = Literal["threat-actor","campaign","malware","attack-pattern","indicator"]
  class CtiNode(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      stixType: StixObjectType; stixId: str; name: str
      customerId: uuid.UUID | None; digest: str
  class CtiEdge(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      fromId: str; toId: str; relType: Literal["uses","targets","attributed-to","indicates","derived-from"]
  ```
- **AC:**
  1. граф tenant-scoped (`customer_id`) + общий CTI (`customer_id IS NULL`); RLS ENABLE+FORCE; definer-проекция; `forbid_mutation`.
  2. существующие пробы/тесты «no STIX/TAXII» остаются зелёными: `0033_memory_probe.sql`, `0028/0030/0031/0034/0036/0037` probes, `test_analyst_contract_has_no_operator_surface.py`, `test_m4c_hypothesis_validation.py`, `test_m5c_search.py`, `test_m7d_contract.py`; 0 STIX-полей в существующих таблицах; 0 STIX в `contracts/analyst/openapi.json`.
  3. 0 кросс-tenant рёбер; обход графа ограничен глубиной; циклы не ломают обход.
  4. 0 сокетов; STIX-импорт — из локального/подписанного источника, не из сети на критическом пути.
  5. `0001–0053` diff 0.
  6. **OQ-16-03 (2027-01-01):** STIX 2.1 хранится **реляционно в Postgres** (без отдельной graph DB); глобальная CTI без `customer_id`, sightings — под RLS.
- **TDD RED→GREEN:** RED: SQL-проба на отсутствие `cti.*`; существующие no-STIX тесты зелёные до и после → GREEN: схема `cti` + definer, без касания analyst-контракта.
- **Verification command:**
  ```powershell
  uv run --directory backend alembic upgrade head
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0054_cti_probe.sql
  uv run --directory backend pytest -q tests/test_m16_cti_graph.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m5c_search.py
  ```
- **Rollback condition:** появление STIX в существующей таблице/analyst-контракте, кросс-tenant ребро или правка `0001–0053` → revert M16-05 + downgrade waiver.
- **Collision owner:** Engineer (db-delegation); задаёт контракты `cti/**` для M16-06/08/11/12/13.

---

### M16-06 — Sightings клиентов во времени под RLS + корреляция «актор/TTP уже видели»

- **Severity:** HIGH · **Owner (role):** Engineer (db-delegation)
- **Scope:** sightings клиента (наблюдения IOC/TTP во времени) поверх графа M16-05: `cti.sightings` (`customer_id NOT NULL`, `occurred_at`, ссылка на узел/IOC, `source`, `digest`), `ENABLE+FORCE RLS`, definer-проекция; детерминированная агрегация по временным окнам/бакетам. **Корреляция «уже видели»:** при поступлении нового отчёта (актор/TTP) система детерминированно (фон, без LLM) сверяет его с sightings клиента; при совпадении — уведомление аналитику **этого** клиента (без кросс-tenant раскрытия).
- **Depends on:** M16-05.
- **Files touched:** `backend/app/modules/cti/{sightings.py,correlation.py}` (new), `backend/alembic/versions/0055_sightings.py` (new), `backend/tests/test_m16_sightings.py` (new), `docs/evidence/M16-06.md` (new).
- **Type contracts:**
  ```python
  class Sighting(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      id: uuid.UUID; customerId: uuid.UUID; nodeId: str | None; iocId: uuid.UUID | None
      occurredAt: datetime; count: int; source: str; digest: str
  class SightingWindow(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      start: datetime; end: datetime; bucket: Literal["hour","day","week"]
  class SightingMatch(BaseModel):        # корреляция нового отчёта с историей клиента
      model_config = ConfigDict(extra="forbid", frozen=True)
      customerId: uuid.UUID; actorOrTtp: str; lastSeen: datetime; sightingCount: int
  ```
- **AC:**
  1. sighting всегда tenant-scoped; 0 кросс-tenant чтений через definer.
  2. временные окна/бакеты детерминированы; пустое окно → 0.
  3. корреляция «уже видели»: совпадение актора/TTP нового отчёта с sightings клиента → уведомление аналитику **этого** клиента; детерминированно (0 LLM), фоном; уведомление не раскрывает данные других клиентов.
  4. append-only; `forbid_mutation` блокирует UPDATE/DELETE.
  5. `0001–0054` diff 0.
- **TDD RED→GREEN:** RED: запрос без scope возвращает чужие sightings; корреляция не срабатывает или уведомляет чужого клиента (баг) → GREEN: RLS+definer+детерминированная корреляция.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_sightings.py
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0055_sightings_probe.sql
  ```
- **Rollback condition:** кросс-tenant чтение/уведомление, нестабильная корреляция или правка `0001–0054` → revert M16-06 + downgrade waiver.
- **Collision owner:** Engineer (db-delegation).

---

### M16-07 — Память агентов: shared из глобального CTI + approval; эпизоды запусков; retrieval tools

- **Severity:** HIGH · **Owner (role):** Engineer (db-delegation)
- **Scope:** расширение `memory` (0033, **не редактировать**): (1) общая (shared) запись допускается **только** при `customer_id IS NULL` **и** `entity_type='CLAIM'`, **только из глобального CTI** и **только через одобрение** (provenance-проверка источника; 0 клиентских данных в shared); (2) **агенты реально читают память** при генерации (детерминированный retrieval-шаг до LLM, tenant-scoped); (3) **эпизодическая память запусков per-tenant** (что сделал агент в конкретном run); (4) retention. Аддитивная миграция `0056` через `CREATE OR REPLACE` для `memory.assert_record()`/`memory.authorized_history()` (расширение, не переписывание).
- **Depends on:** 0033 (M5-D); после `M15-05b` (retention в `memory/**`).
- **Files touched:** `backend/app/modules/memory/{service.py,models.py,retrieval.py}` (new/расширение), `backend/alembic/versions/0056_memory_shared_claim.py` (new, только `CREATE OR REPLACE`), `backend/tests/test_m16_memory_shared.py` (new), `docs/evidence/M16-07.md` (new). **0033 не редактировать.**
- **Type contracts:**
  ```python
  MemoryScope = Literal["private", "shared"]  # shared ⇒ customer_id IS NULL AND entity_type='CLAIM'
                                              #           AND provenance=GLOBAL_CTI AND approved
  class MemoryRetrievalQuery(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      scopeKey: str; entityType: Literal["HYPOTHESIS","CLAIM"] | None
      since: datetime | None; tlp: Literal["CLEAR","GREEN","AMBER","RED"] | None
  # retrieval-tools (tenant — только из сессии):
  #   get_actor_history(actor) · find_similar_ttp(ttp) · pivot_ioc(ioc) · search_reports(query, since, tlp)
  ```
- **AC:**
  1. shared-запись с непустым `customer_id`, `entity_type≠CLAIM`, provenance ≠ GLOBAL_CTI или без одобрения → отказ trigger'а.
  2. приватная запись требует `customer_id`; `authorized_history` возвращает свои + shared, детерминированно; **0 клиентских данных в shared**.
  3. агенты реально читают память: retrieval-шаг вызывается до LLM; retrieval-tools `get_actor_history`/`find_similar_ttp`/`pivot_ioc`/`search_reports` берут tenant **только из сессии** и поддерживают фильтры дата/TLP; 0 кросс-tenant.
  4. эпизодическая память запусков per-tenant: run-эпизод tenant-scoped, retrieval ограничен своим tenant.
  5. retention применяется; digest/аудит сохраняются; `0033` diff 0 (изменения только в `0056`).
  6. retrieval — без LLM на критическом пути.
- **TDD RED→GREEN:** RED: shared-запись с `customer_id` принимается; агент не читает память; retrieval-tools игнорируют tenant (баг) → GREEN: trigger-отказ + provenance-гейт + retrieval.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_memory_shared.py
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0056_memory_probe.sql
  git diff --exit-code <base> -- backend/alembic/versions/0033_relational_memory.py
  ```
- **Rollback condition:** shared-запись с клиентскими данными, обход одобрения/provenance, retrieval-tool без tenant, ослабление RLS или правка 0033 → revert M16-07 + downgrade waiver.
- **Collision owner:** Engineer (db-delegation); `memory/**` — очередь после M15-05b.

---

### M16-08 — IOC store: нормализация, first/last seen, TLP, IOC↔IOC связи, pivot, глобальный кэш обогащения

- **Severity:** HIGH · **Owner (role):** Engineer (db-delegation)
- **Scope:** хранилище IOC поверх графа (DDL `0057`): нормализация (тип, значение, канонизация, дедуп по digest), `first_seen`/`last_seen`, TLP, **связи IOC↔IOC** (`resolves_to`, `asn`, `c2`, `cert`), **pivot 1–2 hop с лимитом узлов**, **глобальный кэш обогащения** (общий, не по клиенту; без сети на критическом пути), AQL sweeps — static-check черновик, без исполнения в QRadar.
- **Depends on:** M16-05.
- **Files touched:** `backend/app/modules/cti/{ioc_store.py,ioc_relations.py,enrichment_cache.py}` (new), `backend/alembic/versions/0057_ioc_store.py` (new), `backend/tests/test_m16_ioc_store.py` (new), `docs/evidence/M16-08.md` (new).
- **Type contracts:**
  ```python
  IocType = Literal["ipv4","ipv6","domain","url","sha256","md5","sha1","cert_sha256","email","registry","asn"]
  IocRelType = Literal["resolves_to","asn","c2","cert"]
  class IocRecord(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      type: IocType; value: str; canonical: str
      tlp: Literal["CLEAR","GREEN","AMBER","RED"]
      firstSeen: datetime; lastSeen: datetime; customerId: uuid.UUID | None
  class IocRelation(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      fromIocId: uuid.UUID; toIocId: uuid.UUID; relType: IocRelType
  class IocPivot(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      rootIocId: uuid.UUID; maxHops: Literal[1, 2]; maxNodes: int; nodes: tuple[IocRecord, ...]
  ```
- **AC:**
  1. нормализация детерминирована (каноническая форма; дедуп по digest); типы включают `ipv6`, `cert_sha256`, `asn`.
  2. `first_seen`/`last_seen` монотонны.
  3. связи IOC↔IOC типов `resolves_to`/`asn`/`c2`/`cert`; pivot ограничен 1–2 hop и `maxNodes` (превышение → fail-closed).
  4. глобальный кэш обогащения не содержит клиентских данных; обогащение — без сети на критическом пути.
  5. TLP управляет распространением; `RED` не участвует в M16-12/M16-14.
  6. AQL sweep — только static-check, 0 исполнения в QRadar; 0 `EXTERNAL_EXECUTE`.
  7. 0 кросс-tenant; definer; `0001–0056` diff 0.
- **TDD RED→GREEN:** RED: дубль IOC создаёт вторую запись; pivot без лимита; TLP=RED уходит в агрегат (баг) → GREEN: дедуп + лимиты + TLP-гейт.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_ioc_store.py
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0057_ioc_probe.sql
  ```
- **Rollback condition:** дедуп/нормализация неверны, pivot без лимита, клиентские данные в глобальном кэше, TLP нарушается или правка `0001–0056` → revert M16-08 + downgrade waiver.
- **Collision owner:** Engineer (db-delegation).

---

### M16-09 — Удачная охота → правило QRadar через человека; реестр telemetry gaps; метрики TH

- **Severity:** HIGH · **Owner (role):** Engineer
- **Scope:** `closed_findings` (M15-05a/`M15-06a`) → черновик правила QRadar как **deliverable**, подтверждаемый человеком (H-gate; автор ≠ утверждающий), **без** прямого исполнения в SIEM; реестр telemetry gaps (`telemetry_gaps`, DDL `0058`); метрики threat hunting (покрытие, gaps, closed rate) — детерминированно.
- **Depends on:** M16-01, `M15-06a`.
- **Files touched:** `backend/app/modules/hunting/{qradar_rule_export.py,telemetry_gaps.py,th_metrics.py}` (new), `backend/alembic/versions/0058_telemetry_gaps.py` (new), `backend/tests/test_m16_hunt_rules.py` (new), `docs/evidence/M16-09.md` (new).
- **Type contracts:**
  ```python
  class QradarRuleDraft(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      name: str; aql: str; sourceId: str; window: str
      status: Literal["PROPOSED","APPROVED","REJECTED"]; approvedBy: uuid.UUID | None
  class TelemetryGap(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      customerId: uuid.UUID; techniqueId: str
      missing: Literal["field","source","parser"]; severity: Literal["LOW","MEDIUM","HIGH"]
  class ThMetrics(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      closedFindings: int; closedNegative: int; coverage: float; gaps: int
  ```
- **AC:**
  1. правило создаётся только человеком (H-gate; автор ≠ утверждающий); 0 `EXTERNAL_EXECUTE`, 0 вызовов QRadar.
  2. gaps-реестр tenant-scoped, RLS ENABLE+FORCE; definer.
  3. метрики детерминированы и совпадают на повторном прогоне.
  4. 0 LLM на критическом пути; `git diff --exit-code <base> -- backend/app/modules/harness/gates.py backend/app/modules/harness/human_gates.py` = 0.
- **TDD RED→GREEN:** RED: правило создаётся без H-gate; метрики нестабильны → GREEN: human-gate + детерминированные метрики.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_hunt_rules.py
  git diff --exit-code <base> -- backend/app/modules/harness/gates.py backend/app/modules/harness/human_gates.py
  ```
- **Rollback condition:** правило уходит в QRadar без человека, gaps-кросс-tenant, нестабильные метрики или правка frozen gates → revert M16-09 + downgrade waiver.
- **Collision owner:** Engineer.

---

### M16-10 — pgvector + tsvector + RRF (amendment к 0032) ★

- **Severity:** MED · **Owner (role):** Engineer (db-delegation)
- **Scope:** расширение `search` (0032, **не редактировать**): аддитивная миграция `0059` добавляет vector-колонку (pgvector) и гибридный ранк RRF (vector + tsvector); definer-поиск расширяется. **Решение OQ-16-01 (закрыт 2027-01-01): pgvector — да.** Миграция **НЕ выполняет `CREATE EXTENSION`** (у приложения нет superuser): расширение `vector` ставит **DBA**, миграция только **проверяет наличие**; нет расширения → fail-closed на FTS. **Прямо отменяет INV-M5-14** («no vector/embedding storage», `0032_fts_probe.sql:5`, docstring 0032) → ★ amendment (одобрен владельцем 2027-01-01) и правка **только** пробы INV-M5-14. Векторный режим зависит от **in-contour embedding-модели (`M15-OPS-01`)**; без неё — fail-closed на FTS.
- **Depends on:** ★ amendment INV-M5-14 (одобрен владельцем 2027-01-01); расширение `vector` устанавливает **DBA** (миграция не создаёт); **in-contour embedding-модель (`M15-OPS-01`)** — без неё vector-режим fail-closed, поиск остаётся на FTS.
- **Files touched:** `backend/app/modules/search/{service.py,models.py}`, `backend/alembic/versions/0059_search_hybrid.py` (new), `backend/tests/sql/0032_fts_probe.sql` (обновление INV-M5-14 — только тест, со ссылкой на amendment), `backend/tests/test_m16_search_hybrid.py` (new), `docs/evidence/M16-10.md` (new). **0032 не редактировать.**
- **Type contracts:**
  ```python
  HybridRank = Literal["tsvector", "vector", "rrf"]
  RRF_K: Final[int] = 60  # pinned
  class HybridSearchQuery(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      query: str; mode: HybridRank; limit: int  # tenant — из сессии
  ```
- **AC:**
  1. миграция `0059` **не выполняет `CREATE EXTENSION`**; наличие расширения `vector` проверяется детерминированно (`pg_extension`/`to_regtype('vector')`); при отсутствии расширения — fail-closed на FTS (обычный 0032-FTS не ломается).
  2. при отключённом vector результаты FTS byte-stable; RRF детерминирован.
  3. RLS/definer/revocation сохраняются; 0 кросс-tenant.
  4. `git diff --exit-code <base> -- backend/alembic/versions/0032_scoped_fts.py` = 0; изменена только проба INV-M5-14.
  5. embeddings не строятся на критическом пути и не уходят в сеть.
  6. **зависимость от in-contour embedding-модели (`M15-OPS-01`):** без неё (или при её недоступности) vector/RRF fail-closed → поиск остаётся на FTS; 0 сетевых вызовов.
- **TDD RED→GREEN:** RED: проба INV-M5-14 зелёная, hybrid-поиск отсутствует → GREEN: `0059` + обновлённая проба + RRF.
- **Verification command:**
  ```powershell
  uv run --directory backend alembic upgrade head
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0032_fts_probe.sql
  uv run --directory backend pytest -q tests/test_m16_search_hybrid.py tests/test_m5c_search.py
  ```
- **Rollback condition:** падение обычного FTS, кросс-tenant, отсутствие прав на extension или правка 0032 → revert M16-10 + downgrade waiver; INV-M5-14 восстанавливается.
- **Collision owner:** Engineer (db-delegation); `search/**` и `0032_fts_probe.sql` — только M16-10.

---

### M16-11 — Сходство ATT&CK по technique ID (weighted Jaccard по редкости) — для корреляции и novelty

- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** сходство по **наборам ATT&CK technique ID** отчётов/sightings, взвешенное по редкости (weighted Jaccard), используется для **корреляции** (какие отчёты/sightings связаны), а не только для novelty. Дополнительно заменяет/дополняет токен-Jaccard novelty (`hypothesis_evaluation.py:702`, `_tenant_tokens` в `shape_lexicon.py:304`). **Сигнатуры frozen `hypothesis_evaluation.py` не менять.** **Решение OQ-16-04 (закрыт 2027-01-01):** rarity — новый модуль, frozen diff 0, флаг default off; **включение — только по данным пилота M14-08**; amendment frozen не требуется.
- **Depends on:** M16-05.
- **Files touched:** `backend/app/modules/harness/attack_similarity.py` (new, предпочтительно) или `backend/app/modules/hunting/attack_similarity.py`, `backend/tests/test_m16_attack_similarity.py` (new), `docs/evidence/M16-11.md` (new). `hypothesis_evaluation.py`/`shape_lexicon.py` — 0 diff.
- **Type contracts:**
  ```python
  class RarityWeights(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      weights: Mapping[str, float]; method: Literal["rarity"]
  class TtpSetSimilarity(BaseModel):        # корреляция по наборам technique ID
      model_config = ConfigDict(extra="forbid", frozen=True)
      left: tuple[str, ...]; right: tuple[str, ...]
      weightedJaccard: float; sharedTechniques: tuple[str, ...]
  class SimilarityScore(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      value: float; method: Literal["jaccard", "rarity"]
  ```
- **AC:**
  1. веса редкости детерминированы и воспроизводимы (derived из графа/каталога, без сети).
  2. корреляция по technique ID: `weightedJaccard` детерминирован; редкие общие техники дают больший вклад, чем частые.
  3. default-поведение (Jaccard) не меняется; rarity — за флагом (default off).
  4. `git diff --exit-code <base> -- backend/app/modules/harness/hypothesis_evaluation.py backend/app/modules/harness/shape_lexicon.py` = 0.
  5. существующий `test_m14_assessment_core.py::test_novelty_exact_jaccard_and_half_up` остаётся зелёным.
  6. **OQ-16-04 (2027-01-01):** rarity — новый модуль (frozen diff 0), флаг default off; включение rarity-пути — только по данным пилота M14-08; ★ amendment frozen не требуется.
- **TDD RED→GREEN:** RED: корреляция по technique ID отсутствует / флаг меняет default → GREEN: новый модуль, default неизменен.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_attack_similarity.py tests/test_m14_assessment_core.py
  git diff --exit-code <base> -- backend/app/modules/harness/hypothesis_evaluation.py backend/app/modules/harness/shape_lexicon.py
  ```
- **Rollback condition:** изменение default-поведения, правка frozen без amendment или нестабильные веса → revert M16-11, novelty возвращается к Jaccard.
- **Collision owner:** Engineer; `harness/**` — 0 diff, иначе ★ amendment.

---

### M16-12 — Обезличенная межклиентская сводка (k-anonymity, N = 5, одобрение CTI) ★

- **Severity:** MED · **Owner (role):** Engineer (db-delegation)
- **Scope:** k-anonymity сводка по клиентам поверх sightings (M16-06): **N = 5 различных `customer_id` (pinned; решение владельца OQ-16-05, закрыт 2027-01-01)** + guard доминирования (>50% от одного клиента → подавление); **агрегат не разбивается по секторам/категориям, если в конкретном секторе число различных клиентов < N**; публикация **только** после одобрения CTI-роли; отдельная definer-проекция. **Прямо отменяет M15-инвариант «0 межклиентских агрегатов»** → ★ amendment (§6), действует только для этой проекции.
- **Depends on:** M16-06; ★ GO.
- **Files touched:** `backend/app/modules/cti/cross_client_summary.py` (new), `backend/alembic/versions/0060_cross_client_summary.py` (new), `backend/tests/test_m16_cross_client_summary.py` (new), `docs/evidence/M16-12.md` (new).
- **Type contracts:**
  ```python
  K_ANON_MIN_CLIENTS: Final[int] = 5            # pinned (OQ-16-05 закрыт 2027-01-01); меняется только ★ amendment
  K_ANON_MAX_DOMINANCE: Final[float] = 0.5      # один клиент > 50% агрегата → запись подавляется
  class KAnonThreshold(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      minClients: int = K_ANON_MIN_CLIENTS
      maxDominanceShare: float = K_ANON_MAX_DOMINANCE
  class CrossClientSummary(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      bucket: str; techniqueId: str; iocType: IocType | None
      clientCount: int  # ≥ N различных customer_id; без tenant-идентификаторов и сырых значений
  ```
- **AC:**
  1. **N = 5 различных `customer_id` (pinned):** наблюдение включается в сводку только при ≥ 5 различных клиентах; счётчик — именно различных клиентов, **не событий**; иначе запись не публикуется (fail-closed/пусто).
  2. **Guard доминирования:** если один клиент даёт > 50% агрегата — запись подавляется целиком.
  3. **Обезличивание:** в сводке нет tenant-идентификаторов и сырых значений — только обезличенные счётчики и таксономия (`techniqueId`/`IocType`); деанонимизация отдельного клиента невозможна.
  4. `TLP=RED` не участвует.
  5. публикация агрегата — только после одобрения CTI-роли (human gate).
  6. отдельная definer-проекция; RLS не ослабляется для обычных ролей; существующие «0 cross-tenant» тесты прежних путей зелёные.
  7. **Правило по секторам (OQ-16-05):** агрегат **не разбивается по секторам/категориям**, если в конкретном секторе число различных клиентов < N (сектор с < 5 клиентами не выделяется).
- **TDD RED→TARGET:** RED: сводка с `clientCount < N` **или** с долей одного клиента > 50% отдаётся (баг) → GREEN: k-anon-гейт (N=5) + dominance-guard + правило секторов + CTI-одобрение.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_cross_client_summary.py
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0060_cross_client_probe.sql
  ```
- **Rollback condition:** деанонимизируемый вывод, ослабление RLS для обычных ролей или правка `0001–0059` → revert M16-12 + downgrade waiver; межклиентский агрегат отключается.
- **Collision owner:** Engineer (db-delegation).

---

### M16-13 — Практики Ashlar: независимые источники (circularity), collection_gaps, blind review H1, blast radius, SHA, SAT

- **Severity:** MED · **Owner (role):** Engineer
- **Scope (по `github.com/BitsOfBinary/ashlar`):** (1) **circularity = подсчёт НЕЗАВИСИМЫХ источников**: перепосты одного вендорского отчёта **не** считаются подтверждением (несколько ссылок на одну первооснову = 1 источник); (2) реестр `collection_gaps`; (3) **blind review H1**: аналитик фиксирует своё решение H1 **ДО** показа оценки ИИ; (4) **assumption dependencies / blast radius**: при опровержении утверждения (напр. атрибуции) — список затронутых гипотез/охот по клиентам; (5) SHA-снапшоты входов/выходов (content-addressed); (6) SAT-скиллы (structured analytic techniques как APPROVED skills — текст, не код).
- **Depends on:** M16-05, M16-06.
- **Files touched:** `backend/app/modules/harness/circularity.py` (new, либо `modules/analysis/`), `backend/app/modules/cti/{collection_gaps.py,blast_radius.py}` (new), `backend/alembic/versions/0061_collection_gaps.py` (new, если не покрыто `0058`), `backend/tests/test_m16_ashlar.py` (new), `docs/evidence/M16-13.md` (new).
- **Type contracts:**
  ```python
  class IndependentSourceCount(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      claimId: str; distinctSources: int; repostsCollapsed: int   # перепосты одного отчёта = 1 источник
  class CollectionGap(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      customerId: uuid.UUID; techniqueId: str; missing: str
  class BlastRadius(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      refutedClaimId: str
      affected: tuple[tuple[uuid.UUID, str], ...]   # (customerId, hypothesisId|huntId)
  class ContentSnapshot(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      sha256: str; ref: str
  ```
- **AC:**
  1. circularity: подтверждение считается по **независимым** источникам; N перепостов одного вендорского отчёта → 1 источник (не N); детерминировано.
  2. blind review H1: аналитик фиксирует своё решение **до** показа оценки ИИ; до фиксации оценка ИИ недоступна ревьюеру.
  3. blast radius: опровержение утверждения (напр. атрибуции) возвращает список затронутых гипотез/охот по клиентам; tenant-scoped.
  4. SHA-снапшоты воспроизводимы (тот же вход → тот же `sha256`).
  5. SAT-скиллы проходят REVIEWER (PROPOSED→APPROVED); не исполняемый код.
  6. 0 LLM на критическом пути; `git diff --exit-code <base> -- backend/app/modules/harness/human_gates.py` = 0.
- **TDD RED→GREEN:** RED: перепосты считаются независимыми источниками; ревьюер видит оценку ИИ до своего решения; нет blast radius → GREEN: детекторы + blind view + snapshots + SAT.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_ashlar.py
  git diff --exit-code <base> -- backend/app/modules/harness/human_gates.py
  ```
- **Rollback condition:** circularity считает перепосты независимыми, утечка оценки ИИ до решения H1, нестабильные snapshots или правка `human_gates.py` → revert M16-13 + downgrade waiver.
- **Collision owner:** Engineer.

---

### M16-14 — Именной межклиентский вид для внутренних аналитиков MSSP (роль `CROSS_TENANT_ANALYST`, без k-anon, с аудитом) ★

- **Severity:** MED · **Owner (role):** Engineer (db-delegation)
- **Scope:** отдельный **именной** вид, показывающий данные **нескольких клиентов сразу** внутренним аналитикам MSSP. k-anonymity **не применяется** (прямое указание владельца): в выдаче видны tenant-id и данные клиентов — **только** этой роли. Отдельная роль **`CROSS_TENANT_ANALYST`**, назначается **персонально** аналитику MSSP (**не наследуется** от tenant-ролей) и выдаётся **явным grant**, отзывается отдельно. **Полный аудит каждого чтения** (кто, когда, какой запрос, хэш выдачи). **Read-only**; tenant — **из сессии, не из аргументов запроса**; сырые payload вне approved-полей по-прежнему запрещены. Отдельная definer-проекция; обычные роли остаются ограничены своими `customer_id`. **Прямо отменяет M15-инвариант «0 межклиентских агрегатов»** → ★ amendment (§6), действует только для этой проекции и роли.
- **Depends on:** M16-04 (роль/OIDC), M16-06 (sightings); ★ GO.
- **Files touched:** `backend/app/modules/cti/cross_tenant_view.py` (new), `backend/alembic/versions/0062_cross_tenant_analyst.py` (new: definer-проекция + роль/гранты; таблиц не добавляет), `backend/tests/test_m16_cross_tenant_view.py` (new), `docs/evidence/M16-14.md` (new).
- **Type contracts:**
  ```python
  CrossTenantRole = Literal["CROSS_TENANT_ANALYST"]   # персональный grant, не наследуется от tenant-ролей
  class CrossTenantRow(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      customerId: uuid.UUID          # именной: клиент раскрыт by design
      techniqueId: str; iocType: IocType | None
      lastSeen: datetime; count: int
  class CrossTenantAudit(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      actorId: uuid.UUID; role: CrossTenantRole; query: str
      customerIds: tuple[uuid.UUID, ...]; outputHash: str; at: datetime
  ```
- **AC:**
  1. вид доступен **только** роли `CROSS_TENANT_ANALYST`; роль назначается **персонально** аналитику MSSP и **не наследуется** от tenant-ролей; прочие роли → 403; обычные definer-проекции не ослабляются.
  2. каждый доступ пишет `CrossTenantAudit`: **кто, когда, какой запрос, хэш выдачи** (+ затронутые `customer_id`); аудит неизменяем (append-only).
  3. доступ выдаётся **явным grant** и отзывается отдельно; без grant роль не действует.
  4. **read-only**; tenant — **из сессии, не из аргументов запроса**; сырые payload вне approved-полей запрещены.
  5. `TLP=RED` не участвует (как в M16-08).
  6. отдельная definer-проекция; RLS обычных ролей не меняется; существующие «0 cross-tenant» тесты прежних путей зелёные; `0001–0061` diff 0.
- **TDD RED→TARGET:** RED: вид отдаёт данные нескольким клиентам без роли/grant/аудита (баг) → GREEN: персональный роль-гейт + grant + аудит с хэшем.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m16_cross_tenant_view.py
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0062_cross_tenant_probe.sql
  ```
- **Rollback condition:** доступ без роли/grant, отсутствие аудита (в т.ч. хэша выдачи), запись через вид, tenant из аргументов, ослабление RLS обычных ролей или правка `0001–0061` → revert M16-14 + downgrade waiver; именной вид отключается.
- **Collision owner:** Engineer (db-delegation); `cross_tenant_view.py` — отдельно от `cross_client_summary.py` (M16-12).

---

## 3. Сводка AC и оценок

| Тикет | Severity | Слой | Depends on | DDL | Роль-владелец | Ключевой AC | ★ GO |
|---|---|---|---|---|---|---|---|
| M16-01 | HIGH | Парсер/DDL | merge M15 | `0052` | Engineer (db-delegation) | 3 режима `sources`/`event_catalog`/`field_sample` (AQL дословно); `LOGSOURCETYPENAME`; `field kind`; PROPOSED→REVIEWER; удаление образцов | DDL 0052 + head-pin |
| M16-02 | HIGH | Inventory/AQL | 01 | — | Engineer | `get_tenant_inventory(technique)` без tenant; `payload_only` отклоняется | — |
| M16-03 | MED | Парсеры/DDL | 01 (+M15-03) | `0053` | Engineer | Windows XML/JSON (**без EVTX**); AI-профиль за флагом→REVIEWER; scope org\|global | DDL 0053 |
| M16-04 | HIGH | Auth/OIDC | M15-AUTH-01 | — | Engineer | `X-Dev-User`→403 вне dev; группы→роли; customer_access; роль CROSS_TENANT_ANALYST | OIDC (пилот) |
| M16-05 | HIGH | CTI/DDL | merge M15 | `0054` | Engineer (db-delegation) | STIX 2.1 **реляционно** в схеме `cti` (без graph DB); no-STIX инварианты зелёные | схема `cti` (OQ-16-03 закрыт) |
| M16-06 | HIGH | CTI/DDL | 05 | `0055` | Engineer (db-delegation) | sightings tenant-scoped + корреляция «уже видели»; RLS+definer | DDL 0055 |
| M16-07 | HIGH | Memory/DDL | 0033, M15-05b | `0056` | Engineer (db-delegation) | shared только из глобального CTI+approval; эпизоды запусков; retrieval-tools; 0033 diff 0 | DDL 0056 |
| M16-08 | HIGH | CTI/DDL | 05 | `0057` | Engineer (db-delegation) | нормализация, first/last seen, TLP, IOC↔IOC (resolves_to/asn/c2/cert), pivot 1–2 hop, глобальный кэш | DDL 0057 |
| M16-09 | HIGH | Hunting/DDL | 01, M15-06a | `0058` | Engineer | правило QRadar только через человека; gaps; TH-метрики | DDL 0058 |
| M16-10 | MED | Search/DDL | ★ amendment, M15-OPS-01 | `0059` | Engineer (db-delegation) | pgvector+RRF; миграция без `CREATE EXTENSION` (ставит DBA), presence-check, иначе fail-closed на FTS; 0032 diff 0 | amendment INV-M5-14 (одобрен) |
| M16-11 | MED | Similarity | 05 | — | Engineer | weighted Jaccard по technique ID (корреляция+novelty) за флагом; frozen 0 diff; вкл. по данным M14-08 | — (amendment не требуется) |
| M16-12 | MED | CTI/DDL | 06 | `0060` | Engineer (db-delegation) | k-anon **N = 5 pinned** + guard >50% + правило секторов < N + CTI-одобрение; 0 tenant-id/сырых значений | cross-tenant aggregate (OQ-16-05 закрыт) |
| M16-13 | MED | Analysis/DDL | 05, 06 | `0061*` | Engineer | независимые источники (circularity), gaps, blind H1 до оценки ИИ, blast radius, SHA, SAT | DDL 0061* |
| M16-14 | MED | CTI/DDL | 04, 06 | `0062` | Engineer (db-delegation) | именной вид `CROSS_TENANT_ANALYST` (персональный grant, без k-anon, полный аудит с хэшем выдачи, read-only, tenant из сессии) | cross-tenant named view |

\* `0061` — только если `collection_gaps` не покрыт `0058` (M16-09).

**Оценка (ориентир, дни):** M16-01 3–4 · M16-02 1–2 · M16-03 3–4 · M16-04 3–5 · M16-05 4–6 · M16-06 3–4 · M16-07 4–5 · M16-08 4–5 · M16-09 3–5 · M16-10 2–3 · M16-11 2–3 · M16-12 2–3 · M16-13 4–5 · M16-14 2–3. **Итого ≈ 40–58 д.** Спека/тикеты (этот документ) — 1–2 дня. M17 (Later) — вне оценки M16.

---

## 4. Универсальные команды проверки (после GO на реализацию; сейчас НЕ запускались)

```powershell
# Backend targeted
uv run --directory backend pytest -q tests/test_m16_*.py

# Полный гейт
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports

# UI
pnpm --dir apps/analyst-web lint
pnpm --dir apps/analyst-web test
pnpm --dir apps/analyst-web build

# Заморозка / добавление / секреты / миграции
node scripts/check-openapi-additive.mjs
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist
git diff --exit-code <base> -- backend/alembic/versions/00{01..51}*
git diff --exit-code <base> -- backend/app/modules/harness/contracts.py backend/app/modules/harness/hypothesis_evaluation.py backend/app/modules/harness/gates.py backend/app/modules/harness/human_gates.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py
```

**Откат на уровне вех:** каждый тикет M16 откатывается `git revert` + `alembic downgrade -1` (waiver `app.allow_m16_drop`) с возвратом прежнего `EXPECTED_HEAD`; M16-05/06/08/12/13 — только через откат схемы `cti`; M16-10 — возврат INV-M5-14. Живые OIDC/QRadar/Threadlinqs в гейтах не проверяются (synthetic/mock + egress-spy + `socket_guard`).

---

## 5. Grill: конфликты инвариантов, решения и открытые вопросы (/grill-with-docs)

Проверено против реального кода `cyberjab-intelligence @ bbf618e` (head миграций `0048`, M15 не влит). Найденные конфликты и решения:

| # | Конфликт (факт из кода) | Решение в тикетах |
|---|---|---|
| G1 | **STIX 2.1 (M16-05) против существующих «no STIX/TAXII surface».** `0033_memory_probe.sql:399`, пробы `0028/0030/0031/0034/0036/0037`, `test_analyst_contract_has_no_operator_surface.py:124`, `test_m4c_hypothesis_validation.py:523`, `test_m5c_search.py:391`, `test_m7d_contract.py:181`. | STIX живёт **только** в новой схеме `cti`; существующие таблицы/analyst-контракт не получают STIX-полей; пробы и тесты остаются зелёными (AC M16-05.2). |
| G2 | **pgvector (M16-10) против INV-M5-14.** `0032_fts_probe.sql:5` и docstring 0032: «no vector/embedding storage». | ★ amendment (одобрен, OQ-16-01 закрыт 2027-01-01); аддитивная `0059` **без `CREATE EXTENSION`** (ставит DBA, presence-check); 0032 не редактируется; обновляется **только** проба INV-M5-14. |
| G3 | **Межклиентские виды (M16-12, M16-14) против «0 межклиентских агрегатов»** (M15 §0.5). | ★ amendment (§6): M16-12 — k-anon definer (**N = 5** pinned, guard >50%, правило секторов < N, TLP-гейт, одобрение CTI; OQ-16-05 закрыт); M16-14 — именной вид за ролью `CROSS_TENANT_ANALYST` с полным аудитом; обычные роли RLS не ослабляют. |
| G11 | **Windows-логи: бинарный EVTX (M16-03, п.8).** | Решение: EVTX **не** парсится, только XML/JSON-экспорт (без новой зависимости и без ★-исключения); нативный EVTX — отдельный ★-тикет при желании. |
| G4 | **Rarity-сходство (M16-11) против frozen `hypothesis_evaluation.py`.** Jaccard считается в frozen-файле (`:702`; `shape_lexicon.py:304`; тест `test_m14_assessment_core.py:833`). | Новый модуль весов + rarity-путь за флагом, default off; frozen signatures 0 diff (OQ-16-04 закрыт: amendment не требуется). |
| G5 | **Память shared CLAIM (M16-07) против 0033.** 0033 уже допускает `customer_id IS NULL` как «shared», но только для claim by design. | Новая аддитивная `0056` через `CREATE OR REPLACE` `assert_record()`/`authorized_history()`; shared только `entity_type='CLAIM'`; 0033 diff 0. |
| G6 | **`get_tenant_inventory` без tenant (M16-02) против привычных сигнатур с `customer_id`.** | Новый публичный вход без tenant-параметра; tenant — из сессии/definer; инъекция чужого tenant конструктивно невозможна. |
| G7 | **Правило QRadar (M16-09) против `EXTERNAL_EXECUTE = DENY`.** | Правило — deliverable, создаётся человеком (H-gate), 0 вызовов QRadar; AQL только static-check. |
| G8 | **Миграции.** Head в main = `0048`; M15 займёт `0049–0051`. | M16 — линейно `0052+`; head-pin синхронизируется отдельным механическим коммитом (по образцу M15-01b). |
| G9 | **OIDC (M16-04) против dev-only `auth.py`** («Dev-only identity adapter; OIDC arrives later»), `config.py:50` запрещает `AUTH_MODE=mock` в prod. | M16-04 делает OIDC production, реюзая M15-AUTH-01; запрет `X-Dev-User` вне `development` — AC1. |
| G10 | **«Один Engineer на файл».** `cti/**` нужен 5 тикетам; `log_parsers/__init__.py` — 2. | M16-05 задаёт контракты `cti/**`; далее по одному файлу на тикет; `log_parsers/__init__.py` — очередь 01 → 03 (карта §1). |

**Решения владельца по OQ (2027-01-01) — все OQ закрыты:**

- **OQ-16-01 (ЗАКРЫТ 2027-01-01):** pgvector — да. Миграция `0059` **не выполняет `CREATE EXTENSION`** (у приложения нет superuser): расширение `vector` ставит DBA, миграция только проверяет наличие; нет расширения → fail-closed на FTS.
- **OQ-16-02 (ЗАКРЫТ 2027-01-01):** ★ amendment «0 межклиентских агрегатов» для k-anon сводки M16-12 одобрен вместе с OQ-16-05 (порог N и guard-и).
- **OQ-16-03 (ЗАКРЫТ 2027-01-01):** схема `cti`, STIX 2.1 **реляционно в Postgres**, без отдельной graph DB; глобальная CTI без `customer_id`, sightings — под RLS.
- **OQ-16-04 (ЗАКРЫТ 2027-01-01):** rarity — новый модуль, frozen diff 0, флаг default off; включение — только по данным пилота M14-08; amendment frozen не требуется.
- **OQ-16-05 (ЗАКРЫТ 2027-01-01):** N = 5 различных `customer_id` + guard доминирования >50%; **без разбивки по сектору, если в секторе < N**. Зафиксировано как pinned в AC M16-12.
- **OQ-16-06 (ЗАКРЫТ 2027-01-01):** роль `CROSS_TENANT_ANALYST` и именной межклиентский вид — оформлено тикетом M16-14 (без k-anon, полный аудит, read-only).

**Порядок реализации:** GO на реализацию M16 — **после merge M15 в `main`**. Текущий приоритет: M14-08 evidence → M15-02a receipt → merge M15. Реализацию M16 не начинать. Открытых `NEEDS INPUT` нет.

---

## 6. Scope amendments (2027-01-01)

Точечные исключения из frozen-списка §0/§1. Каждое действует **только** в объёме своего тикета.

| Тикет | Исключение | Граница | Статус ★ |
|---|---|---|---|
| `M16-05` | новая схема `cti` (STIX 2.1) | STIX 2.1 **реляционно в Postgres** (без graph DB) в `cti`; 0 STIX-полей в существующих таблицах и в `contracts/analyst/openapi.json`; no-STIX пробы/тесты зелёные | **одобрено** (OQ-16-03, 2027-01-01) |
| `M16-10` | INV-M5-14 («no vector/embedding storage», 0032) | только проба `0032_fts_probe.sql`; `0032_scoped_fts.py` diff 0; миграция **без `CREATE EXTENSION`** (ставит DBA), presence-check, иначе fail-closed на FTS; зависит от `M15-OPS-01` | **одобрено** (OQ-16-01, 2027-01-01) |
| `M16-12` | M15 §0.5 «0 межклиентских агрегатов» | только k-anon definer-проекция M16-12 (**N = 5** pinned, guard >50%, правило секторов < N, TLP-гейт, одобрение CTI); RLS обычных ролей не ослабляется | **одобрено** (OQ-16-05, 2027-01-01) |
| `M16-14` | M15 §0.5 «0 межклиентских агрегатов» + роли `identity` | только именной вид для персональной роли `CROSS_TENANT_ANALYST` (явный grant, без k-anon, полный аудит с хэшем выдачи, read-only); новая роль в `identity`; RLS обычных ролей не ослабляется | на этапе реализации |
| `M16-07` | `memory/**` (0033) | только `CREATE OR REPLACE` `assert_record()`/`authorized_history()` в новой `0056`; shared только из глобального CTI + approval; 0033 diff 0 | на этапе реализации |
| `M16-11` | — (не требуется) | OQ-16-04 закрыт 2027-01-01: rarity — новый модуль, frozen diff 0, флаг default off; amendment не требуется | — |
| `M16-03` | — (не требуется) | EVTX-зависимость **отклонена** (п.8): Windows только XML/JSON; новых runtime-зависимостей нет | — |
| `M16-01` | — (не требуется) | docs-only исправление канонических AQL до версии L1 (§2 M16-01); парсер `qradar_csv.py` принимает **обе** формы выгрузки (L1 и прежнюю), режим определяется детерминированно, при неоднозначности — fail-closed | — |
| `M16-02` | — (не требуется) | **SRC-P03**: детерминированная оценка готовности телеметрии (Ready / Ready with limitations / Partially ready / Not ready / Unknown); `payload_only` ≠ доступное поле; 0 LLM | на этапе реализации |
| `M16-09` | — (не требуется) | **SRC-P04** (находки → существующие черновики правил/`telemetry_gaps`), **SRC-P05** (чек-лист ADE, `aql_static_check.py` diff 0), **SRC-P06** (уровень V0–V2), **SRC-P10** (словарь метрик) | на этапе реализации |
| `M16-01/02/03` | — (не требуется) | **SRC-P13**: инвентарь по клиенту/источнику/группе хостов + декларативная карта эквивалентности телеметрии; канонические AQL решения 9 не меняются | на этапе реализации |
| `M16-13` | — (не требуется) | **SRC-P08**: надёжность источника по факту (независимые источники; `admiralty.py` без изменений) | на этапе реализации |
| `M16-07/10` | — (не требуется) | **KB-01** (поиск заметок через M16-10), **LEARN-01** (клиентская область памяти — тот же MemoryBackend) | на этапе реализации |
| `M16-05/06/12` | — (не требуется) | **LEARN-02**: обучение на атаках → sightings M16-06; межклиентский сигнал — только через M16-12 (N ≥ 5) | на этапе реализации |
| `AQL-M15-04a` | `backend/app/modules/hunting/aql_parser.py`, `backend/app/modules/hunting/aql_static_check.py` (M15-04a), `backend/tests/test_m15_aql_checker.py` | **★ amendment AQL** (см. §6A): расширить static-check под канонические L1-запросы, сохранив ограничения безопасности; канонические запросы и frozen-файлы не меняются | **реализовано и влито** (`M15-04a-fix` @ `49da806`, merge `d30d753` → `main @ b84ef3c`) |

**Безусловные ограничения (поверх всех amendments):**
1. **Frozen v2:** `harness/contracts.py`, сигнатуры `hypothesis_evaluation.py`, правило `contentDigest`, `hypothesis_v2.py`, `gates.py`, `human_gates.py`, `cloud_model_adapter.py`, `vault_writer.py` — `git diff --exit-code <base>` = 0 (кроме явного ★ из таблицы).
2. **`main`/M15 не трогать:** разработка — на отдельной ветке после merge M15; merge M16 в `main` — только по отдельному письменному GO.
3. **Миграции:** `0001–0051` не редактировать; новые — только линейные аддитивные `0052+` с `ENABLE+FORCE RLS`, definer-проекциями и SQL-пробами; head-pin — отдельным механическим коммитом.
4. **Контур и секреты:** 0 реальных сокетов, 0 облачного fallback для отчёта/YAML/PIR/цитат, 0 секретов в аудите/логах, `EXTERNAL_EXECUTE = DENY`, denylist 0 hits, additive-only OpenAPI.
5. **Tenant-first:** tenant — только из session/job; все чтения через definer + `app.current_customer_ids()`; 0 кросс-tenant, кроме явных k-anon (M16-12) и именного `CROSS_TENANT_ANALYST` (M16-14) видов.

---

## 6A. ★ amendment AQL — поддержка канонических L1-запросов в static-check M15-04a (реализовано и влито: `M15-04a-fix` @ `49da806`, merge `d30d753`)

> Отдельный ★ amendment к frozen-границе M15-04a. **Реализован и влит** (`M15-04a-fix` @ `49da806`, merge `d30d753` в `m15-multiagent` → `main @ b84ef3c`); статус — в §6 (строка `AQL-M15-04a`). Канонические запросы M16-01 этим amendment не менялись.

**Проблема (факт из кода @ `65363af`).** `static_check_aql_extended` (`backend/app/modules/hunting/aql_static_check.py`) и парсер `aql_parser.py` отклоняют все три канонических L1-запроса M16-01:

1. `LOGSOURCETYPENAME(devicetype)` → `LOGSOURCETYPENAME requires the logsourceid system field` (`_SYSTEM_FIELD_FOR = {"QIDNAME": "qid", "LOGSOURCETYPENAME": "logsourceid"}`, `aql_static_check.py:410-413,445-450`). По документации IBM QRadar функция `LOGSOURCETYPENAME` принимает **`devicetype`**; текущий checker требует неверный `logsourceid`.
2. `LOGSOURCENAME(logsourceid)` и `UTF8(payload)` → `function not allowed` (`_ALLOWED_FUNCTIONS = {QIDNAME, LOGSOURCETYPENAME, COUNT}`, `aql_static_check.py:404-406`).
3. Функция в `WHERE` (`LOGSOURCETYPENAME(devicetype)='…'`) → парсер не поддерживает функцию слева от предиката (`aql_parser.py::_parse_field_predicate` → `unsupported operator after field 'LOGSOURCETYPENAME'`).
4. Запросы 1–2 (агрегатные, без `LIMIT`) → `a bounded LIMIT is required` (`aql_parser.py:333-334`).

Тесты M15-04a: `test_allowed_grammar_passes` считает допустимым **неверный** вариант `LOGSOURCETYPENAME(logsourceid)` (`backend/tests/test_m15_aql_checker.py:70-77`); `test_unsafe_constructs_fail` отклоняет `LOGSOURCETYPENAME(qid)` и `QIDNAME(Image)`. Проверка используется в M15-05a (`check_hunt_control_pair`, `backend/app/modules/multiagent/hunt_control.py:185-186`) и в `backend/tests/golden/m15_promotion/grader.py:115`.

**Что было изменено (реализовано в `M15-04a-fix` @ `49da806`):**

1. **Аргументы системных функций.** `LOGSOURCETYPENAME` принимает `devicetype` (документация IBM QRadar), `LOGSOURCENAME` — `logsourceid`, `QIDNAME` — `qid`, `UTF8` — `payload`. Добавить `LOGSOURCENAME` и `UTF8` в allowlist. Аргументы — фиксированные системные поля QRadar, не tenant-поля, поэтому кросс-tenant поверхность **не расширяется**.
2. **Функции в `WHERE`/`GROUP BY`.** Разрешить вызовы тех же системных функций слева от предиката и в `GROUP BY` — та же закрытая форма (аргумент строго из `{devicetype, logsourceid, qid, payload}`); значение сравнения — только строковый/числовой литерал. Любая другая функция или поле инвентаря в позиции аргумента → FAIL.
3. **`LIMIT` для агрегатных запросов.** Для агрегатных (`GROUP BY` + `COUNT`) сделать `LIMIT` **необязательным** (результат ограничен числом групп, а не строками); для не-агрегатных (`SELECT *` или список полей) `LIMIT` **остаётся обязательным**. `MAX_AQL_LIMIT = 10000` и требование окна (`LAST`/`START-STOP`) сохраняются.
4. **Тесты.** Убрать неверный `LOGSOURCETYPENAME(logsourceid)` из «разрешённых»; добавить три канонических L1-запроса в таблицу PASS; добавить негативные кейсы (произвольная функция в `WHERE`, `UTF8` не от `payload`, не-агрегатный без `LIMIT`) → FAIL.

**Что НЕ меняется:** канонические запросы M16-01; frozen-файлы; `hunting/contracts.py`; закрытая грамматика (UNION / subquery / несколько операторов / комментарии → FAIL); лимиты токенов/глубины; проверка всех полей по approved inventory; `check_hunt_control_pair` продолжает использовать тот же checker.

**Граница безопасности:** допускаются ровно `devicetype`/`logsourceid`/`qid`/`payload` как аргументы системных функций — не поля инвентаря; снимается `LIMIT` только для агрегатов; обязательное окно сохраняется.

**Затронутые тикеты:** M15-04a (checker + тесты — правка), M16-01 (канонические L1-запросы — источник требования), M15-05a (использует checker), M17-HUNT-02 / SRC-P05 (AQL шагов). Сами канонические запросы и frozen-файлы не меняются.

**Verification command:** `uv run --directory backend pytest -q tests/test_m15_aql_checker.py tests/test_m15_positive_control.py tests/test_m17_*.py`; `git diff --exit-code <base> -- backend/app/modules/hunting/contracts.py backend/app/modules/harness`.

**Rollback condition:** расширение допускает поле инвентаря как аргумент функции, не-агрегатный запрос без `LIMIT` или снятие обязательного окна → revert amendment.

**Открытый вопрос (OQ-AQL-01):** подтвердить по документации IBM QRadar точную сигнатуру `LOGSOURCETYPENAME`/`LOGSOURCENAME`/`UTF8` перед реализацией (внешняя проверка при подготовке не выполнялась — web-поиск недоступен). **Закрыт реализацией** `M15-04a-fix`: приняты `LOGSOURCETYPENAME(devicetype)`, `LOGSOURCENAME(logsourceid)`, `UTF8(payload)` (`aql_static_check.py::_SYSTEM_FIELD_FOR`).

---

## 7. M17 (Later) — вне объёма M16

Раздел фиксирует последующие вехи: **без DDL и без реализации**, только scope и роли (agent-department.md). Все зависят от готовности M16 и требуют отдельного GO.

> **Полный пакет M17/UI/ASST/SRC/KB (APPROVED-BY-OWNER 01.01.2027):** `docs/M17-tickets.md` (19 M17: REL-01…07, R1/R2/R4, HUNT-01…09), `docs/UI-tickets.md` (33 UI + 7 BE-UI), `docs/ASST-tickets.md` (17 ASST, QC Shield), `docs/SRC-amendments.md` (SRC-P01…P14), `docs/KB-LEARN-tickets.md` (KB/LEARN фаза 1). База — `origin/m15-multiagent @ 65363af`. Раздел ниже (`M17-R1/R2/R4`) сохранён как краткая исходная запись; канонические тикеты — в `docs/M17-tickets.md`.

### M17-R1 — Утренняя сводка релевантности (Later)
- **Severity:** MED · **Owner (role):** Engineer (+ Verifier для расписания)
- **Scope:** утренняя автоматическая сводка релевантных изменений (новые отчёты / sightings / гипотезы) по клиентам; доставка аналитикам. Расписание — внешний cron/automation.
- **Depends on:** M16-06, M16-09. **DDL:** — (переиспользует существующие таблицы).

### M17-R2 — Тепловая карта ATT&CK + пробелы по клиенту (Later)
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** тепловая карта покрытия ATT&CK по клиенту + подсветка пробелов (collection/telemetry gaps) на основе M16-09/M16-13.
- **Depends on:** M16-09, M16-13. **DDL:** —.

### M17-R4 — CyberJab MCP-сервер (Later)
- **Severity:** MED · **Owner (role):** Engineer
- **Scope:** CyberJab как MCP-сервер для внешних агентов: **read-only**, tenant **из токена**, после OIDC (M16-04). Без записи и без исполнения.
- **Depends on:** M16-04. **DDL:** —.
