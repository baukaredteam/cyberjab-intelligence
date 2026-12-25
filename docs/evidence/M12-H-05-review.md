# M12 H-05 — двухосевое ревью + /interrogate (Reviewer)

- **Вердикт:** **PASS** — **P0 = 0, P1 = 0**; **P2 = 1 advisory** (известный принятый остаток P2-2, подтверждён как приемлемый; новых P2 нет); **P3 = 6 advisory** (новые hardening/quality-замечания, не блокируют).
- **Проверенный HEAD:** `82a30db7bf9c0930bf63c2ed369dda3e1bf5eff1` (`docs(M12-H-05): add independent re-verification evidence (READY)`); проверенный код — `e2041c5` (без изменений кода после `f793db8`), фикс `f793db8`, база `m12-integration @ fbd841b`.
- **Ветка:** `m12-05-apply` = `origin/m12-05-apply` (`82a30db`); `main = f0d87f3`, `m12-integration = fbd841b` не тронуты; merge/push в `main` не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-05`.
- **БД:** disposable `cyberjab_test` (PostgreSQL 18, `localhost:5432`), пересобрана `scripts/m3-e2e-prepare.mjs`, `alembic current` = `0047 (head)`.
- **Дата:** 2026-12-25.
- **Спецификация:** `M12-tickets.md` §H-05, `M12-H-01-copilot-schema-design.md` §5.1–5.2.
- **Артефакты проб Reviewer (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-rev\` (`reviewer_probe.py`, `reviewer_probe2.py`, логи; SHA-256 в §7). Код H-05 не правился; этот evidence-коммит добавляет только данный файл.

## 1. Границы и заморозка

| Проверка | Exit | Факт |
| --- | ---: | --- |
| `git status --short --branch` (до evidence) | 0 | `## m12-05-apply...origin/m12-05-apply`, рабочее дерево чисто |
| `git diff --name-status fbd841b..82a30db` | 0 | 13 файлов: `copilot/{suggestions.py,adapters.py,service.py}`, `copilot_routes.py`, `test_m12_suggestions.py`, `openapi.json`, `generated.ts`, 6 evidence `M12-apply*.md`; только H-05-файлы |
| `git diff --exit-code fbd841b..HEAD -- 0043/0044/0045/0046/0047 harness hunting field_onboarding.py memory products relevance` | **0** | замороженные модули и миграции не изменены |
| `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | 1 (0 матчей) | `EGRESS_MATCHES=0`; сетевых токенов нет |

## 2. Гейты (фактические exit codes, прогон Reviewer)

| # | Команда | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| R0 | `EXPECTED_HEAD=0047 node scripts/m3-e2e-prepare.mjs` | **0** | `alembic current` → `0047 (head)`; `M3 test database prepared at head 0047.` |
| R1 | `uv run --directory backend pytest -q tests/test_m12_suggestions.py tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | **`480 passed, 1 warning in 53.50s`** |
| R2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.61s` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| R6 | `uv run --project backend python backend/export_openapi.py` (+ нормализация CRLF→LF) → `git diff --exit-code contracts/analyst/openapi.json` | **0 / 0** | экспорт пишет CRLF; после нормализации diff пуст (byte-stable) |
| R7 | собственный `openapi_additive_check.py` (`fbd841b` vs HEAD) | **0** | `REMOVED 0`, `CHANGED 0`; `ADDED 3`: +2 пути (`/suggestions/{suggestion_id}/apply`, `/discard`), +1 схема (`CopilotSuggestionDecisionIn`) |
| R8 | `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code apps/analyst-web/src/api/generated.ts` | **0 / 0** | генерация exit 0; diff пуст (byte-stable) |
| R9 | `pnpm --dir apps/analyst-web lint`; `pnpm --dir apps/analyst-web build` | **0; 0** | eslint чисто; `tsc --noEmit && vite build`, `✓ built in 347ms` (только pre-existing warning chunk) |

## 3. Независимые пробы Reviewer (HTTP/DB, real turns, гонки, границы)

Все пробы — собственные сценарии Reviewer в `m12-05-rev\`; фикстуры/хелперы seed берутся из `tests/test_m12_suggestions.py`; решения проходят через HTTP-роуты.

| Проба | Exit | Результат |
| --- | ---: | --- |
| `reviewer_probe.py` | **0** | **`REVIEWER_PROBE total=30 passed=30 failed=0`** |
| `reviewer_probe2.py` | **0** | наблюдения `OBS_*` (дубли surface, `reworkRound`, cross-run H1, порядок CAS→роль) — см. §4–§5 |

### 3.1 Что подтверждает `reviewer_probe.py` (30/30 PASS)

- **Реальный путь H-04 → Apply (`A1–A15`):** turn `surface_run_artifact` на `RUN_H1` даёт 1 карточку `HUNT_PLAN`; `body.parentArtifactId == targetRef.artifactId` (S3), digest совпадает; Apply ANALYST → **200**, `HARNESS_ARTIFACT/S3/GO`; новая ревизия `PROPOSED` с `parent_artifact_id = S3`, `created_by = ANALYST`; старый артефакт не изменён; ровно 1 `G3 GO`; ровно 2 события `ARTIFACT_APPENDED`+`GATE_RESULT` с `advanceKey = sha256("explicit|copilot:{suggestion_id}")`; replay → 409 `COPILOT_SUGGESTION_CONFLICT`; Discard после APPLIED → 409. Реальный turn `simplify_aql` → `QUERY_DRAFT` → Apply → **200**, новая S4-ревизия `parent_artifact_id = source`, `reworkRound = parent + 1`, ровно 1 `G4 PASS`, 2 события, replay → 409 без лишней ревизии; отдельная PROPOSED-карточка → Discard **200** `DISCARDED`, повтор 409, цель (S4-артефакты) не меняется. `hunting.hunt_hypotheses`/`memory.records`/`products.products` до=после `(2,0,0)`; `socket_guard()` вокруг Apply — 0 сети.
- **Гонка «одна карточка ×6» (`B1–B2`):** 6 параллельных Apply одной `NOTE` → коды ровно `[200, 409×5]`; статус `APPLIED`; `COPILOT_SUGGESTION_APPLIED = 1`, `COPILOT_NOTE_APPLIED = 1`.
- **Гонка Apply vs Discard (`C1`, 8/8):** в каждом раунде ровно один 200 и один 409; победитель согласован со статусом/аудитом: при APPLIED — `APPLIED=1, DISCARDED=0, NOTE=1, result_ref != null`; при DISCARDED — `APPLIED=0, DISCARDED=1, NOTE=0, result_ref = null`. Частичных записей нет.
- **Параллельные `HUNT_PLAN` с одинаковым телом на одном родителе (`D1–D3`):** коды `[200, 409]`; `artifacts +1`, `gate_results +1` (G3 GO), `run_events +2`, `APPLIED-аудит +1`; проигравший остаётся `PROPOSED`, `result_ref = null`; `run_events.seq` гаплесс `[1,2]`.
- **Параллельные `HUNT_PLAN` с разными телами (`E1`):** оба **200**; `artifacts +2`, `gates +2`, `events +4`, `seq = [1,2,3,4]` без разрывов/дублей (сериализация через `FOR UPDATE` строки run в `append_artifact`/`next_run_event_seq`).
- **Параллельные `QUERY_DRAFT` с одинаковым телом (`F1`):** коды `[200, 409]`; `artifacts +1`, `gates +1`, `events +2`; новый `reworkRound = 1`; ровно один `G4 PASS`; проигравший `PROPOSED` без `result_ref`.
- **Роли/изоляция (`J1–J4`):** REVIEWER-владелец Apply `HUNT_PLAN` → **403** `COPILOT_ROLE_DENIED` + ровно 1 `COPILOT_APPLY_DENIED`, статус `PROPOSED`; не-владелец → **404** `COPILOT_SUGGESTION_NOT_FOUND`; чужой тенант → **404**; владелец без chat-роли → Apply **403** и Discard **403**, статус остаётся `PROPOSED`.

### 3.2 Наблюдения `reviewer_probe2.py` (exit 0)

- `OBS_DUP_1/2/3`: после Apply реальной `HUNT_PLAN`-карточки следующий turn «покажи артефакты» возвращает **2** карточки `HUNT_PLAN` (родитель + дочерняя); повторный Apply карточки старого родителя → **200**, `harness.artifacts` типа `HUNT_PLAN` `2 → 3` (ещё одна ревизия, `parent = старый родитель`). Целостность не нарушена (CAS на карточку, артефакты неизменяемы), но дубли surface растут — см. P2-1.
- `OBS_ROUND`: дочерняя `QUERY_DRAFT` после реального Apply имеет `reworkRound = 1`; подделанная (DB-level) карточка с `body.reworkRound = 0` на изменённом запросе → **200**, новый артефакт `reworkRound = 0` при `parent = ревизия round 1` — см. P3-1.
- `OBS_CROSSRUN`: подделанная (DB-level) карточка `HUNT_HYPOTHESIS` с `runId = RUN_H1`, но `hypothesisId` гипотезы из `RUN_H1SELF` → **200**, `resultRef = {kind:"H1_QUEUE", runId: RUN_H1, hypothesisId: HYP_SELF, hypothesisRevisionId: ...}` — см. P3-2.
- `OBS_I`: каноническая форма `HUNT_PLAN` с подделанным `targetRef.hypothesisRef` → **200**, но новая ревизия берёт `hypothesisRef` родителя (подделка проигнорирована) — см. P3-3.
- `OBS_ROLE_ORDER`: REVIEWER-владелец с неверным `expectedDigest` на `HUNT_PLAN` → **409** `COPILOT_SUGGESTION_CONFLICT`, `COPILOT_APPLY_DENIED = 0` — см. P3-6.

## 4. Axis 1 — Корректность и архитектура

- **Матрица ролей и решения:** `policy.APPLY_ROLES`/`can_apply`/`available_actions` (H-03, не менялись) и их использование в `suggestions.py` совпадают с §5.2: `HUNT_HYPOTHESIS/HUNT_PLAN/QUERY_DRAFT → ANALYST`, `FIELD_MAPPING → CUSTOMER_STEWARD`, `REPORT_DRAFT/MEMORY_CANDIDATE → REVIEWER`, `NOTE → любая chat-роль`; для всех требуется chat-роль. Компактный `suggestions.py` держит порядок `lock → CAS → роль → адаптер → apply_suggestion(CAS) → аудит`.
- **Атомарность/откат:** весь Apply/Discard идёт в одной транзакции запроса (`deps.get_session`: `with session.begin(): yield session`); `session.begin_nested()` в `_record_gate_and_events`/`_append_harness_event` создаёт только savepoint'ы; любое исключение адаптера/финализации/аудита откатывает и цель, и suggestion. Подтверждено гонками (§3.1) и существующими тестами `test_failed_cas_rolls_back_target_writes`. Denial-аудит (`COPILOT_APPLY_DENIED`) пишется отдельной транзакцией и переживает 403-откат (J1: `denied=1`).
- **Гонки:** сериализация — `lock_suggestion` (`FOR UPDATE OF g`) на карточке и `FOR UPDATE` строки run в `harness.append_artifact`/`append_gate_result`/`next_run_event_seq`; `apply_suggestion`/`discard_suggestion` definer'ы возвращают 40001 → 409 `COPILOT_SUGGESTION_CONFLICT`. Все проверенные гонки (B, C, D, E, F) дали согласованные коды и нулевые частичные записи.
- **Повтор/идемпотентность:** replay Apply/Discard → 409; `advanceKey = sha256("explicit|copilot:{id}")` совпадает с `Orchestrator._advance_key` (A6, R1-тест).
- **Отклонение от `Orchestrator.advance`:** обосновано замороженной сигнатурой (`validate_artifact_input` не знает `HUNT_PLAN`/`QUERY_DRAFT`, `advance` блокирует `WAITING_HUMAN`); адаптер пишет только через `ArtifactStore.append`, `harness.append_gate_result`, `harness.append_run_event`, предварительно считая `evaluate_g3`/`evaluate_g4` + `static_check_aql` до записи (FAIL → 409 без записей). State machine не переводится, approval/self-review остаются человеку; PolicyGate/бюджет/`TOOL_DECISION` не задействованы — это **human-endpoint** решения по карточке, что соответствует §5.2 (порядок без PolicyGate). Записи в `memory.*`/`products.*`/`hunting.*` отсутствуют (A15; для H1/H3 — только `resultRef`-очередь).
- **P2-2 (остатки):** подтверждены как осознанные: Apply не вызывает PolicyGate/бюджет; родитель не `SUPERSEDED`; card views не пересоздаются (обновит штатный advance); `sigma_aql.transpile_*` не реализован (долг H-04, H-05 не добавляет синтез). Дубли `PROPOSED` — **advisory** (P2-1), не функциональный дефект целостности: CAS не даёт применить карточку дважды, артефакты неизменяемы, `latest_artifact` выбирает дочернюю ревизию. Побочный эффект — рост числа карточек на повторных turn'ах и возможность применить устаревшую карточку-родителя (создаст ещё одну ревизию), что уже покрывается принятым O-02; практичный фикс — фильтровать в `_surface_candidates` (`service.py:2129-2142`) артефакты, у которых есть дочерняя ревизия (`parent_artifact_id`), либо оставить как есть по O-02.
- **`reworkRound`-перебор (до 32):** детерминирован — при коллизии digest тело пересобирается с `parent.reworkRound + bump` (`adapters.py:511-523`, `:727-740`); при исчерпании/гонке (`created=False`) → 409 `revision_conflict` с откатом; старый артефакт и digest-адресация не меняются (A11, D1, F1; подтверждено и `probe_r2_edges` Verifier).
- **Legacy H-04-форма `HUNT_PLAN`:** принимается только при точном совпадении `body.parentArtifactId/Digest` с `targetRef.hypothesisRef` **и** при совпадении `parent_plan.hypothesisRef` с ним же (`adapters.py:452-486`); подделанный `hypothesisRef`/digest → 409 (Verifier `probe_r2_edges` 9/9), новая ревизия всегда `parent_artifact_id = target_artifact_id` (A4, Verifier legacy-проба).
- **P2-4 (`MAX_QUERY_CONTENT = 4000`):** `_screen_query_text` (`service.py:227-235`) зеркалит `screen_content(kind="suggestion")`, но с лимитом 4000 только для ключа `query`; `simplify_aql` использует его же (`service.py:2023`); длинные валидные AQL 2143/2100 проходят (R1), лимит 4000/4001 и свободный текст 2001 подтверждены Verifier.
- **Типизация/модульность:** `mypy app` 0 (206 файлов), `lint-imports` 0; `suggestions.py` не импортирует интеграции (порт передаётся из routes как `Protocol`); `resultRef` — только закрытые Pydantic-модели `extra="forbid"` (`adapters.py:80-115`).

## 5. Axis 2 — Безопасность и отказы (находки)

**Блокирующих (P0/P1) нет.** Все пункты ниже — advisory (P2/P3); P3-1…P3-4 достижимы только при подмене строки `copilot.suggestions` на уровне БД (HTTP API не позволяет задавать `body`/`targetRef`; они генерируются сервером и связаны `content_digest`), поэтому это hardening-запас, не уязвимость периметра.

| ID | Severity | Где | Сценарий отказа | Конкретный фикс |
| --- | --- | --- | --- | --- |
| P2-1 | P2 advisory (известный P2-2) | `modules/copilot/adapters.py:546-573`, `modules/copilot/service.py:2129-2142` | После Apply `HUNT_PLAN`/`QUERY_DRAFT` родитель и ребёнок оба `PROPOSED`; следующий `surface_run_artifact` отдаёт 2 карточки; Apply устаревшей карточки-родителя создаёт ещё одну ревизию (наблюдение: `plan_artifacts 2→3`). Рост шума/лишних записей, целостность не страдает. | Принять по O-02 (advisory), либо в `_surface_candidates` отфильтровывать артефакты, на которые уже ссылается `parent_artifact_id` более новой ревизии; в H-05 не блокер. |
| P3-1 | P3 advisory (hardening) | `modules/copilot/adapters.py:732-736` | `apply_query_draft` берёт стартовый и базовый `reworkRound` из `body.reworkRound` карточки, а не из `parent_batch.reworkRound` (в отличие от `HUNT_PLAN`, `:516-519`). При подмене строки: карточка с `body.reworkRound=0` к родителю round 1 создала ревизию `reworkRound=0` (наблюдение `OBS_ROUND`); реальный H-04 всегда кладёт `batch.reworkRound`, поэтому через API не воспроизводится. | `validated = seal_batch(parent_batch.reworkRound)`, `base_round = parent_batch.reworkRound`; при `body.reworkRound != parent_batch.reworkRound` — 409 `body_target_mismatch`. |
| P3-2 | P3 advisory (hardening) | `modules/copilot/adapters.py:325-377` | `apply_hunt_hypothesis` проверяет run `WAITING_HUMAN/H1`, статус/ревизию/`reportId`/`reportDigest` гипотезы, но не привязку гипотезы к `targetRef.runId`. При подмене строки: карточка `runId=RUN_H1` с `hypothesisId` гипотезы из `RUN_H1SELF` вернула 200 `H1_QUEUE {runId: RUN_H1, hypothesisId: HYP_SELF}` (наблюдение `OBS_CROSSRUN`); H-04 всегда берёт `hypothesisId` из S4_VIEW-артефакта этого же run (`service.py:1790-1877`). | Сверить `hypothesisId` с `HUNT_HYPOTHESIS_CARD_VIEW`-артефактом этого run (последним PROPOSED/ACCEPTED) и вернуть `card_missing`/`body_target_mismatch` при расхождении. |
| P3-3 | P3 advisory (consistency) | `modules/copilot/adapters.py:448-486` | Каноническая форма `HUNT_PLAN` не сверяет `targetRef.hypothesisRef` с `parent_plan.hypothesisRef` (legacy-ветка сверяет, `:482-486`). Подделанный `targetRef.hypothesisRef` принимается 200, но игнорируется: новая ревизия берёт `hypothesisRef` родителя (наблюдение `OBS_I`). | Выполнять сверку `targetRef.hypothesisRef == parent_plan.hypothesisRef` для обеих форм (или удалить неиспользуемую ветку legacy-сверки). |
| P3-4 | P3 advisory (hardening) | `modules/copilot/adapters.py:655-665` | Происхождение маппинга синтезируется: для поля, которого нет в `parent_sigma`, `sigmaField` подставляется равным `field`, а `source` принудительно `DETERMINISTIC`; G4 проверяет только membership поля в closed schema. Для реальных карточек H-04 все поля берутся из `draft.mapping` родителя, поэтому через API не воспроизводится. | Отклонять поля `payload.mapping`, отсутствующие в `parent_sigma` (`mapping_provenance_missing`), вместо синтеза `sigmaField`. |
| P3-5 | P3 advisory (robustness) | `modules/copilot/suggestions.py:63-102` | `_record_apply_denied`: при `session.get_bind()`, не являющемся `Engine` (Connection-bound session), аудит пишется в транзакцию запроса, которая откатывается на 403 → denial-аудит теряется; ошибка отдельной audit-транзакции подменяет 403 на 500. В production-фабрике bind — Engine, аудит сохраняется (J1: `denied=1`). | Использовать выделенный engine (как `request.app.state.denial_engine` в `_ensure_customer_access`) или отдельный `sessionmaker`; при неудаче аудита не терять исходный 403 (логировать). |
| P3-6 | P3 advisory (design-consistent) | `modules/copilot/suggestions.py:187-197` | CAS проверяется до роли: REVIEWER-владелец с неверным `expectedDigest` на `HUNT_PLAN` получает 409 и **не** получает `COPILOT_APPLY_DENIED` (наблюдение `OBS_ROLE_ORDER`); с верным digest — 403 + аудит (J1). Порядок CAS→роль зафиксирован в §5.2, утечки нет (владелец знает свой digest). | Опционально: проверять роль до CAS ради аудита каждой попытки, либо зафиксировать текущий порядок в тикете как намеренный. |

Дополнительно (code quality, не находка): `apply_for_kind(..., env=None)` делает `del env` и `env` не используется по цепочке (`suggestions.py:179` → `adapters.py:1005-1014`) — лишний параметр, можно удалить при следующей чистке.

**Trust boundaries / секреты / egress:** сетевых токенов в `modules/copilot/*` и `copilot_routes.py` нет (`EGRESS_MATCHES=0`; `socket_guard()` в пробах и R1); AQL не исполняется (static-check only, G4 PASS); `resultRef` — закрытые схемы; `NOTE` пишет `author="human"` с `viaAgent` в аудит (A-тесты, R1 `test_note_apply_writes_human_audit_and_validates_target`), цель валидируется по типу/тенанту (`_ensure_note_target`, 404 при отсутствии).

## 6. /interrogate — что ломается при 10x / malformed input

- **10x параллельных Apply на одну карточку:** сериализация `FOR UPDATE` + CAS даёт ровно 1×200, остальные 409; аудит ровно 1 (проверено 6 потоками, B1–B2). Apply vs Discard — ровно один победитель, согласованный статус/аудит (8/8, C1).
- **10x параллельных Apply разных карточек на один run:** `append_artifact`/`next_run_event_seq` держат `FOR UPDATE` строки run → `seq` без разрывов; одинаковое тело → один 200 + 409 `revision_conflict` без частичных записей, разные тела → оба 200 (D, E, F).
- **Malformed/подменённое тело карточки:** `_payload` валидирует `targetRef`/`body` по закрытым схемам `extra="forbid"` → 409 `invalid_suggestion_payload`; подделанный digest → 409 до записи; legacy-форма и подделанные ссылки — 409/игнорируются (P3-1…P3-3 — только про подмену строки в БД, не про HTTP-вход). Пустой/огромный payload отсекается Pydantic (422/409).
- **Повторные turn'ы/дубли карточек:** CAS на карточку гарантирует однократность; поверхность может расти (P2-1) — принято как advisory (O-02).
- **Откат после записи цели:** любое исключение после `ArtifactStore.append`/аудита NOTE откатывает всю транзакцию (существующий `test_failed_cas_rolls_back_target_writes`, D1/F1 для гонок).
- **Обратная совместимость:** H-04-карточки старой формы применяются (legacy-ветка + `test_hunt_plan_apply_accepts_legacy_h04_parent_shape`); H-04-регресс 480 pytest, 23 контрактных, OpenAPI additive (0 removed/changed), `generated.ts` byte-stable; P2-4 граница 4000/4001 не сломана.

## 7. Артефакты проверки (вне repo, SHA-256)

`C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-rev\`:

- `reviewer_probe.py` — `C99F3F6B3A800BF08A9047EF9592EA3AF2C1A9E4F67F04EE30B09A0E0D624C8F` (exit 0; 30/30 PASS)
- `reviewer_probe2.py` — `2F308799799ABBA029E4D72FDB63EB939A32D7FD4FE46CEA95D21971124A3506` (exit 0; наблюдения `OBS_*`)
- `reviewer_probe.log` — `C095F984DEFDBD2F96BB7C6970655730D4079335C9A68D5A67792242B44721AE`
- `reviewer_probe2.log` — `1EA0A26EF4DDDEF05A9D4BBF9E75C5A124A3B0F840CF91ADF7A7F9BEAFAFEEC7`
- `openapi_additive_check.py`, `base-openapi.json` — вспомогательные файлы R7 (base получен `git show fbd841b:contracts/analyst/openapi.json`).
- Логи гейтов Reviewer: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-rev-*.log` (`prepare`, `g1`, `contract`, `ruff`, `mypy`, `lint-imports`, `export`, `generate-api`, `web-lint`, `web-build`).

## 8. Что не проверялось / вне scope

- H-06 UI/Vitest/Playwright E2E — вне H-05 (UI не запускался; проверен только `generated.ts` byte-stable + web lint/build).
- Полный `scripts/test.ps1 -DbTests -E2E` (все SQL probes/Playwright) не запускался; запускались целевые гейты §2 и независимые пробы §3.
- Живые QRadar/Threadlinqs/LLM/Vault/PII-правила — **P-4 BLOCKED** (как и ранее); все пробы шли с 0 сети.
- Remote CI, merge в `main`/`m12-integration`, deploy — не выполнялись. После этого evidence-коммита в ветку добавлен только `docs/evidence/M12-H-05-review.md`.

## 9. Итог

**PASS.** P0 = 0, P1 = 0; P2 = 1 advisory (известный P2-2 — подтверждён как приемлемый, не блокер); P3 = 6 advisory (hardening/quality, не блокируют). Реальный путь H-04 `surface_run_artifact → HUNT_PLAN Apply` и `simplify_aql → QUERY_DRAFT Apply` работает end-to-end (200, новая `PROPOSED`-ревизия, G3 GO/G4 PASS, 2 события, `advanceKey` = Orchestrator); роль/тенант/self-review, CAS, Discard, атомарность и гонки подтверждены независимыми пробами Reviewer и гейтами (exit 0). Рекомендация: принять H-05; P3-1…P3-6 — в backlog как отдельные hardening-пункты (вне объёма H-05), P2-1 — оставить в backlog по O-02 или закрыть фильтром `_surface_candidates` в H-06/H-08.
