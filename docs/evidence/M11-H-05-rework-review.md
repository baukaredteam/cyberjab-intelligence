# M11 H-05 — независимое re-review round 2 (`/code-review` + `/interrogate`)

- **Вердикт:** **PASS** — P0 = 0, **P1 = 0** (P1-1, P1-2, P1-3 закрыты), P2-1 и P2-2 закрыты, P3-1/P3-2 закрыты. Новых блокирующих дефектов нет; новых advisory: **P2 = 2**, **P3 = 4** (не блокируют).
- **Дельта:** `89320ee..82f4a6a` (`3f9bfdb` fix — код+тесты, 10 файлов, `+1159/−81`; `8a74356` rework evidence; `82f4a6a` Verifier READY evidence). Оба docs-коммита — только `docs/evidence/M11-H-05-rework*.md`.
- **База:** `m11-integration @ a4d3401`, `main @ b52a1cc` не тронуты; ветка `m11-05-s3-s4-h1`; push/merge не выполнялись; код ревьюером не правился, добавлен только этот evidence-файл docs-коммитом.
- **Дата:** 2026-12-23.
- **Проверено против:** `M11-tickets.md` §H-05 (строки 199–209), `M11-threat-intel-harness-grill-spec.md` §3.7–3.9, §4.2–4.3, §5.1, §5.5, а также против findings прошлого ревью (`docs/evidence/M11-H-05-review.md`).
- **Собственные пробы (не отчёт Verifier/Engineer):** `probe_review_h05_rework.py` в рабочей папке Reviewer (`...\cc73495e-...\849c42b0-...\probe_review_h05_rework.py`), живой FastAPI через `TestClient` + disposable `cyberjab_test @ 0045`; 9 независимых кейсов A–I, **131/131 PASS, exit 0**, лог `probe_log_all.txt`. После проб БД чистая (`harness.* = 0`, `hunting.* = 0`, `h05`-пользователей 0, advisory-локов 0, `alembic_version=0045`).

## 1. Закрытие findings прошлого раунда (собственные пробы)

| Finding | Где закрыто | Собственная проба | Статус |
| --- | --- | --- | --- |
| **P1-1** одно решение хоронит run / остальные карточки навсегда `PROPOSED` | `human_gates.py:542-594` (переход run только когда `remaining_proposed` пуст; `any_accepted` → `ACCEPT`→S6, иначе `REJECT`→COMPLETED/DONE; RC → S2); `orchestrator.py:1251-1275,1406-1411,1944-2051` (rework только target-техники, `replaced_prior`); `h1.py:54-104,131-140` (`card_lineage_ids`, лимит по линии) | **A:** ACCEPT #1 → 200, run остаётся `WAITING_HUMAN/H1`, card1 `ACCEPTED`, card2 `PROPOSED`, `RUN_FINISHED` нет; повторный ACCEPT #1 → 409, H1-строк 1; REJECT #2 → 200, card2 `REJECTED`, обе гипотезы финализированы (`ACCEPTED`/`REJECTED`), run `RUNNING/S6`, H1 = `[ACCEPT, REJECT]`, feedback 2, повтор → 409. **B:** REJECT #1 → run всё ещё H1; REJECT #2 → `COMPLETED/DONE`, ровно 1 `RUN_FINISHED`, обе `REJECTED`, поздний ACCEPT → 409. **C:** ACCEPT #1 + `REQUEST_CHANGES` #2 → S2, card2 `SUPERSEDED`, card1 не тронута (тот же digest/revisionId/`ACCEPTED`); S2/S3/S4 только target `T1053.005`, один PASS-draft, `reworkRound=1`, новый card с `parentArtifactId = старая card2`, `reviewNote` во всех 4 артефактах; повторное решение по старой card2 → 409; ACCEPT новой card2 → S6, обе `ACCEPTED`, H1 = `[ACCEPT, REQUEST_CHANGES, ACCEPT]`. **D:** RC A → rework A2; RC B (исходная) → 200 `round=1`, rework только B2, A2 не тронута; ACCEPT A2 остаётся H1, ACCEPT B2 → S6. **E:** RC round1 → v2 (`parent=v1`), RC round2 → v3 (`parent=v2`), третий RC → 409, артефактов не прибавилось, run H1/card `PROPOSED`, RC-строк на линии 2; другая карточка независимо получает `round=1` 200 | **ЗАКРЫТО** |
| **P1-2** S4 читает Sigma/Splunk из самого свежего feed item, не из пиненной ревизии | `stages/intake.py:120-168` (`load_pinned_report_attachments`: `content_digest == context.reportDigest`, иначе `REPORT_PIN_MISMATCH`); `orchestrator.py:1813-1818,1823-1831` | **F1:** после S0 вставлен новый `intel.feed_items` по тому же `report_id` с чужим digest и Sigma `explorer`/`WINWORD`/`ParentImage`; S3/S4 → 200 `GO/PASS`, H1; оба draft-запроса и обе карточки — только `powershell`/`svchost`, `explorer`/`WINWORD`/`ParentImage` отсутствуют, 2 гипотезы. **F2:** пиненный item удалён, чужой оставлен → S4 **409**, `HARNESS_ADVANCE_BLOCKED` с `reason=REPORT_PIN_MISMATCH` в аудите, артефактов не прибавилось (4=4), `QUERY_DRAFT`/карточек/гипотез/G4 нет, run остаётся `RUNNING/S4` | **ЗАКРЫТО** |
| **P1-3** M10-маршрут обходит H1 | `orchestrator.py:2029-2037` + `human_gates.py:71-136` (append-only маркер `HARNESS_CARD_VIEW_PUBLISHED` на каждую harness-карточку); `hunt_routes.py:140-152` (409 + denial-аудит до M10-сервиса) | **G:** маркеры есть ровно на обе карточки (`object_id = hypothesis_id`); `POST …/hunting/hypotheses/{card}/decisions` от `REVIEWER_A` → **409**, аудит `HUNT_HYPOTHESIS_HARNESS_ROUTE_DENIED` (`object_id=card`, actor=`REVIEWER_A`, `reason=harness_h1_required`); гипотеза осталась `PROPOSED` с той же revision; артефакты/события/H1/feedback без изменений (`7=7`, `30=30`, H1=0, feedback=0); H1 ACCEPT после отказов → 200 `ACCEPTED`. **A/C:** M10-маршрут также 409 для обеих карточек после финализации и для переработанной гипотезы. Чужой `REVIEWER_B` на customer A → 404, denial-аудит не добавился | **ЗАКРЫТО** |
| **P2-1** self-review не проверяет requester | `human_gates.py:397-409` (requester-проверка до записей; `_DENIED` в `harness_routes.py:61-68,266-268` → 403 + аудит `HARNESS_SELF_REVIEW_DENIED`) | **H:** `SELF_A` создал run, `ANALYST_A` прошёл S0→S4; `SELF_A` (REVIEWER) ACCEPT → **403**, `REQUEST_CHANGES` → **403**; 2 аудита `HARNESS_SELF_REVIEW_DENIED` с actor `SELF_A`; состояние не изменилось: card/hyp `PROPOSED`, H1-строк 0, gate-строк 5=5, feedback 0, run `WAITING_HUMAN/H1`; затем `REVIEWER_A` ACCEPT → 200 `ACCEPTED` | **ЗАКРЫТО** |
| **P2-2** заметка `REQUEST_CHANGES` теряется | `h1.py:34,107-156` (`note` ≤500 + `noteDigest` полного текста + `techniqueId`); `contracts.py:406,468,498,511` (`reviewNote`); `planner.py:196-200`, `query.py:193-196`, `orchestrator.py:1251-1275,1417-1418,1635-1636,1829-1830,2009-2010` | **I:** заметка 703 символа (lead-canary в начале, tail-canary за 500-м) → RC 200; `gate_results.details.note` = ровно первые 500 нормализованных, `noteDigest=sha256(полного 703)`, `techniqueId=T1059.001`; tail-canary отсутствует в `gate_results`, `audit_events`, `run_events`, `artifacts`, `feedback` (и после rework тоже); `reviewNote` = 500 в proposal/plan/draft/new card; **C:** `reviewNote` проброшен и в смешанном сценарии | **ЗАКРЫТО** |
| **P3-1** G4 не требует draft на каждую story | `gates.py:690-704` (`expected_ids - seen_story_ids` → `MISSING_STORY_DRAFT`, `missingStoryIds`) | чтение кода + `pytest tests/test_m11_s3_s4_h1.py` (22 passed; тест G4 дополнен) | **ЗАКРЫТО** |
| **P3-2** G3 не сверяет `conditions` с `telemetryGaps` | `gates.py:583-593` (`set(conditions) == {PROVIDE_TELEMETRY:<gap>}` → `CONDITIONS_MISMATCH`); `planner.py:159-161` тот же формат/обрезка 200 | чтение кода + `pytest tests/test_m11_s3_s4_h1.py` (22 passed; тест G3 дополнен) | **ЗАКРЫТО** |
| **P3-3** note необязателен для REJECT/REQUEST_CHANGES | не менялось | **I:** `REQUEST_CHANGES` с `note="   "` → 200 (нормализуется в `None`) | остаётся advisory (P3-R4) |

## 2. Новые advisory (P2/P3, не блокируют merge)

### P2-R1. `reworkRound` в артефактах считается глобально по run, а лимит кругов — по линии карточки
- **Где:** `orchestrator.py:1251-1275` (`_rework_context` возвращает `len(rows)` по всем H1 `REQUEST_CHANGES` run; `:1256` `del artifacts` — мёртвый параметр), используется в S2 `:1292,1417`, S3 `:1565,1635`, S4 `:1720,1829`, CardView `:2009`; при этом лимит/`round` — по `card_lineage_ids` (`human_gates.py:415,430-451`, `h1.py:54-104`).
- **Сценарий (проба D):** после RC карточки A (round 1) первый RC нетронутой карточки B получает в H1-ответе `round=1`, но артефакты S2/S3/S4/CardView B несут `reworkRound=2` (`OBS D.reworkRound_for_B_first_rework: 2`). Сейчас `reworkRound` нигде не валидируется гейтами (используется только в моделях/снапшотах), поэтому влияние — неверные метаданные ревизии в аудите/будущих проверках.
- **Фикс:** считать rework-раунд по целевой технике/линии (`sum(1 for row in rc_rows if details.get("techniqueId") == rework_technique)`), убрать `artifacts`/`del artifacts`.

### P2-R2. Контракт заметки: запрос до 4000, хранится/передаётся 500; `vault://` в заметке → 422
- **Где:** `contracts.py:666` (`H1DecisionRequest.note` `max_length=4000`), `h1.py:34,121-125` (`bounded_note` → 500), `:114-118` (`noteDigest` от полного текста); `human_gates.py:199` + `contracts.py:157-159` (`assert_safe_value` отвергает любую строку с `vault://` → `ValidationError`).
- **Сценарий (проба I):** заметка 703 символа → в `details`/rework попадает 500, `noteDigest` — от 703; ревьюеру нигде не сказано об усечении. Заметка «see vault://secret/path …» → **422 VALIDATION**, состояние не изменилось (card/hyp `PROPOSED`, H1-строк не прибавилось, артефактов 11=11, run H1) — fail-closed, но неожиданный отказ для легитимного текста.
- **Фикс:** ограничить `note` 500 символами в схеме (или возвращать в `H1DecisionOut` `noteStored`/`noteTruncated` + digest), для `vault://` — отдельное понятное сообщение 422 либо экранирование при сохранении заметки.

### P3-R1. M10-маршрут проверяет harness-маркер раньше роли
- **Где:** `hunt_routes.py:140-152` — `require_customer_access` → `is_harness_origin_hypothesis` → 409 + denial-аудит; проверка роли `REVIEWER` живёт в `decide_hunt_hypothesis`.
- **Сценарий (проба G):** `ANALYST_A` (есть доступ к customer, нет роли REVIEWER) на harness-карточку получает **409** (а не 403), и в аудит пишется `HUNT_HYPOTHESIS_HARNESS_ROUTE_DENIED` от его имени (1 → 2 записи). Мутаций нет; раскрывается только факт harness-происхождения гипотезы в своём тенанте.
- **Фикс:** проверять роль до marker-check либо отвечать не-REVIEWER одинаковым 403 без отдельного harness-аудита.

### P3-R2. `load_pinned_report_attachments` фильтрует digest в Python после выборки `raw` всех feed items отчёта
- **Где:** `stages/intake.py:134-154` — `SELECT content_digest, raw … WHERE report_id = :report_id ORDER BY fetched_at DESC, id DESC`, затем list-comprehension по digest.
- **Сценарий 10x:** при большом числе ревизий/фидов одного `report_id` (payload с `raw` JSONB) в память тянутся все строки, чтобы отобрать одну; лишний объём/время на S4 (и в ретраях).
- **Фикс:** `AND content_digest = :report_digest` в SQL (и `LIMIT`/выбор по `fetched_at DESC` среди совпадающих).

### P3-R3. Legacy H1 `REQUEST_CHANGES` без `details.techniqueId` (только чтение кода, не воспроизводил)
- **Где:** `orchestrator.py:1406-1411` — фильтр proposals по `rework_technique` только если он не `None`; `:1938-1944,1994-2001,2047-2051` — `prior_by_technique`/`replaced_prior`.
- **Сценарий:** если бы в run существовала RC-строка без `techniqueId` (строки до этого rework-коммита), `_advance_s2` пересобрал бы proposals всех техник, S3/S4 создали бы новые карточки по всем техникам, включая уже `ACCEPTED`/`REJECTED` (supersede только `PROPOSED`). Этот код сам таких строк не создаёт, фича ещё не в main и данных до неё нет, поэтому не блокирует.
- **Фикс:** при `rework_round > 0 and rework_technique is None` — fail-closed (`HarnessAdvanceBlocked`) или выводить технику из линии `artifact_id` RC-строки.

### P3-R4. P3-3 прошлого раунда: `REJECT`/`REQUEST_CHANGES` допускают пустую заметку
- **Где:** `human_gates.py` / `contracts.py:658-674` — `note=None` допустим; спека §3.7 («причина в feedback/аудит» для `REJECT`). Проба I: `note="   "` → 200. Advisory, не менялось в rework.

## 3. Adversarial interrogation (`/interrogate`)

- **Гонка/10x (2 карточки, два ревьюера):** `decide_h1` берёт транзакционный advisory-lock run (`human_gates.py:333`), затем заново читает run/artifacts (`:344-355`); definer `append_gate_result` дополнительно лочит artifact и `(customer, artifact, H1)` (`0045:852-864`) и запрещает второе финальное решение. Значит два одновременных решения разных карточек сериализуются: первое оставит run в H1 при наличии второй `PROPOSED`, второе увидит свежий снапшот и завершит run по правилу `any_accepted`. Два одновременных RC: первый переводит run в `RUNNING/S2`, второй после лока получит 409 `RUN_NOT_AT_H1` (потерянных обновлений нет). Гонку потоками не запускал — вывод из кода и транзакционной семантики; все последовательные сценарии A–E/E покрыты пробами.
- **Malformed input:** устаревший digest/revision, решение по `SUPERSEDED`-карточке, повторное решение → 409 (пробы A, C, E); заметка с `vault://` → 422 без мутаций (проба I); `details` ограничен `octet_length(details::text) <= 4096` (`0045:171-174`), `bounded_note` режет 500 символов до записи; `assert_safe_value` вызывается до вставки (`human_gates.py:100,153,199`).
- **Backward compatibility:** миграций нет; `0043/0044/0045`, `cloud_model_adapter.py`, `vault_writer.py`, `modules/agents`, `hunting/contracts.py` — `git diff --exit-code a4d3401..82f4a6a` → 0. Дельта `89320ee..82f4a6a` не трогает эти файлы, `review_service.py` (кроме 3 comment-строк CLEAN `dd7cf4a` vs `a4d3401`), OpenAPI и `generated.ts` (`git diff --stat 89320ee..82f4a6a` пусто). `reviewNote` — optional-поле с default `None` в 4 внутренних моделях (`contracts.py:406,468,498,511`), старые артефакты без поля парсятся.
- **Fail-closed rework:** если в rework S4 пиненное вложение недоступно, S4 → 409 `REPORT_PIN_MISMATCH`, run остаётся `RUNNING/S4` (можно повторить после восстановления), карточки/гипотезы не создаются (проба F2). Если rework заканчивается G3 `NO_GO`/G4 `FAIL`, run терминален, а нерешённые `PROPOSED`-карточки других техник остались бы в `hunting` и M10-маршрут для них закрыт — остаточный риск дизайна multi-card H1 (в штатном детерминированном in-contour пути G3/G4 на rework дают те же PASS/GO, что и в первом круге; отдельной пробой не воспроизводил).
- **Rollback:** revert `3f9bfdb` + docs-коммитов; `0044/0045`, H-03/H-04, `main`/`m11-integration` не затронуты.
- **Наблюдение (не дефект):** смешанный `ACCEPT + REJECT` ведёт в `RUNNING/S6` без `RUN_FINISHED` (событие пишется только для терминальных статусов, `human_gates.py:572-586`); lead-canary заметки ожидаемо присутствует в `gate_results.details` и `reviewNote` новых артефактов (4 вхождения) — tail-canary за 500-м отсутствует везде.

## 4. Прогоны и проверки

| Проверка | Команда | Результат |
| --- | --- | --- |
| Собственные пробы A–I | `python probe_review_h05_rework.py all` (TestClient + `cyberjab_test @ 0045`) | **exit 0**, `131 PASS, 0 FAIL` (`PROBE_DONE failures=0`) |
| Целевой pytest | `uv run --directory backend pytest -q tests/test_m11_s3_s4_h1.py tests/test_m10_sigma_aql.py tests/test_m10_review.py` | **exit 0**, `93 passed, 1 warning in 20.57s` (22 H-05 + 71 M10) |
| ruff | `uv run --directory backend ruff check .` | **exit 0**, `All checks passed!` |
| mypy | `uv run --directory backend mypy app` | **exit 0**, `Success: no issues found in 191 source files` |
| import-linter | `uv run --directory backend lint-imports` | **exit 0**, `Contracts: 2 kept, 0 broken` |
| Заморозка vs `a4d3401` | `git diff --exit-code a4d3401..82f4a6a -- 0043_agent_control.py 0044_m10_hunt_hypotheses.py 0045_harness_schema.py cloud_model_adapter.py vault_writer.py modules/agents hunting/contracts.py` | **exit 0**, пусто |
| Дельта vs `89320ee` | `git diff --stat 89320ee..82f4a6a` | 12 файлов: 10 код/тесты (`3f9bfdb`) + 2 evidence (`8a74356`,`82f4a6a`); `git diff --check` → 0 |
| OpenAPI / generated | `git diff --stat 89320ee..82f4a6a -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | пусто (rework контракт не менял) |
| Полный `scripts/test.ps1 -DbTests -E2E` | не перезапускал (есть READY Verifier: `82f4a6a`, gate exit 0, pytest 1257, vitest 85, Playwright 15, SQL 0027–0045 PASS, пробы 10/10) | не проверял лично |
| Чистота БД после проб | `db_state.py` под `cyberjab_migrator` | `harness.*=0`, `hunting.*=0`, `alembic=0045`, `h05_users=0`, `locks=0` |

## 5. Что осталось непроверенным / отложено

- Полный gate `scripts/test.ps1 -DbTests -E2E`, SQL-пробы 0027–0045, Playwright/vitest — со слов Verifier READY (`M11-H-05-rework-verify.md`), мной не перезапускались.
- Живые LLM/внешние фиды/QRadar/Vault не вызывались; 0 сети/исполнения AQL сохранены (проверка сети не входила в мои пробы).
- Новые advisory P2-R1, P2-R2, P3-R1…R4 — не блокируют merge, рекомендованы к отдельному мелкому фиксу; P3-R3 — только чтение кода.
- Вне scope H-05: S6/S7-бизнес-логика, UI, `execution_approvals`, промоушен в `analysis.hypotheses`; `0046` не создавалась.
- Rollback: revert этого docs-коммита; код на `3f9bfdb`, `main`/`m11-integration` не тронуты.

## 6. Итог

**PASS**: P1-1 (multi-card H1: ACCEPT/REJECT по карточкам, финализация run только после всех решений, rework только target-карточки, лимит по линии), P1-2 (S4 читает только вложения с digest пиненной ревизии, fail-closed 409), P1-3 (M10-маршрут → 409 + аудит, H1 работает), P2-1 (requester self-review → 403 + аудит до записей), P2-2 (заметка ≤500 в `gate_results.details` + `reviewNote` в S2/S3/S4/CardView), P3-1/P3-2 — подтверждены собственными пробами и кодом. Новых P1 нет; P2/P3 advisory зафиксированы выше.
