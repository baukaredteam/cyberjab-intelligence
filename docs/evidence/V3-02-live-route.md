# V3-02 — Live-маршрут `fetch-live`: wire `q`, Vault-DI, `threats`, аудит, ошибки

- **Тикет:** V3-02 (`V1-V3-tickets.md` §V3-02), спека `V1-V3-grill-spec.md` §6.4/§6.5 (OQ-23), inventory D-12/D-13.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v3-02` (изолированный, создан от `origin/main`).
- **Ветка:** `v3-02-fetch-live`.
- **База:** `origin/main` = `126393432973ad79ddec72465227e174b9a0ce25` (V1-01 и V3-01 уже влиты; main-копия и `main` не изменялись).
- **Коммиты:** `cf6a54fb1b46be3712f7659cebbab0d690b77cf8` — код, тесты, контракты; `24f0a4a50d7d408a18aeb2de1742f4ad89208bad` — evidence; `138e003f17f840c378359ea5b8db0a1b605f37f8` — CLEAN-рефактор тестов; rework V3-02 — отдельные коммиты кода/тестов и evidence (`git log --oneline origin/main..HEAD`).
- **Дата:** 2026-12-27 (America/Los_Angeles).
- **Миграции:** нет; Alembic head остаётся `0048`, `backend/alembic/versions/` без изменений.
- **Push/merge/deploy:** не выполнялись.

## 1. Объём изменений

| Файл | Что изменено |
| --- | --- |
| `backend/app/integrations/mcp_source/egress_policy.py` | `WIRE_ARGUMENTS = {"search_threats": "q"}`, `wire_argument(tool)` (default `query`); `EgressQueryArguments`: `query`/`q` опциональны, ровно одно непустое 1..512 (`model_validator`), сериализация опускает `None` (`model_serializer(mode="wrap")`), JSON-схема сохраняет оба поля через явный `__get_pydantic_json_schema__`; `build_wire` заполняет нужное поле |
| `backend/app/integrations/mcp_source/live_adapter.py` | `call_tool`: `"arguments": wire.arguments.model_dump(exclude_none=True)` |
| `backend/app/integrations/threadlinqs_feed_port/live_adapter.py` | `_ITEM_KEYS += "threats"`; `build_v9_row_adapter(row)` — каркас V3-02: только уже нормализованные строки `{external_id, published_at, payload, tlp?}`, иная форма → `FeedAdapterUnavailableError`; ветка `threats` вызывает его в `_page` |
| `backend/app/modules/intel/live_fetch.py` | guard в начале `fetch_source_live`: `transport_factory is None and secret_resolver is None` → `EgressDisabledError` до политики/аудита/сети; `LiveFetchResult.adapter_error: bool = False`; `run_egress` вызывается до ingest: при `outcome is None` → пустой `LiveFetchResult()`, при `outcome.status != "OK"` (FAILED/DENIED) → метаданные аудита с нулевыми счётчиками и `adapter_error=False`, `feed_ingestion.fetch_source` не вызывается; только при `OK` captured-ответ отдаётся в `LiveThreadlinqsFeedPort`/`fetch_source`, `FeedAdapterUnavailableError` после OK → `adapter_error=True` (аудит-строка `run_egress` уже записана) |
| `backend/app/main.py` | `app.state.vault_secret_resolver = VaultSecretResolver(vault_settings) if vault_settings is not None else None`; `app.state.threadlinqs_live_enabled` из `THREADLINQS_LIVE_ENABLED` (`1/true/yes/on`); `threadlinqs_feed_port` не выставляется |
| `backend/app/interfaces/analyst_api/feed_routes.py` | `LiveFetchIn` (`extra="forbid"`, `terms` 1..32), `LiveFetchOut` (§6.5), `LIVE_ROLES = ("ANALYST",)`, `POST .../feed-sources/{source_id}/fetch-live`; `require_customer_access` → `require_role` → deployment-гейт (`503 SERVICE_UNAVAILABLE`); `EgressDisabledError → ServiceUnavailableError` (503); `NotFoundError`/`ValidationError` — штатные `AppError` (404/422); `session.commit()` до возврата во всех ветках 200, включая `adapter_error` |
| `backend/tests/test_v3_live_route.py` (новый) | 78 тестов: pure (wire/transport/feed port/guard) + DB-backed (route, audit, idempotency, TLP, ошибки, mock-off, DI); rework добавил 3 регресс-теста и усилил проверки FAILED-веток |
| `backend/tests/test_openapi_contract.py` | проверка пути `fetch-live` (ровно один раз, `post`, `200 → LiveFetchOut`, requestBody `LiveFetchIn`) |
| `backend/tests/test_m13_contracts.py` | V3-допуски поверх неизменного baseline: +1 путь, +2 схемы, `EgressQueryArguments` — третья документированная расширенная схема; baseline-хэш `BASE_SCHEMAS_SHA256` не ослаблен (нормализованный `EgressQueryArguments` возвращается в набор и воспроизводит baseline-хэш); pin `generated.ts` обновлён на `27bdfefb64913ce53c50bcb55f777017f0017d9f08d7792736b11869300f52cf` |
| `contracts/analyst/openapi.json` | регенерирован: 126→127 paths, 216→218 schemas; добавлены `LiveFetchIn`, `LiveFetchOut`, путь `fetch-live`; изменена только `EgressQueryArguments` (`+ q`, оба поля optional nullable); SHA-256 `eaee3a5be9cdc44136f207e5e7a61dc5bd4b2b3e598de5f04bb90b2a19800e39` |
| `apps/analyst-web/src/api/generated.ts` | регенерирован (`pnpm --dir apps/analyst-web run generate:api`), SHA-256 `27bdfefb64913ce53c50bcb55f777017f0017d9f08d7792736b11869300f52cf` |

`contracts/operator/openapi.json` не изменён (`git diff --exit-code -- contracts/operator/openapi.json` → exit `0`).

## 2. TDD — RED → GREEN

| Шаг | Команда | Exit | Результат |
| --- | --- | --- | --- |
| RED (initial) | `uv run --directory backend pytest tests/test_v3_live_route.py -q` | **2** | `ImportError: cannot import name 'WIRE_ARGUMENTS' from 'app.integrations.mcp_source.egress_policy'` |
| GREEN (pure, без DB env) | `uv run --directory backend pytest tests/test_v3_live_route.py -q` | **0** | `44 passed, 30 skipped` |
| GREEN (DB, disposable `cyberjab_v101_test`) | `uv run --directory backend pytest tests/test_v3_live_route.py -q` | **0** | `75 passed, 1 warning in 4.62s` |

Два первых DB-прогона выявили ошибки в самих новых тестах (не в коде): `["phishing"] * 33` дедуплицируется до 1 термина (заменено на 33 уникальных allowlist-термина); две audit-строки одного цикла имеют одинаковый `created_at` — порядок проверяется по `tlp_decision`, а не по позиции. После правок — зелёный прогон.

### 2.1 Rework V3-02 после Verifier (P2-1 / P3-1)

**Причина (отчёт Verifier `v3-02-verify`):** при `FAILED/response_too_large` и `FAILED/timeout` с валидной `threats`-строкой `runner()` возвращал `captured[-1]` без проверки `outcome.status`, поэтому `feed_ingestion.fetch_source` сохранял `feed_item` и `LINKED`-событие (`stored=1`) при статусе цикла `FAILED`; при oversize без валидных строк `adapter_error` становился `True` для не-OK цикла (P3-1).

**Что изменено в rework:**
- `backend/app/modules/intel/live_fetch.py`: `egress_policy.run_egress` выполняется до ingest. При `outcome is None` возвращается пустой `LiveFetchResult()`; при `outcome.status != "OK"` (`FAILED`/`DENIED`) возвращается `LiveFetchResult(queryDigest, attempts, auditId, outcome)` с `stored=0`, `duplicates=0`, `rejectedTlp=0`, `adapter_error=False`; `feed_ingestion.fetch_source` в этих ветках не вызывается, поэтому нет `feed_item`, `LINKED`-событий и новых строк в `governance.audit_events` (аудит цикла `FAILED`/`DENIED` уже записан `run_egress`). Только при `outcome.status == "OK"` captured-ответ передаётся в `LiveMcpSourcePort`/`LiveThreadlinqsFeedPort` и вызывается `fetch_source`; `adapter_error=True` выставляется только при `FeedAdapterUnavailableError` после `OK` (ответ без `threats` или невалидная нормализация). OK-цикл, идемпотентность и TLP-гейт не изменены.
- `backend/tests/test_v3_live_route.py`: добавлены 3 регресс-теста — `test_route_failed_oversize_with_valid_threat_row_does_not_ingest` (spy oversize + валидная `threats`-строка), `test_route_failed_late_timeout_with_valid_threat_row_does_not_ingest` (spy с задержкой и валидной строкой), `test_route_real_transport_oversize_with_valid_threat_row_does_not_ingest` (реальный `LiveMcpTransport` + fake opener, компактный JSON 18 401 B ≤ 64 KiB, `structuredContent.threats` с валидной строкой и `counts:[1]*9000` → `response_too_large`). Все три проверяют `FAILED`, `stored/duplicates/tlpRestricted=0`, `adapterError=False`, 0 `feed_items`, 0 `LINKED`-событий, 0 `governance.audit_events`, одну audit-строку `FAILED` с причиной. Существующие `test_route_transport_error_is_failed_with_audit`, `test_route_timeout_is_failed_with_audit`, `test_route_oversized_response_fails_without_retry` усилены проверками `adapterError=False`, 0 `feed_items`/`governance.audit_events`; OK-поток (`test_route_success_cycles...`) и `test_route_adapter_error_commits_ok_audit_and_returns_200` остались зелёными.

**Verification rework (disposable `cyberjab_v101_test`, head `0048`):**

| Команда | Exit | Результат |
| --- | --- | --- |
| `uv run --directory backend pytest tests/test_v3_live_route.py -q` | **0** | `78 passed, 1 warning in 5.35s` |
| `uv run --directory backend pytest tests/test_m8a_egress_policy.py tests/test_m8b_live_adapter.py tests/test_m7a_feed.py tests/test_m8c_report_link.py -q` | **0** | `177 passed, 1 warning in 10.95s` |
| `uv run --directory backend pytest tests/test_openapi_contract.py tests/test_m13_contracts.py -q` | **0** | `20 passed, 1 warning in 18.34s` |
| `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| `uv run --directory backend mypy app` | **0** | `Success: no issues found in 212 source files` |
| `uv run --directory backend lint-imports` | **0** | `Analyzed 212 files, 860 dependencies. Contracts: 2 kept, 0 broken.` |
| `pnpm --dir apps/analyst-web run build` | **0** | `✓ built in 13.43s` (только warning о размере чанка) |
| `DENYLIST_FILE=<main>/.denylist-terms node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist apps/analyst-web/src/api/generated.ts` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 11 text file(s).` |
| `git diff --exit-code -- contracts/operator/openapi.json` | **0** | операторский контракт без изменений |
| `git status --short backend/alembic/versions` | **0** | пусто; head `0048` |
| `git diff --check` | **0** | whitespace-ошибок нет |

## 3. Verification commands (exit codes, counts)

Окружение: disposable PostgreSQL `cyberjab_v101_test` (head `0048`), роли из `db/roles-and-databases.sql`:

```powershell
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v101_test'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v101_test'
```

| # | Команда | Exit | Вывод (счётчики) |
| --- | --- | --- | --- |
| 1 | `uv run --directory backend pytest tests/test_v3_live_route.py -q` | **0** | `75 passed, 1 warning in 4.62s` |
| 2 | `uv run --directory backend pytest tests/test_m8a_egress_policy.py tests/test_m8b_live_adapter.py tests/test_m7a_feed.py tests/test_m8c_report_link.py -q` | **0** | `177 passed, 1 warning in 13.63s` |
| 3 | `uv run --directory backend pytest tests/test_m9_egress.py tests/test_m9_06_pooled.py tests/test_m9_06_wiring.py tests/test_v3_vault_discovery.py tests/test_0048_intel_notification.py -q` | **0** | `86 passed, 1 warning in 17.99s` (M9 + V3-01 + head 0048) |
| 4 | `uv run --directory backend python export_openapi.py` | **0** | `wrote ...\contracts\analyst\openapi.json`; повторный запуск: SHA файла не изменился (`OPENAPI_IDEMPOTENT=True`) |
| 4 | `pnpm --dir apps/analyst-web run generate:api` | **0** | `../../contracts/analyst/openapi.json → src/api/generated.ts`; повторный запуск: SHA не изменился (`GENERATED_IDEMPOTENT=True`) |
| 5 | `uv run --directory backend pytest tests/test_openapi_contract.py -q` | **0** | `11 passed, 1 warning in 3.96s` |
| 5 | `uv run --directory backend pytest tests/test_m13_contracts.py -q` | **0** | `9 passed, 1 warning in 4.39s` |
| 6 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 6 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 212 source files` |
| 6 | `uv run --directory backend lint-imports` | **0** | `Analyzed 212 files, 860 dependencies. Contracts: 2 kept, 0 broken.` |
| 7 | `pnpm --dir apps/analyst-web run build` | **0** | `✓ built in 1.27s` (только warning о размере чанка) |
| 8 | `DENYLIST_FILE=<main>/.denylist-terms node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist apps/analyst-web/src/api/generated.ts` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 11 text file(s).` (CI release-цели) |
| 9 | `git diff --exit-code -- contracts/operator/openapi.json` | **0** | операторский контракт без изменений |
| 10 | `git status --short backend/alembic/versions` | **0** | пусто; head `0048` |

### 3.1 Denylist: полный target тикета и baseline

Точная команда из тикета `node scripts/denylist-scan.mjs --require-all backend apps/analyst-web contracts` с `DENYLIST_FILE=<main>/.denylist-terms` (5 терминов) даёт **exit 1** — это baseline-шум уже существующего кода/кэшей, как и в V3-01:

- baseline (`main @ 1263934`, тот же скан в main-копии): `terms_loaded=5`, `total_hits=289`, exit `1`;
- текущее дерево V3-02: `terms_loaded=5`, `files_scanned=642`, `total_hits=331`, exit `1`; дельта `+42`:
  - `backend/tests/test_v3_live_route.py` (новый): 28/4/4 по `term_index` 0/1/2 — неизбежные имена провайдера/URL/схемы секрета в тестах (как `test_v3_vault_discovery.py` и `test_m8b_live_adapter.py` в baseline);
  - `backend/app/interfaces/analyst_api/feed_routes.py` +1 (`threadlinqs_live_enabled`), `backend/app/main.py` +2 (`THREADLINQS_LIVE_ENABLED`, `threadlinqs_live_enabled`), `backend/app/modules/intel/live_fetch.py` +1 (импорт `threadlinqs_feed_port`), `backend/.import_linter_cache` +2;
  - новых попаданий в `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, `apps/analyst-web/dist` — **0** (строка 8 таблицы, exit `0`).

Секреты/ключи не использовались; в evidence и отчётах токенов нет.

## 4. Acceptance Criteria 1–10

Числа — кейсы `tests/test_v3_live_route.py` (78 collected после rework), плюс регрессии/линтеры из §3.

| AC | Статус | Доказательство (тесты / проверки) |
| --- | --- | --- |
| **1. Wire** | PASS | `test_wire_table_maps_search_threats_to_q`; `test_build_wire_search_threats_sends_only_q` (`model_dump(exclude_none=True) == {"q": "phishing"}`, `model_dump_json` без `query`); `test_build_wire_other_tools_keep_query` (`{"query": "ipv4 phishing"}`); `test_egress_query_arguments_require_exactly_one_bounded_key` (8 негативных кейсов) + `test_egress_query_arguments_accept_q_or_query`; `test_build_wire_refuses_invalid_or_oversized_terms` (5 кейсов, включая 33 термина) + `test_build_wire_refuses_query_longer_than_512_characters`; `test_live_transport_posts_one_tools_call_with_q_and_clears_token` (fake opener: 1 POST, `params.arguments == {"q":"phishing"}`, `close()` → токен очищен); `test_live_transport_maps_error_json_is_error_and_broken_json` (3 кейса) |
| **2. Guard без фабрики/резолвера** | PASS | `test_fetch_source_live_without_factory_or_resolver_is_disabled` (pure, сессия `None` — до любого I/O); `test_guard_without_factory_or_resolver_zero_audit_and_calls` (DB: `EgressDisabledError`, 0 connects/calls/audit/feed_items) |
| **3. Deployment-гейт 503** | PASS | `test_route_503_when_live_flag_is_off`, `test_route_503_when_vault_resolver_is_missing` (503 `code=="SERVICE_UNAVAILABLE"`, 0 connects/calls/closes, 0 audit); DI: `test_create_app_enables_live_flag_from_env` (6 кейсов), `test_create_app_live_flag_defaults_off` (6), `test_create_app_without_vault_settings_has_no_resolver`, `test_create_app_wires_vault_secret_resolver_when_vault_is_configured` (`VaultSecretResolver`, `threadlinqs_feed_port` не выставлен) |
| **4. Доступ, tenant, валидация, kill-switch** | PASS | `test_route_reviewer_only_is_403_with_zero_egress`; `test_route_foreign_tenant_and_unknown_source_are_404` (чужой tenant, чужой source, неизвестный source, foreign ANALYST → 404, 0 egress); `test_route_invalid_terms_are_422_with_zero_egress` (7 кейсов: `[]`, `[""]`, вне таксономии ×2, 33 термина, 513 символов); `test_route_rejects_malformed_bodies_with_422` (3 кейса); `test_route_kill_switch_is_503_with_zero_egress` (`EGRESS_KILL_SWITCH=1` → 503, 0 вызовов/аудита) |
| **5. Флаги источника выключены** | PASS | `test_route_disabled_source_flags_return_disabled_without_egress` (3 кейса: `enabled=false`, `egress_enabled=false`, пустой allowlist) → 200, `egressStatus=="DISABLED"`, `auditId==None`, 0 вызовов/аудита/items |
| **6. Успешный цикл** | PASS | `test_route_success_cycle_audits_ingests_and_links`: 200 `OK`, `attempts==1`, `adapterError==False`, `stored==1`, `tool=="search_threats"`, `queryDigest==canonical_query_digest(["phishing"])`, `bytesOut>0`, `bytesIn>0`, `destinationHost=="intel.threadlinqs.com"`; spy: 1 connect/call/close, payload `{"q":"phishing"}`; в БД 1 `mcp_egress_audit` (`OK`, `attempts=1`, `tool=search_threats`, `query_digest=…`, `tlp_decision=UNKNOWN`, `id==auditId`, байты совпадают), 1 `feed_item`, 1 `LINKED`-событие, 1 `intelligence.reports`; `GET /egress/audit` отдаёт эту строку; повтор → `stored==0, duplicates==1`, 2-я audit-строка (`OK`), items по-прежнему 1. Доп.: `test_route_success_opens_no_real_socket` (запрет `socket.socket`) |
| **7. Ошибки/адаптер** | PASS | `test_route_transport_error_is_failed_with_audit` (`FAILED/transport_error`, audit FAILED, `adapterError==False`, 0 `feed_items`/`audit_events`); `test_route_timeout_is_failed_with_audit` (`timeout`, 2 попытки, audit FAILED, 0 `feed_items`/`audit_events`); `test_route_oversized_response_fails_without_retry` (`response_too_large`, `attempts==1`, `spy.calls==1`, audit FAILED, `adapterError==False`, 0 `feed_items`/`LINKED`/`audit_events`); `test_route_failed_oversize_with_valid_threat_row_does_not_ingest`, `test_route_failed_late_timeout_with_valid_threat_row_does_not_ingest`, `test_route_real_transport_oversize_with_valid_threat_row_does_not_ingest` (реальная `LiveMcpTransport` + fake opener, 18 401 B, валидная `threats`-строка → `FAILED`, `stored==0`, `adapterError==False`, 0 `feed_items`/`LINKED`/`audit_events`); `test_route_transport_error_json_is_error_and_broken_json_are_failed` (3 кейса с реальным `LiveMcpTransport` + fake opener: JSON-RPC error / `isError` / битый JSON → 200 `FAILED/transport_error`, 1 POST); `test_route_adapter_error_commits_ok_audit_and_returns_200` (2 кейса: ответ без массива и lean v9-строка → 200 `OK`, `adapterError==True`, `stored==0`, audit `OK` сохранён и виден в `GET /egress/audit`) |
| **8. Mock off** | PASS | `test_route_success_ignores_a_poisoned_mock_feed_port` (`app.state.threadlinqs_feed_port` — объект, бросающий при вызове; `fetch-live` со spy → 200 `OK`, `stored==1`, poison.calls==0); `POST .../fetch` не изменён — регресс `tests/test_m7a_feed.py` в §3 #2; DI-тесты подтверждают, что `create_app` не выставляет `threadlinqs_feed_port` |
| **9. TLP restricted** | PASS | `test_route_tlp_restricted_is_not_stored_and_audited_rejected` (2 кейса: `RED`, `AMBER+STRICT` в паре с `CLEAR`) → `stored==1`, `tlpRestricted==1`, в БД только CLEAR-item, 2 audit-строки: цикл `OK/UNKNOWN` + `REJECTED` с `failure_reason=="tlp_restricted"` |
| **10. Контракты/регрессии/линтеры** | PASS | §3: OpenAPI diff только additive (+1 путь, +2 схемы, `EgressQueryArguments` расширена и baseline-хэш схем воспроизведён); `contracts/operator/openapi.json` без изменений; M7/M8/M9/V3-01/0048 зелёные (177 + 86 passed); ruff/mypy/lint-imports exit 0; build exit 0; denylist CI-цели 0 hits (полный target — baseline, см. §3.1) |

## 5. Socket-free HTTP-транскрипт (spy/dev, без реальной сети)

Команда-эквивалент для dev-контура (когда API запущен вне этого evidence-прогона; заголовок `X-Dev-User` — только dev/mock identity):

```bash
curl -sS -X POST "$API/api/analyst/v1/customers/$C/egress/sources/$S/preview" \
  -H "Content-Type: application/json" -H "X-Dev-User: analyst@test.local" \
  -d '{"terms":["phishing"]}'
curl -sS -X POST "$API/api/analyst/v1/customers/$C/feed-sources/$S/fetch-live" \
  -H "Content-Type: application/json" -H "X-Dev-User: analyst@test.local" \
  -d '{"terms":["phishing"]}'
```

Фактический транскрипт ниже получен in-process через `TestClient` (реальный FastAPI-стек + PostgreSQL, `app.state.egress_transport_factory = EgressSpy.factory`, синтетическая нормализованная строка `{"threats":[...]}`), без uvicorn и без сетевых сокетов провайдера; `TRANSCRIPT_EXIT=0`, тестовые строки удалены фикстурой:

```json
{
  "source": {
    "GET egress status": {
      "status": 200,
      "tool": "search_threats",
      "egressEnabled": true,
      "destinationAllowlist": ["intel.threadlinqs.com/mcp"]
    }
  },
  "preview": {
    "status": 200,
    "body": {
      "queryDigest": "dad4e85095a4d985932a8ae6a0defe74cc65ccb0dc526e5fa74ed9b7c170c7df",
      "wire": {"name": "search_threats", "arguments": {"q": "phishing"}},
      "redactedTerms": ["phishing"]
    }
  },
  "fetch_live": {
    "status": 200,
    "body": {
      "sourceId": "ec4f433f-5d91-4d25-a27e-5cd3c545addb",
      "egressStatus": "OK",
      "auditId": "6ff038ee-a23c-474a-b083-81d4433d2f94",
      "tool": "search_threats",
      "queryDigest": "dad4e85095a4d985932a8ae6a0defe74cc65ccb0dc526e5fa74ed9b7c170c7df",
      "attempts": 1,
      "bytesOut": 54,
      "bytesIn": 314,
      "destinationHost": "intel.threadlinqs.com",
      "failureReason": null,
      "stored": 1,
      "duplicates": 0,
      "tlpRestricted": 0,
      "adapterError": false
    }
  },
  "spy": {
    "connects": 1,
    "calls": 1,
    "closes": 1,
    "wire": {"name": "search_threats", "arguments": {"q": "phishing"}},
    "wire_json": "{\"name\":\"search_threats\",\"arguments\":{\"q\":\"phishing\"}}"
  },
  "audit": {
    "status": 200,
    "rows": [
      {
        "id": "6ff038ee-a23c-474a-b083-81d4433d2f94",
        "tool": "search_threats",
        "status": "OK",
        "attempts": 1,
        "queryDigest": "dad4e85095a4d985932a8ae6a0defe74cc65ccb0dc526e5fa74ed9b7c170c7df",
        "destinationHost": "intel.threadlinqs.com",
        "tlpDecision": "UNKNOWN"
      }
    ]
  }
}
```

`preview` подтверждает, что HTTP-сериализация `EgressQueryArguments` отдаёт ровно `{"q":"phishing"}` (без `"query":null`); `fetch_live.auditId` совпадает с `id` строки аудита.

## 6. OpenAPI diff (additive)

- paths: `126 → 127` (+1: `/api/analyst/v1/customers/{customer_id}/feed-sources/{source_id}/fetch-live`, только `post`, ответ `200 → #/components/schemas/LiveFetchOut`, requestBody `#/components/schemas/LiveFetchIn`);
- schemas: `216 → 218` (+`LiveFetchIn` with `terms: string[]`, minItems 1, maxItems 32; +`LiveFetchOut` с `sourceId/egressStatus/auditId/tool/queryDigest/attempts/bytesOut/bytesIn/destinationHost/failureReason/stored/duplicates/tlpRestricted/adapterError`);
- изменённая существующая схема ровно одна — `EgressQueryArguments`: `q` (nullable, 1..512) добавлен, `query` стал nullable/optional, `required` снят; нормализация (удалить `q`, вернуть `query` строкой и `required:["query"]`, вернуть прежнее описание) воспроизводит baseline SHA-256 `1ec9d569…06c8c`; полный baseline-хэш остальных схем (`BASE_SCHEMAS_SHA256`) проверяется в `test_m13_contracts.py` без ослабления;
- `apps/analyst-web/src/api/generated.ts` перегенерирован и побайтово совпадает с выводом `openapi-typescript` (проверено тестом `test_generated_typescript_is_byte_stable_and_carries_the_m13_surface`, а также `build`).

## 7. Отклонения и примечания

1. **Disposable DB:** использована существующая disposable-база `cyberjab_v101_test` (head `0048`); тестовые tenant UUID V3-02 изолированы (`…0e30a1`, `…0e30b1`), фикстура сбрасывает/удаляет только их строки; `cyberjab_dev`/прод не затрагивались.
2. **Сериализация `EgressQueryArguments`:** обычный `BaseModel` с двумя опциональными полями добавлял бы `q: null` (или `query: null`) в `model_dump()`/HTTP JSON, ломая существующие ассерты (`set(arguments)=={"query"}`) и AC-1 («`model_dump_json` содержит `"q"`, не `"query"`»). Использованы приватный базовый класс с общими полями, `model_serializer(mode="wrap")` (опускает `None` в т.ч. во вложенной и HTTP-сериализации) и `__get_pydantic_json_schema__`, возвращающий честную схему полей (без него OpenAPI-схема вырождалась в generic object). Существующие ассерты `test_m8a`/`test_m8b` не менялись.
3. **Denylist:** полный target тикета (`backend apps/analyst-web contracts`) возвращает exit 1 из-за baseline-попаданий (289 на `main`, 331 после V3-02; дельта — новый тест и имена/переменные Threadlinqs в существующих файлах, см. §3.1), как зафиксировано в V3-01. CI release-цели (`contracts`, `generated.ts`, `dist`) — exit 0, 0 hits.
4. **`LiveFetchOut` для `DISABLED`:** `tool` и `destinationHost` — пустые строки, `queryDigest=null`, `auditId=null`, счётчики 0; AC-5 фиксирует только `egressStatus=="DISABLED"`/`auditId:null`/0 вызовов/0 аудита. `auditId` типизирован `uuid.UUID | None` (в JSON — строка).
5. **Сеть/Vault:** реальные сетевые вызовы и Vault не выполнялись; транспорт — `EgressSpy` и fake opener, резолвер в тестах — синтетическая функция; `THREADLINQS_LIVE_ENABLED` по умолчанию off.

## 8. Rollback

`git revert <merge-sha>` (или серии коммитов ветки): маршрут additive, флаг по умолчанию off, миграций и данных не создаётся; миграция данных не требуется.
