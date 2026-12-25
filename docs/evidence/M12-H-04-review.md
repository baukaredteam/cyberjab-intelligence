# M12 H-04 — двухосевое ревью (`/code-review` + `/interrogate`)

- **Вердикт: BLOCK** — **P0 = 0, P1 = 1, P2 = 3, P3 = 2**, плюс оценка 4 вынесенных долгов (все — advisory, не блокеры).
- **Проверяемый HEAD:** `e793cb9a9117da19df78fbdb5fad5f971bfdab35` (`m12-04-api` = `origin/m12-04-api`); production-код = `956902c` (`git diff --exit-code 956902c e793cb9 -- '*.py'` → **0**; 3 evidence-коммита поверх — только `docs/evidence/*.md`).
- **База диффа:** `m12-integration @ 44276308f93d522565d699e7650a48f4b854e574`; `main = origin/main = f0d87f3df21ad7b9926101d1c778780e7b66cc67` — не изменялись; merge не выполнялся.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04` (код не правился; этот отчёт — единственный добавленный файл).
- **Дата:** 2026-12-25 (UTC) / 2026-12-24 (Pacific).
- **БД проб:** disposable `cyberjab_test` (localhost:5432, PostgreSQL 18), head `0047`, runtime-роль `cyberjab_app`; пересобрана `m3-e2e-prepare.mjs` (exit 0).
- **Артефакты проб (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\review-h04\` (`probe_h04.py`, `probe_h04.json`, `openapi_diff.py`, логи).

## 1. Что проверялось (кумулятивный дифф `4427630..e793cb9`)

Изменены только: `backend/app/modules/copilot/service.py` (новый, 3025 строк), `backend/app/interfaces/analyst_api/copilot_routes.py` (новый, 228), `backend/app/interfaces/analyst_api/router.py` (+2 строки include), `backend/tests/test_m12_api.py` (новый), `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, `docs/evidence/M12-api*.md`. Замороженные `harness/*`, `hunting/*`, `customers/*`, `memory/*`, `products/*`, `relevance/*`, `agents/*`, `core/*`, `integrations/model_port/*`, `modules/copilot/{contracts,policy,intents,redaction,templates,agents,errors,retention}.py`, `0043–0047` — diff пуст (см. §4).

## 2. Issues

### P1 (блокер) — 1

#### P1-1 — Write-time `screen_content` не применяется к `assistant.content` и к `body`/`target_ref` suggestion'ов: сырые PII и секретоподобные строки сохраняются в `copilot.messages` и `copilot.suggestions`

**Где:**
- `backend/app/modules/copilot/service.py:2691` — `screen_content(..., kind="user")` вызывается **только** для пользовательского ввода; повторно для kind=`assistant`/`suggestion` `screen_content` в `service.py` не вызывается нигде (grep: только строки 2691 и `assert_safe_content` 2870).
- `service.py:2868-2887` — `answer` только усекается (`_normalize_assistant_text`) и проверяется `assert_safe_content(answer)` (анти-инъекции/HTML), без `redact_text` и без отказа на секреты → `_append_message(role="assistant", content=answer)` сохраняет сырой текст.
- `service.py:2889-2898` → `_create_suggestion` (`service.py:2477-2529`) — тело только валидируется Pydantic-моделями (`validate_target_ref`/`validate_body`) и подписывается digest'ом; ни `redact_text`, ни `contains_secret`/`screen_content(kind="suggestion")` не вызываются.
- Источники неэкранированного текста, попадающего в `answer`/`body`: `service.py:1386` (`view.statement[:300]` гипотезы), `service.py:1443` (`latest['title']` отчёта), `service.py:1636` (`card["statement"]`), `service.py:2004` (HUNT_PLAN `requirements[].statement = f"{dataComponent}: {source}"`), `service.py:2054` (REPORT_DRAFT `title`), `service.py:2097-2113` (MEMORY_CANDIDATE `statement`), `service.py:1882-1890` (QUERY_DRAFT `query`).

**Что требует контракт:** §0 п.7 тикетов («На записи: … секреты → 422 `COPILOT_SECRET_REJECTED` (не сохраняется); `redact_text(mask_ips=True, mask_usernames=True, mask_domains=True, mask_uuids=True, mask_event_names=True)`; `assert_safe_content` → 422»), OQ-06 владельца («PII-маскировка на записи + отклонение секретов»), H-01 §5.1 («`body` … текст ≤ 2000/4000; секреты/PII прогнаны `screen_content`») и §4 шаг 8 (допущение «секреты/PII уже не попадают»). Это допущение **ложно**: harness-артефакты и метаданные отчёта не проходят `redact_text`/`contains_secret` (grep по `backend/app/modules` вне copilot: `redact_text`/`contains_secret_material` есть только в `customers/field_onboarding.py` и `hunting/review_service.py`).

**Фактическое подтверждение (независимая проба, `probe_h04.py`, JSON `probe_h04.json`, exit 0):**
- **A (suggestion body):** в S3 `HUNT_PLAN`-артефакт run `RUN_S7` подставлены `source = "synthetic-vpn c2 203.0.113.77 evil-c2.example"` и `telemetryGaps[0] = "exfil uses password: hunter2 sk-live-abcdef123456"`. `POST /messages` → **201**, создана `PROPOSED` `HUNT_PLAN`-карточка:
  - `body.plan.requirements[0].statement = "Endpoint telemetry: synthetic-vpn c2 203.0.113.77 evil-c2.example"` — сырые IP и домен; `redaction.screen_content(statement, kind="suggestion")` вернул бы `"Endpoint telemetry: synthetic-vpn c2 *** ***"`.
  - `body.plan.telemetryGaps[0] = "exfil uses password: hunter2 sk-live-abcdef123456"` — сырой секрет; `screen_content(gap, kind="suggestion")` → **`CopilotSecretRejected` (422 `COPILOT_SECRET_REJECTED`)**.
  - В `copilot.suggestions.body` (jsonb, SELECT мигратора) — оба сырых значения; retention 180 дней.
- **B (assistant message):** `intelligence.report_revisions.title` (последняя ревизия) = `"Report 203.0.113.77 evil-title.example"`; `POST /messages {"content":"статус"}` (OBJECT_STATUS, REPORT-контекст) → **201**; `assistantMessage.content` содержит `«Report 203.0.113.77 evil-title.example»`, и это же лежит в `copilot.messages.content` (SELECT мигратора: `db_stored_raw_ip = true`); `screen_content(content, kind="assistant")` маскирует (`«Report *** ***»`, `masked_differs = true`).

**Сценарий отказа в продакшене:** отчёт с IOC (IP/домен) или утёкшим секретом в тексте → harness S2–S4 кладёт фрагмент в `statement` гипотезы/`source` плана/`title` драфта → пользователь нажимает «Сгенерировать гипотезу»/«Показать артефакты»/«Статус» → сырой IP/домен/`password: …`/`sk-…` навсегда (до purge 180d) в `copilot.suggestions.body` и `copilot.messages.content`; затем H-05/H-06 отдадут это в UI, а NOTE/аудит — в `governance.audit_events` (у аудита другой срок хранения). Это прямое нарушение жёсткого правила §0 п.7 (OQ-06), а не косметика. Тот же класс, что блокировавшие ранее утечки PII/секретов.

**Конкретный фикс:**
1. В `post_message` перед `_append_message(role="assistant")`: `answer = redaction.screen_content(_normalize_assistant_text(answer), kind="assistant")`; `CopilotSecretRejected`/`CopilotUnsafeContent` здесь не должны давать 422 на уже созданный turn — перехватить и заменить ответ на безопасный шаблон (например, «Ответ содержит секрет/PII и не показан»), а не сохранять сырой текст. Маскировка (`redact_text`) должна реально применяться к `answer`.
2. В `_create_suggestion` (или при сборке каждого `_PendingSuggestion`): прогнать свободный текст `body` через `screen_content(kind="suggestion")` (statement/query/title/requirements/telemetryGaps/fields.name) до `create_suggestion`; при `CopilotSecretRejected` suggestion **не создавать** (как при FAIL static-check: честный текст + `errorCode`, аудит без контента). `target_ref` — только id/дайджесты, текста не содержит (кроме enum'ов) — проверить достаточно `body`.
3. Тесты: (а) report title/hypothesis statement с IPv4+доменом → в `copilot.messages.content` и `copilot.suggestions.body` только `***`; (б) `telemetryGaps`/`statement` с `password: …`/`sk-…` → suggestion не создаётся, в БД нет секрета; (в) `assert_safe_content` на suggestion body (`<script>`/«ignore previous instructions») → suggestion не создаётся. Сейчас в `test_m12_api.py` таких проверок нет (тесты покрывают только `screen_content` пользовательского сообщения, `test_idempotent_client_message_and_content_gate`, строки 1416-1455).

### P2 (advisory, не блокеры) — 3

#### P2-1 — N+1: `list_sessions` выполняет 2 `SELECT count(*)` на каждую сессию
- **Где:** `service.py:282-300` (`_session_out` → `_session_counts`), `service.py:251-279` (два запроса `count(*)` по `copilot.authorized_messages`/`authorized_suggestions`), цикл `service.py:540-545`.
- **Факт (проба C):** 2 сессии → 12 SQL; 12 сессий → 32 SQL (**+2.0 SQL на сессию**); 40 сессий (лимит 100 не достигнут) → **88 SQL, из них 80 `count(*)`**. При `limit=100` — 201+ запрос на один `GET /sessions`, и каждый `count(*)` масштабируется с числом сообщений сессии (500+ строк).
- **Фикс:** считать счётчики одним агрегатным запросом по `session_id = ANY(:ids)` (например, `GROUP BY session_id` поверх `authorized_messages`/`authorized_suggestions` или добавить count-колонки в проекцию `authorized_sessions`), передавать в `_session_out` готовую пару; тест на число SQL (например, `≤ 6` при 40 сессиях).

#### P2-2 — Гонка `PATCH status=ARCHIVED` vs `POST /messages` → **500 `INTERNAL`** вместо 409 `COPILOT_SESSION_ARCHIVED`
- **Где:** `service.py:2634-2641` — статус читается без блокировки строки; `service.py:2655-2678` (`update_session` с контекстом → `23514 copilot:session_archived`, 0047:775-777) и `service.py:2693-2707` (`append_message` → `23514 copilot:session_archived`, 0047:887-890) бросают `CheckViolation`; `post_message` её не мапит (маппинг есть только в `patch_session`, `service.py:629-635`), `except AppError` (`service.py:2815`) `DBAPIError` не ловит → общий хендлер отдаёт 500.
- **Факт (проба D1/D2, детерминированная интерливинья через остановку в `_agent_for` перед записью):** archive → 200; concurrent POST (без `context` и с `context=REPORT`) → **500 `{"code":"INTERNAL","message":"Internal server error"}`** в обоих случаях; сообщений не записано, сессия `ARCHIVED`.
- **Фикс:** в `post_message` обернуть `update_session`/`_append_message` в `try/except DBAPIError` и при `sqlstate == "23514"` с `copilot:session_archived` (или любом 23514 этой сессии) поднимать `CopilotSessionArchived()` (409); тест с детерминированной интерливиньей (архив между проверкой статуса и записью) на 409 и 0 строк.

#### P2-3 — `simplify_aql` ничего не упрощает: нет `sigma_aql.transpile_*`, в suggestion попадает тот же `query`, а ответ утверждает «Черновик AQL упрощён»
- **Где:** `service.py:1756-1912`: импортируется только `aql_static_check` (`service.py:70`), `sigma_aql`/`transpile` не вызывается; берётся последний S4 `QUERY_DRAFT` (`service.py:1773-1786`, **без фильтра по `status`**), `query = draft.query.strip()` (`:1821`), при PASS создаётся `CopilotQueryDraftBody` с тем же `query`/`queryHash` (`:1853`, `:1882-1890`); `templates.py:144-149` отвечает «Черновик AQL упрощён и прошёл static-check (PASS)…».
- **Факт:** `test_m12_api.py:1568` сам фиксирует `query_card["body"]["draft"]["query"] == QUERY_TEXT` (то же, что исходный S4-черновик) — тест закрепляет отсутствие преобразования. Дефект не безопасности: AQL не исполняется, static-check реальный, suggestion `PROPOSED`.
- **Оценка долга:** как **задокументированное отклонение** приемлемо только с честной формулировкой (не «упрощён», а «перепроверен и предложен как новая PROPOSED-ревизия») и с явным предупреждением H-05, что Apply продвинет неизменённый черновик; по тикету H-04 ожидался `sigma_aql.transpile_*` — рекомендую реализовать трансформацию (или переименовать интент в «проверить AQL») до/в H-05. Дополнительно: отбор `query_artifacts` без `status` может взять `REJECTED`/`SUPERSEDED` S4-черновик — фильтровать по `status == "PROPOSED"` (или брать последний принятый пайплайном).

### P3 (advisory) — 2

#### P3-1 — TOCTOU `PATCH title` vs архив: title применяется к уже архивной сессии (200)
- **Где:** `service.py:569-573` (проверка `previous_status != "OPEN"` без блокировки) → `service.py:576-601` → `copilot.update_session` (`0047:754-761`): ветка `p_title IS NOT NULL` не проверяет `v_row.status` (в отличие от ветки контекста, `0047:775-777`), поэтому после `SELECT … FOR UPDATE` архивной строки title всё равно перезаписывается.
- **Факт (проба E, детерминированная пауза после чтения строки):** archive → 200; title PATCH → **200**; итог в БД: `status = ARCHIVED`, `title = "Raced title after archive"`, в аудите только `COPILOT_SESSION_CREATED` + `COPILOT_SESSION_ARCHIVED` (события изменения title в контракте нет). Verifier-проба с barrier наблюдала то же в 20/20 попытках (`m12-04-verify/r2-archive-race.log`, `title_200_on_archived: 20`).
- **Фикс:** в `copilot.update_session` после `FOR UPDATE` отклонять `p_title IS NOT NULL AND v_row.status <> 'OPEN'` тем же `check_violation` (`copilot:session_archived`), а в `patch_session` мапить 23514 на `CopilotSessionArchived` для обеих веток; тест с интерливиньей. (Правка 0047 — в рамках H-02/H-05 отдельным тикетом; в H-04 достаточно не считать title-на-архивной валидным.)

#### P3-2 — Повторные turn'ы создают дубли `PROPOSED`-предложений на тот же артефакт (by code inspection)
- **Где:** `service.py:2889-2898` + `_create_suggestion` (`:2477-2529`) всегда делают `INSERT`; в `0047` нет UNIQUE по `content_digest`/`(session_id, target_kind, target_artifact_id)`; `_tool_surface_run_artifact` (`:1983-2130`) и `_tool_generate_hypothesis` (`:1717-1727`) не ищут существующее `PROPOSED`-предложение с тем же `content_digest`.
- **Сценарий:** два сообщения «покажи артефакты» (или «сгенерируй гипотезу» при уже существующем run на H1) → две одинаковые карточки `PROPOSED` в ленте; H-05 Apply одной оставит вторую висеть `PROPOSED`. Не блокер (контракт дедупликацию не требует), но стоит либо возвращать существующую `PROPOSED` с тем же digest, либо помечать старую `SUPERSEDED` в H-05. Отдельной пробой не проверялось (вывод из кода).

### Оценка вынесенных долгов (вопрос брифа)

| Долг | Вердикт | Обоснование |
| --- | --- | --- |
| `MEMORY_CANDIDATE.body.candidateKind` из `candidate.entityType` (`service.py:2097`) | **Приемлемо (P3, H-05 согласовать семантику)** | `MemoryCandidate.entityType: Literal["HYPOTHESIS","CLAIM"]` (`harness/contracts.py:917`) — строгое подмножество `CopilotMemoryCandidateBody.candidateKind: Literal["HYPOTHESIS","CLAIM","OBSERVATION","DECISION"]` (`contracts.py:625`), runtime-рассинхрона для валидных артефактов нет; `epistemicClass` (OBSERVATION/DECISION) в H-04 не используется — H-05 должен решить, брать ли его для памяти. |
| `simplify_aql` только перепроверяет существующий `QUERY_DRAFT` | **P2-3 (advisory), не блокер** | Безопасно (0 исполнения, реальный static-check), но ответ шаблона вводит в заблуждение («упрощён») и расходится с тикетом (`transpile_*` отсутствует); см. P2-3. |
| `draft_field_mapping` для `HARNESS_RUN` → `NEEDS_CONTEXT` | **Приемлемо (P3 UX)** | `intents.py:164` пропускает HARNESS_RUN к интенту, но `_preflight_hint` (`service.py:2601-2606`) до tool-call возвращает честный `NEEDS_CONTEXT`; 0 мутаций, `outcome=NEEDS_CONTEXT` в аудите; для FIELD_ONBOARDING работает. |
| `HUNT_HYPOTHESIS_CARD_VIEW` без строки в `hunting` → nullable id опускаются (`service.py:1642-1679`) | **Приемлемо для H-04 (P3, H-05 обязан разрешать по run/card)** | `hypothesisId`/`hypothesisRevisionId` опциональны в контракте (`contracts.py:485-486, 494-495`), `target_run_id` и `queue="H1"` сохраняются; реальный harness S2–S4 создаёт строку гипотезы, затрагивает только сид-фикстуру; H-05 при `null` id должен возвращать `card_missing`/искать карточку в run, а не падать. |

## 3. `/interrogate` — ответы

1. **Что сломается при 10x нагрузке / худших входах?**
   - `GET /sessions?limit=100` при 100 сессиях по 500+ сообщений: 201 SQL, из них 200 `count(*)` по всем сообщениям сессии (P2-1) — линейный рост задержки и нагрузки на БД; лечится агрегатом.
   - Конкурентный архив + сообщение: 500 вместо 409 (P2-2); конкурентный архив + переименование: title «протекает» на архивную (P3-1).
   - Худший вход по размеру: `content` 4000 символов с большим числом `key: value` → `screen_content` укладывается в бюджет (H-03 замеры: ≤35 мс на 8k); `list_messages` отдаёт ≤500 строк за запрос (есть `afterSeq`), но подтягивает **все** suggestions сессии без LIMIT (`service.py:694-715`) — при тысячах suggestions это лишние данные/память; рекомендация: фильтровать suggestions по `message_id` из выборки.
2. **Что если внешний вызов/LLM упадёт?**

   - `generate_hypothesis` → `run_service.create_run` внутри транзакции запроса, под `FOR UPDATE` строки сессии и advisory-lock; `AppError` (включая kill-switch/role) ловится в `service.py:2815-2822` → tool_call `ALLOW` с `errorCode`, `resultDigest=sha256('error:'+code)`, честный текст; не-`AppError` исключения откатят всю транзакцию (пользовательское сообщение тоже не сохранится) → 500. 0 LLM-вызовов из чата, кроме allowlisted `create_run`; сетевых токенов в `service.py`/`copilot_routes.py` нет (rg: 0 совпадений).
   - Kill-switch `COPILOT_KILL_SWITCH=1`: проба F — `toolCalls=[{verdict:"STOP", errorCode:"kill_switch"}]`, `suggestions=0`, turn 201, мутаций цели нет.
3. **Что если payload пустой/невалидный?**
   - `content` пустой/`>4000` → Pydantic 422 `ErrorEnvelope` до сервиса (тесты + контракт); секрет в user-сообщении → 422 `COPILOT_SECRET_REJECTED` (проба F), строк не появляется; roleless → 403 `COPILOT_ROLE_DENIED` (проба F); чужая сессия/клиент → 404 `COPILOT_SESSION_NOT_FOUND` (проба F), `_ensure_customer_access` пишет denial-аудит на отдельном соединении; `REVIEWER` на `generate_hypothesis` → `DENY role_denied`, 0 suggestions, harness не мутирует (проба F).
   - Невалидные/устаревшие `ContextRef`: `_validate_context` (`service.py:316-433`) проверяет принадлежность через `relevance.matches` + `report_revision_belongs_to_report` + digest (последняя или `report_revision_meta`), `hunting.authorized_hunt_hypothesis`, `run_service.fetch_run_row`, `onboarding.authorized_threads`; для PATCH — `CopilotStaleContext` 409. Для REPORT на не-последней ревизии с совпавшим digest сессия создаётся, но `explain_relevance` затем вернёт `COPILOT_CONTEXT_NOT_FOUND` внутри tool-call (честный текст, не 500).
4. **Rollback safety:** H-04 — только новые файлы + `include_router` + регенерированные `openapi.json`/`generated.ts`; `git revert` коммита H-04 возвращает контракты к базе H-04, `0047`/H-02/H-03 остаются; таблицы и definer-функции не меняются, данные не мигрируются. `git diff m12-integration..HEAD -- 0043..0047` = 0, замороженные файлы = 0. Схема/данные обратимы; H-05 не начат.
5. **Single-flight идемпотентность `clientMessageId`:** подтверждаю по коду и независимой пробе F: повтор → `201` затем `200`, тот же `userMessage.id`, 1 suggestion, без новых строк/аудита; `pg_advisory_xact_lock(hashtextextended('copilot:message:{session_id}:{cid}',0))` (`service.py:914-922`, вызов `:2638`) держится до commit (`deps.get_session` → `with session.begin()`), захват **до** `_existing_turn` (`:2642-2648`), затем повторное чтение сессии и повторная проверка `ARCHIVED` (`:2639-2641`). Порядок локов: 1 advisory → `FOR UPDATE` сессии (`append_message`, 0047:877-882) → `FOR SHARE` сессии (`create_suggestion`, 0047:977-982, реентерабельно в той же транзакции); один запрос держит только один advisory-ключ → цикла нет. Коллизия 64-бит `hashtextextended` даёт лишь лишнюю сериализацию, не ошибку. Худший случай — `replay` при отсутствующем assistant → `ConflictError` 409 (`:891-892`), это корректно.
6. **Trust boundary / tenant:** все чтения/записи copilot-таблиц — через definer-проекции (`authorized_*`) с `identity.user_id` и `[customer_id]`; `available_actions` везде получает серверный `is_owner` (`service.py:797-798`, `2978-2979`), который для не-владельца всегда false (проекция отдаёт только `s.user_id = p_user_id`). `screen_content` вызывается 1 раз на пользовательский ввод (не на сохранённом тексте). Токены сети в `service.py`/`copilot_routes.py` — 0. См. P1-1 про PII/секреты.

## 4. Фактические команды и exit codes (независимый прогон Reviewer)

| # | Команда (worktree; `TEST_DATABASE_URL(_MIGRATOR)` → disposable `cyberjab_test`) | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| R0 | `EXPECTED_HEAD=0047 node scripts/m3-e2e-prepare.mjs` | **0** | `0047 (head)`; `M3 test database prepared at head 0047.` |
| R1 | `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | `454 passed, 2 warnings in 27.15s` |
| R2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.24s` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies`; `Contracts: 2 kept, 0 broken.` |
| R6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 (raw rg, 0 matches)** | сетевых токенов нет |
| R7 | `uv run --project backend python backend/export_openapi.py` → CRLF→LF → `git diff --exit-code -- contracts/analyst/openapi.json` | **0 / 0** | diff пуст |
| R8 | `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0** | `openapi-typescript 7.13.0`; byte-stable |
| R9 | `python openapi_diff.py` (`m12-integration` vs `HEAD`) | **0** | `added_paths=5, removed_paths=0, changed_paths=0; added_schemas=15, removed_schemas=0, changed_schemas=0; other=[], components_other=[]` |
| R10 | `git diff --exit-code m12-integration..HEAD -- 0043 … 0047` | **0** | `0043–0047` не тронуты |
| R11 | `git diff --exit-code m12-integration..HEAD -- harness hunting customers memory products relevance agents copilot/{contracts,policy,intents,redaction,templates,agents,errors,retention}.py core integrations/model_port/cloud_model_adapter.py` | **0** | замороженные файлы не изменены |
| R12 | `git diff --exit-code 956902c e793cb9 -- '*.py'` | **0** | evidence-коммиты поверх кода не меняли Python |
| R13 | `python probe_h04.py` (независимые пробы, см. §5) | **0** | все 7 секций выполнены; JSON `probe_h04.json` |
| R14 | `git status --short` после прогонов | — | пусто (код не тронут) |

## 5. Независимые adversarial-пробы (`probe_h04.py`, exit 0; JSON `probe_h04.json`)

Пробы используют disposable `cyberjab_test` (seed/cleanup из `tests.test_m12_api`, runtime-роль `cyberjab_app`, мигратор — только фикстуры/чтение/cleanup), реальный ASGI `TestClient(create_app(...))`, отдельные `TestClient`/соединения для конкурентных сценариев; код приложения не изменялся, для детерминированной интерливиньи на время секции подменялись `service._agent_for`/`service._session_row` (восстанавливались в `finally`).

| Секция | Что сделано | Факт |
| --- | --- | --- |
| A | S3 `HUNT_PLAN` run `RUN_S7` с `source` = IP+домен и `telemetryGaps[0]` = `password: hunter2 sk-live-…`; `POST /messages "покажи артефакты"` | 201; `HUNT_PLAN` suggestion создан; `statement` содержит `203.0.113.77` и `evil-c2.example` сырыми; `telemetryGaps[0]` содержит сырой секрет; `screen_content(kind="suggestion")` дал бы `*** ***` / `CopilotSecretRejected`; в `copilot.suggestions.body` — сырые значения. **P1-1** |
| B | title последней ревизии отчёта = `Report 203.0.113.77 evil-title.example`; `POST "статус"` в REPORT-сессии | 201; `assistantMessage.content` и `copilot.messages.content` содержат сырые IP/домен; `screen_content(kind="assistant")` их маскирует. **P1-1** |
| C | `GET /sessions` с listener на `before_cursor_execute` (SQLAlchemy `Engine`) | 2 сессии → 12 SQL; 12 → 32 SQL (+2 SQL/сессия); 40 → 88 SQL, 80 `count(*)`. **P2-1** |
| D1 | archive (200) между проверкой статуса и записью при `POST /messages` без context | POST → **500 `INTERNAL`**, 0 сообщений, сессия `ARCHIVED`. **P2-2** |
| D2 | то же с `context=REPORT` в теле POST | POST → **500 `INTERNAL`**, 0 сообщений, `ARCHIVED`. **P2-2** |
| E | archive (200) между `_session_row` и `update_session` при `PATCH title` | PATCH title → **200**; итог: `ARCHIVED` с новым title; аудит: `COPILOT_SESSION_ARCHIVED`, `COPILOT_SESSION_CREATED`. **P3-1** |
| F | sanity: replay; `COPILOT_KILL_SWITCH=1`; cross-tenant; roleless; secret; REVIEWER generate | replay `[201, 200]`, тот же user-message id, 1 suggestion; kill-switch `STOP/kill_switch`, 0 suggestions; чужая сессия → 404 `COPILOT_SESSION_NOT_FOUND`; roleless → 403 `COPILOT_ROLE_DENIED`; «пароль: hunter2» → 422 `COPILOT_SECRET_REJECTED`; REVIEWER generate → `DENY role_denied`, 0 suggestions. Все — ожидаемо. |

SHA-256 артефактов: `probe_h04.py` `1F976376184226F3C04A408C3DDF75A6B8759496D7B74D1889D66CF2A7D2A55C`; `probe_h04.json` `A07FFD07E7566FF0E19D621502E16907DB29716FB3C65AC56A0377BF18D45C07`; `openapi_diff.py` `D81C93500B8D9978736CAFE8694CF9DED4EDE065786FB7BC7D8CA57D7D1F4777`.

## 6. Тестовые пробелы (следствие находок)

- Нет ни одного теста на PII/секреты в `assistant.content` и `suggestions.body` (P1-1) — есть только на пользовательский ввод.
- Нет тестов на гонки archive vs `POST /messages` (P2-2) и archive vs `PATCH title` (P3-1); DB-тесты rework покрывают только последовательные сценарии (архив уже совершён).
- Нет проверки числа SQL для `GET /sessions` (P2-1) и на дубли suggestions (P3-2).
- `test_harness_object_status_surface_and_simplify_aql` (`test_m12_api.py:1568`) закрепляет отсутствие упрощения AQL (P2-3).

## 7. Что не проверялось / вне scope

- H-05 (`apply`/`discard`, CAS, self-review, target-адаптеры), H-06 UI/Playwright, H-07 purge CLI, H-08 полный runtime gate `scripts/test.ps1 -DbTests -E2E` — не запускались (в H-04 их нет).
- `pnpm --dir apps/analyst-web lint` / `build` / vitest Reviewer не перезапускал (только `generate:api`); remote CI, merge/deploy не выполнялись.
- Живые QRadar/Threadlinqs/LLM/Vault/PII-правила — P-4 BLOCKED (вне H-04); egress-путь `harness.create_run` проверен только кодом/существующими тестами, не живым вызовом.
- Нагрузочный бенчмарк 10x (реальные RPS) не проводился: выводы P2-1 — по числу SQL и известной сложности `count(*)`; гонки D/E — детерминированная интерливинья, не вероятностный стресс.
- Семантика `result_ref`/`SUPERSEDED` и дедупликация suggestions — зона H-05; P3-2 — вывод из кода без отдельной пробы.

## 8. Итог

**BLOCK** из-за **P1-1**: H-04 сохраняет в `copilot.messages.content` и `copilot.suggestions.body` сырые PII и секретоподобные строки из отчётов/harness-артефактов, хотя §0 п.7 / OQ-06 / H-01 §5.1 требуют write-time `screen_content` (маскировка PII, отклонение секретов, `assert_safe_content`). P2-1…P2-3 и P3-1/P3-2 — advisory в backlog; вынесенные долги приемлемы как P3, кроме `simplify_aql` (P2-3: исправить формулировку или реализовать трансформацию). После фикса P1-1 (+ тесты из §2) и прогона гейтов H-04 можно возвращать на re-review; evidence-коммит только добавляет этот файл и пушится в `origin/m12-04-api`, merge не выполняется.
