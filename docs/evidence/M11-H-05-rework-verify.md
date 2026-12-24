# M11 H-05 — независимая re-verify (round 2): P1-1…3 + P2 закрыты

- **Вердикт:** **READY** — код не правился; все обязательные проверки прошли, дефектов не найдено.
- **Проверяемая ветка:** `m11-05-s3-s4-h1 @ 8a74356` (код rework `3f9bfdb` поверх review-коммита `89320ee`).
- **База:** `m11-integration @ a4d3401`; `main @ b52a1cc` — не тронуты; push/merge не выполнялись.
- **Дата:** 2026-12-23.
- **Worktree:** `...\66824f1e-f6d2-4ade-b35a-6ab11f61a321\cyberjab-m11-05`; логи и пробники — в рабочей папке Verifier `...\1837ef8d-e177-41d2-aba8-c2926a49d25d`, в репозиторий добавлен только этот evidence-файл.

## 1. Полный гейт (`scripts/test.ps1 -DbTests -E2E`)

```powershell
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -RepoRoot <worktree> -DbTests -E2E
```

- **Exit code: 0** (`All requested test suites passed.`, `GATE_EXIT=0 ELAPSED_SEC=752`); лог: `gate-h05-rework.log`.
- Подготовка disposable `cyberjab_test`: `M3 test database prepared at head 0045.` дважды (перед pytest и перед Playwright), `alembic current = 0045 (head)`.
- SQL-пробы `0027–0045`: **PASS** (18 маркеров `ALL 00xx … PASSED` / соответствующих проверок).
- pytest: **`1257 passed, 1 warning in 580.08s (0:09:40)`** (1230 прежних + 27 H-05; rework добавил 7 тестов к 15).
- vitest: **`Test Files 18 passed (18)`, `Tests 85 passed (85)`**.
- Playwright: **`15 passed (1.9m)`**.

## 2. Независимые HTTP/pure-пробы Verifier (`probe_h05_rework.py`)

Собственная синтетическая семья `115e` / `h05w-…@test.local` (не фикстуры Engineer), живой FastAPI через `TestClient` + disposable `cyberjab_test @ 0045`; свои отчёты и feed items. Итог: **exit 0, 10/10 PASS, elapsed 13s**, `cleanup_counts = [0,0,0,0,0,0,0,0,0,0]`, `socket_attempts=1` (только внутренний loopback psycopg), `socket_blocked=0`, non-loopback = 0. JSON: `probe_h05_rework_results.json`, лог: `probe_h05_rework.log`.

| # | Проба | Результат |
| --- | --- | --- |
| R01 | pure: лимит кругов по линии, G3 `conditions`, G4 `missingStoryIds`, note-биндинг, pinned static | Линия A: 2 RC допустимы, 3-й → `REVIEW_ROUND_LIMIT/409`; линия B независимо начинает с round 1. G3: `CONDITIONAL` с `PROVIDE_TELEMETRY:second_telemetry` OK; неверные/пустые `conditions` → `NO_GO` + `CONDITIONS_MISMATCH` + `VISIBILITY_GAP`. G4: batch без story-2 → `FAIL`, `MISSING_STORY_DRAFT`, `missingStoryIds=["story-2"]`, `failedStoryIds=[]`; с полным batch → `PASS`. `h1_gate_details`: `note` ровно 500 символов, `noteDigest=sha256(full 776)`, `techniqueId` есть. Статическая проверка по пиненной схеме: `SIGMA_OK=PASS`, `SIGMA_PINNED_FAIL=FAIL`; та же FAIL-схема против v2 = `PASS`. |
| R02 | multi-card H1: `ACCEPT` card1 + `REJECT` card2 | `ACCEPT` #1 → 200, card1 `ACCEPTED`, card2 `PROPOSED`, run остаётся `WAITING_HUMAN/H1`; повторный `ACCEPT` #1 → 409 без новых строк. `REJECT` #2 → 200, card2 `REJECTED`, обе гипотезы финализированы (`ACCEPTED`/`REJECTED`), H1 rows `[ACCEPT, REJECT]`, feedback `[ACCEPT, REJECT]`, run `RUNNING/S6`; повторный `REJECT` #2 → 409. |
| R03 | multi-card H1: все `REJECTED` | После `REJECT` #1 run остаётся `WAITING_HUMAN/H1`, card2 `PROPOSED`; после `REJECT` #2 run `COMPLETED/DONE`, H1 rows `REJECT`×2, `RUN_FINISHED COMPLETED`, повтор → 409. |
| R04 | `ACCEPT` card1 + `REQUEST_CHANGES` card2 → rework только target | card2 `SUPERSEDED`, новая ревизия с `parentArtifactId = старая card2`, `techniqueId=T1071.001`, `reviewNote="please clarify benign baseline"`; card1 не тронута (`ACCEPTED`, тот же digest/revision), hyp A `ACCEPTED` с той же revision; S2/S3/S4 содержат только target technique, один PASS-draft, `reworkRound=1`; повторный RC по старой card2 → 409; `ACCEPT` новой card2 → 200, run `RUNNING/S6`, обе гипотезы `ACCEPTED`. |
| R05 | лимит кругов по линии карточки в runtime | Card A: RC round1 → 200, rework; RC round2 → 200, rework; RC round3 → 409 `CONFLICT`, run остаётся `WAITING_HUMAN/H1`, у A ровно 2 RC-строки, A `PROPOSED`. Card B (та же run, untouched original `PROPOSED`): первый RC → **200, round=1**, run `RUNNING/S2` — лимит не глобальный. |
| R06 | pinned attachments после S0 | (1) После S0 вставлен новый `intel.feed_items` по тому же `report_id`, с другим digest и Sigma (`explorer`/`WINWORD`, `fetched_at +1h`): S3/S4 → `GO/PASS`, оба draft и обе карточки используют только пиненную Sigma (`powershell`/`svchost`, static `PASS`), `explorer`/`WINWORD`/`ParentImage` отсутствуют. (2) Пиненный item удалён, оставлен только чужой digest: S4 → **409 `CONFLICT`**, аудит `HARNESS_ADVANCE_BLOCKED` с `reason=REPORT_PIN_MISMATCH`; run остаётся `RUNNING/S4`, `run_counts` не изменился, `QUERY_DRAFT`/`HUNT_HYPOTHESIS_CARD_VIEW`/G4-строки/гипотезы не созданы. |
| R07 | M10 route обходит H1? | Прямой POST `.../hunting/hypotheses/{harness_card}/decisions` (`ACCEPT`, REVIEWER) → **409 `CONFLICT`**; аудит `HUNT_HYPOTHESIS_HARNESS_ROUTE_DENIED` (`reason=harness_h1_required`, `route=m10_hypothesis_decisions`, actor REVIEWER). Гипотеза осталась `PROPOSED` с той же revision, артефакты и `run_counts` не изменены, H1/feedback не добавлены. Последующий H1 `ACCEPT` → 200. Обычная не-harness гипотеза: GET → 200 `PROPOSED`, M10 POST → 200 `ACCEPTED`, feedback/audit созданы. |
| R08 | requester / author / не-REVIEWER | Requester `SELF_A` создал run, `ANALYST_A` провёл S0–S4; попытка `SELF_A` (REVIEWER) принять → **403**, `HARNESS_SELF_REVIEW_DENIED` (1 аудит), без изменений. Автор `SELF_A` (создал `ANALYST_A`, вёл `SELF_A`) → **403** + аудит, без изменений. Не-REVIEWER `ANALYST_A` → **403**, без строк. После отказов `REVIEWER_A` принимает обе карточки → 200/200. |
| R09 | note `REQUEST_CHANGES` (длинная заметка) в контуре | Вход 776 символов (canary в начале + маркер за 500-м); в `gate_results.details`: `note` = ровно 500 символов, `noteDigest=sha256(full 776)`, `techniqueId`; хвостовой canary отсутствует. После S2→S4: `reviewNote` 500/500/500 в proposal/plan/draft/card, новые S2/S3/S4-артефакты только по target `T1566.001`, новая карточка с `parentArtifactId`, card B исходная `PROPOSED` не тронута. Скан утечек по audit 330 / events 409 / artifacts 83 / gates 75 / feedback 10: **0** (включая хвостовой canary); non-loopback сокетов 0. |
| R10 | runtime guards / проекции / итог | Под `cyberjab_app` прямой SELECT `harness.runs` заблокирован (`42501`); `harness.authorized_runs`: A=10, B=0, сумма 10 = total; `alembic_version=0045`; advisory-локи 0; canary-утечек 0; non-loopback сокетов 0; очистка семьи 0. |

## 3. Регресс H-04, H-03, P-3

- **H-03 regression probe:** `probe_h03_regress_h05_rework.py` → **exit 0, 25/25 PASS**, elapsed 13s, cleanup `[0,0,0]`, `probe_h03_regress_h05_rework_results.json`.
- **H-04 rework probe:** `probe_h04_rework.py` → **exit 0, 3/3 PASS** (budget boundaries S1/S2, concurrent S2 dedup race 2/4 runs, P3 rules/replay), cleanup `[0,0,0,0,0,0]`, `socket_attempts=1` loopback, `socket_blocked=0`.
- **H-04 base probe:** `probe_h04.py` → 8/10 PASS; 2 устаревших ожидания относительно ветки до H-05 (не регрессии): `p01` ожидал `S3 → 409`, теперь `S3 → 200`; `p07` ожидал после S3 `BLOCKED:STAGE_NOT_IMPLEMENTED`, теперь S3 → `RUNNING/S7` и затем `BLOCKED:STAGE_NOT_IMPLEMENTED`. Все проверки S0–S2, egress 4 поля/0 утечек, G1/G2, budget, dedup прошли.
- **H-04 + H-03 pytest:** `uv run --directory backend pytest -q tests/test_m11_s0_s2.py tests/test_m11_core.py` → **exit 0, 55 passed, 1 warning in 26.58s** (`h04-h03-tests.log`).
- **P-3 smoke:** `uv run --directory backend pytest -q tests/test_m10_log_onboarding.py` → **exit 0, 35 passed, 1 warning in 4.46s** (`p3-smoke.log`).
- Комбинированный прогон этих же 3 файлов: **exit 0, 90 passed, 1 warning in 29.85s** (`regress-targeted.log`).

## 4. Статика, контракты, заморозка

| Проверка | Команда | Exit | Результат |
| --- | --- | --- | --- |
| ruff | `uv run ruff check .` (backend) | **0** | `All checks passed!` |
| mypy | `uv run mypy app` | **0** | `Success: no issues found in 191 source files` |
| import-linter | `uv run lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| denylist | `node scripts/denylist-scan.mjs --require-all ...` (5 терминов из `.denylist-terms`) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 37 text file(s).` |
| сеть/исполнение AQL | `rg -n -i 'qradar.*(post\|execute\|fetch)\|requests\.(post\|get)' backend/app/modules/harness backend/app/modules/hunting` | **1 (0 matches)** | пусто |
| заморозка vs `a4d3401` | `git diff --exit-code a4d3401..HEAD -- 0043_agent_control.py 0044_m10_hunt_hypotheses.py 0045_harness_schema.py cloud_model_adapter.py vault_writer.py backend/app/modules/agents backend/app/modules/hunting/contracts.py` | **0** | пусто; `HuntHypothesisCard` не изменён |
| review_service | diff `a4d3401..HEAD` | — | только 3 строки docstring (CLEAN `dd7cf4a`), логика/definer не менялись |
| OpenAPI additive | структурный diff `a4d3401 → HEAD` | — | `paths_added=[.../harness/runs/{run_id}/h1/decisions]`, `paths_removed/changed=[]`; `schemas_added=[H1DecisionOut, H1DecisionRequest]`, `schemas_removed/changed=[]`; OpenAPI 3.1.0 |
| OpenAPI rework | структурный diff `89320ee → HEAD` | — | все 6 списков `paths/schemas` пустые (rework контракт не менял) |
| генерация контракта | `export_openapi.py` → **0**; `pnpm --dir apps/analyst-web generate:api` → **0**; `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | `generated.ts` SHA-256 до/после `8E8A7EB0B295C29AD6A555B3D39B741ED0E2B9DE94E0814320BC7AE2585E8BFF` (byte-stable); рабочее дерево после генерации чистое |
| `git diff --check` | `git diff --check` | **0** | пусто |

## 5. Чистота БД после проб

После всех проб и тестов выполнен финальный disposable-сброс `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0045`, `PREPARE_EXIT=0`, `M3 test database prepared at head 0045.`; лог `prepare-final.log`) и проверка `psql` под `cyberjab_migrator`:

- `alembic_version = 0045`; `0046` отсутствует.
- `harness.runs / artifacts / run_events / gate_results = 0 / 0 / 0 / 0`.
- `hunting.hunt_hypotheses / hunt_hypothesis_feedback / hunt_hypothesis_evidence = 0 / 0 / 0`.
- `pg_locks(advisory) = 0`; синтетических пользователей проб `h05w-/h05v-/h04v-/h03v2-` = 0.

## 6. Что осталось непроверенным / отложено

- Живые LLM/внешние фиды/QRadar/Vault не вызывались: 0 non-loopback сокетов, 0 исполнения AQL, только loopback-коннект к PostgreSQL.
- Вне scope: S6/S7-бизнес-логика после H1, UI, `execution_approvals`, промоушен в `analysis.hypotheses`; `0046` не создавалась.
- P3-3 (обязательная заметка для `REJECT`/`REQUEST_CHANGES`) — advisory, не менялось.
- Rollback: revert этого docs-коммита; код на `3f9bfdb` не менялся; `main`/`m11-integration`, `0043/0044/0045`, H-03/H-04 не затронуты.
