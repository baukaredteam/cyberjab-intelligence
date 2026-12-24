# M11 H-07 — независимое ревью (двухосевое + `/interrogate`)

- **ВЕРДИКТ: BLOCK** — **P0 = 0, P1 = 1**, P2 = 1 (advisory), P3 = 4 (advisory).
- **Ветка / tip:** `m11-07-report-memory` @ `2615c267506db880113f71db00e0ced425af5e5d` (код H-07: `d8a1f82` RED → `cca2fbe` GREEN → `a8728fb` CLEAN; `bc0b96e` docs Engineer; `2615c26` verify Verifier).
- **База дельты:** `9e022e0edad36d4e6b489aea29b4db9b1939f088` (`m11-integration`, H-06 слит). `main = b52a1cc` и `m11-integration = 9e022e0` не тронуты; push/merge/deploy не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-07`.
- **Дата:** 2026-12-23.
- **Проверялось против:** `M11-tickets.md` §H-07 (строки 223–233), `M11-H-01-harness-schema-design.md` X-04/X-05 и §6 (`HuntReportDraft`, `MemoryCandidate`, H3), `M11-threat-intel-harness-grill-spec.md` S7/H3/OQ-06/17, бриф Chief of Staff.
- **Код не правился.** В ветку добавлен только этот evidence-файл (docs-коммит). Все собственные пробники и логи лежат в `C:\Users\b.tole\.openmausbot\task-workspaces\cc73495e-9113-4de7-b28c-1939634b00cc\83e8c942-5517-4c22-81c5-bf74168bbb1f\review-h07\`.

---

## 1. Блокирующий дефект

### P1-1 (Axis 1 — Correctness / Backwards compatibility): H3 ACCEPT ломает существующие `GET /api/analyst/v1/products` и `GET /api/analyst/v1/products/{id}` (HTTP 500 у всего tenant)

- **Где:**
  - `backend/app/modules/products/service.py:255-267` — `list_products()` выбирает **все** строки `products.products` тенанта, не фильтруя `product_type`; новый `HUNT_REPORT` попадает в выдачу.
  - `backend/app/interfaces/analyst_api/review_routes.py:159-175` — `_product_out()` строит legacy `ProductOut`: `hypothesis_id=product.hypothesis_id` (строка 165) и `source_refs=[SourceRefOut.model_validate(ref) for ref in revision.source_refs]` (строка 171).
  - `backend/app/interfaces/analyst_api/analysis_schemas.py:188-193` — `SourceRefOut` требует `{entity, revision_id, digest}` и `extra="forbid"`; `:208-214` — `ProductOut.hypothesis_id: uuid.UUID` **не** nullable.
  - `backend/app/interfaces/analyst_api/review_routes.py:190-203` — оба legacy-роута (`/products`, `/products/{product_id}`) используют `_product_out`.
  - Новый продукт создаётся `backend/app/modules/products/service.py:143-238` (`publish_hunt_report`) с `hypothesis_id=None`, `product_type="HUNT_REPORT"`, а `source_refs` — это `[{artifactId, digest}]` (`backend/app/modules/harness/stages/report.py:566-601`).
- **Сценарий отказа (воспроизведён живьём, не теория):** tenant A проходит S0→S7 и H3 `ACCEPT` (любой исход — REFUTED/SUPPORTED/visibility gap). В БД появляется один `DRAFT` `HUNT_REPORT`: `hypothesis_id=NULL`, `source_refs=[{artifactId, digest}]`. После этого любой аутентифицированный пользователь tenant A вызывает существующий `GET /api/analyst/v1/products` (его использует M4-C UI/API) — `products.list_products()` возвращает и строку `HUNT_REPORT`, `_product_out()` падает с `pydantic_core.ValidationError` на `SourceRefOut` (extra `artifactId`, нет `entity`/`revision_id`) и на `hypothesis_id=None`; FastAPI отдаёт `500 INTERNAL`. `GET /api/analyst/v1/products/{hunt_report_id}` падает так же. В результате у тенанта перестают открываться/листиться **и старые `ANALYSIS_BRIEF`-черновики**. До H3 тот же `GET /products` возвращал `200`.
- **Доказательство (моя проба):** `review-h07\probe_http_h07.py::test_review_r01_products_routes_after_hunt_report_draft` (лог `review-h07\probe_http_h07.log`):
  - до H3: `GET /api/analyst/v1/products` → `200`;
  - H3 `ACCEPT` → `200`, создан ровно 1 `HUNT_REPORT`;
  - после H3: `LIST_AFTER_STATUS 500 {"code":"INTERNAL",...}`, `GET_AFTER_STATUS 500 {"code":"INTERNAL",...}`;
  - в логе: `Unhandled error: ValidationError` и трейс на `review_routes.py:171` (`SourceRefOut`: `extra_forbidden` для `artifactId`, missing `entity`/`revision_id`); `hypothesis_id=None` не проходит non-nullable `uuid.UUID`.
  - Существующие 20 H-07-тестов и регресс этого не ловят: `GET /products` после H3 никем не вызывается.
- **Почему P1:** это регрессия существующего контрактного endpoint'а (OpenAPI `ProductOut` не менялся), а не только отсутствие нового UI: после штатного H3 ACCEPT продуктовая выдача тенанта возвращает 500, включая ранее созданные `ANALYSIS_BRIEF`. Нарушен axis «backwards compatibility» и контракт H-07 «`products.create_draft` не изменён / OpenAPI additive».
- **Конкретный фикс (без изменения legacy-контракта `ProductOut`/OpenAPI):**
  1. В `products.service.list_products` (`service.py:256-258`) ограничить выборку `Product.product_type == "ANALYSIS_BRIEF"` (legacy-роут отдаёт только brief-черновики).
  2. В `review_routes.get_product` (или отдельном legacy-хелпере) для `product_type != "ANALYSIS_BRIEF"` возвращать `NotFoundError` (404), чтобы legacy `GET /products/{id}` не строил `ProductOut` из `HUNT_REPORT`; либо в H-08 добавить отдельный аддитивный DTO/endpoint для `HUNT_REPORT` и переключить на него UI, но legacy-роуты всё равно не должны падать на `HUNT_REPORT`-строках.
  3. Добавить регрессионный тест: после H3 `ACCEPT` — `GET /products` → 200 и содержит только `ANALYSIS_BRIEF` (плюс ранее созданный brief), `GET /products/{hunt_report_id}` → 404/типизированный ответ, но **никогда** 500; отдельно проверить, что до H3 список был 200.
  - Альтернатива (если продукт обязан быть видим в старом `/products` уже в H-07) — менять `ProductOut`/`SourceRefOut` под оба типа, но это меняет OpenAPI-схемы (`schemas_changed>0`) и выходит за рамки H-07 additive-контракта — требует решения Chief/владельца.

---

## 2. Advisory-находки (не блокируют; исправить по возможности)

### P2-1 (Axis 2 — Security / Audit): чужой/несуществующий `memoryRevisionId` → 404 без denial-аудита

- **Где:** `backend/app/modules/harness/human_gates.py:1170-1191` (`_resolve_promoted_revision`): при `row is None` или `customer_id !=` бросается обычный `NotFoundError("Memory revision not found")` (`:1191`). `backend/app/interfaces/analyst_api/harness_routes.py:67-74` (`_DENIED`) содержит только `Harness*`-исключения; `decide_h3_route` (`:340-360`) перехватывает только `_DENIED` (`:356`), поэтому `NotFoundError` не попадает в `_record_denial`.
- **Сценарий:** REVIEWER_A подставляет в H3 `memoryRevisionId` ревизии tenant B или несуществующий UUID. Возврат — 404 (утечки данных/записей нет, 0 продуктов/памяти/gate-строк, транзакция откатывается), но в `governance.audit_events` не остаётся denial-следа попытки cross-tenant доступа, хотя соседние отказы H3 (`ROLE_DENIED`, `TENANT_SCOPE`, `SELF_REVIEW`) аудируются.
- **Доказательство:** `probe_http_h07.py::test_review_r05_foreign_memory_revision_refused_without_writes`: `foreign.status_code == 404`, записей 0, `DENIAL_AUDITS_AFTER_FOREIGN_MEM []` (`review-h07\probe_http_h07.log`).
- **Фикс:** в `_resolve_promoted_revision` при отсутствии/чужом tenant бросать `HarnessTenantDenied(customer_id=customer_id, run_id=run_id)` (или отдельный `Harness*NotFound` в `_DENIED`) — роут вернёт тот же 404 и запишет `HARNESS_ACCESS_DENIED`/`TENANT_SCOPE` с `attempted_customer_id`. Тест: чужой `memoryRevisionId` → 404 + 1 denial-аудит, записей 0.

### P3-1 (Contract note): H3 `REQUEST_CHANGES` → 422, не отдельная ветка

- `H3DecisionRequest.decision` — `Literal["ACCEPT","REJECT"]`; запрос с `REQUEST_CHANGES` отвергается 422 без записей (подтверждено `probe_http_h07.py::test_review_r03_h3_edge_refusals`; также `editedStatement` на `REJECT` и лишнее поле → 422). Это соответствует каталогу H3 (`ACCEPT|REJECT`) и тикету H-07 (`REJECT` → продукт/память не создаются); формулировка брифа «`REJECT`/`REQUEST_CHANGES` → продукт/memory не создаются» фактически выполняется (ничего не создаётся), но через 422 контракта. Код не требует правки; стоит выровнять формулировку в документации.

### P3-2 (Few-shot hygiene): H1 ACCEPT уже пишет `ACCEPT`-строки до H3; H3 ACCEPT добавляет ещё 2 строки

- `human_gates.py:1367-1394`: H3 `ACCEPT` пишет `ACCEPT` (или `EDIT` при `editedStatement`) для каждой `ACCEPTED` карточки через M10 definer. H1 ACCEPT к этому моменту уже записал по `ACCEPT`-строке на карточку (M10-механика). Чтение `SqlFewShotFeedback._select` (`hunting/few_shot.py`) дедуплицирует одинаковые `statement`, поэтому выдача few-shot не раздувается, но в `hunting.hunt_hypothesis_feedback` появляются дублирующие строки. Не блокер; можно ограничить H3-запись только `EDIT`/новыми формулировками или явно задокументировать семантику двух записей.

### P3-3 (Audit link): аудит создания продукта не привязан к `run_id` через `correlation_id`

- `products/service.py:219-232`: `product.hunt_report.draft_created` пишется с `object_id=product.id`, `payload.harness_run_id=run_id`, но `correlation_id` — общий request correlation (как у legacy `product.draft.created`), а не `run_id`. H3 gate/decision аудиты и `HARNESS_GATE_RESULT` имеют `correlation_id=run_id`; поиск всех событий run по correlation не увидит создание продукта. Связь восстановима по payload. P3 advisory: писать зеркало в harness-аудит с `correlation_id=run_id` либо добавить run correlation в product-аудит.

### P3-4 (State hygiene): `MEMORY_CANDIDATE` остаётся в статусе `PROPOSED` после терминального H3

- `human_gates.py:1261` берёт `MEMORY_CANDIDATE` из `artifacts`; `decide_h3` делает CAS статуса только report-артефакта (`human_gates.py:1423`), а run уходит в `COMPLETED/DONE`. В таймлайне терминального run остаётся `MEMORY_CANDIDATE` со статусом `PROPOSED` (даже когда память принята или deferred). На запись в `memory.*`/продукт не влияет. P3 advisory: либо CAS-ить candidate-артефакт в том же tx (семантика ACCEPTED/REJECTED/deferred), либо явно задокументировать, что decision-bearing является только `HUNT_REPORT_DRAFT`, а candidate — вспомогательный артефакт; добавить assertion в тест терминального таймлайна.

---

## 3. Собственные пробы Reviewer (не отчёт Verifier)

Все пробы запускались на disposable `cyberjab_test @ 0046` c раздельными ролями (`cyberjab_app` runtime, `cyberjab_migrator` DDL/seed). Артефакты: `review-h07\`.

### 3.1. HTTP/FastAPI проба (`probe_http_h07.py`, лог `probe_http_h07.log`)

`uv run --directory backend pytest -q -s tests\test_zz_review_h07_probe.py` (временный файл в worktree; после прогона удалён, копия в `review-h07\`). Итог: `4 passed` (проверки-наблюдения r01 намеренно не валят пробу, а фиксируют 500).

| # | Что проверено | Результат |
| --- | --- | --- |
| R01 | `GET /products` до H3 → 200; H3 ACCEPT → 200 и 1 `HUNT_REPORT`; после H3 `GET /products` и `GET /products/{id}` | **500 / 500** (P1-1); до H3 — 200 |
| R03 | H3 `REQUEST_CHANGES` → 422, `editedStatement` на `REJECT` → 422, extra field → 422, `artifactId=MEMORY_CANDIDATE` → 409; H3 gate-строк 0, продуктов 0, памяти 0 | PASS (отказы без записей) |
| R04 | H3 `ACCEPT` с `memoryRevisionId`, где автор ревизии — сам REVIEWER → 403 + `HARNESS_SELF_REVIEW_DENIED` (1), записей 0; затем 3 ревизии: rev2 (не head, автор ANALYST_A) → 409 `STALE_MEMORY_REVISION`, записей 0; rev3 (head) → 200, 2 memory-записи, обе на rev3, продукт 1 | PASS |
| R05 | H3 `ACCEPT` с ревизией памяти tenant B → 404, продуктов/памяти/gate-строк 0; denial-аудит после отказа — **пуст** (P2-1) | PASS с замечанием P2-1 |

### 3.2. SQL-проба схемы/RLS `0046` (`probe_sql_h07.py`, лог `probe_sql_h07.log`)

Своя синтетическая семья `2207a/2207b`, собственные `harness.create_run` под runtime, транзакция откатывается, cleanup выполнен. **Итог: exit 0, 12/12 PASS, `failed=[]`.**

- head `0046`; `products.products`: `product_type text NOT NULL DEFAULT 'ANALYSIS_BRIEF'`, `hypothesis_id` nullable, `harness_run_id` nullable;
- `products.products` RLS `ENABLE+FORCE`;
- 3 констрейнта/FK на месте: `ck_products_product_type`, `ck_products_type_hunt` (HUNT требует run и запрещает hypothesis; ANALYSIS_BRIEF требует hypothesis), `fk_products_harness_run` — композитный на `harness.runs` с `customer_id`;
- `memory.*` CHECK (11 констрейнтов): `ENTITY_TYPES` = `HYPOTHESIS`/`CLAIM`, epistemic `OBSERVATION`/`DECISION`, 5 `LINK_TYPES`; `HUNT_HYPOTHESIS`/`HUNT_OUTCOME` отсутствуют — схема памяти не расширена;
- гранты runtime: `harness.runs SELECT = false`, запись в `products.products`/`memory.records` разрешена;
- runtime `SELECT harness.runs` → `42501`;
- runtime `INSERT` собственного `HUNT_REPORT` с run своего тенанта → успех;
- runtime отказы: неизвестный `product_type` → `42501` (RLS), `ANALYSIS_BRIEF` с run → `42501`, cross-tenant run → `42501`;
- tenant B не видит `HUNT_REPORT` tenant A (`count=0`).

Downgrade/upgrade `0046→0045→0046` подтверждён прогоном `tests/test_0046_hunt_report_product.py` (включая `test_owner_waiver_is_required_to_drop_hunt_report_products`: отказ без waiver с сообщением guard, exit≠0; с `app.allow_m11_report_drop=true` — exit 0, head `0045`, колонки удалены; повторный upgrade — exit 0, `0046`).

---

## 4. Регресс и статика (собственные прогоны)

### 4.1. Pytest (последовательно, `cyberjab_test @ 0046`)

| Команда | Exit | Результат |
| --- | --- | --- |
| `pytest -q tests/test_m11_report_memory.py tests/test_0046_hunt_report_product.py` | **0** | `20 passed, 1 warning in 16.67s` |
| `pytest -q tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_m11_s0_s2.py tests/test_m11_core.py tests/test_0045_harness_schema.py` | **0** | `119 passed, 1 warning in 58.81s` (H-06 + H-05 + H-04 + H-03 + 0045) |

Покрытие H-07 подтверждено этими тестами + собственными пробами: S7 `HuntReportDraft` (каждый section → непустой `artifactRefs`; disclaimer; эскалация первой секцией/строкой; `MemoryCandidate[]` с `retentionDays=1826`), H3 (`REVIEWER≠author`, self-review 403 + аудит до записей, повтор 409, привязка к `(artifact.id,digest)`, `ACCEPT` без `memoryRevisionId` → `MEMORY_CANDIDATE_DEFERRED` + `details.memoryDeferred=true` и 0 записей в `memory.*`; `ACCEPT` с ревизией → 2 записи, `retention_until − occurred_at = 1826 дней`, `scope_key=harness:<run>`, tenant-scoped `memory.history`; `REJECT` → без продукта/памяти/фидбека; продукт `HUNT_REPORT` DRAFT, `hypothesis_id NULL`, `harness_run_id`, `source_refs=artifactRefs`, 0 deliveries/export/notify; few-shot ACCEPT/EDIT tenant-scoped), 0046.

**Не перезапускалось Reviewer'ом (по брифу):** полный `scripts/test.ps1 -DbTests -E2E`, vitest 85, Playwright 15, полный pytest 1306 (Verifier: exit 0, `1306 passed`, probe 8/8, H-03 25/25, targeted 245); remote CI/deploy/живые QRadar/LLM/Vault/PII не запускались.

### 4.2. Статика/контракты/замороженные файлы

| Проверка | Exit | Результат |
| --- | --- | --- |
| `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` |
| `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| OpenAPI diff `9e022e0 → 2615c26` | — | ADDITIVE: `paths_added=['/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/h3/decisions']`, `paths_removed=[]`, `paths_changed=[]`; `schemas_added=['H3DecisionOut','H3DecisionRequest']`, `schemas_removed=[]`, `schemas_changed=[]`; компоненты/прочие top-level не менялись |
| `uv run --project backend python backend/export_openapi.py`; `pnpm --dir apps/analyst-web generate:api` | **0** | `openapi.json` SHA-256 до=после `B6C4CDD19AE433A185173FBFBE0FA1B284F80DAE981705F4F4F6C4F1BA0C7034`; `generated.ts` до=после `9A33F67F6495A637F643CC84A9358E037C5BFBBEDD41FC49296629C1F12B5595` (byte-stable) |
| `node scripts/denylist-scan.mjs --require-all ...` (35 файлов: openapi, generated.ts, harness, routes, products, H-07 tests, SQL, 0046, M11-S7.md, verify) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 35 text file(s).` |
| `rg -n -i 'qradar.*(post\|execute\|fetch)\|requests\.(post\|get)' backend/app/modules/harness backend/app/modules/hunting` | **1** | 0 совпадений |
| `rg` активных head-pin `0045` (`HEAD_REVISION="0045"`, `EXPECTED_HEAD=0045`, `?? "0045"`) по `backend/tests`, `scripts`, `.github` | **1** | 0 совпадений (все пины на `0046`) |
| `git diff --exit-code 9e022e0..2615c26 -- 0043 0044 0045 cloud_model_adapter.py vault_writer.py modules/agents modules/memory 0033 hunting/contracts.py hunting/review_service.py` | **0** | пусто: замороженные файлы/M10-карточка и `memory.*` без diff |
| `git diff 9e022e0..2615c26 --stat -- backend/app/modules/products/service.py` | — | только `+107` (импорт `dataclass`, `PublishedHuntReportProduct`, аддитивный `publish_hunt_report`); тело `create_draft` не изменено |
| `git diff --check 9e022e0..2615c26` | **0** | whitespace чисто |
| Состояние БД после всех прогонов | — | head `0046`; `harness.runs=0`, `products HUNT_REPORT=0`, `memory.records=0`, синтетических семей/записей `2207`/`h07` нет |

---

## 5. /interrogate — обязательные вопросы к дельте

1. **Что ломается в production после штатного H3 ACCEPT?** Существующий `GET /api/analyst/v1/products` (и `/products/{id}`) возвращает 500 всему tenant — см. P1-1. Это не покрыто тестами; фикс обязателен до merge.
2. **Что при чужом/битом `memoryRevisionId`?** 404/409 без записей, транзакция откатывается (проверено R04/R05 и тестом `test_db_h3_tenant_role_binding_and_foreign_memory_revision_are_refused`). Остаётся audit-gap P2-1.
3. **Что при self-review/повторе/неверной роли/чужом tenant?** self-review (автор отчёта, requester, автор ревизии памяти) → 403 + `HARNESS_SELF_REVIEW_DENIED`, 0 записей; повтор после ACCEPT/REJECT → 409; ANALYST → 403; REVIEWER_B → 404; stale digest/чужой artifact → 409/404; 0 записей (тесты + R04/R05). Замечание: для self-review по автору ревизии памяти аудит есть (R04), для чужого/несуществующего `memoryRevisionId` — нет (P2-1).
4. **Что при 10x load / гонке?** H3 берёт run advisory lock + CAS артефакта/состояния; `publish_hunt_report` — отдельный xact advisory lock на `harness.report:<customer>:<run>`, idempotent по digest, иначе 409; повторный H3 после commit упирается в `RUN_NOT_AT_H3` (409). Прямой DB-уникальности `(customer_id, harness_run_id)` для `HUNT_REPORT` нет (P3: защита только сервисным lock'ом); для прикладного пути этого достаточно.
5. **Может ли `HUNT_REPORT` уйти в доставку/экспорт/нотификацию?** API-пути: `create_export` отвергает `source_refs` не из 4 legacy-сущностей (`_exact_source_refs` → 409), `record_human_delivery` требует существующий `export_artifacts`, т.е. delivery недостижима; H3/`publish_hunt_report` доставок/уведомлений не создают (0 deliveries/exports в тестах/пробе). Но legacy `GET /products` падает на `HUNT_REPORT` до любой доставки — P1-1.
6. **Изменилась ли память/схема необратимо?** `memory.*` DDL/CHECK/ENTITY_TYPES/LINK_TYPES не менялись (diff 0 + SQL-проба). `0046` аддитивна (колонки/CHECK/FK/политики), downgrade guard работает только при наличии `HUNT_REPORT`; waived downgrade удаляет только `HUNT_REPORT`-черновики и восстанавливает политики `0021`; повторный upgrade — exit 0.
7. **Есть ли скрытая сетевая активность/egress?** S7/H3 — детерминированный код без импортов сетевых библиотек; `rg` 0; в тестах `socket_guard()` активен; мой HTTP-прогон новых исходящих сокетов не открывал (только loopback к тестовой БД). Живые LLM/QRadar/Threadlinqs не вызываются.
8. **Остаются ли артефакты/статусы согласованными?** `MEMORY_CANDIDATE` остаётся `PROPOSED` после терминального H3 (P3-4); report-артефакт CAS-ится в ACCEPTED/REJECTED; run → COMPLETED/DONE; H3 gate/human events пишутся. Не блокер, но стоит зафиксировать семантику.

---

## 6. Итог и состояние

- **ВЕРДИКТ: BLOCK** — **P1-1** (500 на legacy `/products` и `/products/{id}` после H3 ACCEPT) должен быть исправлен и перепроверен до merge H-07. Остальное — advisory P2-1 (audit-gap для чужого `memoryRevisionId`) и P3-1…P3-4.
- **Код H-07 не изменялся Reviewer'ом**; в ветку `m11-07-report-memory` добавлен только `docs/evidence/M11-H-07-review.md` docs-коммитом поверх `2615c26`. `main = b52a1cc`, `m11-integration = 9e022e0` не тронуты; push/merge/deploy не выполнялись.
- **Ограничения:** полный E2E-гейт/remote CI/живые данные не перезапускались (P-4/по брифу); UI H-08 и финальный H-09 не проверялись. После исправления P1-1 нужен повторный прогон целевых H-07-тестов, регресса H-03…H-06 и проверки `GET /products` после H3 ACCEPT (должен быть 200/404, не 500).
