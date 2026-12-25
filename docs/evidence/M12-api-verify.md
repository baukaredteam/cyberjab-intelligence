# M12 H-04 — независимая проверка API-слоя Copilot (Verifier)

- **Вердикт:** **BLOCKED** — P0 = 0, P1 = 0, **P2 = 1** (нарушена идемпотентность `clientMessageId`: дубли assistant-сообщений и suggestions при конкурентном повторе и в сессии >500 сообщений), P3 = 1 advisory.
- **Проверенный HEAD:** `4fb166aadf303b23fb705402f9daebb76c00b097` (`refactor(M12-H-04): strip narration comments (CLEAN)`), ветка `m12-04-api` = `origin/m12-04-api`.
- **База:** `m12-integration @ 44276308f93d522565d699e7650a48f4b854e574`; `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`; `main`/`m12-integration` не изменялись, merge не выполнялся.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`.
- **БД:** disposable `cyberjab_test` (localhost:5432, PostgreSQL 18), runtime-роль `cyberjab_app`, владелец `cyberjab_migrator`, head `0047`; пересобрана `m3-e2e-prepare.mjs` (exit 0, `M3 test database prepared at head 0047.`).
- **Дата:** 2026-12-25 UTC / 2026-12-24 Pacific.
- **Артефакты проверки (вне репозитория):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-04-verify\` (probe-скрипты, логи; SHA-256 в §6). Секретов/сырых логов/URL с паролями в evidence нет.

## 1. Независимо перезапущенные команды и фактические exit codes

| # | Команда (worktree, Windows PowerShell; для БД экспортированы `TEST_DATABASE_URL(_MIGRATOR)` на `cyberjab_test`) | Exit | Ключевой вывод |
| --- | --- | --- | --- |
| V0 | `EXPECTED_HEAD=0047 node scripts/m3-e2e-prepare.mjs` | **0** | миграции down/up до `0047 (head)`, seed/fixtures/relevance; `M3 test database prepared at head 0047.` |
| V1 | `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | `450 passed, 1 warning in 20.87s` (warning: StarletteDeprecationWarning) |
| V2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 7.08s` |
| V3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| V4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| V5 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies`, `Contracts: 2 kept, 0 broken.` |
| V6 | `uv run --project backend python backend/export_openapi.py` → нормализация CRLF→LF → `git diff --exit-code -- contracts/analyst/openapi.json` | **0 / 0** | export перезаписал файл (CRLF), после нормализации LF diff с `HEAD` пуст |
| V7 | собственный `openapi_diff.py` (JSON `4427630` vs `HEAD`) | **0** | `base_paths=114`, `head_paths=119`, **`added_paths=5`**, `removed_paths=0`, `changed_existing_paths=0`; **`added_schemas=15`**, `removed_schemas=0`, `changed_schemas=0`; `other_changed=[]` |
| V8 | `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0** | `openapi-typescript 7.13.0`, diff пуст (байт-стабилен) |
| V9 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 (raw rg), matches = 0** | 0 совпадений (для `rg` exit 1 = «нет матчей»); сетевых/LLM-токенов в коде H-04 нет |
| V10 | `git diff --exit-code 4427630..HEAD -- backend/app/modules/harness backend/app/modules/hunting backend/app/modules/customers/field_onboarding.py backend/app/modules/memory backend/app/modules/products backend/app/modules/relevance backend/app/modules/copilot/{contracts,policy,intents,redaction,templates,agents,errors,retention}.py backend/alembic/versions/0047_copilot_schema.py` | **0** | пустой diff; замороженные файлы не изменены |
| V11 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без ошибок |
| V12 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; `built in 363ms`; только pre-existing warning о chunk >500 kB |
| V13 | собственный `verify_probes.py` (ASGI TestClient + реальный Postgres под `cyberjab_app`; свои фикстуры/cleanup) | **0** | **`checks_passed=447`, `sections_failed=0`** (13 секций, см. §2) |
| V14 | собственный `edge_probes.py` (диагностический скрипт пограничных случаев; печатает JSON и всегда exit 0) | **0 (скрипт завершился)** | воспроизведён **P2-1** (см. §4); JSON в `edge-probes.log` |

OpenAPI additive (V7) добавленные пути: `/agents`, `/relevance/{report_id}/{report_revision_id}/explain`, `/sessions`, `/sessions/{session_id}`, `/sessions/{session_id}/messages`. Добавленные схемы: `CopilotAgentListOut`, `CopilotAgentOut`, `CopilotContextRef`, `CopilotMessageIn`, `CopilotMessageListOut`, `CopilotMessageOut`, `CopilotRelevanceExplainOut`, `CopilotRelevanceFactorOut`, `CopilotSessionCreateIn`, `CopilotSessionListOut`, `CopilotSessionOut`, `CopilotSessionPatchIn`, `CopilotSuggestionOut`, `CopilotToolCallOut`, `CopilotTurnOut`. Существующие пути/схемы не изменены.

## 2. Независимые HTTP/DB-пробы (`verify_probes.py`, 447 проверок, exit 0)

Все запросы — через ASGI (`TestClient(create_app(...))`), реальный Postgres под runtime-ролью `cyberjab_app` (не migrator). Мигратор использовался только для собственных фикстур/cleanup и проверки строк. Собственные UUID и cleanup; 2 тенанта, 9 пользователей (ANALYST/REVIEWER/CUSTOMER_STEWARD/SECURITY_ADMIN/roleless/dual-role/tenant B).

| Секция | Что проверено фактически |
| --- | --- |
| 1. Agents | `GET /agents` → ровно `["copilot","hypothesis_generator","field_onboarding"]`: `copilot` первым BUILTIN/role=copilot/enabled/chatCapable; APPROVED+enabled из 4 ролей; отсутствуют `log_parser`, `intel_ingest_triager`, disabled `field_mapper`, PROPOSED `hunt_planner`; roleless → 403 `COPILOT_ROLE_DENIED` (ErrorEnvelope); чужой клиент → 404 `COPILOT_SESSION_NOT_FOUND` + `CUSTOMER_ACCESS_DENIED` в аудите; STEWARD/SECURITY_ADMIN получают 200 |
| 2. Sessions CRUD / isolation / audit | `POST /sessions` 201 (`CLIENT`, `digest=None`, `retentionDays=180`, `expiresAt` = +180 календарных дней, counts 0, audit `COPILOT_SESSION_CREATED` только {contextKind,contextDigest,agentKey}); список только свои; REVIEWER/ANALYST_A2 той же тенанты не видят/не читают/не патчат/не пишут → 404 `COPILOT_SESSION_NOT_FOUND`; чужой клиент → 404 без утечки id + `CUSTOMER_ACCESS_DENIED`; `PATCH` title/context (audit `COPILOT_CONTEXT_CHANGED`), фильтры `status/q/limit/offset` (literal `%` экранируется); invalid PATCH → 422 `VALIDATION`; archive 200 + `COPILOT_SESSION_ARCHIVED`, POST message/context в archived → 409 `COPILOT_SESSION_ARCHIVED`, повторный archive 200 (idempotent); `PATCH title` на archived — наблюдение P3-1 |
| 3. Context / report pairs | `REPORT`: report без relevance match → 404 `COPILOT_CONTEXT_NOT_FOUND`; revision не принадлежит report → 422 `COPILOT_INVALID_CONTEXT`; digest mismatch на create → 404 `COPILOT_CONTEXT_NOT_FOUND`; Pydantic-невалидный context (missing digest, non-canonical digest, extra field) → 422 `VALIDATION`, **0 новых session rows**; PATCH stale old revision / wrong digest → 409 `COPILOT_STALE_CONTEXT`, контекст сессии не меняется; PATCH wrong revision-report → 422; PATCH report без match → 404; `GET /relevance/{report}/{revision}/explain` 200 (MATCH, factors, PROFILE_EVALUATION), несанкционированная пара/old revision → 404, tenant B своя пара → 200; CLIENT/HARNESS_RUN/HUNT_HYPOTHESIS/FIELD_ONBOARDING contexts проверены в секциях 4–6 |
| 4a. Explain / snapshot / UNKNOWN | Turn с `context=REPORT`: 201, user seq 1/assistant seq 2, `agentKey=copilot`, definition null, оба `contextRef` — снимок REPORT с digest; toolCalls ровно `explain_relevance` READ ALLOW (только разрешённые ключи); 0 suggestions; egress 0; после `PATCH` в CLIENT старые сообщения сохраняют REPORT-снимок; UNKNOWN turn: 201, toolCalls `[]`, suggestions `[]`, честный отказ «Не понял запрос», seq 3/4 строго растут, DB `tool_calls=[]`; audit `COPILOT_MESSAGE_APPENDED` (4 шт. на 4 сообщения) без content; доменные таблицы не изменились |
| 4b. Recommend fields | Turn `T1059.001` → tool `recommend_fields` READ ALLOW; текст содержит `CommandLine`, `Image`, `username`, `synthetic-vpn`, id approved inventory; **не содержит** `UNPROVED_FIELD_CANARY`/`unapproved-log-source-CANARY`/id unapproved revision; 0 suggestions; без техники на CLIENT → 0 tool-call + честный «Не хватает контекста»; egress 0 |
| 4c. Simplify AQL | RUN_H1: tool `simplify_aql` PROPOSE ALLOW; `aql_static_check.static_check_aql` вызван 1 раз; suggestion `QUERY_DRAFT` PROPOSED, `staticCheck=PASS`, query совпадает, targetRef привязан к approved inventory; RUN_BAD: static-check FAIL → та же 1 проверка, **suggestion не создан**, tool ALLOW с честным FAIL-текстом, `errorCode=None`; harness.artifacts/runs не меняются; egress 0; AQL не исполняется |
| 4d. Generate hypothesis + egress | `CLOUD_REQUEST_KEYS` ровно 4 (`organizationName`, `logSourceTypes`, `fieldNames`, `techniqueId`); spy на `harness.run_service.create_run`: вызван 1 раз с `triggerKind=REPORT_REVISION`, triggerRef ровно 3 поля `{reportId, reportRevisionId, reportDigest}`; существующий RUN_H1 → карточка `HUNT_HYPOTHESIS` (runId, report pin, hypothesisId=`HYP_A`, hypothesisRevisionId, preview T1059.001/admiralty B/2, actions APPLY+DISCARD); повтор не создаёт новый run (count 1), 0 model calls, 0 sockets; новый run для tenant B: 1 run на два вызова, повторный вызов с тем же pin возвращает тот же run, 0 model calls/sockets |
| 4e. Role policy | REVIEWER на `generate_hypothesis` → HTTP 201 (turn состоялся), toolCall DENY/role_denied, suggestions [], новый run не создан, audit `COPILOT_TOOL_DECISION` с verdict=DENY/reason=role_denied и без content; ANALYST на `draft_field_mapping` → DENY/role_denied, 0 suggestions; ROLELESS `POST /sessions` → 403 `COPILOT_ROLE_DENIED` |
| 5. Harness object status / surface | RUN_H1 «статус» → `object_status` + `surface_run_artifact` ALLOW; HUNT_PLAN card (feasibility GO, actions APPLY+DISCARD); RUN_S7 → REPORT_DRAFT card (`disclaimer="DRAFT · 0 доставок"`, sectionCount 1, coverage TP=1) + MEMORY_CANDIDATE card (CLAIM, retentionDays 1826); для ANALYST actions обеих карточек `["DISCARD"]` (серверная роль); HUNT_HYPOTHESIS status → object_status видит HYP_A/PROPOSED; REPORT status → title/latest; FIELD_ONBOARDING status → upload count; доменные таблицы не меняются; egress 0 |
| 6. Draft field mapping / note | STEWARD на FIELD_ONBOARDING THREAD_A → `draft_field_mapping` ALLOW; FIELD_MAPPING card с uploadId/inventoryRevisionId/threadId, поля eventName/srcip/srcuser/action, `example="***"`, PII-флаги; сырые значения payload/audit не попадают; onboarding-таблицы не меняются. Неподтверждённый hunt upload → `errorCode=redaction_not_confirmed`, 0 suggestions. Definition-агент `field_onboarding` со STEWARD → ALLOW, в assistant `agentKey/definitionId/definitionVersion` и атрибуция. `draft_note` → NOTE card, PII замаскированы, toolCalls/audit без сырого текста; actions APPLY+DISCARD; egress 0 |
| 7. Content gate / sequential idempotency / append-only | Обычный повтор `clientMessageId` в короткой сессии → 200, те же id/content, 0 новых строк/аудита; `seq` растёт 1..4; секрет/unsafe/too-long (включая context override) → 422 (`COPILOT_SECRET_REJECTED`, `COPILOT_UNSAFE_CONTENT`, `VALIDATION`/`COPILOT_MESSAGE_TOO_LONG`), **0 новых copilot rows, 0 audit, context не изменён**, canary нигде не сохранены; runtime-роль `cyberjab_app` не может напрямую UPDATE/DELETE `copilot.messages` (privilege/append-only отказ), сообщения целы |
| 8. H-03 constraints / owner | `screen_content` вызван ровно 1 раз на входе turn и 0 раз при чтении сохранённых сообщений (и 1 раз на отклонённом входе); `CopilotContextRef(kind="CLIENT").digest is None`, CLIENT context в API/БД без digest; `userId` в теле POST /sessions → 422 (identity только серверная); `available_actions`/`_suggestion_out`: is_owner=True для ANALYST → APPLY+DISCARD, is_owner=False → `[]`; REVIEWER на HUNT_PLAN → только DISCARD; ANALYST на HUNT_PLAN → APPLY+DISCARD; исходник service.py передаёт `identity.user_id` в definer-проекции и `is_owner=is_owner` в `available_actions`, не импортирует сеть/model adapter |
| 9. Agent metadata / errors / pagination | ANALYST с `agentKey=hypothesis_generator` на REPORT → 201, ALLOW, assistant `agentKey=hypothesis_generator`, `agentDefinitionId=DEF_HG`, version=1, атрибуция «Verify Generator · hypothesis_generator»; `log_parser`/`field_mapper`(disabled)/`hunt_planner`(PROPOSED)/`intel_ingest_triager`/unknown → 404 `COPILOT_AGENT_NOT_AVAILABLE`, 0 новых сообщений; `attachments` → 422 `VALIDATION`; `afterSeq=1` возвращает seq 2; query params invalid (`status`, `limit=0/101`) → 422; `/suggestions/{id}/apply` в H-04 отсутствует (404) |

Ключевые egress-инварианты: вокруг всех turn'ов (explain, recommend, simplify PASS/FAIL, generate, object_status/surface, draft_field_mapping, draft_note, UNKNOWN) стоял собственный spy, блокирующий `socket.connect/connect_ex/create_connection/getaddrinfo/gethostbyname` и `complete_hypothesis` (`InContourHypothesisModel`, `CloudModelAdapter`, `KilledHypothesisModel`) / `MockModelPort.complete`; **ни одного socket attempt и ни одного model call** (включая `generate_hypothesis`; там вызывается только существующий `create_run`, без сети). Отдельно подтверждено, что `create_run` получает ровно 3-полевой trigger pin и не расширяет 4-полевой `CLOUD_REQUEST_KEYS`.

## 3. Соответствие ограничениям H-04 / H-03

- `availableActions` всегда считается сервером с явным `is_owner` (не default): `service.py:743-751`, `:790-807`, `:2935-2936`; прямой вызов `_suggestion_out(..., is_owner=False)` даёт `[]`.
- `screen_content` — только на входе: `service.py:2648`; чтение через `_message_out` не пере-скрининит; счётчик вызовов подтвердил 1/0.
- `CLIENT` не несёт digest и id-колонок: `contracts.py:180-185`, API/БД проверены.
- Definer-проекции получают `identity.user_id` (не пользовательский ввод): `service.py:222-223`, `:259-266`, `:270-277`, `:677-685`, `:703-710`; `userId` в теле отклоняется Pydantic.
- Замороженные файлы H-03/H-01 (`contracts,policy,intents,redaction,templates,agents,errors,retention`, `0047`, `harness/*`, `hunting/*`, `customers/field_onboarding.py`, `memory/*`, `products/*`, `relevance/*`) — `git diff --exit-code 4427630..HEAD` = 0 (V10).
- `tool_calls`/audit: только `tool,toolClass,verdict,argsDigest,resultDigest,durationMs,errorCode`; сырых args/results/content в ответах, БД и `audit_events` нет (проверено whitelisted keys и поиском canary).

## 4. Issues

### P2-1 — BLOCKER: `clientMessageId` не идемпотентен при конкурентном повторе и после 500 сообщений (дубли assistant и suggestions)

**Файлы/строки:**
- `backend/app/modules/copilot/service.py:79` (`MAX_MESSAGE_ROWS = 500`)
- `backend/app/modules/copilot/service.py:665-691` (`_message_rows`: `LIMIT :limit`, `limit=MAX_MESSAGE_ROWS`)
- `backend/app/modules/copilot/service.py:848-883` (`_existing_turn` ищет cid только в первых 500 сообщениях)
- `backend/app/modules/copilot/service.py:2586-2607` (`post_message`: pre-check `_existing_turn` до блокировки/записи)
- `backend/app/modules/copilot/service.py:2390-2435` (`_append_message` возвращает строку без признака «создано/уже было»)
- `backend/app/modules/copilot/service.py:2650-2664`, `:2830-2844`, `:2952-2960` (после user append всегда создаётся assistant и возвращается `created=True`)
- `backend/alembic/versions/0047_copilot_schema.py:891-901` (`append_message` при найденном `client_message_id` возвращает существующую строку и при этом не даёт сервису отличить повтор)

**Воспроизведение 1 (последовательно, >500 сообщений; `edge_probes.py`, exit 0 только как диагностического скрипта; результат в `edge-probes.log`):**
1. Создать сессию; отправить 250 обычных turn'ов через `POST /api/analyst/v1/customers/{A}/copilot/sessions/{id}/messages` (каждый добавляет 2 сообщения) → в БД 500 сообщений (`seq 1..500`).
2. Отправить сообщение с `clientMessageId = X` → **201**, `userMessage.seq=501`, `assistantMessage.seq=502`, user id `…` (сохранён с cid X).
3. Повторить тот же запрос с тем же `clientMessageId = X` → ожидается **200** с тем же turn без новых строк; фактически **201**, `userMessage.seq=501` (тот же id), `assistantMessage.seq=503` (**новый id**); `copilot.messages`: 502 → **503** строки. User-строка с cid одна, но появился **второй assistant**.

**Воспроизведение 2 (конкурентно, свежая сессия; два параллельных `POST .../messages` с одинаковым `clientMessageId` через TestClient/ASGI и реальный Postgres):**
- 5 из 6 попыток: оба запроса вернули **201** (ожидалось 200 + 201), в сессии 3 сообщения: user seq 1, assistant seq 2 и **дубль assistant seq 3** (вместо 2 сообщений).
- Для PROPOSE-интента (`заметка: конкурентная заметка`) 3 из 3 попыток: оба **201**, 2 assistant-сообщения и **2 строки `copilot.suggestions`** (`NOTE`, `PROPOSED`) на один `clientMessageId` (ожидалась одна карточка/один turn).

**Причина (root cause):** `post_message` проверяет повтор через `_existing_turn` вне блокировки и только по первым 500 строкам; затем `copilot.append_message` под блокировкой сессии сам находит дубликат `client_message_id`, но просто возвращает существующую user-строку, не сообщая сервису, что вставка не произошла. Сервис продолжает выполнение turn'а и создаёт новый assistant/audit/suggestions, возвращая `created=True` → HTTP 201. В гонке оба запроса успевают пройти pre-check до коммита первого.

**Что нужно (не исправлялось Verifier):** получать признак «строка уже существовала» из append/definer (или лочить/проверять cid после получения session lock до создания turn'а) и при повторе возвращать существующий turn без новой assistant-строки/предложений/аудита; искать дубликат по `client_message_id` без лимита 500 (или использовать `afterSeq`/прямой запрос по cid); добавить регрессии: (a) повтор после >500 сообщений, (b) два параллельных запроса с одинаковым cid для UNKNOWN и PROPOSE-интента.

### P3-1 — advisory: `PATCH title` на архивированной сессии возвращает 200 и меняет title

- **Файлы/строки:** `backend/app/modules/copilot/service.py:560-607` (проверка `previous_status != "OPEN"` только для `context`, строки 572-574; ветка `title` 576-588), `backend/alembic/versions/0047_copilot_schema.py:754-761` (`update_session` меняет title без проверки `status`), `:775-778` (архив проверяется только для context).
- **Факт:** `POST /sessions` → `PATCH {"status":"ARCHIVED"}` → 200 `ARCHIVED`; затем `PATCH {"title":"Archived Rename"}` → **200**, title изменён (`edge`-наблюдение в секции 2, log `probes-full.log`: `[OBSERVATION] PATCH title on archived session -> 200 ... "title":"Archived Rename"`). `POST message` и `PATCH context` на archived корректно дают 409 `COPILOT_SESSION_ARCHIVED`.
- **Оценка:** H-01 §7.2/тикет требуют 409 для POST message и «смена контекста только OPEN»; прямого запрета на переименование archived нет. Поэтому не блокер: если archived-сессия должна быть полностью неизменяемой, нужно добавить проверку/409; иначе поправить формулировку в `docs/evidence/M12-api.md:55` («PATCH только OPEN, archived → 409» неверно для title).

## 5. Что не проверялось / вне scope H-04

- H-05 (`POST /suggestions/{id}/apply|discard`, матрица Apply, CAS, self-review 403 + `COPILOT_APPLY_DENIED`, target-адаптеры) — в H-04 эндпоинтов нет (проверено: `POST .../suggestions/{id}/apply` → 404); отдельная проверка self-review относится к H-05.
- H-06 UI/Vitest/Playwright E2E, H-07 purge CLI, H-08 полный runtime gate (`scripts/test.ps1 -DbTests -E2E`) — не запускались (вне scope H-04).
- Живые внешние контуры QRadar/SIEM-execute, Threadlinqs, LLM/Vault, реальные PII-правила — **P-4 BLOCKED** (в H-04 не входят; сеть/LLM из чата не вызываются, egress-spy 0).
- Remote CI, push/merge в `main`/`m12-integration`, deploy — не выполнялись; разрешён только push `origin m12-04-api` с этим evidence.
- Не проверялись отдельно: legacy-ветка `draft_field_mapping` для обычного (не hunt-log) onboarding upload (fallback в `service.py:2169-2221`) и production-конфигурация с реальным DB timezone/SSL; в probe проверены hunt-log upload (подтверждённый и неподтверждённый) и обычный Postgres local.

## 6. Артефакты проверки (вне репозитория)

`C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-04-verify\`:

- `verify_probes.py` — SHA-256 `D73CF66A11BE1F69F8569FF657D59E6C7523163824D7400187BAB00AF91B6119`
- `edge_probes.py` — SHA-256 `C35B519C5EEEF8836E4DDD23B3885C4C418BC87470B6A03C0A2D61A83E05AE41`
- `probes-full.log` — SHA-256 `FBEF5E4E0B8C725A683B48F9D00089214FEF2703E2CF9368B4693807CBDCFB8B` (exit 0, 447 checks)
- `edge-probes.log` — SHA-256 `0C98DBC394F2DBADCADD40EDE44E90C78E17DBE77ED4A583A6D9B87A50234935` (P2-1 JSON)
- логи гейтов: `ruff.log`, `mypy.log`, `lint-imports.log`, `pytest-g1.log`, `pytest-g2.log`, `prepare.log`, `web-lint.log`, `web-build.log`, `openapi-additive.json`

## 7. Итог

Все обязательные статические гейты, OpenAPI additive/`generated.ts` byte-stability, регрессия, 447 независимых HTTP/DB/egress проверок — **зелёные** (exit 0). H-04 **не готов к merge** из-за **P2-1** (`clientMessageId` дублирует assistant/suggestions при конкурентном повторе и после 500 сообщений); исправление — только Engineer, затем re-verify.
