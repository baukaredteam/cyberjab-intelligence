# M11 H-07 rework — независимая re-verify (round 2)

- **Вердикт: READY** — блокеры P1-1 (legacy `/products` 500 после H3 ACCEPT) и P2-1 (чужой/несуществующий `memoryRevisionId` без denial-аудита) закрыты и перепроверены независимо; полный гейт exit 0; собственные HTTP-пробы **2/2 PASS**, регресс H-07 **8/8 PASS**, H-03 **25/25 PASS**, целевой pytest **246 passed**; статика/контракты/замороженные файлы чисты; БД после проб чистая.
- **Ветка:** `m11-07-report-memory`; проверяемый tip: `dc7d04f942f6abe2a3c559861bc916d0f97ec64e` (rework: `6c3680f` RED → `52a00e4` fix → `dc7d04f` docs Engineer); база rework/ревью: `8b860e9`; дерево до evidence-коммита чистое.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-07`.
- **База:** `m11-integration @ 9e022e0edad36d4e6b489aea29b4db9b1939f088` (H-06 слит); `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронуты; push/merge/deploy не выполнялись.
- **БД:** disposable `cyberjab_test` (localhost:5432), head `0046`, роли `cyberjab_app` (runtime) / `cyberjab_migrator` (DDL/seed).
- **Дата:** 2026-12-23.
- **Код не правился**; в ветку добавлен только этот evidence-файл (docs-коммит поверх `dc7d04f`).
- **Проверено против:** брифа Chief of Staff на re-verify round 2, `M11-H-07-review.md` (P1-1/P2-1), `M11-H-07-rework.md`, `M11-tickets.md` §H-07, `M11-S7.md`.

## 1. Полный гейт (`scripts/test.ps1 -DbTests -E2E`)

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -RepoRoot <worktree wt-m11-07> -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`, `GATE_EXIT=0 ELAPSED_SEC=779.1`); лог: `...\5f5503e1-...\gate-h07-r2.log`.
- Подготовка: `M3 test database prepared at head 0046.` дважды (перед pytest и перед Playwright) — гейт пересобрал disposable-БД из миграций `0001 → 0046`.
- SQL-пробы `0027–0046`: **PASS** — 19 уникальных маркеров `ALL 00xx … PASSED` (0027 assessment, 0027 review policy, 0028, 0029, 0030, 0031, 0032, 0033, 0034, 0035, 0036, 0037, 0040, 0041, 0042, 0043, 0044, 0045, **0046 HUNT_REPORT**).
- pytest: **`1307 passed, 1 warning in 607.86s (0:10:07)`** (1286 прежних + 20 H-07 round 1 + 1 новый регресс-тест rework = 21 H-07).
- vitest: `Test Files 18 passed (18)`, `Tests 85 passed (85)`.
- Playwright: **`15 passed (1.9m)`** (`Running 15 tests using 1 worker`).
- После гейта БД пересобрана `EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs` → **exit 0** (`PREPARE_EXIT=0`, лог `prepare-h07r2.log`): `M3 test database prepared at head 0046.`; это убрало E2E-остатки Playwright до собственных проб.

## 2. Независимые HTTP-пробы rework (`probe_h07_rework.py`)

Собственный пробник (в репозиторий не коммитился; лёг в рабочую папку Verifier `...\5f5503e1-...\probe_h07_rework.py`, лог `probe_h07_rework.log`, результаты `probe_h07_rework_results.json`). Живой FastAPI через `TestClient` (`X-Dev-User` dev identity) + PostgreSQL `cyberjab_test @ 0046`; собственная синтетическая семья `118c/118d`, `h07v-…@test.local` (не фикстуры Engineer). Итог: **exit 0, `SUMMARY {"total": 2, "passed": 2, "failed": 0, "cleanup_counts": [0,0,0,0,0,0,0,0,0], "socket_attempts": 1, "socket_blocked": 0, "socket_loopback_internal": 1}`** (единственный сокет — внутренний loopback psycopg; non-loopback 0).

> Примечание о первом прогоне пробника: R01 упал на моей же неверной предпосылке, что второй `POST /products` по той же гипотезе создаст второй продукт. Фактически legacy `create_draft` — «create or extend» на гипотезу: тот же `product_id`, `revision_no=2`. Ассерт исправлен на фактическую legacy-семантику (это не дефект кода); повторный прогон — **2/2 PASS**.

### 2.1. R01 — P1-1: legacy `/products` после H3 ACCEPT (PASS)

Сценарий: промоушенная гипотеза `ANALYST_A`; до H3 создан legacy `ANALYSIS_BRIEF`; затем полный `S0→S7→H3 ACCEPT` (без `memoryRevisionId` → `MEMORY_CANDIDATE_DEFERRED`) создаёт `HUNT_REPORT`.

| Шаг | Запрос | Статус / проверка |
| --- | --- | --- |
| До H3 | `GET /api/analyst/v1/products` (ANALYST_A) | **200**, `[]` |
| До H3 | `POST /api/analyst/v1/products` (`analysis_id` промоушенной гипотезы) | **200**, `hypothesis_id=PROMOTED_A.hypothesis`, непустые `current_revision.source_refs` |
| До H3 | `GET /products` / `GET /products/{brief}` | **200** `[brief]` / **200** |
| H3 | `POST …/runs/{run}/h3/decisions` `ACCEPT` | **200**, `productId` создан, `memoryDeferred=true`, `reasonCode=MEMORY_CANDIDATE_DEFERRED`, run `COMPLETED/DONE` |
| БД | `products.products` tenant A | 1 `ANALYSIS_BRIEF` + 1 `HUNT_REPORT` (`hypothesis_id NULL`, `harness_run_id=run`, `revision_no=1`, `source_refs` == уникальные `artifactRefs` отчёта) |
| После H3 | `GET /products` (ANALYST_A, REVIEWER_A) | **200 / 200**; в списке ровно `[brief]`, `HUNT_REPORT` отсутствует; элементы — валидный legacy `ProductOut` (`hypothesis_id` есть) |
| После H3 | `GET /products/{brief_id}` | **200**, `hypothesis_id == PROMOTED_A.hypothesis` |
| После H3 | `GET /products/{hunt_report_id}` (ANALYST_A, REVIEWER_A) | **404 / 404**, `code=NOT_FOUND` (НЕ 500) |
| После H3 | tenant B: `GET /products`, `GET /products/{hunt_id}`, `GET /products/{brief_id}` | **200 `[]`**, **404**, **404** (утечки нет) |
| После H3 | без заголовка: `GET /products`, `GET /products/{hunt_id}` | **401 / 401** |
| После H3 | `POST /products` повторно по той же гипотезе | **200**; legacy create/extend: тот же `product_id`, `revision_no=2`, новый title; `GET /products` → **200** `[brief]` с rev 2; `GET /products/{hunt_id}` → **404**; строк продуктов 2 (1 brief + 1 hunt) |

**Итог R01:** ни одного `500`/`ValidationError` у tenant; старые `ANALYSIS_BRIEF` листятся и открываются; `HUNT_REPORT` не ломает выдачу и на legacy-`GET` даёт типизированный 404; `create_draft` после H3 продолжает работать.

### 2.2. R02 — P2-1: denial-аудит `memoryRevisionId` + легальный ACCEPT (PASS)

Сценарий: run на `WAITING_HUMAN/H3`; промоушенные ревизии: `PROMOTED_A` (автор ANALYST_A), `PROMOTED_A_SELF` (автор REVIEWER_A), `PROMOTED_B` (tenant B).

| Шаг | Запрос H3 `ACCEPT` c `memoryRevisionId` | Ответ | Аудит | Записи (product/memory/H3 gate/run rows) |
| --- | --- | --- | --- | --- |
| 1 | `PROMOTED_B.revision` (чужой tenant) | **404** `NOT_FOUND` | ровно 1: `HARNESS_ACCESS_DENIED`, `payload.reason=MEMORY_REVISION_SCOPE`, `actor_id=REVIEWER_A`, `customer_id=A`, `correlation_id=object_id=run_id`, `object_type=harness_run`, `payload.endpoint=…/runs/{run}/h3/decisions` | 0 / 0 / 0 / run без изменений (`WAITING_HUMAN/H3`, counts совпали) |
| 2 | случайный несуществующий UUID | **404** `NOT_FOUND` | 2-й такой же `HARNESS_ACCESS_DENIED/MEMORY_REVISION_SCOPE` | 0 / 0 / 0 / run без изменений |
| 3 | `PROMOTED_A_SELF.revision` (автор == REVIEWER_A) | **403** | `HARNESS_SELF_REVIEW_DENIED`, `payload.reason=SELF_REVIEW`, actor `REVIEWER_A`, `correlation_id=run_id` (набор: 2× scope + 1× self-review) | 0 / 0 / 0 / run без изменений |
| 4 | `PROMOTED_A.revision` (легальная ручная ревизия, автор ANALYST_A) | **200**, `memoryDeferred=false`, `reasonCode=HUNT_PUBLISHED`, `memoryRecordIds=2`, `productId/productRevisionId` заданы, run `COMPLETED/DONE` | новых denial-аудитов нет (3 прежних); `product.hunt_report.draft_created` = 1 | **2 memory** / **1 HUNT_REPORT** / **1 H3 gate** |
| 5 | повтор H3 после ACCEPT | **409** | — | без новых строк |

После шага 4: memory-записи — `HYPOTHESIS`, привязаны к `PROMOTED_A.hypothesis/revision`, `ACCEPTED`, `scope_key=harness:<run>`, классы `DECISION`+`OBSERVATION`, `retention_until − occurred_at = 1826 дней`, `source_refs` непустые; `memory.history` для A → 2, для B → 0; продукт — `HUNT_REPORT`, `hypothesis_id NULL`, `harness_run_id=run`; H3 gate `details.memoryAccepted=2`, `memoryDeferred=false`; `deliveries=0`, `exports=0`.

**Итог R02:** фикс `HarnessMemoryRevisionDenied` в `_DENIED` работает через живой роут: 404 сохранён, denial-аудит с `MEMORY_REVISION_SCOPE` пишется отдельной транзакцией, записей в `memory.*`/`products.*`/`gate_results` нет; легальный ACCEPT и self-review 403 не сломаны.

### 2.3. Регресс H-07 round 1 (`probe_h07_r1.py`, без изменений)

Повтор прежнего проверенного пробника на `dc7d04f` (свои фикстуры/логика не менялись; лог `probe_h07_r1.log`, результаты `probe_h07_results.json`): **exit 0, 8/8 PASS**, `cleanup_counts=[0×9]`, `socket_attempts=1` (loopback internal), `socket_blocked=0`. Покрыто: p01 pure-контракты отчёта/памяти/H3, p02 SQL-схема/RLS/гринти 0046, p03 downgrade guard + waived roundtrip `0046→0045→0046`, p04 `S0→S7→H3 ACCEPT` (defer `MEMORY_CANDIDATE_DEFERRED`, refusal 403/404/409/422, 0 доставок/экспортов/уведомлений, повтор 409), p05 TP-эскалация (первая строка отчёта и продукта `ESCALATION: SUSPICIOUS_SECURITY_EVENT`) + `memory.accept` + EDIT + tenant-scoped few-shot, p06 `REJECT` и self-review 403, p07 visibility gap, p08 tampered-report отказы. Сетевых вызовов/AQL-исполнения нет (SocketSpy + tool-аудит 0 `EXTERNAL_EXECUTE`).

### 2.4. Независимое подтверждение RED на `6c3680f`

Временный detached-worktree `wt-m11-07-red` на `6c3680f` (тесты Engineer, код до фикса), затем удалён:

```
uv run --directory backend pytest -q \
  tests/test_m11_report_memory.py::test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500 \
  tests/test_m11_report_memory.py::test_db_h3_tenant_role_binding_and_foreign_memory_revision_are_refused
```

**Exit 1: `2 failed, 1 warning in 6.19s`** — P1-1: `pydantic_core…ValidationError: 3 validation errors for SourceRefOut` / `Unhandled error: ValidationError` (HTTP 500 на legacy-выдаче); P2-1: `assert len(scope_denials) == 1` → `assert 0 == 1`. На `dc7d04f` оба теста зелёные (см. §3). Полный лог `red-h07r2.log`.

## 3. Регресс

- **H-03 regression probe** (`probe_h03_regress_h07.py`, копия проверенного пробника с путями текущей папки): **exit 0, 25/25 PASS**, `cleanup=[0,0,0]` (лог `probe_h03_regress_h07_r2.log`, результаты `probe_h03_regress_h07_r2_results.json`): роли/идемпотентность, tenant isolation, guards, forged pins, G0 relevance, PolicyGate, canary digest, kill-switch/stale, budget semantics, list_runs, registry, cancel/terminal, budget0, budget races, denies terminal, rollback lock release, parallel advance, authoritative factors, unknown actor, secrets/egress/projections.
- **Целевой pytest (последовательно на `cyberjab_test @ 0046`)**:

```
uv run --directory backend pytest -q tests/test_m11_report_memory.py tests/test_0046_hunt_report_product.py \
  tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_m11_s0_s2.py tests/test_m11_core.py \
  tests/test_0045_harness_schema.py tests/test_m10_log_onboarding.py tests/test_m10_review.py tests/test_m10_sigma_aql.py
```

**Exit 0, `246 passed, 1 warning in 82.66s`** (лог `targeted-h07r2.log`): H-07 **21** (`test_m11_report_memory.py` 15 + `test_0046_hunt_report_product.py` 6), H-06 **29**, H-05 **22**, H-04 **26**, H-03 **29**, `0045` **13**, P-3/M10 smoke **106** (35+17+54).

## 4. Статика, контракты, замороженные файлы

| # | Команда/проверка | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S2 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` |
| S3 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| S4 | OpenAPI diff `9e022e0 → dc7d04f` (JSON, `openapi_diff_h07.py`) | — | **ADDITIVE:** `paths_added=['/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/h3/decisions']`, `paths_removed=[]`, `paths_changed=[]`; `schemas_added=['H3DecisionOut','H3DecisionRequest']`, `schemas_removed=[]`, `schemas_changed=[]`; `other_changed=[]`; `openapi 3.1.0` |
| S5 | `uv run --project backend python backend/export_openapi.py` → **0**; `pnpm --dir apps/analyst-web generate:api` → **0**; SHA-256 до/после; `git diff --exit-code -- generated.ts openapi.json` | **0** | `generated.ts`: до=после=`9A33F67F6495A637F643CC84A9358E037C5BFBBEDD41FC49296629C1F12B5595` (byte-stable); `openapi.json`: до=после=`B6C4CDD19AE433A185173FBFBE0FA1B284F80DAE981705F4F4F6C4F1BA0C7034` (byte-stable), `git diff` пуст |
| S6 | `git diff --exit-code 8b860e9..HEAD -- 0043_m9_agent_control.py 0044_m10_hunt_hypotheses.py 0045_harness_schema.py 0046_hunt_report_product.py app/modules/memory app/integrations/model_port/cloud_model_adapter.py app/integrations/vault_writer.py app/modules/agents 0033_relational_memory.py app/modules/hunting/contracts.py app/modules/hunting/review_service.py` | **0** | пусто: весь rework-диф не трогает `0043–0046`, `memory/*`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/*`, M10-`HuntHypothesisCard`/`review_service.py`; `0046` также без diff с round-1 tip `a8728fb` (exit 0) |
| S7 | `git diff --stat 8b860e9..HEAD`; `git diff --check 9e022e0..HEAD` | 0 | rework-диф: 5 кодовых/тестовых файлов `+107/−5` (`harness_routes.py` +2/−0, `contracts.py` +12/−0, `human_gates.py` +3/−2, `products/service.py` +9/−2, `test_m11_report_memory.py` +81/−1) + `docs/evidence/M11-H-07-rework.md` +52; whitespace чисто; миграций/OpenAPI-изменений в rework нет |
| S8 | `rg -n -i 'qradar.*(post\|execute\|fetch)\|requests\.(post\|get)' backend/app/modules/harness backend/app/modules/hunting` | **1 (0 matches)** | 0 сетевых вызовов/0 исполнения AQL; подтверждено SocketSpy (0 non-loopback) в обоих пробниках |
| S9 | Активные head-pin `0045`: `rg 'HEAD_REVISION\s*=\s*"0045"\|EXPECTED_HEAD\s*[:=]\s*"?0045"?\|_version\(…\)\s*==\s*"0045"\|current_head\s*==\s*"0045"' backend/tests scripts .github` | **1 (0 matches)** | `0045`-пинов 0; `scripts/test.ps1` (`EXPECTED_HEAD='0046'`), `.github/workflows/ci.yml` (`EXPECTED_HEAD: "0046"`), `scripts/m3-e2e-prepare.mjs` (default `0046`) — на `0046` |
| S10 | `DENYLIST_FILE=...\denylist-terms.txt node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend/app/modules/harness backend/app/interfaces/analyst_api/harness_routes.py backend/app/modules/products backend/tests/test_m11_report_memory.py backend/tests/test_0046_hunt_report_product.py backend/tests/sql/0046_hunt_report_probe.sql backend/alembic/versions/0046_hunt_report_product.py docs/evidence/M11-S7.md docs/evidence/M11-H-07-rework.md docs/evidence/M11-H-07-rework-verify.md` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 36 text file(s).` |
| S11 | Финальная БД (`psql`, `cyberjab_migrator`) | — | `alembic_version=0046`; `harness.runs/artifacts/run_events/gate_results=0/0/0/0`; `hunting.hunt_hypotheses/feedback/evidence=0/0/0`; `products.products=0` (`HUNT_REPORT=0`); `memory.records=0`; advisory locks=0; синтетических пользователей/организаций проб (`h07v-*`, H-03-семья) 0 |

## 5. Наблюдения (не блокеры)

1. **P1-1 закрыт выбранным legacy-совместимым способом:** `/products` теперь отдаёт только `ANALYSIS_BRIEF`, а `HUNT_REPORT` через legacy-роуты недоступен (404 на `GET /products/{id}`). Это соответствует фиксу из review P1-1; для отображения `HUNT_REPORT` в UI H-08 потребуется отдельная аддитивная поверхность (DTO/endpoint), как и предполагалось в ревью.
2. **`HarnessMemoryRevisionDenied` не заполняет `attempted_customer_id`** (в отличие от `TENANT_SCOPE`-отказов): в аудите есть `actor_id`, `customer_id` (tenant вызывающего), `object_id`/`correlation_id=run_id`, `payload.reason=MEMORY_REVISION_SCOPE`, но нет идентификатора чужого tenant'а. Утечки/записей нет, аудит-след есть; на усмотрение Chief/Reviewer, не блокер.
3. **Advisory P3-1…P3-4 не трогались** (соответствует брифу): `REQUEST_CHANGES` → 422 по контракту H3; H3 ACCEPT пишет `ACCEPT`/`EDIT` фидбек (2-я запись, дедуп в `SqlFewShotFeedback`); `product.hunt_report.draft_created` без `correlation_id=run_id` (связь через `payload.harness_run_id`); `MEMORY_CANDIDATE` остаётся `PROPOSED` после терминального H3.
4. **Legacy `create_draft` — «create or extend» на гипотезу** (тот же продукт, следующая ревизия); отражено в R01 после поправки ожидания пробника.

## 6. Ограничения (вне scope / не проверялось)

- Живые QRadar/внешний фид/LLM/Vault/PII-правила (P-4) не вызывались; на S7/H3 сетевых вызовов нет (SocketSpy, `rg`, tool-аудит 0 `EXTERNAL_EXECUTE`). Remote CI/deploy не запускались; UI H-08 и финальный H-09 не проверялись.
- Дополнительно не перепроверялись: H-06 advisory P2/P-3 (без изменений), downgrade с чужими `ANALYSIS_BRIEF` (политика/CHECK 0046 не менялись с round 1).

## 7. Состояние после прогонов

- `git status --porcelain` до добавления этого файла — чисто; `main = b52a1cc`, `m11-integration = 9e022e0` не изменены; поверх `dc7d04f` добавлен только `docs/evidence/M11-H-07-rework-verify.md` (docs-коммит в `m11-07-report-memory`), push/merge не выполнялись.
- Пробники, логи и JSON-результаты (`probe_h07_rework.py/.log/_results.json`, `probe_h07_r1.py` (копия), `probe_h07_r1.log`, `probe_h07_results.json`, `probe_h03_regress_h07.py` (копия с путями), `probe_h03_regress_h07_r2.log/_results.json`, `gate-h07-r2.log`, `run-gate-h07-r2.ps1`, `run-probes-h07r2.ps1`, `run-static-h07r2.ps1`, `prepare-h07r2.log`, `targeted-h07r2.log`, `red-h07r2.log`, `openapi-diff-h07r2.json`, `denylist-terms.txt` (приватный) и пр.) лежат в рабочей папке Verifier `...\38a7b193-...\5f5503e1-5485-4417-ae02-ace622258e41\` и в репозиторий не добавлялись; в ветку добавлен только этот evidence-файл.
