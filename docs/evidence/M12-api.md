# M12 H-04 — API-слой Copilot: evidence

- **Дата:** 2026-12-24
- **Ветка:** `m12-04-api` (от `m12-integration` @ `4427630`)
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`
- **Коммит реализации:** `6318f45` `feat(M12-H-04): add Copilot API service, routes and contracts`
- **HEAD:** коммит с этим evidence-файлом (поверх `6318f45`)
- **main / m12-integration:** не изменялись; merge/push в `main` не выполнялись.

## Изменённые/новые файлы

| Файл | Что |
|---|---|
| `backend/app/modules/copilot/service.py` (new) | `create_session`, `list_sessions`, `get_session`, `patch_session`, `list_messages`, `post_message`, `explain_relevance`, `list_agents`; turn по 8 интентам; definer-функции 0047; аудит `COPILOT_*`; policy/redaction/templates H-03 |
| `backend/app/interfaces/analyst_api/copilot_routes.py` (new) | Роутер `/customers/{customer_id}/copilot`: agents, sessions CRUD/archive/context, messages list/post, relevance explain; `RESPONSES` ErrorEnvelope 401/403/404/409/422/500/503 |
| `backend/app/interfaces/analyst_api/router.py` | Только импорт и `include_router(copilot_router)` |
| `contracts/analyst/openapi.json` | Аддитивный экспорт 5 новых путей (8 методов) и 15 Copilot-схем |
| `apps/analyst-web/src/api/generated.ts` | Перегенерирован `generate:api` |
| `backend/tests/test_m12_api.py` (new) | 14 тестов: openapi/egress-статик, agents, sessions/isolation, contexts, explain+turn, idempotency/content-gate, recommend+note, generate, object_status+surface+simplify, S7 cards, field_mapping, reject/error envelope |
| `docs/evidence/M12-api.md` (new) | этот файл |

Замороженные `modules/copilot/{contracts,policy,intents,redaction,templates,agents,errors,retention}.py`,
`harness/*`, `hunting/*`, `customers/field_onboarding.py`, `memory/*`, `products/*`,
`relevance/*`, `0047` не изменялись.

## TDD RED → GREEN

- **RED (первый прогон, до реализации):** `pytest -q tests/test_m12_api.py` → **exit 1**:
  `2 failed, 8 errors` — отсутствовали `copilot_routes.py`/`service.py` и пути OpenAPI; DB-фикстура также падала на очистке тестовых таблиц (исправлено в тесте: снятие append-only/immutable триггеров на время cleanup).
- **GREEN:** см. команды ниже.

## Проверки (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
|---|---|---|---|
| G1 | `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` (с `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR` на disposable `cyberjab_test`, head `0047`) | **0** | `450 passed, 1 warning in 20.92s` |
| G2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.86s` |
| G3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| G5 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies... Contracts: 2 kept, 0 broken.` |
| G6 | `uv run --project backend python backend/export_openapi.py` | **0** | `wrote .../contracts/analyst/openapi.json` |
| G7 | OpenAPI additive diff (сравнение `git show HEAD:contracts/analyst/openapi.json` с новым JSON) | **0** | `added_paths 5`, `removed_paths 0`, `changed_existing_paths 0`, `added_schemas 15`, `removed_schemas 0`, `changed_schemas 0` |
| G8 | `pnpm --dir apps/analyst-web generate:api` | **0** | `openapi-typescript ... -> src/api/generated.ts` |
| G9 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` после коммита и повторного `generate:api` | **0** | пустой diff (byte-stable) |
| G10 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 у raw `rg`** (нет матчей — ожидаемо); wrapper подсчёта `Measure-Object` | **0 matches**; `forbidden-network-token matches: 0`, wrapper exit 0 |
| G11 | egress-spy `socket_guard()` в `test_m12_api.py` вокруг turn'ов `explain_relevance`, `generate_hypothesis`, `simplify_aql` | **0** | тесты G1 прошли; попыток сети 0 (guard бросил бы исключение) |
| G12 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без ошибок |
| G13 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; `✓ built in 1.41s` (только pre-existing warning о размере чанка >500 kB) |

Примечание: на Windows `export_openapi.py` пишет CRLF; после экспорта файл нормализован в LF согласно `eol=lf` атрибуту репозитория, `git status` чист. Повторный `export_openapi.py` даёт семантически идентичный JSON (G7); `generated.ts` после коммита остаётся байт-стабильным (G9).

## Покрытие контракта H-04

- **Sessions:** `POST/GET/PATCH /sessions`, `GET /sessions/{id}`, `GET/POST /sessions/{id}/messages`; только свои сессии (`copilot.authorized_sessions(user_id, customer_ids)`); `status/q/limit/offset`, `afterSeq`; `seq` 1,2,3…; `lastMessageAt + 180d` → `expiresAt`; `messageCount/suggestionCount`.
- **Контексты 5 видов:** `CLIENT`, `REPORT` (match + `report_revision_belongs_to_report` + digest по `authorized_latest_report`/`report_revision_meta`), `HUNT_HYPOTHESIS` (`authorized_hunt_hypothesis`), `HARNESS_RUN` (`harness.authorized_run`), `FIELD_ONBOARDING` (`onboarding.authorized_threads`); PATCH только OPEN, archived → 409 `COPILOT_SESSION_ARCHIVED`; PATCH REPORT с неактуальной ревизией → 409 `COPILOT_STALE_CONTEXT`.
- **Turn:** все 8 интентов: `explain_relevance` (REPORT / HARNESS_RUN `RUN_G0`), `object_status` (hypothesis/run/report/onboarding), `recommend_fields` (только approved inventory + `list_field_catalog`), `generate_hypothesis` (`harness.run_service.create_run`, `REPORT_REVISION`, идемпотентно; карточка при `WAITING_HUMAN/H1`), `simplify_aql` (повторный `aql_static_check` против closed_schema пиненной approved inventory; FAIL → без suggestion; AQL не исполняется), `surface_run_artifact` (S3 `HUNT_PLAN`, S7 `REPORT_DRAFT`/`MEMORY_CANDIDATE`), `draft_field_mapping` (подтверждённый hunt-log upload / redacted field-onboarding upload, без мутации), `draft_note` (NOTE, PII-маскированный masked content); `UNKNOWN`/`NEEDS_CONTEXT` → 0 tool-call.
- **Policy:** `CopilotPolicy.authorize` на каждый инструмент; `actorRole` выбирается из `Identity.roles` по `COPILOT_TOOL_ROLES`; `agentRole` сужает `COPILOT_ROLE_TOOLSETS`; budget 4 calls / 10s; DENY/STOP пишутся в `tool_calls` и `COPILOT_TOOL_DECISION`/`COPILOT_TOOL_DENIED` без аргументов/результатов; `available_actions` всегда вызывается с серверным `is_owner`.
- **Идемпотентность:** `clientMessageId` повтор → 200 с существующим turn, без новых сообщений/аудита.
- **Безопасность контента:** `screen_content` один раз на входе; секрет/unsafe/too-long → 422 без записи; на чтении сохранённый текст не пере-скринится (`CopilotContextRef.model_validate`/DTO без `screen_content`).
- **Ошибки:** `COPILOT_ROLE_DENIED` 403, `COPILOT_SESSION_NOT_FOUND` 404 (чужая сессия/клиент), `CUSTOMER_ACCESS_DENIED` в аудите для чужого клиента, `COPILOT_AGENT_NOT_AVAILABLE` 404, `COPILOT_SESSION_ARCHIVED` 409, `COPILOT_SECRET_REJECTED`/`COPILOT_UNSAFE_CONTENT` 422; тело — существующий `ErrorEnvelope{code,message,correlation_id}`.
- **Аудит:** `COPILOT_SESSION_CREATED`, `COPILOT_SESSION_ARCHIVED`, `COPILOT_CONTEXT_CHANGED`, `COPILOT_MESSAGE_APPENDED` (без content), `COPILOT_TOOL_DECISION`, `COPILOT_TOOL_DENIED`, `COPILOT_SUGGESTION_CREATED`; payload только id/классы/диджесты.

## Отклонения от H-01 / ограничения (открыто)

1. **`simplify_aql`:** реализован как повторная проверка существующего `QUERY_DRAFT` (S4) через `aql_static_check` против `closed_schema` пиненной approved inventory; отдельный синтез из Sigma/Splunk-вложений отчёта через `transpile_sigma_to_aql`/`transpile_splunk_to_aql` не добавлялся (при отсутствии QueryDraft — `NEEDS_CONTEXT`/`draft_missing`, suggestion не создаётся). Это ужесточает «AQL никогда не исполняется» и не создаёт запросов из воздуха.
2. **`draft_field_mapping`:** для `FIELD_ONBOARDING` поддержаны hunt-log upload (требуется `HUNT_LOG_REDACTION_CONFIRMED`) и обычный redacted upload field-onboarding (детерминированный парсер, без вызова порта). Для `HARNESS_RUN` в `CopilotContextRef` нет uploadId, поэтому возвращается `NEEDS_CONTEXT` без tool-call.
3. **`HUNT_HYPOTHESIS` card при H1:** если артефакт `HUNT_HYPOTHESIS_CARD_VIEW` есть, но строка `hunting.hunt_hypotheses` отсутствует, nullable-поля `hypothesisId`/`hypothesisRevisionId` опускаются (иначе FK `fk_copilot_suggestions_hypothesis` не даст создать suggestion); при наличии строки оба id заполняются.
4. **Pydantic-валидация контекста:** структурно неверный `CopilotContextRef` (несовместимые колонки, digest не 64 hex/не совпал с canonical) отдаётся существующим обработчиком как `422 VALIDATION` (как и оговорено в H-01 §2.3); серверные проверки принадлежности/актуальности дают `COPILOT_CONTEXT_NOT_FOUND` 404 / `COPILOT_INVALID_CONTEXT` 422 / `COPILOT_STALE_CONTEXT` 409.
5. **`errorCode` в `tool_calls`:** для ALLOW-вызова без ошибки поле `errorCode` = null (ключ присутствует); допускается контрактом `CopilotToolCallOut.errorCode: str|None`.
6. **`COPILOT_POLICY_DENIED` 403 вне роутера:** в H-04 нет HTTP-пути для вызова запрещённого класса; политика H-03 (`CopilotPolicy.authorize`) возвращает DENY для forbidden-классов, turn пишет `COPILOT_TOOL_DECISION` + `COPILOT_TOOL_DENIED`. Прямой сервисный вызов запрещённого инструмента в публичном API H-04 не экспонируется (кандидат на runtime-probe H-07).
