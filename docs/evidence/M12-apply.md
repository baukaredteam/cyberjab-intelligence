# M12 H-05 — Suggestions Apply/Discard: evidence

- **Дата:** 2026-12-25
- **Ветка:** `m12-05-apply` (от `m12-integration` @ `fbd841b`, merge H-04)
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-05`
- **Коммиты:** `e6cd0fd` (реализация, тесты, OpenAPI/`generated.ts`), `561fedc` (сортировка импортов адаптера), коммит с этим evidence-файлом — HEAD.
- **main / m12-integration:** не изменялись; merge/push в `main` не выполнялись.

## Изменённые/новые файлы

| Файл | Что |
|---|---|
| `backend/app/modules/copilot/suggestions.py` (new) | Матрица `APPLY_ROLES`/`can_apply`/`available_actions` (реэкспорт матрицы `policy`, единый источник); `apply_suggestion` / `discard_suggestion`; `lock_suggestion` 0047 + CAS `content_digest == expectedDigest`; роль-проверка; `COPILOT_APPLY_DENIED` на отдельном соединении; `copilot.apply_suggestion`/`discard_suggestion`; аудит `COPILOT_SUGGESTION_APPLIED`/`COPILOT_SUGGESTION_DISCARDED` |
| `backend/app/modules/copilot/adapters.py` (new) | Закрытые `result_ref`-модели (`extra="forbid"`, `frozen=True`) и target-адаптеры 7 видов; ошибки целей → `COPILOT_APPLY_TARGET_NOT_READY`/`COPILOT_APPLY_TARGET_CONFLICT` с reason в `message`; `AdvanceArtifact`-совместимый harness-адаптер для `HUNT_PLAN`/`QUERY_DRAFT` |
| `backend/app/interfaces/analyst_api/copilot_routes.py` | 2 роута: `POST /suggestions/{suggestion_id}/apply` и `/discard` (`CopilotSuggestionDecisionIn` → `200 CopilotSuggestionOut`, `RESPONSES` ErrorEnvelope); существующий `_ensure_customer_access`; порт онбординга берётся из `app.state.field_suggestion_port` или `MockFieldSuggestionPort` (как `onboarding_routes`) |
| `backend/app/modules/copilot/service.py` | Точечно: `_screen_query_text` с лимитом 4000 для ключа `query` (advisory P2-4) и `suggestion_out` — публичная обёртка над существующим `_suggestion_out` для ответа Apply/Discard. H-04-поведение не менялось |
| `contracts/analyst/openapi.json` | Аддитивный экспорт `export_openapi.py`: +2 пути, +1 схема (`CopilotSuggestionDecisionIn`), 0 удалений/изменений |
| `apps/analyst-web/src/api/generated.ts` | Перегенерирован `pnpm --dir apps/analyst-web generate:api` (+219 строк, 0 удалений) |
| `backend/tests/test_m12_suggestions.py` (new) | 12 тестов H-05: матрица 7 видов × happy/ошибка/повтор/роль, self-review H1/H3/FIELD_MAPPING, CAS/409, откат частичных записей, NOTE=human, Discard не меняет цель, H3 — только ссылка очереди, длинный AQL 2143/2100 |
| `docs/evidence/M12-apply.md` (new) | этот файл |

Замороженные `modules/harness/*`, `modules/hunting/*`, `modules/customers/field_onboarding.py`,
`modules/memory/*`, `modules/products/*`, `modules/relevance/*`, `0043`–`0047`, UI (кроме `generated.ts`) —
не изменялись: `git diff --exit-code f0d87f3 -- ...` → **0** (см. таблицу проверок).

## TDD RED → GREEN (фактические exit codes)

- **RED:** `uv run --directory backend pytest -q tests/test_m12_suggestions.py` → **exit 1**:
  `12 failed, 1 warning in 10.02s` — отсутствовали `modules/copilot/suggestions.py`,
  `adapters.py` и оба роута (ImportError/404), т.е. все 12 сценариев падали до реализации.
- **Промежуточный RED-фикс тестовых фикстур:** `12 failed` → `8 passed, 4 failed` → `11 passed, 1 failed`
  (уникальность `hunting.hunt_hypotheses` content, 503 для недоступного порта vs 409, ключи inventory
  строго `siem/log_sources/fields`).
- **GREEN (новый файл):** `uv run --directory backend pytest -q tests/test_m12_suggestions.py` → **exit 0**:
  `12 passed, 1 warning in 13.05s`.
- **GREEN (обязательный набор):** см. G1.

## Проверки (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
|---|---|---|---|
| G1 | `uv run --directory backend pytest -q tests/test_m12_suggestions.py tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` (`TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR` на `cyberjab_test`, head `0047`) | **0** | `477 passed, 1 warning in 51.71s` |
| G2 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G3 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| G4 | `uv run --directory backend lint-imports` | **0** | `Analyzed 206 files ... Contracts: 2 kept, 0 broken.` |
| G5 | `uv run --project backend python backend/export_openapi.py` | **0** | `wrote .../contracts/analyst/openapi.json`; после нормализации EOL в LF `git diff --exit-code -- contracts/analyst/openapi.json` → **0** |
| G6 | OpenAPI additive diff (HEAD до H-05 → новый JSON) | **0** | `removed 0 added 3 changed 0`; `added top-level paths: 2` (`/suggestions/{suggestion_id}/apply`, `/discard`); `added schemas: ['CopilotSuggestionDecisionIn']` |
| G7 | `pnpm --dir apps/analyst-web generate:api` | **0** | `openapi-typescript ... -> src/api/generated.ts` |
| G8 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` после коммита и повторного `generate:api` | **0** | пустой diff (byte-stable) |
| G9 | `git diff --exit-code f0d87f3 -- backend/app/modules/harness backend/app/modules/hunting backend/app/modules/customers/field_onboarding.py backend/app/modules/memory backend/app/modules/products` | **0** | пустой diff (замороженные файлы не тронуты) |
| G10 | Статический подсчёт запрещённых сетевых токенов (`httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter`) в `backend/app/modules/copilot/*.py` + `copilot_routes.py` | **0** | `FORBIDDEN_TOKEN_MATCHES=0`; тест `test_m12_core.py::test_copilot_modules_have_zero_forbidden_egress_tokens` в G1 прошёл |
| G11 | Egress-spy: `tests.m8_llm_spy.socket_guard()` вокруг всех Apply в `test_m12_suggestions.py` (H1, HUNT_PLAN, QUERY_DRAFT×2, FIELD_MAPPING, REPORT_DRAFT/MEMORY_CANDIDATE, длинный AQL simplify) | **0** | тесты G1 прошли; любая попытка сети бросила бы исключение; AQL только `static_check_aql`, не исполняется |
| G12 | Denylist: `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py backend/tests/test_m12_suggestions.py docs/evidence/M12-apply.md` (`DENYLIST_FILE` из основного чекаута) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 21 text file(s)`; `terms_loaded=5`, `files_scanned=21`, `missing_targets=[]`, `total_hits=0` |
| G13 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без ошибок |
| G14 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; `✓ built in 1.98s` (только pre-existing предупреждение о размере чанка) |

## Покрытие контракта H-05

- **Матрица ролей (`APPLY_ROLES` из `policy.py`, без новых ролей):** `HUNT_HYPOTHESIS`/`HUNT_PLAN`/`QUERY_DRAFT` — `ANALYST`; `FIELD_MAPPING` — `CUSTOMER_STEWARD`; `REPORT_DRAFT`/`MEMORY_CANDIDATE` — `REVIEWER`; `NOTE` — владелец с ролью из `COPILOT_CHAT_ROLES` (как в `policy.APPLY_ROLES` и H-04 `availableActions`). Не-владелец → `404 COPILOT_SUGGESTION_NOT_FOUND` (definer `lock_suggestion` фильтрует по `s.user_id = current_user_id`); чужой клиент → `404` + `CUSTOMER_ACCESS_DENIED` через существующий `_ensure_customer_access`. Роль не по матрице → `403 COPILOT_ROLE_DENIED` + `COPILOT_APPLY_DENIED` (отдельное соединение, переживает rollback; `payload={suggestionId,targetKind,reason:"role_denied"}`).
- **CAS/409:** `lock_suggestion` → `status == PROPOSED` и `content_digest == expectedDigest` (сравнение `hmac.compare_digest`), иначе `409 COPILOT_SUGGESTION_CONFLICT`; повтор Apply/Discard → 409; `copilot.apply_suggestion`/`discard_suggestion` `40001` → 409 и rollback (включая записи цели). Неверный digest не применяется.
- **`HUNT_HYPOTHESIS`:** run `WAITING_HUMAN`/`H1` + `hunting.review_service.get_hunt_hypothesis` (`PROPOSED`, report-пин совпадает) → `resultRef={kind:"H1_QUEUE",runId,hypothesisId,hypothesisRevisionId,queue:"H1"}`; в `hunting.*`/`harness.*` записей нет (счётчики/`revision_id`/`status` до=после). Run не на H1 → 409 `COPILOT_APPLY_TARGET_NOT_READY` (`run_not_waiting_h1`); карточки нет → `card_missing`; устаревшая ревизия гипотезы → `COPILOT_APPLY_TARGET_CONFLICT`. Решение H1 остаётся человеку-REVIEWER (существующий роут).
- **`HUNT_PLAN` / `QUERY_DRAFT`:** новая `PROPOSED`-ревизия артефакта с `parent_artifact_id = target_artifact_id`; старая строка не меняется (status/revision/digest/body); вычисляется и записывается gate `G3`/`G4` (`harness.append_gate_result`) + события `ARTIFACT_APPENDED`/`GATE_RESULT` в run; `resultRef={kind:"HARNESS_ARTIFACT",runId,artifactId,artifactDigest,stage:"S3"|"S4",gateOutcome}`. Ошибка G3 (`NO_GO`)/G4 (`FAIL`), FAIL `static_check_aql`, несовпадение `queryHash`/`staticCheckDigest`/mapping, stale inventory или parent → `409 COPILOT_APPLY_TARGET_CONFLICT`, suggestion остаётся `PROPOSED`, ни артефакта, ни gate/событий не создаётся. AQL не исполняется.
- **`FIELD_MAPPING`:** проверка активной approved-инвентаризации (`approval_service.revision_state`, digest = `targetRef.inventoryDigest`), затем существующий `hunting.log_onboarding.propose_hunt_fields(..., port=...)`; `resultRef={kind:"ONBOARDING_FIELD_SUGGESTION",onboardingSuggestionId,uploadId,inventoryRevisionId}`; порт вызывается существующим сервисом, не Copilot-кодом. `ServiceUnavailableError` порта → 503 (suggestion `PROPOSED`, строки `onboarding.field_suggestions` нет); `RedactionNotConfirmed` → 403; отсутствующий/чужой upload → 404 `COPILOT_CONTEXT_NOT_FOUND`; отказ/конфликт сервиса → 409 `COPILOT_APPLY_TARGET_CONFLICT`; успех создаёт только `PROPOSED` field suggestion, инвентарь не меняется. Self-review `REVIEWER == proposer` при `decide_suggestion` → 403 существующим роутом + `FIELD_SUGGESTION_REVIEW_DENIED` в аудите; другой REVIEWER принимает.
- **`REPORT_DRAFT` / `MEMORY_CANDIDATE`:** только `run WAITING_HUMAN/H3` + актуальный `PROPOSED` S7-артефакт (`artifactDigest` совпал; для MEMORY_CANDIDATE — `candidateIndex` в границах) → `resultRef={kind:"H3_QUEUE",runId,artifactId,artifactDigest,queue:"H3",candidateIndex?}`. Run не на H3 → 409 `COPILOT_APPLY_TARGET_NOT_READY` (`run_not_waiting_h3`); устаревший digest → `COPILOT_APPLY_TARGET_CONFLICT`. `publish_hunt_report`/`memory.accept` не вызываются: счётчики `memory.*`/`products.*`, артефакты и gate до=после.
- **`NOTE`:** проверка существования цели через проекции (`CLIENT` = id сессии; `REPORT` = `relevance.matches`; `HUNT_HYPOTHESIS` = `authorized_hunt_hypothesis`; `HARNESS_RUN` = `run_service.fetch_run_row`; `FIELD_ONBOARDING` = `authorized_threads`); нет цели → 404 `COPILOT_CONTEXT_NOT_FOUND`, suggestion `PROPOSED`, без `COPILOT_NOTE_APPLIED`. Успех → `audit.service.record(action="COPILOT_NOTE_APPLIED", object_type="copilot_note", object_id=suggestion.id, payload={suggestionId,targetKind,targetId,text,author:"human",viaAgent})` → `resultRef={kind:"AUDIT_NOTE",auditEventId}`. `text` — уже замаскированный на записи H-04.
- **Discard:** владелец с любой ролью из `COPILOT_CHAT_ROLES`, только `PROPOSED` + верный digest → `DISCARDED` (`discarded_by/at`), `COPILOT_SUGGESTION_DISCARDED`; цель не меняется (гипотеза/артефакты до=после); повтор/после Apply → 409; роль без chat-роли → 403.
- **Транзакционность:** одна транзакция запроса (`deps.get_session` `with session.begin()`); при исключении цели/форсированном отказе CAS после записи цели (`_finalize_apply` monkeypatch в тесте) откатываются и запись цели (NOTE-аудит), и `COPILOT_SUGGESTION_APPLIED`; suggestion остаётся `PROPOSED`, затем успешный retry пишет ровно одну пару записей.
- **`result_ref`:** только закрытые frozen-модели в `adapters.py` (`extra="forbid"`, литералы `kind`/`stage`/`queue`, 64-hex дайджесты, UUID); сырой JSON с клиента не принимается.
- **Advisory P2-4 (query 4000):** `service._screen_query_text` применяет лимит 4000 к ключу `query` в `_screen_suggestion_value` и к `draft.query` в `_tool_simplify_aql`, не меняя 2000-лимит свободного текста и `redaction.py`; тесты: 2143-символьный валидный AQL проходит `simplify_aql` → suggestion → Apply (новая S4-ревизия), `HUNT_HYPOTHESIS` с 2100-символьным `aqlDraft.query` сохраняет карточку.

## Отклонения и осознанные решения

1. **`HUNT_PLAN`/`QUERY_DRAFT` — адаптер вместо `Orchestrator.advance` (сигнатура harness не позволяет).** В `harness/contracts.py` `AdvanceArtifact` требует `stage` + `artifactType` (а не `kind`), а `artifact_store.validate_artifact_input` знает только `RUN_CONTEXT` (S0); `Orchestrator.advance` при `validated is not None` после S0 бросает `HarnessAdvanceBlocked("UNEXPECTED_ARTIFACT")`, поэтому внешние `HUNT_PLAN`/`QUERY_DRAFT` через `advance` не принимаются. По правилу тикета («если сигнатура не позволяет — адаптер в своём модуле, не править замороженный файл») адаптер использует существующие публичные компоненты harness без правок: `parse_hunt_plan`/`parse_query_draft_batch`, `seal_stage_artifact`, `ArtifactStore.append` (definer `harness.append_artifact`), `evaluate_g3`/`evaluate_g4`, definer-функции `harness.append_gate_result`/`harness.append_run_event`. Семантика: новая `PROPOSED`-ревизия (`parent_artifact_id` = исходный артефакт), gate G3/G4 вычисляется до записи (fail → 409, без записей), затем пишутся артефакт, gate-результат и события. **Run state не переводится** (Copilot только предлагает; решение/переход остаются harness-потоку). Если `AdvanceArtifact`-путь для S3/S4 нужен — это отдельный тикет на `modules/harness/*` вне заморозки H-05.
2. **Маппинг `HUNT_PLAN`:** тело ревизии строится из `HuntPlan` родителя + `CopilotHuntPlanBody.plan`: `window/feasibility/telemetryGaps` — из suggestion; `requirements` — из `{code,status,statement}` (`available = status=="available"`, `source` восстанавливается из префикса `"{code}: "` statement); `conditions` — `PROVIDE_TELEMETRY:<gap>` только для `CONDITIONAL`; `scope/hypothesisRef/inventoryRevisionId/stories/validationPlan/intelQuestion/reworkRound` наследуются от родителя; `reviewNote=None`. G3 проверяет согласованность с pinned approved inventory, поэтому неконсистентное предложение даёт 409.
3. **Маппинг `QUERY_DRAFT`:** `draftId` заменяет draft с тем же `storyId` в родительском `QueryDraftBatch` (или единственный draft; иначе добавляется); `mapping` — из `{field}` с `sigmaField` родителя либо `field`, `source="DETERMINISTIC"`; `queryDigest` пересчитывается; `reworkRound` из suggestion; `planRef` обязан совпасть с родительским. G4 вызывается с `expected_story_ids=None` (suggestion покрывает один черновик, не требует полноты stories); дополнительно до записи обязательны `staticCheck=="PASS"`, PASS `static_check_aql` по закрытой схеме pinned approved inventory, совпадение `queryHash`/`staticCheckDigest`, все поля запроса покрыты mapping'ом.
4. **Идентичное содержимое:** `harness.append_artifact` идемпотентен по `(run_id, artifact_type, digest)`; если тело ревизии совпало с родителем/уже существует, возвращается существующий `artifactId` (`created=False`), повторные gate/события не пишутся; `resultRef` указывает на этот артефакт. Для «новой ревизии» в тестах тело отличается от родителя.
5. **Advisory P2-3 (`sigma_aql.transpile_*`):** остаётся задокументированным долгом H-04 (deviation №1 в `M12-api.md`); H-05 не добавляет синтез из Sigma/Splunk и не имитирует упрощение — `simplify_aql` по-прежнему перепроверяет существующий `QUERY_DRAFT`.
6. **Advisory P3-2 (дубли `PROPOSED` на повторных turn'ах):** осознанное решение — дубли остаются отдельными `PROPOSED`-предложениями; H-01 §5.1 и O-02 резервируют `SUPERSEDED` на будущее, тикет H-05 прямо выносит `SUPERSEDED`-логику из scope. CAS на каждую карточку гарантирует, что одна карточка не применяется дважды; повторный Apply/Discard той же карточки → 409.
7. **Self-review:** H-05 не меняет существующие сервисы. Тесты покрывают self-review через существующие роуты: H1 (`decide_h1` requester==reviewer → 403 + `HARNESS_SELF_REVIEW_DENIED` `reason=SELF_REVIEW`, без gate/feedback), H3 (`decide_h3` → 403 + тот же аудит, без gate/памяти), FIELD_MAPPING (`decide_suggestion` proposer==reviewer → 403 + `FIELD_SUGGESTION_REVIEW_DENIED`). H2 self-review — существующее поведение `decide_h2` (покрыто M11, не изменялось).
8. **`NOTE` роль:** `policy.APPLY_ROLES["NOTE"] = COPILOT_CHAT_ROLES` (H-03) согласован с H-04 `availableActions`; тест подтверждает Apply NOTE владельцем-REVIEWER.
9. **Маппинг ошибок FIELD_MAPPING:** см. раздел покрытия; `StewardRoleRequired` не достигается из-за матрицы, но пробрасывается как `ForbiddenError` (403) без ослабления.
10. **`COPILOT_APPLY_DENIED`:** пишется на отдельном соединении (паттерн существующих denial-аудитов `onboarding_routes`/`harness_routes`/`SqlHuntReviewStore.append_denial`), поэтому сохраняется при rollback 403-ответа; payload без аргументов/контента.
11. **Правка `service.py`:** только два аддитивных изменения (query-лимит 4000, публичная обёртка `suggestion_out`); регрессий H-04 нет — `test_m12_api.py`/`test_m12_core.py` в G1 зелёные (477 passed суммарно).

## Открытые вопросы

- Нет блокирующих для H-05. Единственное архитектурное отклонение (п.1: `Orchestrator.advance` не принимает S3/S4-артефакты) требует отдельного тикета при желании переводить run state из Copilot Apply; сейчас Apply создаёт `PROPOSED`-ревизию и фиксирует G3/G4, не двигая run.
