# M11 H-05 — REWORK (round 1): P1-1…3 + P2 закрыты

- **База rework:** `m11-05-s3-s4-h1 @ 89320ee` (BLOCK: P0=0, P1=3, P2=2; см. `docs/evidence/M11-H-05-review.md`).
- **Коммит кода/тестов:** `3f9bfdb` (`fix(M11-H-05): close multi-card H1, unpinned attachments and M10 bypass`), 10 файлов, `+1159/-81`; evidence — отдельным коммитом.
- **Ветка / worktree:** `m11-05-s3-s4-h1` / `...\66824f1e-...\cyberjab-m11-05`; `main (b52a1cc)` и `m11-integration (a4d3401)` не тронуты; push/merge не выполнялись.

## P1-1 — H1 теперь per-card/per-artifact, run закрывается только когда все карточки решены

- `human_gates.decide_h1`: решение валидирует и финализирует ровно одну карточку (`artifact_id + digest`, `hypothesis_id + revision_id`) через существующий M10 `decide_hunt_hypothesis`. Пока в run остаются другие `PROPOSED` `HUNT_HYPOTHESIS_CARD_VIEW`, run остаётся `WAITING_HUMAN/H1` (CAS run не вызывается).
- Когда неразрешённых `PROPOSED`-карточек не осталось: если есть хотя бы одна `ACCEPTED` (текущее решение или ранее принятая карточка) → `H1 ACCEPT → RUNNING/S6`; если все `REJECTED` → `H1 REJECT → COMPLETED/DONE` + `RUN_FINISHED`; смешанный `ACCEPT` + `REJECT` → `S6`.
- `REQUEST_CHANGES` одной карточки → `RUNNING/S2`; S2 фильтрует proposals только по `techniqueId` из `latest H1 REQUEST_CHANGES` (детали теперь несут `techniqueId`), S3/S4 строят план/драфты только для этой карточки, `_persist_card_views` создаёт новую ревизию только её карточки (`parent_artifact_id` = предыдущая карточка этой техники) и помечает `SUPERSEDED` только заменённые `PROPOSED`-карточки; уже `ACCEPTED`/решение по другой карточке не трогаются. Лимит `REQUEST_CHANGES` (≤2) считается по линее карточек (`card_lineage_ids`).
- Тесты: `test_db_p1_1_accept_one_reject_other_finalizes_both` (ACCEPT #1 → `WAITING_HUMAN/H1`, REJECT #2 → 200, обе финализированы, run `RUNNING/S6`, повтор → 409), `test_db_p1_1_request_changes_after_accept_revises_only_target_card` (ACCEPT #1 + RC #2 → новая ревизия только #2, #1 `ACCEPTED` с тем же digest/revision, затем ACCEPT #2 → `S6`); обновлены `test_db_s3_s4_h1_accept_end_to_end…`, `test_db_h1_binding_rejects_mismatches_and_reject_closes_run` (все REJECTED → `COMPLETED`), `test_db_h1_request_changes_two_rounds…` (rework только target-карточки, другая остаётся `PROPOSED`).

## P1-2 — S4 читает Sigma/Splunk только из пиненной ревизии отчёта

- `stages/intake.load_pinned_report_attachments`: `intel.authorized_feed_items` фильтруется по `report_id` и `content_digest == context.reportDigest`; при наличии только чужих digest — `HarnessAdvanceBlocked("REPORT_PIN_MISMATCH")` (409), без подмены; если записей нет — пустые вложения (честный FAIL-драфт). `orchestrator._advance_s4` использует этот loader после authorize `read_sigma_attachments`.
- Тесты: `test_db_p1_2_s4_uses_only_pinned_attachment_after_later_feed_item` (новый feed item с другим Sigma/digest после S2/S0 не меняет query — остаются `powershell/svchost`, без `explorer/WINWORD`), `test_db_p1_2_missing_pinned_attachment_fails_closed_not_foreign` (пиненный item удалён, чужой есть → S4 409, 0 `QUERY_DRAFT`/карточек/гипотез).

## P1-3 — M10-маршрут не обходит H1 для harness-карточек

- При сохранении harness-карточки пишется append-only маркер `governance.audit_events.action = HARNESS_CARD_VIEW_PUBLISHED` (`human_gates.record_harness_card_published`). `hunt_routes.decide_hunt_hypothesis_route` перед M10 `decide_hunt_hypothesis` проверяет `is_harness_origin_hypothesis`: для harness-карточки → 409 `ConflictError("This hypothesis is reviewed through the harness H1 gate")` + denial-аудит `HUNT_HYPOTHESIS_HARNESS_ROUTE_DENIED`; статус гипотезы/артефакт/run/H1 не меняются. Обычный M10-путь не затронут (тесты `test_m10_review.py` — 71 passed в целевом прогоне).
- Тест: `test_db_p1_3_m10_route_denies_harness_card_and_h1_remains_available` (M10 ACCEPT → 409, всё `PROPOSED`, feedback 0, H1 rows 0, denial-аудит; затем H1 ACCEPT → 200).

## P2-1 — self-review учитывает requester

- `decide_h1` сравнивает `identity.user_id` не только с `artifact.created_by` (helper `assert_not_self_review`), но и с `runs.requested_by` → 403 `HarnessSelfReviewDenied` + denial-аудит `HARNESS_SELF_REVIEW_DENIED` до любых записей.
- Тест: `test_db_p2_1_requester_cannot_review_own_run` (`SELF_A` создал run, `ANALYST_A` прошёл S0→S4, `SELF_A` как REVIEWER → 403; всё `PROPOSED`, feedback 0; `REVIEWER_A` → 200).

## P2-2 — заметка `REQUEST_CHANGES` сохраняется в контуре и видна в rework

- `stages/h1.h1_gate_details`: в `gate_results.details` пишутся `techniqueId`, `note` (нормализованный текст, ≤500 символов — безопасно для `details::text ≤ 4096` и `assert_safe_value`) и прежний `noteDigest` (sha256 полного нормализованного текста). `human_gates` передаёт `view.card.techniqueId` и `request.note`.
- `orchestrator._rework_context` читает последний H1 `REQUEST_CHANGES` (techniqueId + note); `HypothesisProposalBatch`, `HuntPlan`, `QueryDraftBatch`, `HuntCardView` получили `reviewNote: str | None` (≤500), S2/S3/S4 заполняют его, S2 фильтрует proposals по target technique.
- Тесты: `test_db_p2_2_request_changes_note_stored_and_visible_in_rework` (details `note == note`, `noteDigest`, `techniqueId`; новые HYPOTHESIS_PROPOSAL/HUNT_PLAN/QUERY_DRAFT/CARD_VIEW несут `reviewNote == note`, строка заметки есть в телах артефактов), а также смешанный `test_db_p1_1_request_changes_after_accept…`.

## P3 (по пути, advisory)

- **P3-1:** `evaluate_g4` требует, чтобы каждая `expected_story_ids` имела draft (`MISSING_STORY_DRAFT`, `missingStoryIds`); pure-тест `test_g4_rejects_fail_drafts…` дополнен.
- **P3-2:** `evaluate_g3` для `CONDITIONAL` сверяет `plan.conditions` с `PROVIDE_TELEMETRY:<gap>` (`CONDITIONS_MISMATCH`); pure-тест `test_g3_reports_no_go_visibility_gap…` дополнен.
- **P3-3** (необязательная заметка для `REJECT`/`REQUEST_CHANGES`) — не менялось, вне запроса rework; advisory остаётся.

## TDD RED → GREEN

- **RED (на `89320ee`, новые/обновлённые тесты до фикса):** `pytest -q tests/test_m11_s3_s4_h1.py -k "p1_1 or p1_2 or p1_3 or p2_1 or p2_2"` → **exit 1, 7 failed, 15 deselected**:
  `p1_1` обе multi-пробы (409 на второй карточке), `p1_2` обе (подмена draft-запросов / отсутствие fail-closed), `p1_3` (M10 route 200), `p2_1` (requester 200), `p2_2` (`KeyError: 'note'`).
- **GREEN:**
  - целевые: `uv run --directory backend pytest -q tests/test_m11_s3_s4_h1.py tests/test_m10_sigma_aql.py tests/test_m10_review.py` → **exit 0**, `93 passed, 1 warning in 20.73s` (22 H-05 + 71 M10).
  - расширенный регресс: `... tests/test_m11_core.py tests/test_m11_s0_s2.py tests/test_0045_harness_schema.py tests/test_m10_log_onboarding.py` → **exit 0**, `103 passed, 1 warning in 35.76s`.
  - контрактные: `tests/test_openapi_contract.py ... test_m9_06_wiring.py` → **exit 0**, `41 passed, 1 warning in 11.75s`.

## Гейты (exit codes)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| G1 | целевой pytest (3 файла) | **0** | `93 passed, 1 warning in 20.73s` |
| G2 | расширенный регресс (4 файла) | **0** | `103 passed, 1 warning in 35.76s` |
| G3 | контрактные тесты | **0** | `41 passed, 1 warning in 11.75s` |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 191 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G7 | `export_openapi.py` → **0**; `pnpm --dir apps/analyst-web generate:api` → **0**; `git diff --exit-code 89320ee -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | API не изменился относительно `89320ee` (OpenAPI остаётся additive к `a4d3401`, `generated.ts` byte-stable) |
| G8 | `rg -n -i 'qradar.*(post|execute|fetch)|requests\.(post|get)' backend/app/modules/harness backend/app/modules/hunting` | **1 (0 matches)** | пусто |
| G9 | `git diff --exit-code 89320ee -- <0043/0044/0045, cloud_model_adapter.py, vault_writer.py, hunting/contracts.py, review_service.py>` | **0** | дельта rework не трогает заморозку; `review_service.py` в `a4d3401..HEAD` имеет только 3 comment-строки из CLEAN `dd7cf4a` |
| G10 | denylist scan (harness, hunting, harness_routes, hunt_routes, новый тест) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 35 text file(s).` |
| G11 | `psql cyberjab_test` counts + `alembic_version` | — | `0\|0\|0\|0\|0\|0\|0\|0045` (`harness runs/artifacts/run_events/gate_results`, hunting, feedback, advisory 0) |

## Что осталось непроверенным / отложено

- Полный `scripts/test.ps1 -DbTests -E2E`, CLEAN, Verifier, повторное ревью дельты — не запускались.
- Живые LLM/фиды/QRadar/Vault не вызывались; 0 сети / 0 исполнения AQL сохранены.
- P3-3 (обязательная заметка для REJECT/REQUEST_CHANGES) — advisory, не менялось.
- Вне scope: S6/S7, UI, `execution_approvals`, промоушен в `analysis.hypotheses`; `0046` не создавалась.
- Rollback: revert `3f9bfdb` (+ evidence-коммит); `0044`/`0045`, H-03/H-04 не затронуты.
