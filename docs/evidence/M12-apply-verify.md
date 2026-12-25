# M12 H-05 — независимая проверка (Verifier): Apply/Discard

- **Вердикт:** **BLOCKED** — P0 = 0, **P1 = 1**, P2 = 2, P3 = 1.
- **Проверенный HEAD:** `db878cf9296cdc6cc4cfa38c3bc065f4736bcfc3` (`refactor(M12-H-05): strip narration comments and dead test helper (CLEAN)`); ветка `m12-05-apply` = `origin/m12-05-apply`.
- **Код H-05:** `e6cd0fd` (реализация, тесты, OpenAPI/`generated.ts`), `561fedc` (сортировка импортов), `84b2d2b` (evidence), `db878cf` (CLEAN); код с `db878cf` не менялся.
- **База:** `m12-integration @ fbd841b`; `main = f0d87f3`, `m12-integration = fbd841b` не тронуты, merge/push в `main` не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-05`.
- **БД:** disposable `cyberjab_test` (PostgreSQL 18, `localhost:5432`), head `0047`; пересобрана `scripts/m3-e2e-prepare.mjs` (exit 0).
- **Спецификация:** `M12-tickets.md` H-05 (строки 132–142), `M12-H-01-copilot-schema-design.md` §5.1–5.2 (строки 426–458). `H-01 §6` — это UI-контракт для H-06, к Apply-матрице H-05 он не относится; сверка велась с §5.2 и тикетом H-05.
- **Дата:** 2026-12-25.
- **Артефакты проверки (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-verify\` — собственные probe-скрипты и логи; SHA-256 в §9. Секретов/сырых логов/URL с паролями в evidence нет.

## 1. Границы изменений

| Проверка | Exit | Факт |
| --- | ---: | --- |
| `git status --short --branch` (до evidence) | 0 | `## m12-05-apply...origin/m12-05-apply`, рабочее дерево чисто |
| `git diff --name-status fbd841b..db878cf` | 0 | 9 файлов: `copilot/{suggestions.py,adapters.py,service.py}`, `copilot_routes.py`, `test_m12_suggestions.py`, `openapi.json`, `generated.ts`, `docs/evidence/M12-apply*.md`; только H-05-файлы |
| `git diff --exit-code fbd841b..db878cf -- 0043/0044/0045/0046/0047 harness hunting field_onboarding.py memory products relevance` | **0** | замороженные модули и миграции не тронуты (пустой diff) |

## 2. Гейты (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m12_suggestions.py tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` (`TEST_DATABASE_URL(_MIGRATOR)` на `cyberjab_test`) | **0** | `477 passed, 1 warning in 49.85s` (ожидалось ≥477) |
| G2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.75s` |
| G3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| G5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G6 | `uv run --project backend python backend/export_openapi.py` → нормализация CRLF→LF → `git diff --exit-code -- contracts/analyst/openapi.json` | **0 / 0** | экспорт exit 0; после нормализации diff пуст |
| G7 | собственный `openapi_diff.py` (`fbd841b` vs HEAD) | **0** | `removed 0`, `changed 0`; `added paths: 2` (`/suggestions/{suggestion_id}/apply`, `/discard`), `added schemas: 1` (`CopilotSuggestionDecisionIn`) |
| G8 | `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0** | генерация exit 0; diff пуст (byte-stable) |
| G9 | `pnpm --dir apps/analyst-web lint`; `pnpm --dir apps/analyst-web build` | **0; 0** | eslint без ошибок; `tsc --noEmit && vite build`, `✓ built in 364ms` (только pre-existing warning chunk >500 kB) |
| G10 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1** (0 матчей) | сетевых токенов в Copilot-коде нет; `test_copilot_modules_have_zero_forbidden_egress_tokens` в G1 прошёл; egress-spy `socket_guard` в G1 и в пробах ниже — 0 попыток сети |
| G11 | `pytest -q tests/test_m12_suggestions.py::test_long_valid_aql_2143_and_2100_chars_produce_suggestions -v` | **0** | `1 passed`; P2-4 регресс жив |
| G12 | собственный `probe_p24_boundary.py` | **0** | `query 4000 accepted, 4001 rejected; suggestion free text 2001 rejected` (лимит 4000 только для `query`, 2000 для свободного текста сохранён) |
| G13 | H-04-регресс: прежние пробы `verify_probes_r3.py` (447 проверок) и `round4_probes.py` (517 проверок) на коде H-05 | **0; 0** | `SUMMARY checks_passed=447 sections_failed=0`; `ROUND4_CHECKS=517` (redaction/PII, masked digests, static-check, replay cid, archive, `list_sessions` — без регрессий) |
| G14 | `pytest --collect-only -q tests/test_m12_suggestions.py`; поиск `skip/xfail/pytest.mark` | **0** | `12 tests collected`; единственный `pytest.mark` — `skipif` без `TEST_DATABASE_URL` (строка 145), новых skip/xfail нет |

Примечание: локальный экспорт OpenAPI пишет CRLF, HEAD-файл в git — LF; после нормализации EOL diff пуст (как и в evidence Engineer).

## 3. Независимые HTTP/DB-пробы (Verification Receipt)

Все пробы — собственные скрипты в `m12-05-verify\`, запускались через `uv run --directory backend python ...` на `cyberjab_test`; фикстуры tenant'ов брались из тестовых seed-хелперов, утверждения и сценарии — Verifier'а. Ссылки на строки кода — в HEAD `db878cf`.

| Проба | Exit | Результат |
| --- | ---: | --- |
| `probe_matrix.py` | **0** | **42/42 PASS**: happy/ошибка/повтор/роль для 7 видов, 403 `COPILOT_ROLE_DENIED` + `COPILOT_APPLY_DENIED`, 404 не-владельцу/чужой тенант, 409 CAS/replay/not-ready/conflict, Discard (владелец любой chat-ролью, roleless 403, repeat 409), self-review H1/H3/FIELD_MAPPING 403+аудит, rollback после записи цели для HUNT_PLAN/QUERY_DRAFT/NOTE, egress 0 |
| `probe_harness_semantics.py` | **1 (находка P3-1)** | 9/10 PASS; FAIL: `advanceKey` адаптера ≠ `advanceKey` `Orchestrator.advance` для `idempotencyKey=copilot:{id}` |
| `probe_integration.py` | **1 (находка P1-1)** | реальная карточка `HUNT_PLAN` из H-04 → Apply 409 `body_target_mismatch`; контрфакт с `parentArtifactId=S3-артефакт` → 200, новая PROPOSED-ревизия, G3 GO, 2 события; реальная `QUERY_DRAFT` → 200 |
| `probe_real_flows.py` | **1 (находки P1-1, P2-1)** | **29/31 PASS**: через реальные turn'ы H-04 созданы и применены `HUNT_HYPOTHESIS`, `REPORT_DRAFT`, `MEMORY_CANDIDATE`, `NOTE` (REPORT + FIELD_ONBOARDING + HUNT_HYPOTHESIS), `FIELD_MAPPING`, `QUERY_DRAFT`; FAIL: `HUNT_PLAN` Apply → 409 `body_target_mismatch`; `QUERY_DRAFT` Apply → 200, но 0 новых артефактов/gate/событий |

### 3.1 Что именно подтвердила матрица (`probe_matrix.py`, 42/42)

- `HUNT_HYPOTHESIS`: Apply владельцем-ANALYST → 200, `resultRef={kind:"H1_QUEUE",runId,hypothesisId,hypothesisRevisionId,queue:"H1"}`; `hunting.hunt_hypotheses` (revision/status/updated_at) не изменился; повтор → 409, аудит `COPILOT_SUGGESTION_APPLIED` ровно 1. Не владелец/чужой тенант → 404; неверный digest → 409 и статус остаётся `PROPOSED`; REVIEWER+STEWARD владелец → 403 `COPILOT_ROLE_DENIED` + 1 `COPILOT_APPLY_DENIED`; run не H1 → 409 `COPILOT_APPLY_TARGET_NOT_READY` (`run_not_waiting_h1`); карточки нет → `card_missing`; устаревшая ревизия гипотезы → 409 `COPILOT_APPLY_TARGET_CONFLICT` (`hypothesis_revision_stale`).
- `HUNT_PLAN` (валидная ручная карточка): Apply ANALYST → 200; новая строка `harness.artifacts` `PROPOSED`, `parent_artifact_id=исходный`, `created_by=ANALYST`, digest = `resultRef.artifactDigest`; старый артефакт (status/revision/digest) не изменён; 1 строка `harness.gate_results` G3 GO `FEASIBILITY_OK`; run_events ровно 2: `ARTIFACT_APPENDED` + `GATE_RESULT` (stage S3, `SYSTEM`, одинаковый `advanceKey`); `run.state` не изменён (`RUNNING/S3`); повтор 409; G3 NO_GO → 409 `COPILOT_APPLY_TARGET_CONFLICT` (`gate_g3_no_go`), ни артефакта, ни gate, ни событий; forced rollback после записи цели → 409, счётчики артефактов/gate/событий без изменений, suggestion `PROPOSED`, аудита `APPLIED` нет; retry → ровно один набор записей и 1 аудит.
- `QUERY_DRAFT` (валидная изменённая AQL): Apply ANALYST → 200; новая `PROPOSED`-ревизия `S4` с `parent_artifact_id=исходный`, в теле новый query; старый не изменён; G4 PASS `QUERY_SAFETY_OK`; 2 события; повтор 409; FAIL static-check (неизвестное поле при `staticCheck:"PASS"` в теле) → 409 `aql_static_check_failed`, без записей; подменённый `queryHash` → 409 `query_hash_mismatch`; forced rollback после записи цели → без следов; `socket_guard` — 0 сети, AQL не исполнялся.
- `FIELD_MAPPING`: ANALYST-владелец → 403 `COPILOT_ROLE_DENIED` + `COPILOT_APPLY_DENIED`; порт, бросающий `ServiceUnavailableError`, → 503, suggestion `PROPOSED`, строки `onboarding.field_suggestions` нет; STEWARD+REVIEWER применяет → 200, создаётся `PROPOSED`-предложение онбординга; self-review `decide_suggestion` тем же пользователем → 403 + `FIELD_SUGGESTION_REVIEW_DENIED`, предложение остаётся `PROPOSED`.
- `REPORT_DRAFT`/`MEMORY_CANDIDATE`: ANALYST-владелец → 403 + denial-аудит; run не H3 → 409 `COPILOT_APPLY_TARGET_NOT_READY` (`run_not_waiting_h3`); устаревший digest → 409 `artifact_digest_mismatch`; `candidateIndex` вне границ → 409 `candidate_index_mismatch`; реальные потоки (`probe_real_flows.py`) — 200, `resultRef.kind="H3_QUEUE"`, `queue="H3"`, `candidateIndex` для MEMORY; `memory.records`, `products.products`, `products.product_revisions` до=после; `publish_hunt_report`/`memory.accept` не вызывались (счётчики и gate/artifacts не изменились).
- `NOTE`: реальные turn'ы для REPORT (audit `actor_id=ANALYST_A`, `action=COPILOT_NOTE_APPLIED`, `object_type="copilot_note"`, `object_id=suggestion.id`, `payload.author="human"`, `payload.viaAgent="copilot"`, `resultRef.kind="AUDIT_NOTE"`), FIELD_ONBOARDING и HUNT_HYPOTHESIS → 200; CLIENT/HARNESS_RUN — 200 в матрице; отсутствующая цель → 404 `COPILOT_CONTEXT_NOT_FOUND`, suggestion `PROPOSED`, `COPILOT_NOTE_APPLIED` не пишется; `body.targetKind/targetId` ≠ `target_ref` → 409 `body_target_mismatch`; forced rollback после записи `COPILOT_NOTE_APPLIED` → 409, ни `COPILOT_NOTE_APPLIED`, ни `COPILOT_SUGGESTION_APPLIED`, статус `PROPOSED`; retry → ровно по одной записи каждого аудита; повтор → 409.
- `Discard`: не-владелец 404; неверный digest 409; владелец-REVIEWER (любая chat-роль) → 200 `DISCARDED`, `discarded_by/discarded_at` заполнены, цель не меняется; повтор 409; Apply после Discard 409; владелец без chat-роли → 403 `COPILOT_ROLE_DENIED`, статус `PROPOSED`.
- `Self-review` существующими роутами: H1 (`/harness/runs/{id}/h1/decisions`) и H3 (`/h3/decisions`) владельцем с двойной ролью ANALYST+REVIEWER после Apply → 403 + `HARNESS_SELF_REVIEW_DENIED` (`reason=SELF_REVIEW`, `correlation_id=run_id`), gate не создан, гипотеза/память не изменены; FIELD_MAPPING → 403 + `FIELD_SUGGESTION_REVIEW_DENIED`.

## 4. P1-1 (BLOCKER) — реальная карточка `HUNT_PLAN` из H-04 не применяется: 409 `body_target_mismatch`

**Симптом (воспроизведено дважды: `probe_real_flows.py`, `probe_integration.py`):**

1. H-04-тенант (`cyberjab_test`, обычная фикстура H-04), S3-артефакт `HUNT_PLAN` — контрактно-валидный (`digest == digest_body(body)`, непустые `stories`, G3-проходимые `requirements`), run `WAITING_HUMAN/H1`.
2. Сессия ANALYST с контекстом `HARNESS_RUN`, сообщение «покажи артефакты» → `surface_run_artifact` (реальный продовый путь H-04) создаёт карточку `HUNT_PLAN`.
3. `POST /api/analyst/v1/customers/{customer_id}/copilot/suggestions/{id}/apply` с `{"expectedDigest": <contentDigest>}` владельцем-ANALYST →
   **HTTP 409**, `{"code":"COPILOT_APPLY_TARGET_CONFLICT","message":"Suggestion target rejected the apply (body_target_mismatch)"}`.
   Suggestion остаётся `PROPOSED`, `resultRef=null`, артефакты/gate/события не пишутся (5→5).

**Точная причина (root cause):**
- H-04 `service.py:2224-2239` (`_tool_surface_run_artifact`, ветка `HUNT_PLAN`) кладёт в тело карточки
  `parentArtifactId = hypothesis_ref.artifactId` и `parentArtifactDigest = hypothesis_ref.digest`,
  где `hypothesis_ref = plan.hypothesisRef` — ссылка на **S2 `HYPOTHESIS_PROPOSAL`** (в пробе `...124812`/`"4"*64`), а `targetRef.artifactId/artifactDigest` указывают на **S3 `HUNT_PLAN`** (`...124813`/реальный digest).
- H-05 `adapters.py:440-447` (`apply_hunt_plan`) требует `body.parentArtifactId == target_ref.artifactId` (S3) и `body.parentArtifactDigest == target_ref.artifactDigest`; иначе `_conflict("body_target_mismatch")`.
- Контрфакт (`probe_integration.py`, `probe_real_flows`-условия): та же карточка, но с `body.parentArtifactId = targetRef.artifactId` и `parentArtifactDigest = targetRef.artifactDigest` → **200**, создаётся новая `PROPOSED`-ревизия с `parent_artifact_id = S3-артефакт`, G3 **GO** `FEASIBILITY_OK`, 2 события `ARTIFACT_APPENDED`+`GATE_RESULT`. То есть адаптер и gate работают; ломается стык тела H-04 и проверки H-05.
- `QUERY_DRAFT` из H-04 (`simplify_aql`) этим не страдает: `service.py:2088-2106` кладёт в `body.parentArtifactId` именно `sourceArtifactId` (S4) — совпадает с `targetRef.sourceArtifactId`; Apply → 200.

**Почему тесты H-05 не поймали:** все 12 тестов `test_m12_suggestions.py` (30 вызовов `_insert_suggestion`) собирают `HUNT_PLAN`-карточки вручную; `_plan_target_body` (`test_m12_suggestions.py:1482-1483`) сразу пишет `parentArtifactId=str(plan_id)` и `parentArtifactDigest=plan_digest` — ровно то, что ждёт адаптер. Ни один тест H-05 не проводит карточку через реальный turn `surface_run_artifact → Apply`.

**Соответствие тикету:** H-01 §5.2 (строка 447) и H-05 (строка 136) требуют для `HUNT_PLAN` новую `PROPOSED`-ревизию артефакта с `parent_artifact_id = target_artifact_id`; H-04-карточка в текущем виде даёт `parentArtifactId = hypothesisRef.artifactId`, что противоречит и §5.2, и проверке адаптера. Продуктовый сценарий «предложить S3-план и применить его из Copilot» не работает.

**Что исправить (на выбор, плюс E2E-тест):**
- либо `backend/app/modules/copilot/service.py:2227-2228` — в `CopilotHuntPlanBody` писать `parentArtifactId=artifact_id`, `parentArtifactDigest=artifact_digest` (S3-артефакт; `hypothesis_ref` остаётся в `targetRef.hypothesisRef` и в `HuntPlan.hypothesisRef`);
- либо `backend/app/modules/copilot/adapters.py:440-447` — принимать H-04-форму `body.parentArtifactId == target_ref.hypothesisRef.artifactId`/`parentArtifactDigest == target_ref.hypothesisRef.digest` и использовать `target_artifact_id` как `parent_artifact_id` новой ревизии;
- добавить тест `surface_run_artifact (HUNT_PLAN) → POST /suggestions/{id}/apply → 200` на реальной карточке.

## 5. P2-1 — реальный `QUERY_DRAFT` Apply из `simplify_aql` не создаёт новую ревизию/G4 (тихий no-op)

**Симптом (`probe_real_flows.py`):** реальная карточка `QUERY_DRAFT` из `simplify_aql` (H-04) → Apply ANALYST → **200**, `status="APPLIED"`, но:
- `resultRef = {"kind":"HARNESS_ARTIFACT","stage":"S4","artifactId":<исходный ART_QUERY>,"artifactDigest":<digest исходного>,"gateOutcome":"PASS"}` — `artifactId` и digest совпадают с `targetRef.sourceArtifactId/sourceArtifactDigest` (`...124814`);
- `harness.artifacts`: 5→5 (новой ревизии нет), `harness.gate_results`: 0→0 (строки G4 нет), `run_events`: 0→0.

**Причина:** H-04 `simplify_aql` (`service.py:2002-2106`) не меняет текст запроса (транспиляция Sigma/Splunk не реализована — задокументированный долг H-04), поэтому `new_batch`, который собирает `apply_query_draft` (`adapters.py:637-685`), побайтно совпадает с родительским `QueryDraftBatch`; `harness.append_artifact` идемпотентен по `(run_id, artifact_type, digest)` (`0045_harness_schema.py:735-744`) и возвращает id родителя (`created=False`); `adapters.py:712-733` при `created=False` не пишет gate/события, но всё равно формирует `resultRef` с `gateOutcome:"PASS"` и `stage:"S4"`.
**Оценка:** Engineer описал identical-content ветку как отклонение №4 в `M12-apply.md`, но не отметил, что в единственном реальном продовом пути (`simplify_aql`) она срабатывает **всегда**: Apply сообщает «применено» с `gateOutcome PASS`, хотя новой PROPOSED-ревизии и строки G4 нет. Это не портит данные, но расходится с H-05/§5.2 («новая PROPOSED-ревизия … G4») и с UI-ожиданием ссылки на новую ревизию. **Fix/решение:** либо в ответе/`resultRef` явно отражать идемпотентную привязку к существующему артефакту (и не заявлять новый gateOutcome без gate-строки), либо при Apply всегда создавать ревизию с новой идентичностью (например, учитывать `reworkRound`/`suggestion_id` в теле) — по решению Architect/Chief; и покрыть реальный путь `simplify_aql → Apply` утверждением «новая ревизия + G4». `probe_matrix` с изменённой AQL (`NEW_QUERY_TEXT`) показывает, что при реально изменённом теле адаптер создаёт новую ревизию и G4 PASS корректно.

## 6. Отклонение `Orchestrator.advance` — разбор (не нарушение заморозки; семантические разрывы)

**Проверка утверждения Engineer:** подтверждено кодом и пробой.
- `harness/artifact_store.py:40-42` `_CONTRACTS` знает только `RUN_CONTEXT`; `:60-64` `validate_artifact_input` для `HUNT_PLAN`/`QUERY_DRAFT` бросает `ValidationError("artifact contract is not available in the harness core")` (`probe_harness_semantics.py`: PASS).
- `orchestrator.py:308-312` вызывает `validate_artifact_input` до всего; `:383-386` блокирует `WAITING_HUMAN` (`RUN_AWAITING_HUMAN`); `:447-450` для не-S0 с `validated is not None` бросает `UNEXPECTED_ARTIFACT`. Значит, `Orchestrator.advance` в текущей замороженной сигнатуре не может принимать S3/S4-артефакты; тикетное «если сигнатура не позволяет — адаптер в своём модуле, не править замороженный файл» применено правомерно. Замороженные файлы не изменены (`git diff` exit 0).

**Что адаптер воспроизводит корректно (пробы `probe_matrix.py`, `probe_harness_semantics.py`):**
- Артефакт проходит контракт `HuntPlan`/`QueryDraftBatch`, `seal_stage_artifact` (digest = `digest_body`), `ArtifactStore.append` → `harness.append_artifact` (definer, тот же путь, что Orchestrator; не прямой DML).
- Родитель: новая строка `PROPOSED` с `parent_artifact_id = target_artifact_id`; старая строка не изменена (status/revision/digest/body).
- Gate вычисляется **до** записи: G3 через `evaluate_g3`, G4 через `evaluate_g4` + повторный `static_check_aql` (PASS-only, AQL не исполняется — egress 0); FAIL → 409, ни артефакта, ни gate, ни событий.
- Строки gate/события: `harness.append_gate_result` → `gate_results` + зеркальный `HARNESS_GATE_RESULT` в аудите (как в Orchestrator), `append_run_event` с гапless `seq` через `next_run_event_seq`; payload-ключи `ARTIFACT_APPENDED` (`artifactId,digest,artifactType,stage,advanceKey`) и `GATE_RESULT` (`gate,outcome,reasonCode,artifactId,artifactDigest,gateResultId,advanceKey`) совпадают с `_log_artifact_event`/`_record_stage_gate`; `actor_kind='SYSTEM'`, `stage='S3'/'S4'`.
- Идемпотентность Apply держится на CAS строки suggestion (`lock_suggestion` + `apply_suggestion` 40001): повтор → 409, вторых записей нет; forced rollback после записи цели откатывает всё (проверено для NOTE/HUNT_PLAN/QUERY_DRAFT).

**В чём адаптер расходится с `advance` (зафиксировано как отклонение/дефекты, не заморозка):**
1. **Run state не переводится** (`run.state` остаётся `RUNNING/S3` / `WAITING_HUMAN/H1`), тогда как `_record_stage_gate` в `advance` делает `StageRegistry.next` + `cas_run_state` (G3 → S4, G4 → `WAITING_HUMAN/H1`). Engineer задокументировал это осознанно (Copilot только предлагает); принимается как отклонение, но это не «тот же путь S3/S4-rework» из H-01 §5.2 — следующий шаг harness-потока не увидит новый PROPOSED без отдельного advance.
2. **PolicyGate/бюджет не задействованы:** `advance` для S3/S4 вызывает `_authorize` (`HUNT_PLANNER`/`QUERY_BUILDER`: `read_inventory`, `read_technique_requirements`, `propose_hunt_plan`, `read_inventory_fields`, `read_sigma_attachments`, `propose_field_mapping`, `static_check_aql`), пишет `TOOL_DECISION` и расходует бюджет; адаптер не вызывает `PolicyGate`, `TOOL_DECISION`-событий нет, `budget_spent` не меняется (`probe_harness_semantics`: `events=['ARTIFACT_APPENDED','GATE_RESULT']`, `budget={}->{}`). Приемлемо только если Apply явно выведен из-под бюджета; в evidence это не оговорено.
3. **Старый PROPOSED не `SUPERSEDED`** (тикет требует «старая ревизия не изменена»): после Apply оба `HUNT_PLAN` (родитель и ребёнок) остаются `PROPOSED`, `harness.authorized_artifacts` отдаёт оба, `service._surface_candidates` (`service.py:2129-2142`) возвращает **2** карточки `HUNT_PLAN` на следующий turn «покажи артефакты» (`probe_harness_semantics`: `proposed_plans=2 surface_candidates=2`), `latest_artifact` выбирает дочерний. Это следствие осознанного «старую не менять»; в `advance` rework-путь делает `_supersede_artifact` для prior. Нужно решение: считать дубли допустимыми (как O-02 для PROPOSED-карточек) или исключать родителя из выдачи surface.
4. **`advanceKey` не совпадает с формулой Orchestrator (P3-1):** `adapters.py:294-295` считает `sha256("copilot:{suggestion_id}")`, а `Orchestrator._advance_key` (`orchestrator.py:709-723`) для `idempotencyKey="copilot:{id}"` — `sha256("explicit|copilot:{id}")`. События адаптера (`advanceKey=a0d1...`) не будут найдены replay-поиском `advance` по тому же `idempotencyKey`; коллизия ключа адаптером не проверяется (защита — только CAS suggestion). В `probe_harness_semantics.py` FAIL по этому пункту (9/10 PASS).
5. **Нет `repairRound`/`STAGE_FAILED` и card views:** при G3/G4 FAIL адаптер сразу 409 без записи (по тикету H-05 «FAIL → 409, ничего не записано» — это ок); в отличие от `advance`, G4 PASS не вызывает `_persist_card_views`/`hunting.insert_hunt_hypothesis`, т.е. S4_VIEW-артефакты и H1-карточка не обновляются под новую ревизию запроса. Для «только PROPOSED-предложение» это согласуется с «run state не двигаем», но означает, что применённый QUERY_DRAFT не влияет на card view/последующие H1-решения, пока harness не перезапустит S4.

**Итог по §6:** это **не обход state machine/идемпотентности в смысле самовольного перехода состояния или прямой записи в замороженные таблицы** (переходов нет, записи только через существующие definer'ы/ArtifactStore/гейты; approval/self-review-решения остаются человеку). Но адаптер воспроизводит только часть семантики `advance` (артефакт+G3/G4+gate/events), а не state transition/policy-budget/supersede; расхождения 1–5 нужно либо явно принять как отклонение (1, 3), либо закрыть (2 — оговорить бюджет/политику, 4 — выровнять `advanceKey` или задокументировать, 5 — решение по card views). Блокером является не само отклонение, а P1-1.

## 7. Принятые/задокументированные отклонения (не дефекты H-05)

- `sigma_aql.transpile_*` не реализован — долг H-04 (advisory P2-3 в `M12-api.md`), H-05 не добавляет синтез; `simplify_aql` перепроверяет существующий `QUERY_DRAFT` (подтверждено `verify_probes_r3.py`, 447 checks).
- Дубли `PROPOSED` на повторных turn'ах — H-01 O-02 / тикет H-05 (SUPERSEDED вне scope); CAS на карточку гарантирует однократность Apply/Discard (проверено).
- Self-review H-05 не меняет существующие сервисы; H1/H3/FIELD_MAPPING 403 + denial-аудит подтверждены HTTP-пробами (`probe_matrix.py`, `probe_real_flows.py`).
- `FIELD_MAPPING` default-порт: `_field_suggestion_port` в `copilot_routes.py` использует `app.state.field_suggestion_port` или `MockFieldSuggestionPort()` (как onboarding-роуты); при 503 suggestion остаётся PROPOSED (проверено).

## 8. Что не проверялось / вне scope

- H-06 UI/Vitest/Playwright E2E — вне H-05 (эндпоинты и контракт проверены HTTP/DB-пробами; UI не запускался).
- Живые QRadar/Threadlinqs/LLM/Vault/PII-правила (P-4) — BLOCKED, как и в предыдущих тикетах; все пробы шли с `socket_guard` (0 сети).
- Полный `scripts/test.ps1 -DbTests -E2E` (все pytest/SQL probes/Playwright) не запускался; запускались целевые гейты из §2 и H-04-пробы.
- Remote CI, merge в `main`/`m12-integration`, deploy — не выполнялись; HEAD ветки после evidence-коммита — только docs-файл.

## 9. Артефакты проверки (вне repo)

`C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-verify\`:

- `probe_matrix.py` — SHA-256 `30235586E3818B280D5BB2D59FA72281CB8FC3BA4B9F2C7F5D88F89DE8CC9156` (exit 0; 42/42)
- `probe_real_flows.py` — SHA-256 `1287C555CF8EC0C0A0324A459A36CFB48E2D1A4B00FECDF79CA42C9B350F85BF` (exit 1; 29/31, P1-1/P2-1)
- `probe_integration.py` — SHA-256 `EEEC87972DEB55606E785AB4A6F7483F9B9ADC430BEA518A3A22B444F1762553` (exit 1; P1-1)
- `probe_harness_semantics.py` — SHA-256 `64B13226C4104DDF65894B56A7788D7E71120E259F5029E5D6A7CBF131C89401` (exit 1; 9/10, P3-1)
- `probe_p24_boundary.py` — SHA-256 `B5DF609BDCD3EBCE173A22AF36F4201B98769B99CE39FA684D15F9007876CE49` (exit 0)
- логи: `matrix-probe.log`, `real-flows-probe.log`, `integration-probe.log`, `harness-semantics-probe.log`, `h04-verify-probes-r3.log`, `h04-round4-probes.log`; гейт-логи в `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-*.log`.

## 10. Итог

**BLOCKED.** Гейты, контракт, заморозка, OpenAPI additive/byte-stability, H-04-регресс и 42/42 матричных проверок — зелёные (exit 0). Но реальный продуктовый сценарий `HUNT_PLAN`: карточка из `surface_run_artifact` → `POST /suggestions/{id}/apply` возвращает 409 `body_target_mismatch` (P1-1) — Apply `HUNT_PLAN` не работает end-to-end; `QUERY_DRAFT` из `simplify_aql` применяется как no-op без новой ревизии/G4 (P2-1). Отклонение от `Orchestrator.advance` обосновано замороженной сигнатурой и не нарушает заморозку, но имеет семантические разрывы (P2-2: policy/budget, supersede/дубли surface; P3-1: `advanceKey`). Для READY нужен фикс P1-1 (+ решение по P2-1) и E2E-тест `surface_run_artifact → Apply`; evidence-коммит только добавляет этот файл.
