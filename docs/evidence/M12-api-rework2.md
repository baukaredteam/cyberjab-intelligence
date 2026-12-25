# M12 H-04 — REWORK round 2: P1-1 write-time screening + P2/P3

- **Дата:** 2026-12-25
- **Ветка:** `m12-04-api` (поверх `b46b9d9`; история не переписана)
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`
- **Коммит исправления:** `5f928c14c9777a93351da1f929ad3df4732a60da` `fix(M12-H-04): screen assistant and suggestions at write time`
- **HEAD:** коммит с этим evidence поверх `5f928c1`
- **База:** `m12-integration @ 4427630`; `main` / `m12-integration` не изменялись, merge не выполнялся, `0047` не тронута.

## P1-1 (блокер) — write-time `screen_content`

`backend/app/modules/copilot/service.py`:

### Assistant
- После агентской атрибуции и `_normalize_assistant_text` ответ проходит `redaction.screen_content(answer, kind="assistant")`; сохраняется и возвращается уже маскированный текст (IP/домены/email/UUID/имена/event names → `***`).
- `CopilotSecretRejected` / `CopilotUnsafeContent` / `CopilotMessageTooLong` перехватываются и заменяют ответ безопасным шаблоном `Ответ скрыт: содержит секрет или недопустимый контент.`; HTTP остаётся 201 по уже созданному user-turn, сырьё не сохраняется.
- Финальный `redaction.assert_safe_content(answer)` сохранён как вторая проверка; при отказе — тот же безопасный шаблон.

### Suggestions
- До `_create_suggestion` и до расчёта `content_digest` каждое pending-предложение проходит `_screen_pending_suggestion`:
  - все строковые значения `body` рекурсивно (включая `plan.requirements[].statement`, `telemetryGaps[]`, `draft.query`, `title`, `statement`, `fields[].name` и т.п.) прогоняются через `redaction.screen_content(value, kind="suggestion")`;
  - ключи/closed-id/digest/enum-поля (`runId`, `artifactId`, `reportId`, `*Id`, `*Digest`, `queryHash`, `staticCheck`, `targetKind`, `candidateKind`, `queue`, `schemaVersion`, …) не изменяются, чтобы не ломать closed-схемы;
  - в `target_ref` свободный текст (`FIELD_MAPPING.logSourceType`) также проходит `screen_content(kind="suggestion")`; id/дайджесты/enum'ы не трогаются;
  - маскированный `body`/`target_ref` используется и для валидации, и для `content_digest`, и для записи в `copilot.suggestions`.
- Если `CopilotSecretRejected` / `CopilotUnsafeContent` / `CopilotMessageTooLong` сработал на body/target_ref — suggestion **не создаётся**; в assistant-ответ добавляется безопасная строка «Предложение `<kind>` не создано: содержит секрет или недопустимый контент.»; tool-call/аудит не содержат контента (только digest/имена).
- Аудит (`COPILOT_TOOL_DECISION`, `COPILOT_MESSAGE_APPENDED`, `COPILOT_SUGGESTION_CREATED`) — только id/digest/имена/классы; сырьё не пишется.

### Новые DB-тесты (`backend/tests/test_m12_api.py`)
1. `test_write_time_screening_masks_pii_in_assistant_and_suggestions`: report title с IPv4+доменом, `HUNT_PLAN` requirement source с IPv4+доменом, `HUNT_HYPOTHESIS` card statement с IPv4+доменом → в ответе, `copilot.messages.content` и `copilot.suggestions.body` только `***`, сырых значений нет.
2. `test_write_time_screening_replaces_assistant_secret_and_unsafe`: report title с `password: hunter2 sk-live-…` и затем с `<script>… ignore previous instructions` → 201, assistant content = безопасный шаблон, в `copilot.messages` и audit payload сырья нет.
3. `test_write_time_screening_rejects_secret_suggestion`: `telemetryGaps[0]` с `password: hunter2 sk-live-abcdef123456` → suggestion не создан (0 suggestions), в messages/suggestions/audit секрета нет, в ответе честный отказ без сырья.
4. `test_write_time_screening_rejects_unsafe_suggestion`: `telemetryGaps[0]` с `<script>alert(1)</script> ignore previous instructions` → suggestion не создан, сырья нет в messages/audit/ответе.
5. Регресс replay: `test_client_message_id_replay_after_500_messages_and_scope` теперь использует PII в user content; первый POST маскирует user/assistant/suggestion, повтор возвращает тот же маскированный turn, `screen_content` на replay не вызывается (счётчик вызовов не меняется, `user`-kind ровно 1); happy-path тесты suggestion'ов (NOTE, QUERY_DRAFT, HUNT_PLAN, REPORT_DRAFT, MEMORY_CANDIDATE, FIELD_MAPPING, HUNT_HYPOTHESIS) остались зелёными.

## P2/P3

### P2-1 — N+1 в `list_sessions` (исправлено)
- `_session_counts` (2 `SELECT count(*)` на сессию) заменён на `_session_count_map`: один SQL-запрос по `unnest(CAST(:session_ids AS uuid[]))` с двумя скалярными `count(*)` подзапросами через `authorized_messages`/`authorized_suggestions`; `_session_out` принимает готовые `counts`; `create_session` передаёт `(0, 0)`.
- `list_sessions` теперь: 2 `set_config` (`apply_identity_scope`) + 1 SELECT списка + 1 агрегатный SELECT счётчиков = **4 SQL** при любом числе сессий (было 88 SQL / 80 `count(*)` при 40 сессиях).
- Тест `test_list_sessions_sql_count_is_bounded`: 40 сессий, listener на `before_cursor_execute` вокруг `service.list_sessions` → `len(statements) <= 6` (фактически 4), 40 items.

### P2-2 — гонка archive vs POST /messages (исправлено)
- Добавлен `_is_session_archived_db_error(exc)` (`23514` + `copilot:session_archived`).
- В `post_message` обёрнуты `copilot.update_session` (ветка `body.context`) и оба `_append_message` (user/assistant): при `23514 copilot:session_archived` поднимается `CopilotSessionArchived` → **409 `COPILOT_SESSION_ARCHIVED`**, транзакция откатывается (0 новых сообщений).
- `patch_session` также использует этот маппинг.
- Тест `test_archive_racing_post_message_maps_to_409`: детерминированная интерливинья через monkeypatch `_agent_for` (архив коммитится между проверкой статуса и записью) для POST без context и с `context=REPORT` → оба `409 COPILOT_SESSION_ARCHIVED`, `copilot.messages` = 0, сессия `ARCHIVED`.

### P2-3 — `simplify_aql` формулировка + status (исправлено, задокументированный долг)
- `query_artifacts` теперь фильтруются по `artifact_type='QUERY_DRAFT'`, `stage='S4'`, **`status='PROPOSED'`**; без PROPOSED-черновика — `draft_missing`.
- Само преобразование sigma/Splunk не добавлялось (как и согласовано Reviewer как допустимый долг): сервис честно отвечает «Черновик AQL перепроверен static-check (PASS) … предложение ниже — новая PROPOSED-ревизия **без изменений**, исполнения нет.» / для FAIL — «AQL не прошёл static-check (FAIL) … Черновик-предложение не создано»; слово «упрощён» из ответа убрано. `templates.py` (замороженный H-03) не изменялся; H-05 предупреждён, что Apply продвинет неизменённый черновик.
- Тест `test_harness_object_status_surface_and_simplify_aql` дополнен: в ответе нет «упрощён», есть «без изменений».

### P3-1 — TOCTOU PATCH title vs archive (закрыто на сервисном уровне)
- `_lock_session(session, session_id)` (`pg_advisory_xact_lock(hashtextextended("copilot:session:<id>", 0))`) берётся в `patch_session` до чтения строки; archive/context/title PATCH одной сессии сериализуются. После ожидания второй PATCH читает уже закоммиченный `ARCHIVED` и получает 409.
- Тест `test_patch_title_vs_archive_is_serialized`: archive удерживает session-lock после чтения OPEN-строки (monkeypatch `_session_row` + event), title-запрос стартует параллельно и блокируется; после commit archive title получает `409 COPILOT_SESSION_ARCHIVED`, в БД `ARCHIVED` и исходный title.
- Ограничение: `0047` не менялась (заморожена), поэтому DB-level проверка `p_title` на archived в `copilot.update_session` отсутствует; прямой вызов definer'а в обход сервиса/без advisory-lock остаётся P3 advisory для отдельного тикета H-02/H-05. Через HTTP API гонка закрыта.

### P3-2 — дубли `PROPOSED` (оставлено advisory, H-05)
- Дедупликация/`SUPERSEDED` в H-04 не добавлялись по решению Reviewer/Chief: это зона H-05 Apply/Discard; поведение не расширялось.

## RED → GREEN (фактические exit codes)

| # | Команда | Exit | Результат |
|---|---|---:|---|
| R1 | RED до фикса: `pytest -q tests/test_m12_api.py -k "write_time_screening or sql_count_is_bounded or archive_racing_post_message or patch_title_vs_archive or harness_object_status_surface_and_simplify_aql"` | **1** | `7 failed, 17 deselected` (на момент прогона до добавления отдельного assistant-secret теста: P1-тесты, P2-1 `83 SQL`, P2-2 `500`, P3-1, P2-3) |
| G1 | После фикса (финальный набор): `pytest -q tests/test_m12_api.py -k "write_time_screening or sql_count_is_bounded or archive_racing_post_message or patch_title_vs_archive or harness_object_status_surface_and_simplify_aql"` | **0** | `8 passed, 17 deselected, 1 warning in 8.26s` |
| G2 | `pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | **`461 passed, 1 warning in 32.90s`** |
| G3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| G5 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies`; `Contracts: 2 kept, 0 broken.` |
| G6 | `git diff --exit-code HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | контракт не менялся |
| G7 | `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0** | `openapi-typescript 7.13.0`, diff пуст (byte-stable) |
| G8 | `git diff --exit-code m12-integration -- <0043..0047 + замороженные modules>` | **0** | миграции 0043–0047 и замороженные файлы не изменены |
| G9 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 (raw rg), 0 matches** | `forbidden_matches=0` |

## Изменённые файлы

- `backend/app/modules/copilot/service.py` — write-time screening assistant/suggestions, P2-1 агрегат, P2-2 маппинг 409, P2-3 status/честный текст, P3-1 session advisory-lock.
- `backend/tests/test_m12_api.py` — 7 новых DB-тестов (4 write-time screening, SQL-count, archive race, title/archive race) + обновлены replay/PII и simplify assertions.
- `docs/evidence/M12-api-rework2.md` — этот файл.

Контракт `contracts/analyst/openapi.json`, `generated.ts`, `0047`, `0043–0046`, `templates.py` и остальные замороженные файлы не изменялись.

## Примечания / остаточные долги

1. **P2-3:** фактический `sigma_aql.transpile_sigma_to_aql`/`transpile_splunk_to_aql` по-прежнему не реализован в H-04 (только перепроверка существующего PROPOSED `QUERY_DRAFT` + честная формулировка); это согласованный с Reviewer долг для H-05 — Apply продвинет неизменённый черновик.
2. **P3-1:** DB-level `0047`-проверка `p_title` для archived не добавлена (миграция заморожена); API-путь закрыт session advisory-lock; прямой вызов definer'а в обход сервиса — отдельный тикет H-02/H-05.
3. **P3-2:** дубли `PROPOSED` при повторных turn'ах не дедуплицируются в H-04; зона H-05.
4. `screen_content(kind="assistant")` маскирует UUID в тексте ответа (например, id run в шаблоне становится `***`) согласно `mask_uuids=True`; тест `generate_hypothesis` обновлён: ответ не содержит сырой UUID run, содержит `***`, статус и карточку suggestion.
