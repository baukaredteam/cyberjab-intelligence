# M11 H-07 rework — повторное независимое ревью (round 2, двухосевое + `/interrogate`)

- **ВЕРДИКТ: PASS** — **P0 = 0, P1 = 0**, P2 = 0 (новых; **P2-1 закрыт**), P3 = 6 advisory (P3-1…P3-4 перенесены из round 1 без изменений; **P3-5 и P3-6 — новые advisory**, не блокируют).
- **Ветка / tip:** `m11-07-report-memory` @ `46faa1b8affdc025bf38c993c370f5afa9302a78`.
- **Дельта ревью:** `8b860e9..46faa1b` — `6c3680f` (RED-тесты) → `52a00e4` (фикс P1-1/P2-1) → `dc7d04f` (evidence Engineer) → `46faa1b` (verify Verifier).
- **База:** `8b860e9` (round-1 review BLOCK). `main = b52a1cc` и `m11-integration = 9e022e0` не тронуты; push/merge/deploy не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-07`.
- **Дата:** 2026-12-23.
- **Проверялось против:** `docs/evidence/M11-H-07-review.md` (P1-1, P2-1, P3-1…P3-4), `docs/evidence/M11-H-07-rework.md`, `docs/evidence/M11-H-07-rework-verify.md`, бриф Chief of Staff.
- **Код не правился.** В ветку добавлен только этот evidence-файл (docs-коммит). Собственные пробы и логи: `C:\Users\b.tole\.openmausbot\task-workspaces\cc73495e-9113-4de7-b28c-1939634b00cc\381f08ab-7174-4f54-86d3-b762044ccedd\review-h07-r2\` (`probe_http_h07_r2.py`, `probe_http_h07_r2.log`, `red_6c3680f.log`, `h07-tests.log`, `regress_h07_r2.log`).

---

## 1. Закрытие блокирующих находок round 1

### P1-1 (Axis 1 — Correctness / Backwards compatibility): ЗАКРЫТ

- **Фикс:** `backend/app/modules/products/service.py:241-248` — `get_product` возвращает `NotFoundError` (404) для любого `product_type != "ANALYSIS_BRIEF"` (и для чужого tenant/отсутствующего продукта, как раньше); `service.py:259-265` — `list_products` добавляет `Product.product_type == "ANALYSIS_BRIEF"` в `WHERE`. `ProductOut`/`SourceRefOut`/OpenAPI/`generated.ts` и `create_draft` не менялись; других внутренних вызовов `products.get_product`/`list_products`, кроме legacy-роутов `review_routes.py:178-203`, нет (проверено grep по `backend/app`).
- **Регресс-тест:** `backend/tests/test_m11_report_memory.py:1201-1252` (`test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500`) — создаёт `ANALYSIS_BRIEF`, до H3 `GET /products` → 200 `[brief]`, после H3 `ACCEPT` → `GET /products` 200 только `[brief]`, `GET /products/{brief}` 200, `GET /products/{hunt_report}` 404.
- **RED подтверждён независимо:** detached-worktree на `6c3680f` (только новые тесты, до фикса `52a00e4`) → **exit 1, `2 failed`**: `ValidationError: 3 validation errors for SourceRefOut` на `review_routes.py:171` (extra `artifactId`, нет `entity`/`revision_id`) в legacy-тесте и `assert len(scope_denials) == 1` → `0` в тесте P2-1 (`red_6c3680f.log`).
- **GREEN подтверждён собственной HTTP-пробой** (`probe_http_h07_r2.py::test_review2_p1_products_after_h3_accept`, лог `probe_http_h07_r2.log`):
  - legacy `ANALYSIS_BRIEF` создан через `POST /api/analyst/v1/products` (200, `hypothesis_id` заполнен); `GET /products` до H3 → 200 `[brief]`;
  - после H3 `ACCEPT` в БД реально 2 типа: `PRODUCT_TYPES_A ['ANALYSIS_BRIEF', 'HUNT_REPORT']`;
  - `GET /products` → **200**, только legacy brief (`hypothesis_id` не NULL); `GET /products/{brief}` → **200**; `GET /products/{hunt_id}` → **404 `{"code":"NOT_FOUND","message":"Not found"}`** (не 500);
  - неизвестный UUID → 404, malformed UUID → 422; `POST /products` после HUNT_REPORT → 200 (тот же brief, revision_no 2); повторный `GET /products` → 200 `[brief]`;
  - tenant B: `GET /products` → 200 `[]`, `GET /products/{brief|hunt}` → 404/404; без авторизации → 401/401;
  - смежные legacy-роуты по `hunt_id` — **ни одного 500**: `GET /products/{hunt}/exports` 200 `[]`, `GET /products/{hunt}/deliveries` 200 `[]`, `POST /products/{hunt}/exports` 409 `CONFLICT` (см. P3-5), `POST /products/{hunt}/deliveries` 404 `NOT_FOUND`; доставок/экспортов 0.

### P2-1 (Axis 2 — Security / Audit): ЗАКРЫТ

- **Фикс:** `backend/app/modules/harness/contracts.py:1002-1010` — новый `HarnessMemoryRevisionDenied(NotFoundError)`: `audit_action="HARNESS_ACCESS_DENIED"`, `reason_code="MEMORY_REVISION_SCOPE"`, `audit_customer_id=customer_id` (tenant run'а, прошедший `require_tenant`), `run_id=run_id`, `attempted_customer_id=None`; экспортирован в `__all__` (`contracts.py:1115`). `backend/app/modules/harness/human_gates.py:1191-1192` — `_resolve_promoted_revision` бросает его при `row is None or row["customer_id"] != customer_id` (self-review 403 и stale 409 идут следующими ветками без изменений). `backend/app/interfaces/analyst_api/harness_routes.py:74` — класс добавлен в `_DENIED`, поэтому `decide_h3_route` (`:358-360`) вызывает существующий `_record_denial` (отдельное соединение `denial_engine`, `harness_routes.py:79-131`) и пробрасывает ошибку → 404 через общий обработчик `NotFoundError`. Запись аудита коммитится независимо от отката request-транзакции; в `decide_h3` до этой точки записей нет (только чтения/блокировки).
- **Тест:** `backend/tests/test_m11_report_memory.py:1146-1182` расширен: чужой `memoryRevisionId` (tenant B) → 404 + ровно 1 аудит `HARNESS_ACCESS_DENIED`/`MEMORY_REVISION_SCOPE` (`actor_id=REVIEWER_A`); несуществующий UUID → 404 + второй такой аудит; продуктов/памяти/H3-gate-строк 0; затем легальный `ACCEPT` → 200, 2 memory, 1 продукт.
- **GREEN подтверждён собственной HTTP-пробой** (`probe_http_h07_r2.py::test_review2_p2_1_memory_revision_denials_are_audited`, лог `probe_http_h07_r2.log`):
  - чужой `_PROMOTED_B["revision"]` → **404** `NOT_FOUND` (generic message); ровно **1** строка аудита: `actor_id=REVIEWER_A`, `customer_id=CUSTOMER_A`, `attempted_customer_id IS NULL`, `object_type='harness_run'`, `object_id=run_id`, `correlation_id=run_id`, payload `{reason:"MEMORY_REVISION_SCOPE", method:"POST", endpoint:".../runs/{run_id}/h3/decisions"}`;
  - run остался `WAITING_HUMAN/H3`, report-артефакт `PROPOSED`, H3-gate строк 0, продукты/память/feedback у A и B не изменились (feedback равен baseline до попытки);
  - RLS-видимость под runtime-ролью: `RLS_AUDIT_VISIBILITY 1 0` — tenant A видит 1 denial через `governance.audit_events`, tenant B не видит ни одной строки run'а;
  - несуществующий UUID → **404** + вторая строка `MEMORY_REVISION_SCOPE`; оба аудита с `actor_id=REVIEWER_A`, записей 0;
  - cross-tenant доступ к run'у (`REVIEWER_B`) остаётся `TENANT_SCOPE` (404), число `MEMORY_REVISION_SCOPE` не растёт (2);
  - легальный `ACCEPT` с `_PROMOTED["revision"]` → **200**, `memoryDeferred=false`, 2 `memoryRecordIds`, 2 строки `memory.records` на этой ревизии, `retention_until - occurred_at = 1826 дней`, 1 `HUNT_REPORT` DRAFT (`id == productId`), 0 deliveries, 0 exports; legacy `GET /products` после легального ACCEPT → 200 `[]`; повтор → **409**, новых denial-аудитов нет (по-прежнему 2).
- **Регресс self-review/stale подтверждён отдельной пробой** (`test_review2_self_authored_revision_still_403_audited`): ревизия памяти, где автор — REVIEWER_A → **403 `FORBIDDEN`** + 1 аудит `HARNESS_SELF_REVIEW_DENIED`/`SELF_REVIEW` (не подменён на 404), `MEMORY_REVISION_SCOPE` = 0, записей 0; не-head ревизия → **409** `STALE_MEMORY_REVISION`, `MEMORY_REVISION_SCOPE` = 0, записей 0.

---

## 2. Advisory-находки round 2

### P3-5 (новая, Axis 1 — латентная хрупкость sibling legacy-роутов экспорта на `HUNT_REPORT`)

- **Где:** `backend/app/modules/products/release.py:102` — `hypothesis = session.get(Hypothesis, product.hypothesis_id)` в `create_export`; `_load_product` (`release.py:29-35`) и `delivery._load_product` (`delivery.py:67-73`) пропускают `HUNT_REPORT` (у него `hypothesis_id IS NULL`).
- **Сценарий/доказательство:** `POST /api/analyst/v1/products/{hunt_id}/exports` → 409 `CONFLICT` (`NOT_APPROVED`), записей 0 — текущего 500/утечки нет. Но SQLAlchemy 2.x в этом же запросе эмитит `SAWarning: fully NULL primary key identity cannot load any object. This condition may raise an error in a future release.` (`release.py:102`, зафиксировано в `probe_http_h07_r2.log`). После будущего обновления SQLAlchemy это станет исключением → 500 на legacy-экспорте для `HUNT_REPORT`. Severity — P3 advisory: на закреплённой версии поведение корректно (409).
- **Конкретный фикс:** в `release._load_product` и `delivery._load_product` (или в начале `create_export` до строки 102) отклонять `product.product_type != "ANALYSIS_BRIEF"` (или `product.hypothesis_id is None`) типизированным `NotFoundError`/`ConflictError("NOT_APPROVED")` без обращения к `session.get(Hypothesis, None)`; тест: `POST /products/{hunt}/exports` → 404/409 без SAWarning. Не блокирует merge H-07.

### P3-6 (новая, Axis 1 — test fidelity denial-аудита)

- **Где:** `backend/tests/test_m11_report_memory.py:1155-1178` — тест читает аудит через migrator-движок (в обход RLS) и проверяет только `action`/`payload.reason`/`actor_id`/количество.
- **Сценарий:** если регрессия позже выставит `audit_customer_id=None` (или перепутает tenant), запись всё равно вставится (INSERT-политика разрешает `customer_id IS NULL`), migrator-чтение теста её увидит и тест пройдёт, а в production SELECT-политика `audit_events_read` (`customer_id = ANY(app.current_customer_ids())`) скроет запись от обоих tenant'ов — denial-аудит фактически пропадёт. Мой пробник проверяет это отдельно под runtime-ролью (`RLS_AUDIT_VISIBILITY 1 0`), но в постоянном тесте проверки нет.
- **Конкретный фикс:** в тесте дополнительно проверять `customer_id == CUSTOMER_A`, `correlation_id == str(run["id"])`, `object_id == run["id"]`, `attempted_customer_id is None` и видимость строки под runtime-ролью/identity scope. Advisory, не блокирует.

### Перенесённые advisory round 1 (код не трогался)

- **P3-1:** `H3DecisionRequest.decision` остаётся `Literal["ACCEPT","REJECT"]`, `REQUEST_CHANGES` → 422 без записей (соответствует каталогу H3; см. round-1 review).
- **P3-2:** H3 `ACCEPT` пишет `ACCEPT`/`EDIT`-строки few-shot поверх уже записанных H1 ACCEPT (дедуп в чтении сохраняется).
- **P3-3:** аудит `product.hunt_report.draft_created` не имеет `correlation_id=run_id` (связь через `payload.harness_run_id`).
- **P3-4:** `MEMORY_CANDIDATE` остаётся `PROPOSED` после терминального H3.

---

## 3. Собственные пробы Reviewer (не отчёт Verifier)

Все пробы — на disposable `cyberjab_test @ 0046` с раздельными ролями (`cyberjab_app` runtime, `cyberjab_migrator` DDL/seed), последовательно, временный файл `backend/tests/test_zz_review_h07_r2_probe.py` после прогона удалён. Артефакты: `review-h07-r2\`.

### 3.1. HTTP/FastAPI проба (`probe_http_h07_r2.py`, лог `probe_http_h07_r2.log`)

`uv run --directory backend pytest -q -s tests\test_zz_review_h07_r2_probe.py` → **exit 0, `3 passed, 2 warnings in 6.47s`**.

| # | Проба | Результат |
| --- | --- | --- |
| P-1 | `test_review2_p1_products_after_h3_accept`: legacy brief через `POST /products`; H3 ACCEPT; `GET /products`, `GET /products/{brief}`, `GET /products/{hunt}`, unknown/malformed UUID, повторный `POST /products`, tenant B, без авторизации, sibling exports/deliveries | **PASS**: 200 только brief / 200 / 404 `NOT_FOUND`; 404/422; 200; B 200 `[]` + 404/404; 401/401; sibling 200 `[]`/200 `[]`/409/404 — 500 нет |
| P-2 | `test_review2_p2_1_memory_revision_denials_are_audited`: чужой и несуществующий `memoryRevisionId`, RLS-видимость, состояние run/артефакта, cross-tenant run, легальный `ACCEPT`, повтор | **PASS**: 404 + 1 аудит / 404 + 2-й аудит (все поля совпали); A видит 1, B — 0; run `WAITING_HUMAN/H3`, артефакт `PROPOSED`, 0 записей; TENANT_SCOPE не смешан; легальный 200, 2 memory (1826 дней), 1 HUNT_REPORT, 0 deliveries/exports, повтор 409 без новых аудитов |
| P-3 | `test_review2_self_authored_revision_still_403_audited`: self-authored ревизия; non-head ревизия | **PASS**: 403 + `HARNESS_SELF_REVIEW_DENIED` (1), `MEMORY_REVISION_SCOPE` 0, записей 0; 409 `STALE_MEMORY_REVISION`, записей 0 |

### 3.2. RED-подтверждение тестов Engineer'а (detached worktree `6c3680f`, лог `red_6c3680f.log`)

| Команда | Exit | Результат |
| --- | --- | --- |
| `pytest -q tests/test_m11_report_memory.py::test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500 ::test_db_h3_tenant_role_binding_and_foreign_memory_revision_are_refused` на `6c3680f` | **1** | `2 failed, 1 warning in 6.10s`: legacy — `ValidationError` `SourceRefOut` (`review_routes.py:171`); P2-1 — `assert len(scope_denials) == 1` → 0. Временный worktree удалён (`git worktree remove --force`), `git status` чист |

---

## 4. Регресс и статика (собственные прогоны на `46faa1b`)

### 4.1. Pytest (последовательно, `cyberjab_test @ 0046`)

| Команда | Exit | Результат |
| --- | --- | --- |
| `pytest -q tests/test_m11_report_memory.py tests/test_0046_hunt_report_product.py` | **0** | `21 passed, 1 warning in 18.86s` (H-07 round 2: 15 + 6; +1 новый тест к 20 round 1) |
| `pytest -q tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_m11_s0_s2.py tests/test_m11_core.py tests/test_0045_harness_schema.py tests/test_review_and_products.py tests/test_m5a_export.py tests/test_m5b_delivery_feedback.py tests/test_openapi_contract.py` | **0** | `155 passed, 1 warning in 76.80s` (H-06 + H-05 + H-04 + H-03 + 0045 + legacy products/review + export + delivery/feedback + OpenAPI contract) |

**Не перезапускалось Reviewer'ом (по брифу):** полный `scripts/test.ps1 -DbTests -E2E`, полный pytest 1307, vitest 85, Playwright 15 (Verifier: exit 0, `46faa1b`); remote CI/deploy/живые QRadar/LLM/Vault/PII не запускались.

### 4.2. Статика/контракты/заморозка

| Проверка | Exit | Результат |
| --- | --- | --- |
| `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| `uv run --directory backend mypy app` | **0** | `Success: no issues found in 193 source files` |
| `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| OpenAPI/`generated.ts` регенерация (`export_openapi.py`; `pnpm generate:api`) | **0** | SHA-256 до=после: `openapi.json` `B6C4CDD1…0C7034`, `generated.ts` `9A33F67F…2B5595`; `git status` после — чисто |
| `git diff --check 9e022e0..46faa1b` | **0** | whitespace чисто |
| `git diff --stat 8b860e9..46faa1b` | — | 7 файлов: 5 кодовых/тестовых (`harness_routes.py` +2, `contracts.py` +12, `human_gates.py` +3/-2, `products/service.py` +9/-2, `test_m11_report_memory.py` +81/-1) + `docs/evidence/M11-H-07-rework.md` +52, `M11-H-07-rework-verify.md` +130; миграций/OpenAPI/`generated.ts`/`release.py`/`delivery.py`/`memory/*` в дельте нет |
| Denylist `scripts/denylist-scan.mjs` | — | **Reviewer не перезапускал**: файла терминов (`.denylist-terms` / `DENYLIST_FILE`) нет в worktree и в сессии; по отчёту Verifier — `0 hits` (36 файлов). Остаётся на подтверждении Verifier/CI |
| Состояние БД после всех прогонов | — | head `0046`; `harness.runs=0`, `products HUNT_REPORT=0`, `memory.records=0`, `audit_events=216` (baseline), synthetic `2207` — 0; временных probe/worktree-файлов и незакоммиченных изменений нет |

---

## 5. /interrogate — вопросы к дельте round 2

1. **Что после штатного H3 ACCEPT на legacy `/products`?** 200, только `ANALYSIS_BRIEF` (включая созданные до и после H3); `GET /products/{hunt_report}` → 404 `NOT_FOUND` (не 500); `GET /products/{brief}` → 200. Tenant B не видит чужих brief/hunt (404/404, список `[]`); без авторизации 401. Подтверждено P-1.
2. **Что с остальными legacy-роутами продукта, если в них передать `HUNT_REPORT`?** `GET .../exports` → 200 `[]`, `GET .../deliveries` → 200 `[]`, `POST .../exports` → 409 (NOT_APPROVED), `POST .../deliveries` → 404; ни одного 500, доставок/экспортов 0. Единственный след — SAWarning в `release.py:102` (P3-5, latent).
3. **Что при чужом/несуществующем `memoryRevisionId`?** 404 `NOT_FOUND` без записей; каждый отказ → 1 строка `HARNESS_ACCESS_DENIED`/`MEMORY_REVISION_SCOPE` в `governance.audit_events` с `customer_id` вызывающего tenant'а (видна ему под RLS и не видна другому tenant'у), `correlation_id=run_id`, `object_type='harness_run'`, `object_id=run_id`; `attempted_customer_id=None` (не раскрывает владельца ревизии). Run остаётся `WAITING_HUMAN/H3`, артефакт `PROPOSED`; легальный последующий `ACCEPT` проходит.
4. **Не перехватил ли новый тип исключения соседние отказы?** Нет: self-authored ревизия по-прежнему 403 + `HARNESS_SELF_REVIEW_DENIED`, non-head — 409 `STALE_MEMORY_REVISION`; чужой run — 404 `TENANT_SCOPE`; `MEMORY_REVISION_SCOPE` в этих случаях = 0. Новый класс — `NotFoundError`-наследник, других `except NotFoundError` на пути `decide_h3` нет.
5. **Что при malformed/пустом входе?** Malformed UUID в пути `GET /products/{id}` → 422; `memoryRevisionId` не-UUID / пустой body / `REQUEST_CHANGES` / лишние поля → 422 на валидации Pydantic до сервиса (round-1 R03 + неизменный контракт). `memory.revision_fact('HYPOTHESIS', ...)` фильтрует по типу сущности (`0033_relational_memory.py:100-106`), ревизия CLAIM не пройдёт как hypothesis-ревизия (вернёт 404 + аудит).
6. **10x / гонка / ресурсы?** `decide_h3` держит advisory/row lock run'а до конца request-транзакции; неуспешный запрос откатывает только чтения/лок, denial-аудит пишется на отдельном null-pool соединении и коммитится независимо. Каждый отказ = ровно 1 audit-row (как у существующих `ROLE_DENIED`/`TENANT_SCOPE`/`SELF_REVIEW`), новых таблиц/записей/сетевых вызовов нет. Отказ записи аудита (БД недоступна) по-прежнему может превратить ответ в 500 — это общее поведение `_record_denial` для всех denial-классов, не изменение этой дельты.
7. **Backwards compatibility контрактов?** `ProductOut`/`SourceRefOut`/OpenAPI/`generated.ts` байт-в-байт прежние (хэши совпали); `create_draft` не изменён; `HUNT_REPORT` намеренно исключён из legacy `/products` и его `GET /products/{id}` до появления аддитивного H-08-эндпоинта. Публичный visible-эффект: после H3 ACCEPT пользователь legacy UI не видит hunt-report (ожидаемо, H-08), но список/карточка legacy brief работают.
8. **Проверяема ли заявка «RED → GREEN»?** Да: на `6c3680f` оба новых теста падают с ожидаемыми причинами (`exit 1`, 2 failed); на `46faa1b` — `21 passed`, мои независимые пробы — `3 passed`.

---

## 6. Итог и состояние

- **ВЕРДИКТ: PASS.** P1-1 и P2-1 закрыты и подтверждены собственными HTTP/RLS-пробами и RED/GREEN-прогоном; новых P0/P1/P2 нет. Новые advisory: P3-5 (`release.py:102`, latent SAWarning на legacy export `HUNT_REPORT` → возможный 500 после будущего обновления SQLAlchemy) и P3-6 (тест denial-аудита не проверяет `customer_id`/RLS-видимость); перенесённые P3-1…P3-4 без изменений. Advisory не блокируют merge H-07.
- **Код H-07 не изменялся Reviewer'ом**; в ветку `m11-07-report-memory` добавлен только `docs/evidence/M11-H-07-rework-review.md` docs-коммитом поверх `46faa1b`. `main = b52a1cc`, `m11-integration = 9e022e0` не тронуты; push/merge/deploy не выполнялись.
- **Ограничения:** полный E2E-гейт, полный pytest 1307, vitest/Playwright и denylist-скан Reviewer'ом не перезапускались (см. §4); remote CI, живые QRadar/LLM/Vault/PII, UI H-08 и финальный H-09 не проверялись. P3-5/P3-6 рекомендуется закрыть в H-08 или отдельным гигиеническим коммитом.
