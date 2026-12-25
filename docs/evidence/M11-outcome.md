# M11 H-06 — S6: ввод результатов охоты, `HuntOutcome`, G5, human gate H2

- **Ветка / worktree:** `m11-06-outcome` / `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-06`.
- **База:** `m11-integration @ 9826e2f` (H-05 слит); `main = b52a1cc` и `m11-integration = 9826e2f` не тронуты; push/merge не выполнялись.
- **Коммиты:** `19fd57f` (`test(M11-H-06): add failing S6 outcome, G5 and H2 tests`, RED), `53f00f2` (`feat(M11-H-06): implement HuntOutcome intake, G5 and H2 gate`), evidence — отдельным коммитом.

## Что сделано

- **`contracts.py` (аддитивно):** `OutcomeWindow`, `OutcomeHitInput` (`disposition: TP|FP|BENIGN|UNDETERMINED | None`), `OutcomeHit`, `DispositionCounts`, `ValidationReport` (вложенный отчёт покрытия/диспозиций), `HuntOutcomeIntake` (ручной ввод `ANALYST`), `HuntOutcome` (`hypothesisRef{artifactId,digest}`, `cardDigest`, `queriesRun[]`, `window{start,end}` (TZ обязателен), `dataActuallyQueried[]`, `coverageConfirmed`, `hits[{queryId, disposition, noteDigest}]`, `exclusions[]`, `verdict`, `escalate`, `typedOutcomes[]`, `validation`, `notesDigest`), `OutcomeRecordOut`, `H2DecisionRequest`/`H2DecisionOut`. `HuntOutcomeType` — ровно 4 MVP категории; `SECURITY_CONTROL_ISSUE` и `THREAT_INTELLIGENCE_OBSERVABLE` не входят в контракт и отвергаются (422). `ValidationReport` вложен в тело `HuntOutcome`; отдельной таблицы/миграции нет (`0043`/`0044`/`0045` без diff).
- **`stages/outcome.py` (только код, без I/O):**
  - `compute_verdict(...)` — чистая coverage-bounded функция: `SUPPORTED` при любом `TP`; `REFUTED` только если подтверждено покрытие + все истории плана выполнены + окно покрывает плановое окно и не выходит за retention + нет `TP`/`UNDETERMINED`; иначе `INCONCLUSIVE`. G5: `ESCALATE` при `TP`/`UNDETERMINED`, `PASS` при `REFUTED`, `INCONCLUSIVE` иначе; reason codes `TRUE_POSITIVE`, `UNTRIAGED_HIT`, `UNDETERMINED_HIT`, `COVERAGE_CONFIRMED`, `WINDOW_OUTSIDE_RETENTION`, `WINDOW_SHORTENED`, `INCOMPLETE_STORIES`, `COVERAGE_UNCONFIRMED`.
  - Непротриаженный hit (`disposition` отсутствует) нормализуется в `UNDETERMINED` (никогда не `BENIGN`), счётчик `untriagedHits` и код `UNTRIAGED_HIT`. `TP`/`UNDETERMINED` → `escalate=true` и `SUSPICIOUS_SECURITY_EVENT` первым в `typedOutcomes` (остальные выбранные человеком — в фиксированном порядке). `notes`/`note` хранятся только как sha256-дайджест нормализованного текста; сырые заметки в артефакт/БД/аудит не попадают.
  - `build_hunt_outcome(...)` проверяет пинованные `HuntPlan` + `QueryDraftBatch` (tenant/run, совпадение story ids, `staticCheck=PASS`), нормализует `queriesRun`/`dataActuallyQueried`/`exclusions`, отвергает hits по невыполненному запросу и неизвестные story (422), пересчитывает `validation` и `typedOutcomes`. `recompute_outcome_validation(...)` — для G5 (повторная проверка body, hits ⊆ queriesRun, `untriagedHits ≤ hits`).
  - `h2_reason_code`/`h2_transition`/`h2_gate_details` — чистые H2-хелперы (`ACCEPT → S7`, `REJECT`/`REQUEST_CHANGES → S6`; детали с `expectedArtifactId`, `expectedArtifactDigest`, `expectedRevisionId`, `noteDigest`, `verdict`, `escalate`, `round`).
- **`gates.py`:** `parse_hunt_outcome`, `evaluate_g5` (пересчитывает вердикт/эскалацию/`ValidationReport` из body и пинованных plan/batch, сверяет `hypothesisRef == plan.hypothesisRef`, `cardDigest ∈ accepted card digests`, `SUSPICIOUS_SECURITY_EVENT` первым при эскалации, tampered body → `StageArtifactInvalid`); `evaluate_gate("G5", ...)` теперь требует пинованные plan/query_batch/accepted_card_digests (без них — `StageArtifactInvalid`; `test_m11_core` обновлён: G5 реализован, `H2` в `evaluate_gate` остаётся `GateNotImplementedError`).
- **`human_gates.py`:**
  - `record_outcome` (`ANALYST`, `POST /customers/{customer_id}/harness/runs/{run_id}/outcome`): только `RUNNING/S6` (иначе 409 `RUN_NOT_AT_S6`); находит принятую карточку по `cardDigest` (`HUNT_HYPOTHESIS_CARD_VIEW`, `status=ACCEPTED`), берёт из неё пинованные `planRef`/`queryRef` (`HUNT_PLAN`/`QUERY_DRAFT`), сверяет `hypothesisRef`; собирает `HuntOutcome`, пишет immutable артефакт `HUNT_OUTCOME`/`S6` через `ArtifactStore.append` (пины ревизий из `RunContext`, `parent_artifact_id` = предыдущий outcome для ревизий после H2 `REJECT`/`REQUEST_CHANGES`), вызывает `evaluate_g5`, пишет G5 в `gate_results` (`decided_by=NULL`, аудит-зеркало definer'а), `ARTIFACT_APPENDED`+`GATE_RESULT` в `run_events`, CAS run → `WAITING_HUMAN/H2`. Повтор того же body → 409 `OUTCOME_UNCHANGED`; артефакт не появляется при любой ошибке (транзакция откатывается).
  - `decide_h2` (`REVIEWER`, `POST /customers/{customer_id}/harness/runs/{run_id}/h2/decisions`): только `WAITING_HUMAN/H2`; артефакт `HUNT_OUTCOME`/`S6` с `(artifactId, expectedArtifactDigest)`; self-review (автор артефакта или requester) → 403 `HarnessSelfReviewDenied` до записей + denial-аудит `HARNESS_SELF_REVIEW_DENIED`; повтор финального решения → 409 (`H2_ALREADY_DECIDED` + partial unique `uq_harness_human_final_decision`); `ACCEPT → RUNNING/S7`, `REJECT`/`REQUEST_CHANGES → RUNNING/S6`; CAS артефакта (`ACCEPTED`/`REJECTED`/`SUPERSEDED`), append-only H2 gate result, `HUMAN_DECISION`+`GATE_RESULT` события, CAS run. Статус `hunting.hunt_hypotheses` не читается и не мутируется ни в `record_outcome`, ни в `decide_h2`.
- **`harness_routes.py`:** два аддитивных маршрута (`/outcome`, `/h2/decisions`) с существующим `_DENIED` и denial-аудитом; `router.py` уже включает `harness_router`, правка не потребовалась.
- **Тесты (`test_m11_outcome.py`, 29):** таблица всех комбинаций coverage × все-ли-истории × окно (full/short/within-retention/before-retention) × диспозиции (пусто/FP+BENIGN/TP/UNDETERMINED/TP+UNDETERMINED) → verdict/escalate/G5; untriaged→UNDETERMINED; TP→эскалация и SUSPICIOUS первым; 4 MVP категории приняты, reserved/6-я отвергнуты; контракт/вложенный `ValidationReport`/`notesDigest`; G5 tamper (вердикт/эскалация/`cardDigest`); hit по невыполненному запросу/неизвестная story; AST+`socket_guard()` 0 сети/исполнения; H2 pure-хелперы; DB-flow: REFUTED→G5 PASS→H2 ACCEPT→S7 с проверкой неизменности `hunting.hunt_hypotheses` и отсутствия сырых заметок; TP→ESCALATE→H2 REJECT→S6→untriaged UNDETERMINED→ESCALATE→родительская цепочка; short window/coverage false→INCONCLUSIVE, H2 REQUEST_CHANGES/REJECT→ревизии→REFUTED→H2 ACCEPT, гипотеза остаётся `ACCEPTED` (NOT_OBSERVED ≠ REJECTED); H2 self-review 403+аудит, repeat 409; роль/tenant/стадия/привязки (403/404/409/422), H2 неверный digest 409.
- **OpenAPI / UI-контракт:** `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts` перегенерированы и закоммичены.

## Таблица вердикта (RED → GREEN)

| coverage | все истории | окно | диспозиции | verdict | escalate | G5 |
| --- | --- | --- | --- | --- | --- | --- |
| true | да | покрывает план | нет / FP / BENIGN | `REFUTED` | false | `PASS` |
| true | да | шире плана в пределах retention | FP | `REFUTED` | false | `PASS` |
| true | да | покрывает план | TP (+ любые) | `SUPPORTED` | true | `ESCALATE` |
| true | да | покрывает план | UNDETERMINED (без TP) | `INCONCLUSIVE` | true | `ESCALATE` |
| false | да | покрывает план | FP / пусто | `INCONCLUSIVE` | false | `INCONCLUSIVE` |
| true | нет | покрывает план | FP | `INCONCLUSIVE` | false | `INCONCLUSIVE` |
| true | да | короче плана | FP | `INCONCLUSIVE` | false | `INCONCLUSIVE` |
| true | да | раньше retention bound | FP | `INCONCLUSIVE` | false | `INCONCLUSIVE` |
| false | нет | короче плана | UNDETERMINED | `INCONCLUSIVE` | true | `ESCALATE` |
| false | да | короче плана | TP | `SUPPORTED` | true | `ESCALATE` |

## TDD RED → GREEN

- **RED:** `uv run --directory backend pytest -q tests/test_m11_outcome.py` на базе `9826e2f` (только новый тест) → **exit 2**, `ImportError: cannot import name 'H2DecisionRequest' from 'app.modules.harness.contracts'` (collection error; контракты/вердикт/G5/H2 ещё не реализованы).
- **GREEN:** целевой прогон `uv run --directory backend pytest -q tests/test_m11_outcome.py` → **exit 0**, `29 passed, 1 warning in 8.74s`.
- **Регресс:** `uv run --directory backend pytest -q tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_m11_s0_s2.py tests/test_m11_core.py tests/test_0045_harness_schema.py` (DB-прогоны последовательно на `cyberjab_test @ 0045`) → **exit 0**, `119 passed, 1 warning in 58.59s`.
- **Контрактные/M10:** `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m10_sigma_aql.py tests/test_m10_review.py` → **exit 0**, `80 passed, 1 warning in 5.57s`.

## Гейты (exit codes)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m11_outcome.py` | **0** | `29 passed, 1 warning in 8.74s` |
| G2 | `uv run --directory backend pytest -q tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_m11_s0_s2.py tests/test_m11_core.py tests/test_0045_harness_schema.py` | **0** | `119 passed, 1 warning in 58.59s` (DB на `cyberjab_test @ 0045`, последовательно) |
| G3 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m10_sigma_aql.py tests/test_m10_review.py` | **0** | `80 passed, 1 warning in 5.57s` |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 192 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G7 | `uv run --project backend python backend/export_openapi.py` → **0**; `pnpm --dir apps/analyst-web generate:api` → **0**; повторный export → hash `937F8554…B6532` дважды; повторный generate → hash `E782C09E…11C0B` дважды | **0** | ADDITIVE: `paths_added=['/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/h2/decisions', '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/outcome']`, `paths_removed=[]`, `schemas_added=[ArtifactRef, DispositionCounts, H2DecisionOut, H2DecisionRequest, HuntOutcome, HuntOutcomeIntake, OutcomeHit, OutcomeHitInput, OutcomeRecordOut, OutcomeWindow, ValidationReport]`, `schemas_removed=[]`, `schemas_changed=[]`; `generated.ts` +503/-0, byte-stable |
| G8 | `rg -n -i 'qradar.*(post|execute|fetch)\|requests\.(post\|get)' backend/app/modules/harness backend/app/modules/hunting` | **1 (0 matches)** | пусто; 0 сети/0 исполнения AQL |
| G9 | `git diff --exit-code 9826e2f -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/alembic/versions/0045_harness_schema.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/hunting/contracts.py backend/app/modules/hunting/review_service.py` | **0** | замороженные файлы и M10-контракт без diff; новых миграций нет |
| G10 | `DENYLIST_FILE=<repo>\.denylist-terms node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend/app/modules/harness backend/app/interfaces/analyst_api/harness_routes.py backend/tests/test_m11_outcome.py docs/evidence/M11-outcome.md` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 24 text file(s).` |
| G11 | `psql cyberjab_test` counts + `alembic_version` | — | `0045`; `runs\|artifacts\|run_events\|gate_results\|hunt_hypotheses\|feedback = 0\|0\|0\|0\|0\|0` |

## Что осталось непроверенным / вне scope

- Полный `scripts/test.ps1 -DbTests -E2E`, CLEAN, Verifier, Reviewer — за пределами этого прогона.
- Живые QRadar/LLM/фиды/Vault не вызывались; сетевых вызовов и исполнения запросов нет; `execution_approvals` не создавались.
- H-05 advisory P2 (`reworkRound` глобальный вместо per-lineage; note 4000→500; `vault://` в payload) и P3 (marker-check раньше роли; digest-фильтр в Python; legacy RC без `techniqueId`) не блокируют H-06 и не трогались.
- Вне scope: validation hook/attack-симуляции, автозапуск по MATCH, уведомления SOC, S7/H3/`0046` (H-07), UI (H-08), две зарезервированные категории typed outcomes.
- Rollback: revert `19fd57f` и `53f00f2` (+ evidence-коммит); `0045`, H-05 и артефакты H1 остаются валидными.
