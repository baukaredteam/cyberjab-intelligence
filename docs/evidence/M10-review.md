# M10-06 — Очередь «На ревью»: accept/reject, заметка, привязка, few-shot

- **Ветка:** `m10-06-review` от `c0bdc05` (`docs(M10-05)`); `main` (`c16fe47`) и `m9-integration` (`4772030`) не тронуты; push, merge, deploy не выполнялись; живые Vault/LLM/Threadlinqs/QRadar не вызывались.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-06`.
- **Коммит реализации:** `f485f91abdd81a2170f66c22de6fea48ceabf0d2` (`feat(M10-06): hunt review queue, human gate CAS and in-contour few-shot feedback`).
- **Коммит evidence:** docs-коммит поверх реализации (HEAD ветки).
- **Вход:** `M10-tickets.md` §M10-06; `M10-hunt-hypotheses-prototype-grill-spec.md` §1 п.5–6, §2 п.6–7, §3 FR-10/FR-11, §5.

## 1. Что сделано

- **Допущение A-4 (рабочее, владелец спит):** few-shot только в контуре. `CLOUD_REQUEST_KEYS`, `PROMPT_TEMPLATE`, `OUTBOUND_*` и весь `cloud_model_adapter.py` не изменены (`git diff c0bdc05` = 0). Принятые гипотезы подмешиваются как `FewShotExample{sector, techniqueId, statement}` в **внутриконтурный** генератор карточки по `(sector, techniqueId)`; в облачный payload/prompt примеры не уходят (egress-spy в тестах: body = ровно 4 allowlisted-ключа, текста примера в `sent_text()` нет).
- **Очередь «На ревью»:** `queue_hypotheses` + `SqlHuntReviewStore.list_queue` возвращают только карточки `PROPOSED`/`IN_REVIEW` через tenant-scoped definer-проекцию `hunting.authorized_hunt_hypotheses(uuid[])`; после решения карточка из очереди исчезает. Доступ: `require_customer_access` + роль из `ANALYST/REVIEWER/CUSTOMER_STEWARD/SECURITY_ADMIN`.
- **Human gate (`decide_hunt_hypothesis`):**
  - только роль `REVIEWER` (`require_role`), чужой клиент → `NotFoundError` 404;
  - блокировка `lock_decision` (advisory xact lock) + CAS по `expectedRevisionId`: чужая/устаревшая ревизия → `ConflictError` 409; повторное решение → 409;
  - автор ≠ ревьюер: автор берётся из append-only audit-события `HUNT_HYPOTHESIS_PROPOSED` (`record_hypothesis_author`); если автор не записан — fail-closed `ForbiddenError` 403; self-review → 403 с записью отказа `HUNT_HYPOTHESIS_REVIEW_DENIED` в audit (коммит на отдельном соединении, чтобы отказ сохранился при rollback запроса);
  - `HuntDecisionRequest{expectedRevisionId, decision, note, linkedCustomerId, linkedAsset}` — `extra="forbid"`, `reviewerId`/`authorId` невозможны; `linkedCustomerId` проверяется на доступ ревьюера; `linkedAsset` — существующий контракт `HuntLinkedAsset{name,scope}` из `contracts.py`, новой сущности/таблицы asset нет;
  - `ACCEPT`/`REJECT` меняют только review-поля через `hunting.cas_hunt_hypothesis(...)` (definer с CAS и ротацией `revision_id`); feedback пишется через `hunting.insert_hunt_hypothesis_feedback(...)` (`ACCEPT` → `accepted_statement = statement`, `REJECT` → `NULL`); audit — `governance.audit_events` (`HUNT_HYPOTHESIS_ACCEPTED`/`HUNT_HYPOTHESIS_REJECTED`, payload: decision, expectedRevisionId, revisionId, feedbackId, techniqueId, sector, note, linkedCustomerId, linkedAsset, contentDigest);
  - **секреты/refs в audit не пишутся:** `assert_audit_safe` отклоняет `vault://`, `sk-…` и `api_key=…`/`password=…`/`token=…` в note/asset до любых записей (422); в audit payload нет ни одного поля с ключом/ref/телом репорта.
- **Few-shot (`few_shot.py`):** `FewShotExample{sector, techniqueId, statement}`, `build_few_shot_example`, `InMemoryFewShotFeedback`, `SqlFewShotFeedback` (читает только `ACCEPT`/`EDIT` через `hunting.authorized_hunt_hypotheses` + `hunting.authorized_hunt_hypothesis_feedback`, фильтр по `sector` case-insensitive и точному `techniqueId`, dedupe, limit 3), `as_generator_examples`, адаптер `as_generator_reader()` под существующий порт `HuntFewShotReader` M10-04. Проверено: после `ACCEPT` следующая `generate_hunt_card(...)` для того же `(aviation, T1059.001)` содержит `Precedent: <statement>`; для другого сектора или техники — нет; `generate_hunt_card_for_report(..., few_shot_reader=as_generator_reader())` применяет пример в штатном in-contour usecase.
- **Роуты (`hunt_routes.py`, new; `router.py`, +4 строки):** `GET .../hunting/hypotheses/queue`, `GET .../hunting/hypotheses/{id}`, `POST .../hunting/hypotheses/{id}/decisions` — все с `include_in_schema=False`, скрыты до M10-07; `/hypotheses/from-feed` не вызывается и не упоминается в коде (AST-проверка строковых констант вне docstring), `HypothesisBridge`/`generate_hunt_card` в `review_service.py` отсутствуют.
- **Границы:** `0044`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/*` (включая `hypothesis_bridge.py`) не изменялись; UI/OpenAPI-публикация M10-07 не делалась; AQL не выполнялся.

### Файлы

| Файл | Тип | Что |
| --- | --- | --- |
| `backend/app/modules/hunting/review_service.py` | new | `HuntDecisionRequest`, `HuntReviewOut`, `HuntReviewStore`, `InMemoryHuntReviewStore`, `SqlHuntReviewStore`, `decide_hunt_hypothesis`, `queue_hypotheses`, `get_hunt_hypothesis`, `record_hypothesis_author`, `assert_audit_safe`/`contains_secret_material`, константы действий/ролей |
| `backend/app/modules/hunting/few_shot.py` | new | `FewShotExample`, `build_few_shot_example`, `as_generator_examples`, `InMemoryFewShotFeedback`, `SqlFewShotFeedback`, `_GeneratorFewShotReader` |
| `backend/app/interfaces/analyst_api/hunt_routes.py` | new | 3 скрытых (`include_in_schema=False`) analyst-роута очереди/чтения/решения |
| `backend/app/interfaces/analyst_api/router.py` | edit (+4) | `include_router(hunt_router)` |
| `backend/tests/test_m10_review.py` | new | 17 тестов: 14 pure + 3 DB (реальная БД на head 0044) |
| `docs/evidence/M10-review.md` | new | этот файл |

## 2. TDD RED → GREEN

- **RED:** `uv run --directory backend pytest -q tests/test_m10_review.py` → exit **2**, `ModuleNotFoundError: No module named 'app.modules.hunting.few_shot'` (тесты и контракт написаны до реализации).
- **GREEN (targeted, без DB env):** `14 passed, 3 skipped` (DB-тесты пропущены без `TEST_DATABASE_URL`).
- **GREEN (targeted, с тестовой БД `cyberjab_test` на head 0044):** `uv run --directory backend pytest -q tests/test_m10_review.py` → exit **0**, `17 passed, 1 warning in 2.44s`.
- **GREEN (гейт-пара):** `uv run --directory backend pytest -q tests/test_m10_review.py tests/test_m8e_contract.py` → exit **0**, `20 passed, 1 warning in 3.19s`.

### RED-сценарии (падали до GREEN, проходят сейчас)

1. **Автор ревьюит сам себя → 403:** `test_author_cannot_review_own_hypothesis_and_denial_is_audited`, `test_db_self_review_is_forbidden_and_denial_is_audited` — `ForbiddenError`, карточка остаётся `PROPOSED`, feedback = 0, в audit ровно 1 `HUNT_HYPOTHESIS_REVIEW_DENIED`; при отсутствии автора — fail-closed 403 (`test_unknown_author_fails_closed`); без роли `REVIEWER` — 403 (`test_reviewer_role_is_required`).
2. **CAS по чужой ревизии → 409:** `test_stale_expected_revision_is_a_conflict`, `test_db_stale_revision_and_foreign_reviewer_are_refused` — `ConflictError`, ни feedback, ни audit; повторное решение после `ACCEPT` → 409 (`test_decided_hypothesis_cannot_be_reviewed_again`); чужой клиент/чужой reviewer → 404.
3. **Accept с заметкой/привязкой попадает в audit и feedback:** `test_accept_records_note_linkage_feedback_and_audit`, `test_db_accept_persists_card_feedback_audit_and_few_shot` — статус `ACCEPTED`, `note`, `linkedCustomerId`, `linkedAsset{name,scope}` сохранены в карточке и в audit payload; строка `hunt_hypothesis_feedback` (`kind=ACCEPT`, sector=aviation, technique=T1059.001, accepted_statement=statement, reviewer_id) в БД; `auditId`/`feedbackId`/новая `revisionId` возвращены; `REJECT` → `accepted_statement IS NULL`, few-shot нет.
4. **Few-shot не применялся к следующей генерации той же техники:** `test_accepted_few_shot_applies_to_next_generation_of_same_sector_and_technique`, `test_db_accept_persists_card_feedback_audit_and_few_shot` — после `ACCEPT` пример `{aviation, T1059.001, statement}` читается `InMemoryFewShotFeedback`/`SqlFewShotFeedback`, следующая `generate_hunt_card` (и `generate_hunt_card_for_report` через `as_generator_reader()`) даёт `Precedent: <statement>`; другой сектор/техника пример не получают; облачный payload — ровно `CLOUD_REQUEST_KEYS`, текста примера в outbound нет; `socket_guard()` — 0 сокетов.
5. **`/hypotheses/from-feed` как shorthand:** `test_routes_are_hidden_from_openapi_and_never_use_from_feed` — в коде `hunt_routes.py`/`review_service.py` нет строки `from-feed` (вне docstring), нет `HypothesisBridge`/`generate_hunt_card`; OpenAPI не содержит путей `hunting/hypotheses`; все 3 роута `include_in_schema=False`; `HuntDecisionRequest` отвергает лишние ключи (`reviewerId`) и неизвестное решение.
6. **Очередь только PROPOSED/IN_REVIEW:** `test_queue_lists_only_proposed_and_in_review` + DB-проверка, что после решения очередь пуста.

## 3. TDD-циклы и exit codes

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| C1 | `uv run --directory backend pytest -q tests/test_m10_review.py` (RED) | **2** | `ModuleNotFoundError: No module named 'app.modules.hunting.few_shot'` |
| C2 | `uv run --directory backend pytest -q tests/test_m10_review.py` (GREEN, с тестовой БД) | **0** | `17 passed, 1 warning in 2.44s` |
| C3 | `uv run --directory backend pytest -q tests/test_m10_review.py tests/test_m8e_contract.py` (с тестовой БД) | **0** | `20 passed, 1 warning in 3.19s` |
| C4 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **0** | prepare head `0044`; SQL-пробы 0027–0044 PASS (включая `ALL 0044 HUNT HYPOTHESIS CHECKS PASSED`); **1121 passed, 1 warning in 534.46s** (baseline 1104 на `c0bdc05` + 17 новых); vitest `15 files / 69 tests passed`; Playwright `7 passed (1.2m)`; `All requested test suites passed.` |
| C5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C6 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 170 source files` |
| C7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C8 | `uv run --directory backend python export_openapi.py` + `git diff --exit-code -- contracts/analyst/openapi.json contracts/operator/openapi.json` | **0** / diff **0** | OpenAPI не изменён (роуты скрыты до M10-07) |
| C9 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** | `generated.ts` не изменён |
| C10 | `git diff --exit-code c0bdc05 -- backend/app/integrations/model_port/cloud_model_adapter.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/vault_writer.py backend/app/modules/agents` | **0** | замороженные файлы и `agents/*` не изменены |
| C11 | `DENYLIST_TERMS=<3 синтетических термина> node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json backend/app/modules/hunting/few_shot.py backend/app/modules/hunting/review_service.py backend/app/interfaces/analyst_api/hunt_routes.py backend/app/interfaces/analyst_api/router.py backend/tests/test_m10_review.py` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 6 text file(s).` (термины — синтетические canary в command env; реальные термины в evidence не печатаются) |
| C12 | `git diff --exit-code -- contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/src/api/generated.ts` после `git restore contracts/analyst/openapi.json` | **0** | рабочее дерево после docs-коммита чистое |

## 4. Допущения, ограничения, непроверенное

- **A-4** зафиксирован как рабочее допущение (few-shot только в контуре; облачный outbound не расширялся) — требует подтверждения владельца утром.
- **Provenance автора:** в `0044` нет колонки `author_id`, а M10-04 (`hypothesis_bridge.py`, `agents/*`) по границе задачи не изменялся. Автор читается из append-only audit-события `HUNT_HYPOTHESIS_PROPOSED`, которое пишет `record_hypothesis_author(session, customer_id=..., hypothesis_id=..., author_id=...)`. Пока M10-07/M10-08 не вызовут его после генерации карточки, решение по карточке честно fail-closed → 403 «author is unknown» (в тестах событие сидируется). Это сознательный выбор: разрешать ревью без известного автора нельзя.
- **`linkedAsset`:** принимается существующий контракт `{name, scope}` (`HuntLinkedAsset`, границы 1..200 / 1..300), новая сущность/таблица asset не создавалась; сверка с конкретной строкой ревизии инвентаря в этом тикете не выполнялась (в `0044` поле — свободный `jsonb` с CHECK формы).
- **Живые сервисы** (Vault/LLM/Threadlinqs/QRadar) не вызывались; тесты используют stub/`LLMSpy` и `socket_guard()`.
- **Remote CI не запускался** (push не выполнялся); зелёные — только локальные гейты C1–C12.
- Коммит `f485f91` содержит только реализацию M10-06 + тесты; evidence — отдельным docs-коммитом.
