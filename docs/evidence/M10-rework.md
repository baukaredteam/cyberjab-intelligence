# M10-rework — закрытие H-1 / H-2 / H-3 по вердикту финального review

- **Ветка / worktree:** `m10-rework` / `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-rework`, создан от `63c0dd2` (`m10-clean`).
- **Коммит реализации:** `0a058746c7bb6b2ccd255de6cc94bfe263abae60` (`fix(M10-rework): per-call analyst key, fail-closed enabled gate, canonical Admiralty`).
- **База:** `main @ c16fe47` и `m9-integration @ 4772030` не тронуты; push, merge, deploy не выполнялись; живые Vault/LLM/Threadlinqs/QRadar не вызывались.
- **Область:** только три High/P1 блокера из `docs/evidence/M10-review.md` (`8a1c252`). Medium не исправлялись и перечислены ниже как открытые.

## 1. Что исправлено

### H-1 [Security] — HTTP-генерация на per-call ключе аналитика — FIXED

- `backend/app/interfaces/analyst_api/hunt_generation_routes.py`: вместо `build_hypothesis_model` (серверный `config.apiKeyRef`) маршрут получает `api_key_ref` через `analyst_keys.key_ref_for_run(session, identity, customer_id)` и вызывает `build_analyst_hypothesis_model(..., api_key_ref=api_key_ref)`.
- Нет ключа → `key_ref_for_run` бросает `ForbiddenError` (403) до `generate_hunt_hypothesis`, чтения отчёта и вызова модели. Битый ref → `validate_ref`/`validate_api_key_ref` → `ValidationError` (422). Серверный `CLOUD_MODEL_API_KEY_REF` не используется как fallback.
- Тесты:
  - `test_http_generation_uses_each_analysts_own_key_and_fails_closed_without_one` (`test_m10_demo.py`): при включённых `CLOUD_MODEL_*` и заданном серверном ref аналитик без строки в `agents.analyst_keys` получает 403, `spy.attempts == 0`, `spy.resolves == 0`, `spy.refs == []`; затем ANALYST_A и STEWARD_A с разными per-call ref получают 201, `spy.refs == [ANALYST_KEY_REF_A, STEWARD_KEY_REF_A]`, `spy.resolves == 2`, `spy.attempts == 2`, серверный ref не резолвился, body каждого вызова — ровно `CLOUD_REQUEST_KEYS`, `detect_forbidden(spy.sent_text()) == {}`.
  - `test_generate_request_is_strict_about_unknown_keys`: `build_analyst_hypothesis_model` с `https://...` ref → `ValidationError` (422), 0 попыток/резолвов.

### H-2 [Security] — fail-closed гейт `enabled` — FIXED

- `HuntGenerateRequest.agentDefinitionId: uuid.UUID` — поле обязательно (ранее `| None = None`). OpenAPI/`generated.ts` перегенерированы (см. §2).
- `backend/app/modules/hunting/generation_service.py`:
  - `_require_definition_enabled` проверяет владение определением через tenant-scoped `agents.authorized_definitions(CAST(:ids AS uuid[]))` → нет строки (несуществующее/чужое) → `NotFoundError` 404;
  - затем `agents.authorized_agent_enabled(CAST(:ids AS uuid[]))` → отсутствие строки или `enabled != true` → `ForbiddenError` 403;
  - из `generate_hunt_hypothesis` удалён параметр `agent_enabled` (дефолта `True` в usecase больше нет). Чистые статические слои (`require_customer_access`, роль, tool allowlist) по-прежнему отрабатывают до любого чтения сессии; фактический `enabled`-гейт резолвится из БД сразу после них, до чтения сектора/профиля/отчёта/логов и до вызова модели. `agents/*` не изменялись (замороженный `authorize_hunt_card_generation` вызывается с явным `agent_enabled=True` только как статический слой; см. комментарий в коде).
- Тесты:
  - `test_http_demo_flow_generates_reviews_and_reuses_few_shot` (`test_m10_demo.py`): без `agentDefinitionId` → 422; случайный/чужой (`DEF_B`) id → 404; определение без строки toggle (`DEF_A_UNTOGGLED`) → 403; `enabled=false` (`DEF_A_DISABLED`) → 403; во всех случаях 0 карточек; `enabled=true` (`DEF_A`) → 201.
  - `test_generate_request_is_strict_about_unknown_keys`: `HuntGenerateRequest.model_validate({"reportId": ...})` → `ValidationError`.
  - `test_generation_service_refuses_before_any_database_read`: статические отказы (чужой клиент/нет роли/`log_parser`/чужой tool allowlist) не доходят до `_BoomSession`.
  - `test_http_route_reports_gate_refusal_and_denies_foreign_customer`: тела запросов обновлены с обязательным `agentDefinitionId`; gate-отказ 409 и чужой клиент 404 сохранены.

### H-3 [Correctness] — Admiralty из канонических рейтингов, без фабрикации B/2|3 — FIXED

- `backend/app/modules/intel/admiralty.py`: добавлена `accepted_report_admiralty(session, identity, customer_id, report_id) -> tuple[Reliability, Credibility] | None` — читает только `ACCEPTED` `DECISION` по `intel.authorized_feed_ratings` для feed-item'а, привязанного к report_id, через tenant-scoped `intel.authorized_feed_items`; proposal/rejected/отсутствие рейтинга → `None`.
- `backend/app/modules/hunting/hunt_card_generator.py`: удалён `DEFAULT_SOURCE_RELIABILITY = "B"` и расчёт `"2" if len(evidence) >= 2 else "3"`; `_resolve_admiralty(None) -> HuntAdmiralty(sourceReliability=None, informationCredibility=None, confidence="LOW")`; при переданных кодах — `weakest_admiralty` без среднего/числового скринга; невалидные коды → `CardRefused`.
- `backend/app/modules/hunting/generation_service.py`: HTTP-путь передаёт `admiralty_codes=accepted_report_admiralty(...)` в `generate_hunt_card`.
- Тесты:
  - `test_admiralty_never_exposes_a_numeric_score_or_average` (`test_m10_hunt_card.py`): без кодов → `None/None/LOW`; явные `("A","4")` → `A/4/LOW`; невалидные коды → `CardRefused`; в `hunt_card_generator.py` нет `DEFAULT_SOURCE_RELIABILITY`.
  - `test_usecase_reads_definer_report_verifies_digest_persists_and_dedupes`: замороженный внутренний usecase без рейтинга отдаёт `None/None/LOW` (не фабрикует B/3).
  - `test_http_demo_flow_...`: отчёт A имеет только `REJECTED` рейтинг (`C/5`) → карточка `sourceReliability=None, informationCredibility=None, confidence=LOW`; перед генерацией B засеян `ACCEPTED` рейтинг (`A/2`) → `A/2/HIGH`.
  - `apps/analyst-web/e2e/m10-demo.spec.ts`: E2E сеет `ACCEPTED` рейтинг для A (`A/2/HIGH`), для B без рейтинга проверяет `null/null/LOW`; генерирует с обязательным `agentDefinitionId` и per-call ключом в `agents.analyst_keys`.

## 2. Контракт / OpenAPI

- `uv run --project backend python backend/export_openapi.py` → exit 0.
- `pnpm --dir apps/analyst-web generate:api` → exit 0.
- После коммита повторный экспорт/генерация: `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` → **exit 0** (byte-stable).
- Diff против `63c0dd2`: `paths_removed=[]`, `ops_removed=[]`, `ops_changed=[]`, `schemas_removed=[]`, `schemas_added=[]`, `schemas_changed=['HuntGenerateRequest']`; у схемы `props_removed=[]`, `props_added=[]`, `required: ['reportId'] → ['reportId','agentDefinitionId']`, тип `agentDefinitionId` сужен с nullable-опционального до обязательного `uuid`. **REMOVED=0**; единственное намеренное изменение — обязательность `agentDefinitionId` по H-2.

## 3. TDD RED → GREEN

- **RED:** `uv run pytest -q tests/test_m10_hunt_card.py tests/test_m10_demo.py` до реализации → **exit 1**, `6 failed, 36 passed, 1 warning` (падали: Admiralty B/3 vs nulls, отсутствие обязательного `agentDefinitionId`, per-call ключ/403, canonical Admiralty в HTTP).
- **GREEN (targeted сначала):** те же два файла → **exit 0**, `42 passed, 1 warning`.
- **GREEN (расширенный targeted, после коммита `0a05874`):**
  `uv run pytest -q tests/test_m10_demo.py tests/test_m10_hunt_card.py tests/test_m10_sigma_aql.py tests/test_m10_review.py tests/test_m10_relevance_gate.py tests/test_m10_log_onboarding.py tests/test_m10_ui_contract.py tests/test_0044_m10_schema.py tests/test_m9_egress.py tests/test_m8d_cloud_model_adapter.py` → **exit 0**, `241 passed, 1 warning in 18.22s`.

## 4. Гейты (exit codes) на `0a058746c7bb6b2ccd255de6cc94bfe263abae60`

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| C1 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **0** | prepare head `0044`; SQL-пробы 0027–0044 PASS (включая `ALL 0044 HUNT HYPOTHESIS CHECKS PASSED`); **1136 passed, 1 warning in 533.24s**; vitest `18 files / 85 tests passed`; Playwright **15 passed (1.9m)**; `All requested test suites passed.` Лог: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m10-rework-full-gate.log`. |
| C2 | `uv run ruff check .` (backend) | **0** | `All checks passed!` |
| C3 | `uv run mypy app` | **0** | `Success: no issues found in 172 source files` |
| C4 | `uv run lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C5 | `pnpm --dir apps/analyst-web lint` / `tsc --noEmit` / `build` | **0** | eslint чисто; `tsc --noEmit` 0; `vite build` собрано (`index-BOoq360D.js 442.52 kB`). |
| C6 | `pnpm --dir apps/analyst-web exec playwright test e2e/m10-demo.spec.ts` (до полного gate) | **0** | `3 passed (21.5s)` (включая canonical Admiralty A/2/HIGH и null/null/LOW для B). |
| C7 | `uv run --project backend python backend/export_openapi.py` + `pnpm --dir apps/analyst-web generate:api`; затем `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** / **0** | OpenAPI и `generated.ts` byte-stable; OA diff vs `63c0dd2`: REMOVED=0. |
| C8 | `DENYLIST_TERMS=<3 синтетических canary> node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist backend/app backend/tests apps/analyst-web/src apps/analyst-web/e2e` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 418 text file(s).` |
| C9 | `git diff --exit-code 63c0dd2 -- backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents` | **0** | `0044`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/*` не изменены. |
| C10 | `git diff --check` | **0** | пробелы/конфликт-маркеры чисты. |

**Egress-spy:** в `test_http_generation_uses_each_analysts_own_key_and_fails_closed_without_one` без ключа — `spy.attempts == 0`, `spy.resolves == 0`; с двумя ключами — 2 вызова, body каждого ровно 4 allowlisted-ключа `CLOUD_REQUEST_KEYS`, `detect_forbidden(spy.sent_text()) == {}`, серверный ref не резолвился. В in-contour E2E и `test_m10_demo.py` — `socket_guard()` без сетевых сокетов.

## 5. Открытые Medium из отчёта Reviewer (не входили в scope, не исправлялись)

- **M-1:** `hunting.insert_hunt_hypothesis_evidence` (0044) принимает `p_verified=true` и произвольную цитату без substring-проверки в БД.
- **M-2:** CAS/feedback definer'ы (0044) не держат переходы статуса, роль и tenant `linked_customer_id` на уровне БД.
- **M-3:** regex-редакция PII неполна для IPv6/free-text PII и сырых `eventNames` (`field_onboarding.py`, `log_onboarding.py`).
- **M-4:** глубокие Sigma/Splunk condition дают необработанный `RecursionError` → HTTP 500.
- **M-5:** LLM-маппинг неоднозначных полей не подключён в HTTP-пути; Sigma/Splunk читаются только из `feed_items.raw`.
- **M-6:** N+1 чтение few-shot без SQL `LIMIT`.
- **M-7:** конкурентная генерация одной карточки дважды вызывает модель и оба раза отвечает 201.
- Также по отчёту открыты M-8 и Low L-1..L-5; они не затрагивались.

## 6. Не проверялось / ограничения

- Живые Vault, облачная LLM, Threadlinqs MCP и QRadar не вызывались (A-10); egress/denylist проверены stub/socket-guard/сканером.
- Remote CI не запускался (push не выполнялся); зелёные — локальные гейты C1–C10.
- Merge в `m9-integration`/`main`, push и deploy не выполнялись; для них нужен отдельный письменный GO владельца.
- Подтверждение владельцем A-11/Admiralty-семантики (канонический `ACCEPTED` рейтинг, иначе null/LOW) остаётся за владельцем.
