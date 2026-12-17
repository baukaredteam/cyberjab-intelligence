# M10-08 — Демо end-to-end, egress/denylist, полный гейт, evidence

- **Ветка:** `m10-08-demo` от `bcf7314` (`docs(M10-07)`); `main` (`c16fe47`) и `m9-integration` (`4772030`) не тронуты; push, merge, deploy не выполнялись; живые Vault/LLM/Threadlinqs/QRadar не вызывались.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-08`.
- **Коммит реализации:** `d84e88a4077076372d3da91df6774285f0b737c5` (`feat(M10-08): additive hunt generation HTTP path, Sigma-to-AQL wiring and demo E2E`).
- **Коммит evidence:** следующий docs-коммит в этой же ветке (HEAD).
- **Вход:** `M10-tickets.md` §M10-08; `M10-hunt-hypotheses-prototype-grill-spec.md` §2, §5, §7; M10-01…07 evidence.
- **Дисклеймер о данных:** все данные в тестах и E2E — **минимальные синтетические тестовые** (заголовки `M10-08 SYNTHETIC ...`, `SYNTHETIC_TEST_DATA_REPORT_*`), не реальный лог/репорт владельца. Живой прогон на реальных данных — см. §5 BLOCKED.

## 1. Что сделано

### 1.1 Закрытие разрыва end-to-end (HTTP-путь генерации)

Добавлен аддитивный маршрут:

```text
POST /api/analyst/v1/customers/{customer_id}/hunting/hypotheses/generate
Body: HuntGenerateRequest{reportId, expectedReportDigest?, techniqueId?, uploadId?, agentDefinitionId?}
      (extra="forbid", digest 64 hex, techniqueId ^T[0-9]{4}([.][0-9]{3})?$)
201 -> HuntHypothesisView (новая карточка PROPOSED + revisionId)
200 -> HuntHypothesisView (идемпотентный повтор: та же строка, автор не дублируется)
```

`generation_service.generate_hunt_hypothesis` только композирует существующие блоки M10, без дублирования логики:

1. **Авторизация до любых чтений репорта/профиля/модели:** существующий `authorize_hunt_card_generation` (`require_customer_access` → 404, `require_role` ANALYST/REVIEWER/CUSTOMER_STEWARD/SECURITY_ADMIN, `validate_tool_allowlist` + `require_tool("authorized_latest_report")` по `ROLE_TOOLS`, `agent_enabled`); при переданном `agentDefinitionId` дополнительно `agents.authorized_agent_enabled` (disabled → 403).
2. **Relevance gate:** существующий `relevance.service.gate_report` на одобренной ревизии профиля (`approval_service.profile_state(...).approved`; нет одобренного профиля → `context_complete=False` → `UNKNOWN/NEEDS_CONTEXT`). Не `GENERATE` → `RelevanceGateNotApproved` (HTTP 409), модель не вызывается; аудит `RELEVANCE_GATE_SKIP` для `NO_MATCH` коммитится.
3. **Репорт:** только `intelligence.authorized_latest_report` через `SqlAuthorizedReportRevisionReader` с проверкой digest (если `expectedReportDigest` не передан — берётся digest текущей одобренной ревизии, затем повторно сверяется); чужая ревизия → 404 до модели.
4. **Лог-структура:** `log_onboarding.get_hunt_structure` по `uploadId` либо последний redaction-подтверждённый hunt-upload клиента; неподтверждённая редакция → 422 (`CardRefused`).
5. **Sigma/Splunk-вложения:** читаются только из тенант-scoped проекции `intel.authorized_feed_items` (`raw -> sigma/splunk`) через существующий `read_query_attachments`; клиент не может передать запрос в теле. Новый `build_transpiled_aql_draft` вызывает существующие `transpile_sigma_to_aql`/`transpile_splunk_to_aql` + `static_check_aql` по closed schema из `HuntLogStructureOut`: побеждает первый `PASS`-черновик (sigma раньше splunk), иначе сохраняется первый честный `FAIL`; без вложений — явный `FAIL` «No Sigma or Splunk query is attached… No query was executed.» Никакого исполнения запроса и сетевых вызовов нет.
6. **Генерация карточки:** существующий `generate_hunt_card` (M10-04: код-локатор цитат + точная подстрока, weakest Admiralty, 4-полевый `CloudHypothesisRequest`, in-contour few-shot) теперь использует транспилированный AQL вместо placeholder M10-04. `build_minimal_aql_draft` оставлен для обратной совместимости/старого теста и в генерации больше не вызывается.
7. **Запись и provenance:** `SqlHuntCardStore.save` (definer `hunting.insert_hunt_hypothesis` + evidence, дедуп по content digest), затем сразу `record_generated_hypothesis_author` (идемпотентно; автор = вызывающий аналитик) до коммита транзакции. После решения ревьюера `HUNT_HYPOTHESIS_ACCEPTED/REJECTED` и few-shot работают как в M10-06.
8. **Модель:** маршрут использует существующий `build_hypothesis_model`; при отсутствии облачной конфигурации (`CLOUD_MODEL_ALIAS` не задан) возвращается детерминированный `InContourHypothesisModel` (0 сокетов, 0 сети). `cloud_model_adapter.py`, `vault_writer.py`, `0044`, `agents/*` не изменены.

### 1.2 Файлы

| Файл | Тип | Что |
| --- | --- | --- |
| `backend/app/modules/hunting/generation_service.py` | new | `HuntGenerateRequest`, `RelevanceGateNotApproved`, `read_report_attachments`, `generate_hunt_hypothesis` (авторизация → gate → репорт → лог-структура → вложения → few-shot → `generate_hunt_card` → `SqlHuntCardStore` → `record_generated_hypothesis_author` → view) |
| `backend/app/modules/hunting/hunt_card_generator.py` | edit (+48/−3) | `build_transpiled_aql_draft`; `generate_hunt_card` использует его вместо placeholder |
| `backend/app/interfaces/analyst_api/hunt_generation_routes.py` | new | тонкий POST-роут `/customers/{customer_id}/hunting/hypotheses/generate`, 201/200, коммит SKIP-аудита при 409 |
| `backend/app/interfaces/analyst_api/router.py` | edit (+5) | подключение нового роутера |
| `backend/tests/test_m10_demo.py` | new | 10 тестов: pure (транспиляция вложений, отсутствие вложений, генерация с egress-spy, строгость DTO, отказ до чтения БД, few-shot) + 3 DB (полный HTTP-сценарий, gate 409/404, отсутствие QRadar/сетевых импортов) |
| `apps/analyst-web/e2e/m10-demo.spec.ts` | new | 3 Playwright-сценария: профиль+онбординг; репорт→генерация→карточка→accept; few-shot→reject; SQL-артефакты |
| `contracts/analyst/openapi.json` | regen | аддитивно: +1 путь, +1 схема `HuntGenerateRequest`, 0 удалений/изменений |
| `apps/analyst-web/src/api/generated.ts` | regen | +125 строк, byte-stable после повторного `generate:api` |
| `docs/evidence/M10-runtime.md` | new | этот отчёт |

### 1.3 Аддитивность OpenAPI / `generated.ts`

Сравнение `HEAD:contracts/analyst/openapi.json` (`bcf7314`) с новым снапшотом:

- `paths_removed=[]`, `paths_added=['/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/generate']`;
- `ops_removed=[]`, `ops_changed=[]`;
- `schemas_removed=[]`, `schemas_changed=[]`, `schemas_added=['HuntGenerateRequest']`;
- git diff: `contracts/analyst/openapi.json` `178 0`, `apps/analyst-web/src/api/generated.ts` `125 0` (только добавления);
- повторный `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` → **0** (byte-stable).

### 1.4 E2E-сценарий §2 (синтетические данные)

`apps/analyst-web/e2e/m10-demo.spec.ts` (3 теста, 73 шага в evidence):

1. **Профиль:** steward в UI `/organizations` сохраняет `sector=finance`, `geo=Singapore`, `technologies=windows, exchange`, `website=https://meridian.example`; reviewer одобряет ревизию.
2. **Онбординг лога:** analyst загружает синтетический лог (`Windows Sysmon`, EVENT NAME `Process Creation`), структура содержит только `***`; canary IP/username отсутствуют в DOM и textarea очищен; reviewer подтверждает редакцию; steward предлагает поля; reviewer принимает — ревизия инвентаря создана.
3. **Репорт:** синтетические репорты A/B засеяны в `intelligence.reports/report_revisions` + `relevance.matches/match_revisions` (MATCH) + `intel.mcp_sources/feed_sources/feed_items` (raw JSONB с `sigma`/`splunk` как вложениями). `/intelligence?customer_id=…` отдаёт репорт A с summary; digest = sha256 текста.
4. **Генерация:** `POST …/hunting/hypotheses/generate {reportId, uploadId}` → 201, `PROPOSED`; повтор → 200 тот же `id`; SQL: 1 строка на (customer, report), 1 audit `HUNT_HYPOTHESIS_PROPOSED` с `actor_id=analyst`, 1 verified quote.
5. **Проверка карточки:** каждая цитата дословно входит в summary (`BODY_A` содержит `quote`, `verified=true`), Admiralty `B/3/MODERATE`, ATT&CK `T1059.001`, лог-источник `Windows Sysmon`, AQL `staticCheck=PASS`, `query` содержит `LIKE` по `CommandLine`/`Image`, mapping `DETERMINISTIC` ×2, note «No query was executed…»; в JSON и DOM нет canary username/IP/`vault://`.
6. **Очередь:** analyst видит карточку, кнопка accept disabled; reviewer принимает с заметкой, привязкой к клиенту и активу `{name: "dc-01", scope: "corp.example"}`; на странице карточки статус «Принята», заметка и привязка видны.
7. **Few-shot:** генерация по репорту B (тот же сектор/техника) → новая карточка, `statement` содержит `Precedent: <statement карточки A>`, evidence = цитата B; reviewer отклоняет с заметкой → статус «Отклонена», few-shot `None`.
8. **SQL-артефакты:** `m10-demo-generation-a.txt` → `1 | 1 | 1`; `m10-demo-final.txt` → `2 | 1 | 1 | 1 | 1 | 2 | 1 | 1 | 2` (cards=2, accepted=1, rejected=1, ACCEPT feedback с текстом=1, REJECT feedback без текста=1, author events=2, accepted audit=1, rejected audit=1, verified quotes=2).

## 2. TDD RED → GREEN

- **RED (backend):** `uv run --directory backend pytest -q tests/test_m10_demo.py` → exit **2**, `ModuleNotFoundError: No module named 'app.modules.hunting.generation_service'` (тесты написаны до кода).
- **GREEN (targeted, БД `cyberjab_test` head 0044):** `uv run --directory backend pytest -q tests/test_m10_demo.py` → exit **0**, `10 passed, 1 warning in 2.79s`.
- **GREEN (связанный набор):** `tests/test_m10_demo.py tests/test_m10_ui_contract.py tests/test_m10_hunt_card.py tests/test_m10_sigma_aql.py tests/test_m10_review.py` → exit **0**, `110 passed, 1 warning in 6.37s`.
- **GREEN (E2E spec отдельно):** `pnpm --dir apps/analyst-web exec playwright test e2e/m10-demo.spec.ts` → exit **0**, `3 passed (21.0s)`.
- **REFACTOR:** импорт-сортировка/длины строк; инварианты не менялись.

### Покрытые RED-сценарии (сейчас зелёные)

1. **Вложение Sigma → PASS AQL:** `test_attached_sigma_transpiles_to_passing_aql_with_mapping` — `CommandLine|contains` + `Image|endswith` дают `staticCheck=PASS`, mapping `(CommandLine→CommandLine, DETERMINISTIC)` и `(Image→Image, DETERMINISTIC)`, `LIKE` в запросе, «No query was executed» в note.
2. **Битое первое вложение / Splunk:** `test_selected_aql_is_the_first_passing_attachment` — берётся первый `PASS`.
3. **Нет вложений → честный FAIL:** `test_missing_attachments_yield_an_honest_failing_draft` — `FAIL`, пустой mapping, note про отсутствие вложений и неисполнение.
4. **Egress-spy 0:** `test_generate_hunt_card_uses_transpiled_aql_and_keeps_four_field_egress` — `set(captured.body) == CLOUD_REQUEST_KEYS`, `detect_forbidden(spy.sent_text()) == {}`, цитата/тело репорта/маркер не уходят в outbound, `socket_guard()` — 0 сокетов.
5. **Строгий вход:** `test_generate_request_is_strict_about_unknown_keys` — `sigma`/невалидная техника → 422 (Pydantic `extra_forbidden`/pattern).
6. **Отказ до чтения БД:** `test_generation_service_refuses_before_any_database_read` — чужой клиент→404, нет роли/`log_parser`/`agent_enabled=False`/чужой tool allowlist→403, `_BoomSession` не вызван, `spy.attempts == 0`.
7. **Few-shot:** `test_few_shot_and_missing_evidence_behaviour_are_unchanged` — `Precedent:` в statement.
8. **Полный HTTP-сценарий:** `test_http_demo_flow_generates_reviews_and_reuses_few_shot` — профиль→онбординг→лента→генерация 201/200→очередь→accept→few-shot→reject→feedback, авторы, evidence, AQL.
9. **Gate/чужая зона:** `test_http_route_reports_gate_refusal_and_denies_foreign_customer` — без одобренного профиля gate→409 (нет карточки), чужой клиент→404, `sigma`/битая техника→422.
10. **Нет сети/QRadar:** `test_aql_never_executes_and_no_qradar_client_is_imported` — в `hunting/*.py` нет `requests.`/`httpx.`/`urllib.request`/`qradar_client`; в `generation_service.py` нет `qradar`.

## 3. Гейты и exit codes (финальная вершина `d84e88a`)

| # | Команда | Exit | Наблюдаемый результат |
| --- | --- | --- | --- |
| C1 | `uv run --directory backend pytest -q tests/test_m10_demo.py` (RED) | **2** | `ModuleNotFoundError: No module named 'app.modules.hunting.generation_service'` |
| C2 | `uv run --directory backend pytest -q tests/test_m10_demo.py` (GREEN, `TEST_DATABASE_URL(_MIGRATOR)` = `cyberjab_test`) | **0** | `10 passed, 1 warning in 2.79s` |
| C3 | `uv run --directory backend pytest -q tests/test_m10_demo.py tests/test_m10_hunt_card.py tests/test_m10_sigma_aql.py tests/test_m8d_cloud_model_adapter.py tests/test_m9_egress.py` | **0** | `164 passed, 1 warning in 4.91s` (egress-spy: 0 запрещённых полей/значений, `socket_guard()` 0 сокетов) |
| C4 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **0** | prepare head `0044`; SQL-пробы 0027–0044 PASS (включая `ALL 0044 HUNT HYPOTHESIS CHECKS PASSED`); **1135 passed, 1 warning in 536.64s** (baseline 1125 на `bcf7314` + 10 новых); vitest `18 files / 85 tests passed`; Playwright **15 passed (1.9m)** (12 baseline/M10-07 + 3 M10-08); `All requested test suites passed.` |
| C5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C6 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 172 source files` |
| C7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C8 | `pnpm --dir apps/analyst-web lint && test && build` | **0** | eslint чисто; `Test Files 18 passed (18)`, `Tests 85 passed (85)`; `tsc --noEmit && vite build` ок |
| C9 | `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** / **0** | повторная генерация не меняет `generated.ts` (byte-stable) |
| C10 | `uv run --directory backend python export_openapi.py` + `git diff --ignore-cr-at-eol --exit-code -- contracts/analyst/openapi.json contracts/operator/openapi.json` | **0** / **0** | снапшот аддитивен: REMOVED=0, paths +1, schemas +1, ops_changed=0 |
| C11 | `DENYLIST_TERMS='<3 синтетических термина>' node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist backend/app/modules/hunting/generation_service.py backend/app/modules/hunting/hunt_card_generator.py backend/app/interfaces/analyst_api/hunt_generation_routes.py backend/app/interfaces/analyst_api/router.py backend/tests/test_m10_demo.py apps/analyst-web/e2e/m10-demo.spec.ts` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 12 text file(s).` (приватный `.denylist-terms` в worktree отсутствует; термины синтетические, не печатаются) |
| C12 | `rg`-эквивалент `qradar.*(post|execute|fetch)\|requests\.(post\|get)` по `backend/app/modules/hunting/*.py` | 0 совпадений | `QRADAR_MATCHES=0` (0 вызовов QRadar API) |
| C13 | `git diff --exit-code bcf7314 -- backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents` | **0** | пустой diff: 0044, облачный адаптер, VaultWriter и `agents/*` не тронуты |

### Артефакты полного прогона C4

- **Каталог:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-08\test-results\m10-08-full-gate`.
- **`summary.json`:** `verdict=PASS`, `commit_sha=d84e88a4077076372d3da91df6774285f0b737c5`, `working_tree_dirty=false`, `steps=73`, `failed_steps` пусто, `unexpected_errors=0`, `console_errors=0` (по полям summary).
- **Полный лог:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m10-08-full-gate.log`.
- **Скриншоты** (`screenshots\`): `m10-08-profile-approved.png`, `m10-08-log-upload.png`, `m10-08-log-accepted.png`, `m10-08-card-generated.png`, `m10-08-review-accepted.png`, `m10-08-card-accepted.png`, `m10-08-review-rejected.png`, `m10-08-card-rejected.png`.
- **SQL-артефакты** (`sql\`): `m10-demo-generation-a.txt` (`rows_for_report=1, author_events=1, verified_quotes=1`), `m10-demo-final.txt` (`2|1|1|1|1|2|1|1|2`).
- **API-артефакты** (`api-json\`): `m10-08-generate-a.json` (201), `m10-08-generate-a-repeat.json` (200), `m10-08-generate-b.json` (201), `m10-08-feed.json`.

### Egress / denylist / QRadar — что именно проверено

- **Egress-spy:** тесты M10-04/M10-05/M10-08 проверяют захваченный outbound: ключи ровно `{organizationName, logSourceTypes, fieldNames, techniqueId}`; `detect_forbidden(spy.sent_text()) == {}`; запрещённых полей **0**, запрещённых значений **0**; `socket_guard()` — **0** сокетов. В E2E-прогоне облачная LLM не настроена (`CLOUD_MODEL_ALIAS` не задан) → `InContourHypothesisModel`, сетевых вызовов LLM нет.
- **Denylist:** 0 hits на 12 целях (контракты, `dist`, новые/изменённые файлы) с 3 синтетическими терминами; реальный приватный список владельца в worktree отсутствует.
- **QRadar:** 0 вызовов; транспилятор и static-check чистые, запрос не исполняется; в `hunting/*.py` нет сетевых клиентов/исполнения.

## 4. Принятые допущения (рабочие, владелец спит — требуют подтверждения утром)

- **A-3:** цитаты извлекает и проверяет код (точное вхождение подстроки в текст одобренной ревизии репорта); модель цитаты не пишет и тела репорта не видит (4 allowlisted-поля).
- **A-4:** few-shot только в контуре: `CLOUD_REQUEST_KEYS`/`PROMPT_TEMPLATE`/`OUTBOUND_*` не расширены; accepted-фидбек подмешивается в внутриконтурный `compose_statement` по `(sector, techniqueId)`.
- **A-5:** генерация только при `outcome=MATCH` → `decision=GENERATE`; `UNKNOWN` → 409 `NEEDS_CONTEXT` без вызова модели; `NO_MATCH` → 409 `SKIP` с идемпотентным аудитом; сектор/география нейтральны, технологии/вендоры маппятся в `org_platforms`.
- **A-6:** `website` и `technologies` — аддитивные поля `ProfileRevision.content` (JSONB, без DDL); `website` валидируется, но в релевантности не участвует.
- **A-11:** Admiralty = минимум двух независимых кодов (`A–F`, `1–6`) → `LOW/MODERATE/HIGH`, без среднего/скоринга; по умолчанию `B` + (`2` при ≥2 цитатах, иначе `3`).
- **Новое рабочее допущение M10-08 (архитектурное, не владельца):**
  - Вложения Sigma/Splunk для HTTP-пути читаются из `intel.feed_items.raw` (тенант-scoped `intel.authorized_feed_items`) по ключам верхнего уровня `sigma`/`splunk`. Если реальный payload Threadlinqs кладёт запросы иначе (вложенно/другим ключом), нужен точечный адаптер; живой payload не проверялся.
  - HTTP-путь вызывает детерминированный транспилятор без LLM-контекста: неоднозначные поля дают детерминированный `FAIL`-черновик, `LLM_PROPOSED` через отдельный ключ аналитика в этом маршруте не подключался (M10-05 LLM-ветка покрыта тестами, но не демо-маршрутом).
  - UI-кнопка «Сгенерировать» не добавлялась (минимальный дифф): генерация вызывается аддитивным API, отображение/ревью — существующими страницами M10-07; `generated.ts` перегенерирован аддитивно.
  - `build_hypothesis_model` использует серверную конфигурацию облака (`CLOUD_MODEL_*` env); per-analyst ключ из `agents.analyst_keys` в этот маршрут не подключался (при включённом облаке потребуется отдельный GO/ревью). Для демо без ключа используется in-contour модель.

## 5. BLOCKED — живой прогон на РЕАЛЬНЫХ данных НЕ выполнен (A-10)

Живой прогон на реальных данных QRadar, Threadlinqs MCP и облачной LLM **не выполнялся**, потому что владелец ещё не предоставил:

1. реальный QRadar-лог (согласованный пример по каждому типу источника);
2. токен Threadlinqs MCP (Vault ref);
3. ключ облачной LLM (Vault ref) и выбранного провайдера/модель/endpoint;
4. утверждённые правила PII-маскировки (какие поля считать PII и подлежат маскировке до ИИ/хранения).

Что осталось непроверенным из-за этого: реальные значения полей QRadar-лога и реальный payload APT-репорта; фактическое расположение Sigma/Splunk-вложений в Threadlinqs MCP; качество/латентность/стоимость живой LLM; пригодность AQL для конкретной версии QRadar (исполнение запрещено, проверяется только static-check по инвентарю). Remote CI не запускался (push не выполнялся); `main`/`m9-integration` не изменялись; merge/deploy — только по письменным GO.

### Точные шаги и команды, как прогнать демо, когда появится доступ

1. **Секреты и конфиг (вне репозитория):** положить Threadlinqs-токен и LLM-ключ в Vault (KV v2, HTTPS, host allowlist); в окружении бэкенда задать `CLOUD_MODEL_ALIAS`, `CLOUD_MODEL_REF`, `CLOUD_MODEL_API_KEY_REF=vault://...`, `CLOUD_MODEL_ENDPOINT_REF=https://...`, `MODEL_ENDPOINT_HOST_ALLOWLIST=<host>`, `CLOUD_MODEL_ENABLED=true`, `CLOUD_MODEL_EGRESS_ENABLED=true`, `MODEL_EGRESS_KILL_SWITCH=0` (и Vault-настройки по `docs/evidence/M9-sessions-keys.md`). Проверить, что `GET /api/analyst/v1/intelligence?customer_id=<id>` отдаёт реальный репорт (Threadlinqs синхронизирован существующим M7-fetch; `intel.feed_items.report_id` заполнен, в `raw` — `sigma`/`splunk`).
2. **Профиль клиента:** в UI `/organizations` steward заполняет сектор/географию/технологии/сайт, reviewer одобряет ревизию.
3. **Онбординг реального лога:** `/onboarding` → выбрать тип источника QRadar → вставить реальный лог по EVENT NAME → upload (код маскирует PII/секреты) → reviewer подтверждает редакцию → steward предлагает поля → reviewer принимает в инвентарь. Убедиться, что сырые значения не попали в DOM/аудит.
4. **Генерация карточки:**
   ```powershell
   $body = @{ reportId = "<report_id>"; uploadId = "<upload_id>" } | ConvertTo-Json
   Invoke-RestMethod -Method Post -Headers @{ "X-Dev-User" = "analyst@cyberjab.local" } `
     -ContentType "application/json" -Body $body `
     -Uri "http://127.0.0.1:8000/api/analyst/v1/customers/<customer_id>/hunting/hypotheses/generate"
   ```
   (в prod-аутентификации — обычный analyst-токен вместо `X-Dev-User`). Ожидается `201` + `status=PROPOSED`, цитаты с `verified=true`, `aqlDraft` с `staticCheck` (`PASS` при полном совпадении полей с инвентарём), `mapping` с источником; повтор — `200` тот же `id`.
5. **Ревью:** reviewer в `/hunt-reviews` принимает/отклоняет с заметкой и привязкой к клиенту/активу; следующая генерация по тому же `(sector, techniqueId)` содержит `Precedent: …`.
6. **Проверка инвариантов на реальном прогоне:** egress-spy/audit `governance.audit_events` и `cloud_model_audit` — только 4 разрешённых поля, 0 IP/доменов/имён/тел репорта в outbound; `socket_guard` — 0 сокетов к QRadar; `scripts/denylist-scan.mjs` с реальным приватным denylist (через `DENYLIST_FILE`) → 0 hits; SQL-пробы 0027–0044 → PASS.
7. **Повторный полный гейт (без реальных данных, синтетика):**
   ```powershell
   $wt = "C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-08"
   Set-Location $wt
   $env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
   $env:TEST_DATABASE_URL = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
   ```

## 6. Rollback

- Revert docs- и implementation-коммитов `m10-08-demo`; ветка остаётся изолированной. `0044` и данные M10-01…07 не затрагиваются (маршрут и сервис аддитивны; `build_minimal_aql_draft` сохранён). Merge в `m9-integration`/`main` и deploy — только по отдельным письменным GO.
