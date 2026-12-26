# M13 H-04 — независимая верификация (Verifier)

- **Вердикт: BLOCKED** — P0 = 0, P1 = 1, P2 = 0, P3 = 1 advisory. Единственный блокер — полный гейт Playwright (`m11-demo.spec.ts:783-799`), а не рантайм-дефект H-04: старый M11-08 контрактный тест требует strict additive OpenAPI и отвергает осознанную замену `ExportOut.source_refs.items.$ref` на `anyOf`; подробности и репродукция — в §5–§6.
- **Верифицированный кандидат:** ветка `m13-04-deliverables` @ `80e96eb72b246c46fbcd611a7ba60d69d6077bce` (`origin/m13-04-deliverables` совпадает), база `0f262f0ceb9e63f55fe24ee999b5f2ca0dd09b5e` (`m13-integration`, merge H-03, head `0048`; `origin/main = 1d10236`).
- **Состав кандидата:** `78887ac` (код/тесты/OpenAPI/`generated.ts`) + `c0fd693` (evidence H-04) + `80e96eb` (CLEAN evidence). Этот verify-файл добавляется отдельным docs-коммитом поверх `80e96eb`; product-код не изменялся.
- **Окружение:** Windows, локальный PostgreSQL 18, disposable `cyberjab_test`; рантайм-роль `cyberjab_app`, миграции/фикстуры/cleanup — `cyberjab_migrator`. Секреты и сырые логи не приводились; использованы только синтетические/seed UUID и `example.test`-адреса.

## 1. Гигиена ветки и замороженные зоны

| Команда | Exit | Ключевой результат |
| --- | --- | --- |
| `git merge-base --is-ancestor 0f262f0 HEAD` | **0** | база — предок кандидата |
| `git diff --name-status 0f262f0..80e96eb` | **0** | 10 файлов: 6 Python-файлов H-04, `test_m13_deliverables.py`, `openapi.json`, `generated.ts`, 2 evidence-файла H-04/CLEAN; вне scope изменений нет |
| `git diff --exit-code 0f262f0 -- <замороженные зоны>` | **0** | 0 изменений: `0043`–`0048`, `harness/*`, `hunting/*`, `copilot/*`, `memory/*`, `relevance/*`, `customers/field_onboarding.py`, `products/{service,release,delivery,feedback,models,intel_notifications}.py`, `intel_notification_routes.py`, `delivery_routes.py`, `review_routes.py`, `scripts/test.ps1`, `scripts/m3-e2e-prepare.mjs`, `.github/workflows/ci.yml`, `contracts/operator`, `apps/analyst-web/**` кроме `generated.ts` |
| `git diff --check 0f262f0..80e96eb` | **0** | whitespace-ошибок нет |
| `git status --short --branch` до verify-коммита | **0** | worktree чист, `HEAD = origin/m13-04-deliverables = 80e96eb` |

## 2. Независимые HTTP/DB-пробы H-04 (не тесты Engineer)

Отдельный временный probe-скрипт Verifier (вне репозитория) поднял реальный FastAPI `TestClient` в dev-identity режиме на `cyberjab_app` + RLS, засеял собственные SQL-фикстуры (3 типа продуктов, `export_artifacts`, битые/смешанные refs, orphan/foreign-pointer, инвалидный export-ref, синтетический `harness.runs`) поверх seed-tenant'ов Northwind/Meridian и удалил все свои строки.

- **Результат чистой prepare-базы:** `PROBE_OK checks=119`, exit **0**, `CLEANUP_OK left=0` (`RUNTIME_ROLE=cyberjab_app`).
- **Повтор после полного гейта** (расширен проверкой JSON `/export`): `PROBE_OK checks=82`, exit **0**, `CLEANUP_OK left=0`.
- **`GET /deliverables` (tenant N, только доступный клиент):** 200, `rows=25` на чистой базе; точный порядок равен независимому SQL `ORDER BY created_at DESC, id DESC`; зафиксирован tie-break `INTEL` (больший id) → `HUNT` при одинаковом `created_at`, затем более старый seed `ANALYSIS_BRIEF`. Для всех строк проверены nullable-якоря по типу, `product_type`, `current_revision`; HUNT refs — stored `[artifact2, artifact1]` как `HarnessArtifactRefOut`, INTEL/BRIEF refs — `SourceRefOut`. Продукты с `current_revision_id IS NULL` и с указателем на чужую ревизию отсутствуют; чужой tenant Meridian скрыт. **`deliverable_selects=1`** (без N+1).
- **`GET /deliverables` (N+M analyst):** 200, `rows=27`, ровно объединение SQL-ожидания для двух tenant'ов, Meridian rows = 2, **`deliverable_selects=1`**.
- **Пустой доступ:** HTTP `200 []`, 0 SQL к product-таблицам; прямой вызов сервиса с `identity.customer_ids=[]` → `[]` и **0 SQL всего**.
- **Read-only:** два последовательных GET идентичны; MD5-снимки `products`, `product_revisions`, `export_artifacts`, `deliveries`, `feedback_tasks`, `feedback_triage`, `audit_events`, `outbox_events` до/после совпадают; мутаций/аудита — 0.
- **Смешанные/битые refs:** валидный смешанный список `[SourceRefOut, HarnessArtifactRefOut]` в deliverable сохраняется без подмены (200, типы `SourceRefOut`/`HarnessArtifactRefOut`); гибридный dict с лишним `artifactId` → `500 INTERNAL`, безопасный `ErrorEnvelope {code,message,correlation_id}`, без утечки ref/digest/artifactId, 0 мутаций. `_source_refs_out` отвергает hybrid/неполный/неизвестный/не-dict ref; `DeliverableOut` отвергает лишние поля и неизвестный `product_type`.
- **`ExportOut` / `/exports`:** `GET /products/{hunt}/exports` → 200; artifact-refs валидируются как `HarnessArtifactRefOut`, порядок/значения совпадают; `ExportOut.model_validate` подтверждает union. Смешанный export-артефакт → 200, типы `[SourceRefOut, HarnessArtifactRefOut]`, значения сохранены. `ANALYSIS_BRIEF`-артефакт → 200, все refs `SourceRefOut`, `artifactId` в JSON отсутствует, digest прежний; `/export` для него → 200, JSON-тело побайтно совпадает с прежним рендером. Чужой/пустой доступ к exports → 404. Невалидный export-ref → `500 INTERNAL`, безопасный envelope без утечки, 0 мутаций; `_export_out` отвергает hybrid/неполные/неизвестные refs (`ValidationError`).
- **Границы H-04 (H-05 scope, не дефект):** для HUNT-продукта `GET /export` JSON-артефакта → **200** (payload и artifact-refs без изменений); `GET /export` MD-артефакта → **500 INTERNAL** (`render_document` ещё ожидает `entity`); `POST /exports` → **409 CONFLICT** с `message="NOT_APPROVED"` (ветка создания HUNT-экспорта ещё не реализована); мутаций нет. По тикету `release.py` заморожен, ветки экспорта HUNT/INTEL и `render_document` для artifact-refs относятся к H-05.

## 3. Контрактная дельта и генерация

Независимый скрипт сравнения `git show 0f262f0:contracts/analyst/openapi.json` с текущим снимком: exit **0**, `checks=50`.

- `removed_paths=[]`; `added_paths={'/api/analyst/v1/deliverables': ['get']}`; `changed_existing_paths=[]`; `doubled_prefix=[]`.
- `removed_schemas=[]`; `added_schemas=['DeliverableOut','DeliverableRevisionOut','HarnessArtifactRefOut']`; `changed_existing_schemas=['ExportOut']`.
- `FROZEN_DTOS_IDENTICAL=True names=9`: `ProductOut`, `ProductRevisionOut`, `SourceRefOut`, `ProductDraftRequest`, `IntelNotificationRequest`, `IntelNotificationOut`, `DeliveryOut`, `FeedbackOut`, `ExportRequest`; все остальные базовые схемы, кроме `ExportOut`, идентичны.
- `ExportOut`: top-level, набор свойств и все прочие свойства идентичны; изменён **только** `properties.source_refs.items` → `{"anyOf":[{"$ref":"#/components/schemas/SourceRefOut"},{"$ref":"#/components/schemas/HarnessArtifactRefOut"}]}`.
- `/deliverables`: `get`, без параметров, 200 `array` → `DeliverableOut`; 401/403/404/409/422/500/503 → `ErrorEnvelope`. `DeliverableOut`/`DeliverableRevisionOut`/`HarnessArtifactRefOut` — `additionalProperties=false`, точные наборы полей; `product_type.enum` — три типа; nullable-якоря — `uuid|null`; `source_refs.items` — тот же `anyOf`.
- `operator_paths=[]`; `contracts/operator` не изменён (`git diff --exit-code` 0); operator-only поля в analyst-контракт не добавлены.

| Команда | Exit | Ключевой результат |
| --- | --- | --- |
| `uv run --directory backend python export_openapi.py` | **0** | `OPENAPI_STABLE=True`: SHA-256 `de77bcb0ac3e37e3ba1c02a7a09d69e4e8866a4d03d34950b042b081d72df777` до/после |
| `pnpm --dir apps/analyst-web run generate:api` | **0** | `GENERATED_STABLE=True`: SHA-256 `f665da61499d718694ff7777da6d0cca5a42051d34da50abe9c5f0cc5a4e4ffa` до/после |
| `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | после обеих регенераций diff пуст |

## 4. Targeted, регресс и линтеры

| # | Команда | Exit | Фактический результат |
| --- | --- | --- | --- |
| G1 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` | **0** | `new match revisions: 12`; `alembic current` → `0048 (head)`; `M3 test database prepared at head 0048.` |
| G2 | `uv run --directory backend pytest -q tests/test_m13_deliverables.py tests/test_m13_intel_notifications.py tests/test_m12_api.py tests/test_0048_intel_notification.py tests/test_m5a_export.py tests/test_m5b_delivery_feedback.py tests/test_m5b_sla.py tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `98 passed, 1 warning in 76.72s` |
| G3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| G5 | `uv run --directory backend lint-imports` | **0** | `Analyzed 210 files, 838 dependencies.`; `Contracts: 2 kept, 0 broken.` |

## 5. Полный гейт — FAIL (exit 1)

Команда: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` → **exit 1**.

| Этап | Фактический результат |
| --- | --- |
| SQL probes | **PASS**: все 63 psql-шага (0027–0048, включая 2 probe-файла 0027) завершились 0; 21 строка `ALL ... CHECKS PASSED`, включая `ALL 0048 INTEL NOTIFICATION CHECKS PASSED`; скрипт дошёл до pytest |
| Backend pytest | **PASS**: `1878 passed, 2 warnings in 828.72s (0:13:48)` (база 1844 + H-02/H-03/H-04 новые; H-04 — 11 тестов) |
| Vitest | **PASS**: `Test Files 22 passed (22)`, `Tests 139 passed (139)` in 2.92s |
| Playwright | **FAIL**: `19 passed, 1 failed (3.1m)`; упал только `e2e/m11-demo.spec.ts:783` — `M11-08: OpenAPI is additive and generated.ts is byte-stable` |
| Итог скрипта | `Playwright failed with exit code 1` → `FULL_GATE_EXIT=1`; `All requested test suites passed.` не напечатан |

## 6. Root cause блокера (P1-1) и репродукция

- **Симптом:** `expect(removed).toEqual([])` в `apps/analyst-web/e2e/m11-demo.spec.ts:799` (тест объявлен на строке 783) получает `["/components/schemas/ExportOut/properties/source_refs/items/$ref"]` вместо `[]`.
- **Причина:** тест сравнивает текущий OpenAPI с `git show 786a689:contracts/analyst/openapi.json` и считает удалением любой исчезнувший JSON-pointer. Осознанная H-04 замена `ExportOut.source_refs.items` с `{"$ref": ".../SourceRefOut"}` на `{"anyOf": [...SourceRefOut, ...HarnessArtifactRefOut]}` удаляет старый pointer `.../items/$ref`, хотя по H-01 §6.1 и §0.6 тикетов это зафиксированное не-additive-only расширение, а не регресс; форма JSON для `ANALYSIS_BRIEF` не изменилась.
- **Репродукция standalone:** `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts -g "M11-08: OpenAPI is additive"` → **exit 1**, тот же `removed` pointer, `m11-demo.spec.ts:799:19`. Это не M11-флейк: падение детерминированное, без ретрая.
- **Границы исправления:** `m11-demo.spec.ts` заморожен для H-04 (файл не входит в scope H-04; `release.py`/тесты H-04 не должны его менять). Нужен либо явный allowlist/обновление M11-08 контрактной проверки в рамках H-08 (с учётом также H-06 `FeedbackOut.status`), либо письменный waiver CoS/владельца, что полный гейт не обязан быть зелёным до H-08. Без этого кандидат H-04 непригоден для merge по критерию полного гейта.
- **Что зелёное:** рантайм-поведение H-04, targeted/регресс pytest, линтеры, контрактная дельта и все остальные 19 Playwright-тестов; блокер — только устаревший additive-only контрактный тест.

## 7. Denylist

- В окружении `DENYLIST_TERMS` и `DENYLIST_FILE` **не заданы**, `.denylist-terms` в репозитории отсутствует. Официальный скан `node scripts\denylist-scan.mjs --require-all ...` → **exit 2**, `No denylist configured...` — ограничение окружения, не дефект H-04.
- Ручной эвристический скан добавленных строк `git diff 0f262f0..80e96eb` (2549 строк) по 11 шаблонам (ключи OpenAI/AWS/GitHub/Slack, private key, URL-креды, присвоения password/secret/api-key/token, Bearer, vault-URI-паттерн, denylist-assignment): **0 совпадений**. После добавления этого verify-файла ручной скан повторён на полном diff базы (включая evidence); результат — 0 совпадений. Ручной скан не заменяет приватный denylist в CI/H-08.

## 8. Замечания (P3, advisory) и что не проверялось

- **P3-1 (H-05 boundary, не дефект H-04):** пункт brief о `POST /exports` и `/export` для HUNT с artifact-refs ожидает 200, но на H-04 `GET /exports` и JSON `/export` дают 200, а `POST /exports` → 409 `NOT_APPROVED` и MD `/export` → 500, поскольку создание HUNT-экспорта и `render_document` для artifact-refs явно отнесены к H-05 (`release.py` заморожен). Проверить эти два пути в H-05.
- **Не проверялось:** официальный приватный denylist (нет конфигурации в окружении); живой CI/deploy/staging; экспортные ветки HUNT/INTEL и MD `render_document` (H-05); триаж/история (H-06); UI H-07; новые E2E/contracts H-08; внешние провайдеры/LLM/SIEM. Merge/push в `main` или `m13-integration` и deploy не выполнялись.
