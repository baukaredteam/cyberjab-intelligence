# M12 H-04 — независимая проверка REWORK round 2 (Verifier, round 3)

- **Вердикт:** **BLOCKED** — P0 = 0, **P1 = 1** (остаточная утечка домена при `screen_content`: domain-токен с встроенным IPv4/URL сохраняет domain-суффикс сырым в `copilot.messages.content` и `copilot.suggestions.body`), **P2 = 1** (новая несогласованность внутренних digest'ов после маскировки: `statementDigest`/`queryHash`/`staticCheckDigest` посчитаны по сырому тексту; маскированный AQL не проходит повторный `static_check_aql`). P3 = 2 задокументированных остатка (вне H-04 / H-05).
- **Проверенный HEAD:** `23817499ee26852cb18467ab21a0b48938bf2630` (`docs(M12-H-04): add CLEAN round 3 evidence (no comment changes)`), ветка `m12-04-api` = `origin/m12-04-api`.
- **Проверяемый код:** `5f928c14c9777a93351da1f929ad3df4732a60da` (`fix(M12-H-04): screen assistant and suggestions at write time`); `git diff --exit-code 5f928c1 2381749 -- '*.py'` = **0**; `git diff --exit-code 8d1ad04 5f928c1 -- '*.py'` = **0**. Поверх кода — только evidence-коммиты.
- **База:** `m12-integration @ 44276308f93d522565d699e7650a48f4b854e574`; `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`; `main`/`m12-integration` не изменялись, merge не выполнялся.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`.
- **БД:** disposable `cyberjab_test` (localhost:5432, PostgreSQL 18), runtime-роль `cyberjab_app`, владелец `cyberjab_migrator`, head `0047`; пересобрана `m3-e2e-prepare.mjs` (exit 0).
- **Дата:** 2026-12-25 UTC / 2026-12-24 Pacific.
- **Артефакты проверки (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-04-verify\` (probe-скрипты, логи; SHA-256 в §7); секретов/сырых логов/URL с паролями в evidence нет.

## 1. Дельта rework 2 и границы изменений

| Проверка | Exit | Факт |
| --- | ---: | --- |
| `git diff --name-only b46b9d9..5f928c1` | 0 | только `backend/app/modules/copilot/service.py`, `backend/tests/test_m12_api.py` |
| `git diff --numstat b46b9d9..5f928c1 -- backend/tests/test_m12_api.py` | 0 | **506 добавлено, 7 удалено**; удаления — только замена ожиданий UUID-маскировки/счётчика `screen_content` и импорта |
| `git diff --exit-code 5f928c1 2381749 -- '*.py'` / `8d1ad04 5f928c1 -- '*.py'` | **0 / 0** | evidence/CLEAN-коммиты Python-код не меняли |
| `git diff --exit-code c83e846..5f928c1 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | 0 | контракты/`generated.ts` в rework не менялись |
| `git diff --exit-code m12-integration -- backend/alembic/versions/0043_m9_agent_control.py 0044_m10_hunt_hypotheses.py 0045_harness_schema.py 0046_hunt_report_product.py 0047_copilot_schema.py` | 0 | `0043–0047` не тронуты |
| `git diff --exit-code 4427630..HEAD -- <harness/hunting/customers/memory/products/relevance + modules/copilot/{contracts,policy,intents,redaction,templates,agents,errors,retention}.py + 0047>` | 0 | замороженные файлы не менялись |
| `rg -n 'pytest\.mark\.(skip\|xfail)\|pytest\.skip\|time\.sleep' backend/tests/test_m12_api.py` | 0 | только существующий `db = pytest.mark.skipif(...)` (строка 159); новых skip/xfail/сон-обходов нет |

Новые тесты Engineer (7 добавленных DB-тестов + обновления 3 существующих) проверяют реальные БД-состояния: PII/секрет в `copilot.messages`/`copilot.suggestions`, аудит, отсутствие suggestion при секрете/unsafe, SQL-count listener на `before_cursor_execute`, гонку archive→POST через отдельный `migrator`-commit в хуке `_agent_for`, гонку archive→title через отдельные `TestClient` и event/threads. Тавтологий/ослаблений не выявлено; при этом наши независимые пробы ниже проверяют то же поведение отдельно и нашли остаточный P1-байпас (см. §5).

## 2. Независимые команды и фактические exit codes (round 3)

| # | Команда (worktree; для БД экспортированы `TEST_DATABASE_URL(_MIGRATOR)` на `cyberjab_test`) | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| R0 | `EXPECTED_HEAD=0047 node scripts/m3-e2e-prepare.mjs` | **0** | `M3 test database prepared at head 0047.` |
| R1 | `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | **`461 passed, 1 warning in 33.03s`** (ожидалось ≥461; warning StarletteDeprecationWarning) |
| R2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.24s` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies`; `Contracts: 2 kept, 0 broken.` |
| R6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 (raw rg), matches = 0** | 0 совпадений (`rg` exit 1 = нет матчей) |
| R7 | `uv run --project backend python backend/export_openapi.py` → нормализация CRLF→LF → `git diff --exit-code -- contracts/analyst/openapi.json`; `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0; 0 / 0** | export/generate exit 0, оба diff пусты |
| R8 | собственный `openapi_diff.py` (`4427630` vs `HEAD`) | **0** | `added_paths=5`, `removed_paths=0`, `changed_existing_paths=0`; `added_schemas=15`, `removed_schemas=0`, `changed_schemas=0`; `other_changed=[]` |
| R9 | `pnpm --dir apps/analyst-web lint`; `pnpm --dir apps/analyst-web build` | **0; 0** | eslint без ошибок; `tsc --noEmit && vite build`, `built in 2.23s`, только pre-existing warning chunk >500 kB |
| R10 | адаптированный прежний `verify_probes_r3.py` (447 проверок; правки только под намеренную маскировку UUID/assistant в тексте: 3 ожидания + один счётчик screen_content) | **0** | **`SUMMARY checks_passed=447 sections_failed=0`** |
| R11 | адаптированный `round2_probes_r3.py` (342 проверки; `screen_calls` теперь считает `kind='user'` отдельно, т.к. добавлен `kind='assistant'`/`suggestion`) | **0** | **`ROUND2_CHECKS=342`**: replay >500 → 200; 6-воркерная гонка → `[200×5, 201]`, 1 assistant, 1 NOTE/QUERY_DRAFT suggestion, `user` screen 1 раз; разные сессии/cid, архив — как в round 2 |
| R12 | новый `round3_probes.py` (P1-1 штатные/расширенные сценарии, secret/unsafe, digest, replay, skip keys, P2-1/P2-2/P2-3/P3-1) | **0** | **`ROUND3_CHECKS=482`**, JSON в `r3-round3-probes.log` |
| R13 | новый `round3_edge.py` (адверсариальные domain-токены + проверка внутренних digest'ов/static re-check; диагностический скрипт, печатает JSON) | **0 (скрипт завершился)** | воспроизведены **P1-1 residual** и **P2-1 new** (см. §5, `r3-edge.log`) |

## 3. Что подтверждено зелёным в round 3

- **P1-1 в штатных сценариях Reviewer'а и расширенных источниках — закрыт:**
  - `REPORT` title с PII (`Report 203.0.113.77 evil-title.example`, через пробел) → assistant и `copilot.messages.content` содержат `***`, сырья нет; title с `password: hunter2 sk-live-…` и `<script>… ignore previous instructions` → assistant = `Ответ скрыт: содержит секрет или недопустимый контент.`, 201, в БД/аудите сырья нет.
  - `HUNT_PLAN`: `requirements[].statement` (`source` с PII) и `telemetryGaps[]` с PII маскируются в `copilot.suggestions.body` (`Endpoint telemetry: synthetic-vpn c2 *** ***`, `gap *** ***`); два разных сырых IP/домена дают одинаковый маскированный body и одинаковый `contentDigest`; `contentDigest` совпадает с `suggestion_content_digest(masked targetRef/body)`.
  - **Probe A (Reviewer):** `source = synthetic-vpn c2 203.0.113.77 evil-c2.example` + `telemetryGaps[0] = exfil uses password: hunter2 sk-live-abcdef123456` → 201, **0 suggestions**, assistant содержит «не создано», в `messages/suggestions/audit/response` нет `hunter2`, `sk-live-…`, IP/домена. Unsafe `<script>alert(1)</script> ignore previous instructions` → тоже 0 suggestions, сырья нет.
  - `RUN_S7`: `REPORT_DRAFT.title` и `MEMORY_CANDIDATE.statement` с PII маскируются, обе карточки создаются, `DRAFT · 0 доставок`/`retentionDays=1826` сохранены; секрет в title REPORT_DRAFT отбрасывает только REPORT_DRAFT, безопасная MEMORY_CANDIDATE остаётся, в ответе note «не создано».
  - `HUNT_HYPOTHESIS`: `card.statement` с PII → `body.preview.statement` маскируется; ответ содержит `***`, UUID run в тексте замаскирован (`***`), статус `WAITING_HUMAN` сохранён; `targetRef.hypothesisId/runId` — настоящие UUID; секрет в card.statement → карточка не создаётся. `hunting.hunt_hypotheses.statement` с PII в `object_status` → ответ маскируется.
  - `FIELD_MAPPING`: `target_ref.logSourceType` и `body.logSourceType` с PII → `*** ***` (равны); `fields[].name` с pure-domain `c2.evil-field.example` → `***`; `uploadId/onboardingThreadId/inventoryRevisionId` настоящие UUID; сырья нет в ответе/БД/аудите.
  - `QUERY_DRAFT`: PII в query маскируется (`SELECT * FROM events WHERE Image = 'svchost' AND username=***`), сырья нет; (оговорка — см. P2-1 про `queryHash`/re-check).
  - Replay маскированного turn'а: 201 → 200, `created=[true,false]`, тот же turn/id/toolCalls/suggestion, `screen_content` при повторе не вызывается (`["user","suggestion","assistant"]` без изменений), новых строк/аудита нет.
  - JSON id-поля (`id`, `sessionId`, `messageId`, `runId`, `artifactId`, `uploadId`, `hypothesisId`, `targetId` и т.п.) не замаскированы — остаются UUID; в тексте assistant UUID маскируются (`***`) — соответствует заявленному дизайну.
- **`_SUGGESTION_SCREEN_SKIP_KEYS` (28 ключей) проверен по составу:** `artifactId, hypothesisId, hypothesisRevisionId, inventoryRevisionId, onboardingThreadId, parentArtifactId, reportId, reportRevisionId, runId, sourceArtifactId, targetId, uploadId` (UUID-ссылки); `cardDigest, digest, inventoryDigest, parentArtifactDigest, queryHash, reportDigest, sourceArtifactDigest, staticCheckDigest, statementDigest` (64-hex digest/enum); `candidateIndex, candidateKind, queue, retentionDays, schemaVersion, staticCheck, targetKind` (числа/enum'ы). Пересечение с текстовыми ключами (`statement, query, title, text, source, logSourceType, name, type, telemetryGaps, requirements, fields, disclaimer, verdict, feasibility`) пусто; вложенный dict/list рекурсивно маскируются (проверено прямой пробой). Остаточная проблема не в skip-ключах, а в самом `screen_content` (см. §5 P1-1).
- **P2-1 (N+1 `list_sessions`) закрыт:** 40 сессий (часть с сообщениями/suggestion): `GET /sessions?limit=100` — **9 SQL всего** (3 identity SELECT + 4 `set_config` + 1 список + 1 агрегатный count-запрос), из них **1** запрос с `count(*)` (агрегат по `unnest`), per-session count отсутствует; прямой сервисный вызов — **4 SQL** (2 `set_config` + список + агрегат) ≤ 6; `messageCount`/`suggestionCount` у всех возвращённых карточек сверены с фактическими `COUNT(*)` в БД.
- **P2-2 (archive race vs POST) закрыт:** детерминированная интерливинья (свой monkeypatch `_agent_for`: коммит `ARCHIVED` в отдельном соединении после проверки статуса, до записи) — для POST **без context** и **с `context=REPORT`**: оба **409 `COPILOT_SESSION_ARCHIVED`** (не 500), 0 новых messages/suggestions, 0 нового аудита, сессия остаётся `ARCHIVED`.
- **P2-3 (simplify_aql) закрыт в части формулировки/filter:** `RUN_H1` PROPOSED → текст содержит «перепроверен static-check (PASS) … без изменений», слова «упрощён» нет; при добавлении более нового `SUPERSEDED` S4-артефакта с другим query выбирается прежний `PROPOSED`; `RUN_BAD` PROPOSED FAIL → 0 suggestions, «static-check (FAIL) … не создано»; после перевода S4 в `SUPERSEDED` без PROPOSED → `errorCode=draft_missing`, «нет PROPOSED QueryDraft (S4)», 0 suggestions. Транспиляция `sigma_aql.transpile_*` по-прежнему не реализована — согласованный долг H-05 (см. §6).
- **P3-1 (archive vs PATCH title) закрыт на API-уровне:** 3/3 детерминированных прогонов (archive удерживает session advisory-lock, прочитав OPEN; title-запрос ждёт; после commit archive title получает **409 `COPILOT_SESSION_ARCHIVED`**); в БД статус `ARCHIVED`, title исходный, без новых изменений title.
- **Прежние наборы** (447 + 342) на новом HEAD зелёные (exit 0) с адаптацией только под намеренную маскировку UUID/assistant и новые вызовы `screen_content`; логика egress/0 сети/0 LLM, isolation, availableActions, append-only, 0047 и контрактов не сломана.

## 4. Независимые round-3 пробы: ключевые факты

| Секция `round3_probes.py` | Результат |
| --- | --- |
| Report title PII + assistant secret/unsafe | 201; PII маскируется в ответе/БД; secret/unsafe → безопасный fallback в ответе/БД; аудит без сырья |
| HUNT_PLAN PII nested + digest | statement `… c2 *** ***`, gap `gap *** ***`; `contentDigest` == masked body digest; два разных сырых PII → одинаковый masked body и одинаковый digest |
| Probe A secret + unsafe suggestion | 0 suggestion, 0 сырья в сообщениях/предложениях/аудите/ответе; честный текст «не создано» |
| S7 REPORT_DRAFT/MEMORY_CANDIDATE | обе карточки с masked title/statement; digest совпадает; частичное отклонение REPORT_DRAFT при секрете сохраняет безопасную MEMORY_CANDIDATE |
| HUNT_HYPOTHESIS card + hunting statement | masked preview/assistant; UUID run в тексте → `***`, JSON ID остаются UUID; секрет → 0 карточек; `object_status` по PII-строке гипотезы маскирует ответ |
| FIELD_MAPPING | logSourceType `*** ***`, pure-domain field name `***`, ID/upload/thread/inventory настоящие UUID, digest совпадает |
| QUERY_DRAFT query PII | query маскирован (`username=***`), сырья нет; digest masked body совпадает (но см. P2-1 new) |
| Replay masked turn | 200, `created=false`, тот же turn/ids/suggestions, `screen_content` не вызывается повторно, 0 новых строк/аудита |
| Skip keys | 28 ключей = только UUID/digest/числа/enum'ы; текстовых ключей нет; рекурсивная маскировка вложенных list/dict работает |
| P2-1 sessions SQL/counts | HTTP 9 SQL (3 auth + 4 set_config + список + агрегат), service 4 SQL, 1 агрегатный `count(*)`, 0 per-session count; counts == DB COUNT для всех 40+ сессий |
| P2-2 archive→POST | no context + context=REPORT: 409 `COPILOT_SESSION_ARCHIVED`, 0 rows/audit, status ARCHIVED |
| P3-1 archive→title | 3/3: archive 200, title 409, БД `ARCHIVED` + исходный title |
| P2-3 simplify | PASS/FAIL тексты честные, слово «упрощён» отсутствует; PROPOSED-only фильтр; SUPERSEDED игнорируется; S4 без PROPOSED → `draft_missing` |

## 5. Issues

### P1-1 (residual, BLOCKER) — domain-токен с встроенным IPv4/URL сохраняет domain-суффикс сырым в БД

**Где:**
- `backend/app/modules/customers/field_onboarding.py:1099-1108` — порядок `redact_text`: сначала `_IPV6.sub`/`_IPV4.sub`, затем `_DOMAIN_FREE`/`_DOMAIN_JSON`/`_DOMAIN_KV` (frozen-файл H-03).
- `backend/app/modules/customers/field_onboarding.py:274-279` — `_DOMAIN_FREE` имеет lookbehind `(?<![A-Za-z0-9_.-])`; после замены IP на `***` перед суффиксом домена остаётся `.` (`***.evil-title.example`), поэтому domain-суффикс уже не матчится.
- `backend/app/modules/copilot/redaction.py` (`screen_content` → `_mask_text`/`redact_text`) — H-04 вызывает `screen_content` в `service.py:3041` (assistant) и `service.py:225-250` (`_screen_suggestion_value`/`_screen_pending_suggestion`), но маскировка наследует этот байпас.

**Точное воспроизведение (`round3_edge.py`, exit 0 диагностического скрипта, JSON в `r3-edge.log`):**
1. `UPDATE intelligence.report_revisions SET title = 'Report 203.0.113.77.evil-title.example' WHERE id = REV_A2`; `POST /customers/{A}/copilot/sessions/{sid}/messages {"content":"статус"}` (REPORT-контекст) → **201**.
   - `assistantMessage.content` и `copilot.messages.content` (assistant): `… «Report ***.evil-title.example» …`; `raw_domain_in_response = true`, `raw_domain_in_db = true`.
2. `harness.artifacts` HUNT_PLAN `requirements[0].source = 'synthetic-vpn 203.0.113.77.evil-plan.example'`, `telemetryGaps=[]`; `POST "покажи артефакты"` на RUN_H1 → **201**, `HUNT_PLAN` suggestion создан.
   - `suggestions[0].body.plan.requirements[0].statement = 'Endpoint telemetry: synthetic-vpn ***.evil-plan.example'`; `raw_domain_in_db = true`.
3. Прямой `redaction.screen_content(..., kind='assistant')`: `'Report 203.0.113.77.evil-title.example'` → `'Report ***.evil-title.example'`; `'https://203.0.113.77.evil-site.example/path'` → `'https://***.evil-site.example/path'`; `'c2.203.0.113.77.evil-field.example'` → `'c2.***.evil-field.example'`.

**Оценка:** это тот же класс, что исходный P1-1 — сырой домен (PII) сохраняется в `copilot.messages.content` и `copilot.suggestions.body`; маскируется только IP-часть, а domain-суффикс остаётся в БД и ответе. Обычные разделённые пробелом `IP domain` маскируются корректно; байпас возникает для URL/домена с IPv4-меткой (`https://203.0.113.77.site.example`, `203.0.113.77.site.example`). Исправление требует либо изменения порядка/регулярок в frozen `field_onboarding.redact_text` (отдельный GO владельца), либо дополнительного residual-domain контроля/маскировки в H-04 `screen_content`-обвязке (`service.py`) + регресс-тестов на URL/embedded-IP домены. Verifier код не правил.

### P2-1 (new) — внутренние digest'ы/static-check suggestion'ов остаются от сырого текста после маскировки

**Где:**
- `backend/app/modules/copilot/service.py:191-223` — `_SUGGESTION_SCREEN_SKIP_KEYS` включает `queryHash`, `staticCheckDigest`, `statementDigest` (и др.), поэтому они не пересчитываются при маскировке;
- `service.py:240-269` — `_screen_pending_suggestion` маскирует только `body`/`target_ref.logSourceType`, digest'ы/поля не пересчитывает;
- `service.py:1993-2029` — `query_hash = query_digest(query)`/`static_check_digest` считаются до маскировки; `service.py:2254` — `statementDigest=canonical_digest({"statement": statement})` до маскировки; `service.py:2417` — `previewDigest` до маскировки; затем `_create_suggestion` (`:2617`, `:3071`) сохраняет body как есть.

**Факты (`round3_edge.py`):**
- `MEMORY_CANDIDATE`: `statement = "Memory 203.0.113.84 evil-memory.example"` → сохранён `statement = "Memory *** ***"`, но `statementDigest = 2cebce5d…` ≠ `canonical_digest({"statement":"Memory *** ***"}) = 505f7233…` (`matches_masked=false`).
- `QUERY_DRAFT`: raw query `SELECT * FROM events WHERE Image = 'svchost' AND username = '203.0.113.87 evil-query.example'` → masked query `SELECT * FROM events WHERE Image = 'svchost' AND username=***`; `queryHash = 9e4409…` ≠ `sha256(masked_query) = 9f7360…`; повторный `aql_static_check.static_check_aql(masked_query, closed_schema)` → **FAIL** `a literal is required`, при этом в карточке `staticCheck="PASS"` и старый `staticCheckDigest` от сырого query. Аналогично `previewDigest` в FIELD_MAPPING считается до маскировки (`service.py:2417`) по коду.

**Оценка:** сырой PII/секрет в этих digest'ах не лежит (64-hex), но карточка после write-time маскировки становится внутренне несогласованной; для QUERY_DRAFT она не пройдёт static-check при H-05 Apply и не соответствует заявленному `staticCheck="PASS"`. Нужно либо пересчитывать `queryHash`/`staticCheckDigest`/`statementDigest`/`previewDigest` по masked-тексту и повторно валидировать masked query, либо отклонять suggestion, если маскировка меняет hash-bound поля (по аналогии с секретом). Добавить регресс-тесты.

## 6. Задокументированные остатки (не новые, вне H-04 / H-05)

- **P2-3 (долг H-05):** `simplify_aql` не выполняет `sigma_aql.transpile_sigma_to_aql`/`transpile_splunk_to_aql`, а перепроверяет существующий PROPOSED `QueryDraft`; формулировка и фильтр `status='PROPOSED'` исправлены (см. §3), сырой AQL не исполняется. Согласованный Reviewer долг перед H-05.
- **P3-1 (остаток):** DB-level `copilot.update_session` в `0047_copilot_schema.py:754-761` по-прежнему меняет `p_title` у ARCHIVED при прямом вызове definer'а без advisory-lock; HTTP API-путь закрыт `_lock_session` (`service.py:703-708`) и 409 (проверено 3/3). Требует отдельного тикета/изменения 0047, если прямой вызов definer'а считается угрозой.
- **P3-2 (остаток):** повторные turn'ы создают дубли `PROPOSED`-предложений на тот же артефакт (нет дедупликации/`SUPERSEDED`); по решению Reviewer/Engineer — зона H-05; в round 3 не перепроверялось.

## 7. Что не проверялось / вне scope H-04

- H-05 (`apply`/`discard`, Apply-матрица, CAS, self-review 403, target-адаптеры) — эндпоинтов в H-04 нет; в частности, как H-05 применит masked QUERY_DRAFT/inner digests — не проверялось (выявлен риск в P2-1).
- H-06 UI/Vitest/Playwright E2E; H-07 purge CLI; H-08 полный runtime gate `scripts/test.ps1 -DbTests -E2E` — не запускались.
- Живые внешние QRadar/SIEM-execute, Threadlinqs, LLM/Vault, реальные PII-правила — **P-4 BLOCKED**; egress-спай прежних наборов 0, LLM-вызовов 0 (без изменений в этой дельте).
- Remote CI, merge/push в `main`/`m12-integration`, deploy — не выполнялись; push только `origin m12-04-api` с этим evidence.
- Не проверялись отдельно: legacy-ветка `draft_field_mapping` для обычного onboarding upload, production timezone/SSL.

## 8. Артефакты проверки (вне репозитория)

`C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-04-verify\`:

- `round3_probes.py` — SHA-256 `17438A6DD4E26604832D1B97C6FA09CD27A75CBFEE3CCF48A2B64BF8D8B41CE5` (482 checks, exit 0)
- `round3_edge.py` — SHA-256 `DD36CA8E8706F7FBC05493C584D6CF759154BD9513575321D2B578BFD43428F8` (P1-1 residual / P2-1, exit 0 diagnostic)
- `verify_probes_r3.py` — SHA-256 `CD95978E6CA51CA2F1D61CB86A9FB6E7676388E2ABC35E276A9FA65E8408D78B` (447 checks, exit 0)
- `round2_probes_r3.py` — SHA-256 `B7834322B8962D7C2C252888615F1AC2EA414573F23A3A45599F3F18C88AFB18` (342 checks, exit 0)
- `r3-pytest-g1.log` — SHA-256 `4542BF48560477D8CBF84D306063643F8E13DE788A3290BF4055967F024508E5` (`461 passed`)
- `r3-pytest-g2.log` — SHA-256 `04C2776BF759CB77ED2D5FC7309C6BC38DB81682FCA66FDE86BCB1B3B73377E4` (`23 passed`)
- `r3-round3-probes.log` — SHA-256 `8BF3D657E421268A55D98B5D5CE57CCF39A85213433DB1FF9A1D4E81E53527EA`
- `r3-edge.log` — SHA-256 `74924E9B46CA902E1ED45626D95603FCBAF5E5D70C2BB4F37A3468AC00400F68`
- `r3-probes-old-adapted.log` — SHA-256 `0B7E0D03457280CB1FA32ADAD97D710C5C3DAADCA3E9438CD5015B621464CA73`
- `r3-round2-adapted.log` — SHA-256 `48838DEA2D8558BAC15D165B83A62282871E0506E170354119C93B60ACE714D1`
- прочие логи: `r3-prepare.log`, `r3-ruff.log`, `r3-mypy.log`, `r3-lint-imports.log`, `r3-network-tokens-rg.log`, `r3-export-openapi.log`, `r3-generate-api.log`, `r3-openapi-additive.json`, `r3-web-lint.log`, `r3-web-build.log`

## 9. Итог

Основные исправления round 2 работают: 461 pytest, 23 контрактных, 447 + 342 адаптированных и 482 новых проверки — exit 0; P2-1 N+1, P2-2 archive/POST, P2-3 формулировка/filter, P3-1 API-гонка и штатный P1-1 (PII/секреты/unsafe в заявленных сценариях) подтверждены. Но **H-04 нельзя принимать как READY**: остаётся **P1-1 residual** — raw domain-суффикс сохраняется в БД/ответе для URL/доменов с встроенным IPv4 (`203.0.113.77.evil-title.example`), и **P2-1** — внутренние digest'ы/static-check masked suggestion'ов остаются от сырого текста. Код не правился; evidence-коммит только добавляет этот отчёт и пушится в `origin/m12-04-api`.
