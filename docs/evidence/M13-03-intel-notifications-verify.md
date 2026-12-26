# M13 H-03 — независимая верификация (Verifier)

- **Вердикт: READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 1 advisory (test-only).
- **Верифицированный кандидат:** ветка `m13-03-intel-notifications` @ `34b530e1df905aaae6a81297232d96003ddd7c19` (`origin/m13-03-intel-notifications` совпадает), база `2d84db4751c42b83b8d0b29d4cc88ec3c3866250` (`m13-integration`, head `0048`).
- **Состав кандидата:** `38f106a` (код/тесты/OpenAPI/`generated.ts`) + `d096584` (evidence) + `34b530e` (CLEAN: −3 комментария в тесте + clean-evidence). Проверенный HEAD — `34b530e`; этот файл добавляется отдельным docs-коммитом, product-код не менялся.
- **Окружение:** Windows, локальный PostgreSQL 18, disposable `cyberjab_test`; рантайм-роль `cyberjab_app`, миграции/фикстуры — `cyberjab_migrator`. Секреты и сырые логи в evidence не приводятся; использованы только синтетические UUID и example.test-адреса.

## 1. Гигиена ветки и замороженные зоны

| Команда | Exit | Ключевой результат |
| --- | --- | --- |
| `git diff --name-status 2d84db4..HEAD` | 0 | 9 файлов: 2 новых модуля/роута H-03, тест, `analysis_schemas.py`, `router.py`, `openapi.json`, `generated.ts`, 2 evidence-файла H-03/CLEAN. Вне scope изменений нет. |
| `git diff --check 2d84db4..HEAD` | 0 | whitespace-ошибок нет. |
| `git diff --exit-code 2d84db4..HEAD -- <замороженные зоны>` | **0** | 0 изменений: `0043`–`0048`, `harness/*`, `hunting/*`, `copilot/*`, `memory/*`, `relevance/*`, `customers/field_onboarding.py`, `products/{service,release,delivery,feedback,models}.py`, `export_routes.py`, `delivery_routes.py`, `review_routes.py`, `apps/analyst-web/**` кроме `generated.ts`, `scripts/test.ps1`, `scripts/m3-e2e-prepare.mjs`, `.github/workflows/ci.yml`, `contracts/operator`, `docs/evidence/M13-02-0048.md`. |
| `git diff --exit-code d096584..HEAD -- backend/app contracts apps/analyst-web/src/api/generated.ts backend/alembic scripts .github` | **0** | CLEAN-коммит `34b530e` не менял product/contract-код. |
| AST-сравнение `d096584` vs HEAD для `backend/tests/test_m13_intel_notifications.py` | 0 | `PY_AST_EQUAL: True` (в CLEAN удалены только 3 комментария). |
| `git diff --numstat d096584..34b530e` | 0 | `test_m13_intel_notifications.py` `0/3`, новый clean-evidence `55/0`. |

## 2. Контрактный дельта-анализ (независимый скрипт)

Сравнение `git show 2d84db4:contracts/analyst/openapi.json` с текущим снимком:

- `removed_paths=0`; `changed_existing_paths=0`.
- `added_paths=2`: `/api/analyst/v1/customers/{customer_id}/intel-notifications` (`get, post`) и `/api/analyst/v1/customers/{customer_id}/intel-notifications/{notification_id}` (`get`).
- `removed_schemas=0`; `added_schemas=2`: `IntelNotificationRequest`, `IntelNotificationOut`; `changed_existing_schemas=0`.
- `frozen_dtos_identical=True` для `ProductOut`, `ProductRevisionOut`, `SourceRefOut`, `ProductDraftRequest`, `DeliveryOut`, `ExportOut` (base = cur по каноническому JSON).
- `doubled_prefix_paths=[]`; `operator_paths=[]`; `operator_snapshot_identical=True` (SHA-256 `553242c3…60e44` совпадает с базой).
- `IntelNotificationRequest`: `additionalProperties=false`, ровно `match_revision_id/title/body`, `title` 1..300, `body` 1..20000. `IntelNotificationOut`: `additionalProperties=false`, ровно `id/customer_id/match_revision_id/product_type/current_revision`, `product_type` — `const: INTEL_NOTIFICATION` (Pydantic v2 для `Literal`; другое значение запрещено).
- Коды ответов новых операций: `200, 401, 403, 404, 409, 422, 500, 503`; ошибки — `ErrorEnvelope`.

Регенерация и byte-stability:

| Команда | Exit | Ключевой результат |
| --- | --- | --- |
| `uv run --directory backend python export_openapi.py` | 0 | `OPENAPI_STABLE=True` (SHA-256 `83041cf3…801d15` до/после). |
| `pnpm --dir apps/analyst-web exec openapi-typescript ../../contracts/analyst/openapi.json -o <tmp>` | 0 | `TMP_BYTE_EQUAL=True` с закоммиченным `generated.ts`, SHA-256 `14a70f33303586fcf51fc582b468075381d6ad3cae77155eed5eada99ed69282`. |
| `pnpm --dir apps/analyst-web run generate:api` | 0 | `GENERATED_STABLE=True`; повторная генерация не меняет файл. |
| `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | 0 | После обеих регенераций diff пуст. |

## 3. Targeted, регресс, линтеры и полный гейт

| # | Команда | Exit | Фактический результат |
| --- | --- | --- | --- |
| G1 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` | **0** | `alembic current` → `0048 (head)`; `M3 test database prepared at head 0048.` |
| G2 | `uv run --directory backend pytest -q tests/test_m13_intel_notifications.py tests/test_0048_intel_notification.py` | **0** | `23 passed, 1 warning in 21.45s` |
| G3 | `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `44 passed, 1 warning in 34.96s` |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 208 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Analyzed 208 files, 831 dependencies.`; `Contracts: 2 kept, 0 broken.` |
| G7 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` | **0** | Полный гейт одним прогоном: SQL probes `0027`–`0048` все PASS (включая `ALL 0048 INTEL NOTIFICATION CHECKS PASSED`), pytest **1867 passed, 1 warning in 810.94s**, vitest **22 files / 139 tests passed**, Playwright **20 passed (3.1m)**; `All requested test suites passed.` Известный M11-флейк не проявился — повтор не потребовался. |

## 4. Независимые HTTP/DB/RLS/egress-пробы (не тесты Engineer)

Отдельный временный probe-скрипт Verifier (вне репозитория) поднял реальный FastAPI `TestClient` в dev-identity режиме на `cyberjab_app` + RLS, засеял собственные tenant A/B, reports/revisions/matches (включая outcome `MATCH`/`NO_MATCH`/`UNKNOWN`, missing-meta и bad-digest SQL-фикстуры), прогнал сценарии и удалил свои строки.

**Результат:** `PROBE_OK checks=263 stages=13`, exit **0**, `CLEANUP_OK`.

- **HTTP-контракт:** пустой список своего клиента → `200 []`; точные пути без удвоения (`/api/analyst/v1/api/analyst/v1/...` → 404); чужой клиент/чужой match revision/пользователь без доступа/несуществующий match → `404 NOT_FOUND` (0 записей); detail несуществующего/чужого/не-`INTEL_NOTIFICATION` (`ANALYSIS_BRIEF`) → `404`; `GET /products` остаётся `ANALYSIS_BRIEF`-only; все успешные POST — `200` с ключами `IntelNotificationOut` без `hypothesis_id`/`harness_run_id`.
- **D-02 (все три outcome):** `revision_no=1`; `source_refs` ровно `[report, match]` из БД (id/digest отчёта и match-ревизии), совпадают в ответе и в `products.product_revisions.source_refs`; `content_digest` совпал с независимо посчитанным SHA-256 канонического `{title, body, source_refs}`; строки `products`/`product_revisions` корректны (`hypothesis_id=NULL`, `harness_run_id=NULL`, `match_revision_id`, `created_by`, `current_revision_id`); для outcome-ревизий 0 строк в `analysis.analyses`/`analysis.hypotheses`, общие счётчики analysis-схемы до/после не изменились.
- **Tenant/список/detail:** A видит только свои 3 intel-продукта, B — только свой 1; перекрёстные detail — `404`; собственный detail равен ответу POST; порядок списка сверен с SQL `ORDER BY created_at DESC, id DESC` после подмены timestamp'ов (tie-breaker по id).
- **Идемпотентность/ревизии/аудит:** повтор того же тела → тот же `product.id`/`revision.id`/`revision_no=1`, 0 новых ревизий/аудита; изменённый `title` → `revision_no=2`; изменённый `body` → `revision_no=3`; снимки старых ревизий неизменны; указатель `current_revision_id` переведён; повтор текущего тела — без новых строк/аудита; ровно 3 события `product.intel_notification.draft_created` с `object_type="product"`, `object_id=product.id`, `revision_id=revision.id`, `actor_id`, `customer_id` и payload ровно `{match_revision_id, revision_no, product_type}`; для создания `NO_MATCH` аудит также точный.
- **Provenance/откат:** отсутствие `report_revision_meta`, невалидный `content_digest` match-ревизии и невалидный digest report-ревизии → `409 CONFLICT` с `message="INVALID_PROVENANCE"` и `correlation_id`; 0 продуктов/ревизий/аудита. Инъекция исключения в `record` после flush продукта и ревизии → исключение проброшено, в БД 0 продуктов/ревизий/аудита (реальный rollback транзакции).
- **Валидация 422:** пустые/`null`/отсутствующие `title`/`body`, `title=301`, `body=20001`, невалидный UUID в теле, лишние поля `analysis_id`/`hypothesis_id`/`digest`/`product_type`/`outcome`/произвольное extra, невалидные UUID в путях → `422 VALIDATION` с безопасным envelope, 0 записей/аудита; граничные `title=300`, `body=20000` → `200`.
- **Конкурентность (по 3 сессии):** одинаковый payload на один `match_revision_id` → все `200`, 1 продукт, 1 ревизия (`revision_no=1`), 1 аудит; три разных payload → все `200`, 1 продукт, ревизии `(1,1),(2,1),(3,1)` с уникальными `revision_no`, 3 аудита с разными `revision_id`, `current_revision_id` указывает на ревизию №3.
- **Побочные эффекты/egress:** глобальные счётчики `products.export_artifacts`, `products.deliveries`, `products.feedback_tasks`, `products.feedback_triage`, `operations.outbox_events` до/после не изменились; у intel-продуктов 0 экспортов/доставок/фидбэка. Runtime-спай блокировал не-loopback `socket.connect/connect_ex` и сетевые транспорты `httpx`/`requests`/`urllib`: `non_loopback_attempts=0`; статический AST-скан новых модуля/роута не нашёл сетевых/LLM/export/delivery/harness-импортов (только `app.*`, `fastapi`, `sqlalchemy`, stdlib `re/typing/uuid`).
- **RLS прямыми SQL-пробами под `cyberjab_app`:** при `app.customer_ids = tenant A` роль не видит чужие `products`/`product_revisions` (0 строк); прямой `INSERT` `INTEL_NOTIFICATION`-продукта и ревизии своей tenant-цепочки с обновлением указателя прошёл; 4 негативных вставки (чужой match-revision, чужой tenant, ревизия к чужому продукту, cross-tenant) отклонены RLS/FK.

## 5. Denylist

- В окружении **не заданы** `DENYLIST_TERMS`/`DENYLIST_FILE`, gitignored `.denylist-terms` в репозитории/домашнем каталоге отсутствует. Поэтому официальный приватный скан невыполним: `node scripts/denylist-scan.mjs --require-all ...` → exit **2**, `No denylist configured...`. Это ограничение окружения, не дефект H-03; в CI/H-08 скан должен запускаться с секретом.
- Ручной эвристический скан добавленных строк (`git diff 2d84db4..HEAD`, включая этот evidence-файл) по 11 шаблонам секретов/токенов/приватных ключей/URL с паролем: **0 совпадений**; адресов вне example.test — 0. Ручной скан не заменяет приватный denylist.

## 6. Замечания (P3, advisory) и что не проверялось

- **P3-1 (test-only, advisory):** закоммиченный `backend/tests/test_m13_intel_notifications.py` покрывает отсутствие строки `report_revision_meta` и невалидный `content_digest` match-ревизии, но не покрывает ветку невалидного `content_digest` самой report-ревизии. Независимая проба эту ветку проверила: `409 INVALID_PROVENANCE`, 0 записей; код корректен. Блокером не является; можно добавить тест в следующем окне.
- **Не проверялось:** официальный denylist с приватными терминами (нет конфигурации в окружении); живой CI и deploy/staging; внешние провайдеры/LLM/SIEM; новый UI/H-07/H-08 (вне scope H-03; в полном гейте прошли существующие 20 Playwright-тестов); merge/push в `main` или `m13-integration` (не выполнялись по регламенту).
