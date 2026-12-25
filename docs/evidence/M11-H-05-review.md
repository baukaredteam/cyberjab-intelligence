# M11 H-05 — независимое двухосевое ревью (`/code-review` + `/interrogate`)

- **Вердикт:** **BLOCK** — P0 = 0, **P1 = 3**, P2 = 2, P3 = 2 (advisory). Код ревьюером не правился; evidence добавлено docs-коммитом в `m11-05-s3-s4-h1`.
- **Дельта:** `a4d3401..6e55a92` (`bf1094e` feat → `6d527b0` docs → `dd7cf4a` CLEAN → `6e55a92` VERIFY READY).
- **База:** `m11-integration @ a4d3401`; `main @ b52a1cc` не тронуты; push/merge не выполнялись.
- **Дата:** 2026-12-23.
- **Проверено против:** `M11-tickets.md` §H-05 (строки 199–209), `M11-threat-intel-harness-grill-spec.md` §3.7–3.9, §4.2–4.3, §5.1, §5.5.
- **Собственные пробы (не отчёт Verifier):** `probe_review_h05.py` в рабочей папке Reviewer (`...\c955d25c-...\probe_review_h05.py`), живой FastAPI через `TestClient` + disposable `cyberjab_test @ 0045`; после проб БД чистая (`harness.* = 0`, `hunting.* = 0`, `h05`-пользователей 0, advisory-локов 0, `alembic_version=0045`).

## 1. Что подтверждено (зелёное)

| Проверка | Результат |
| --- | --- |
| `uv run --directory backend pytest -q tests/test_m11_s3_s4_h1.py tests/test_m10_sigma_aql.py tests/test_m10_review.py` | **exit 0**, `86 passed, 1 warning in 11.13s` (15 H-05 + 71 M10) |
| Регресс `tests/test_m11_core.py tests/test_m11_s0_s2.py tests/test_0045_harness_schema.py tests/test_m10_log_onboarding.py` | **exit 0**, `103 passed, 1 warning in 35.44s` |
| Замороженные файлы `0043/0044/0045`, `cloud_model_adapter.py`, `vault_writer.py`, `modules/agents`, `hunting/contracts.py` | `git diff --exit-code a4d3401..6e55a92` → **0**, пусто |
| `review_service.py` | diff только 3 комментария/docstring (`+3/−3`), CAS/логика/0044 definers не изменены |
| `ruff check .` / `mypy app` / `lint-imports` | **0** / `Success: no issues found in 191 source files` / `2 kept, 0 broken` |
| OpenAPI `a4d3401 → 6e55a92` | **ADDITIVE:** `paths_added=[…/harness/runs/{run_id}/h1/decisions]`, `paths_removed=[]`, `paths_changed=[]`; `schemas_added=[H1DecisionOut, H1DecisionRequest]`, `schemas_removed=[]`, `schemas_changed=[]`; openapi 3.1.0 |
| `export_openapi.py` + `pnpm --dir apps/analyst-web generate:api` | SHA-256 `generated.ts` до/после `8E8A7EB0B295C29AD6A555B3D39B741ED0E2B9DE94E0814320BC7AE2585E8BFF` (byte-stable), `git diff --exit-code` → 0 |
| `rg -n -i 'qradar.*(post\|execute\|fetch)\|requests\.(post\|get)' backend/app/modules/harness backend/app/modules/hunting` | **exit 1, 0 matches** (нет сетевых вызовов/исполнения AQL) |
| `git diff --check a4d3401..6e55a92` | **0** |
| Полный `scripts/test.ps1 -DbTests -E2E` | не перезапускался (есть READY Verifier: gate exit 0, pytest 1250, vitest 85, Playwright 15, probe 13/13) |
| Denylist scan | не запускался мной: `DENYLIST_FILE` в моём окружении не задан (Verifier: 0 hits, 5 terms / 34 files) |

Подтверждено кодом и тестами (без возражений): feasibility по пиненной approved inventory (`GO/CONDITIONAL/NO-GO`, окно ≤ retention, `telemetryGaps`, stories malicious/benign); `NO-GO → visibilityGap=true, typedOutcome=VISIBILITY_GAP → S7` без `QUERY_DRAFT`/карточек; `static_check_aql` по `closed_schema(pinned_inventory)`, а не по текущей ревизии; `FAIL` не попадает в карточку (`_persist_card_views` пропускает не-PASS, карточки создаются только при `G4 PASS`), rework ≤1 и затем `NO_GO/DONE`; `compose_hunt_card()` с реальным `QueryDraft` (query/mapping/staticCheck совпадают); self-review по автору карточки → 403 на боевом маршруте с аудитом `HARNESS_SELF_REVIEW_DENIED` до записей; повтор решения → 409; привязка `(artifact.id, digest)` + `(hunt_hypothesis.id, revision_id)` в `gate_results.details`; `REQUEST_CHANGES` ≤2 круга с `parent_artifact_id`; статус `hunting.hunt_hypotheses` от исхода охоты не мутирует; tenant-scope.

## 2. P1 — блокируют merge

### P1-1. H1: одно решение хоронит весь run; остальные карточки раунда навсегда остаются `PROPOSED`

- **Где:** `backend/app/modules/harness/human_gates.py:276-282` (решение разрешено только при `run.status=WAITING_HUMAN, current_stage=H1`), `:341-349` (проверка «уже решено» — по `artifact_id`), `:463-490` (переход run по каждому решению); `backend/app/modules/harness/orchestrator.py:1921-2010` (`_persist_card_views` создаёт по карточке на каждый PASS-draft; штатный run даёт 2 карточки — `story-1`, `story-2`).
- **Сценарий (проба `multi`):** S0→S4, две карточки (`T1059.001`, `T1053.005`). `REVIEWER_A` делает `ACCEPT` карточки 1 → **200**, run `RUNNING/S6`. Затем `REJECT` карточки 2 → **409** (`RUN_NOT_AT_H1`), `REQUEST_CHANGES` карточки 2 → **409**. Итог: card artifact 1 `ACCEPTED`, card artifact 2 `PROPOSED`; гипотезы `[T1059.001 ACCEPTED, T1053.005 PROPOSED]`; строк H1 в `gate_results` — 1. Аналогично `REJECT` одной карточки закрывает run `COMPLETED/DONE`, оставляя вторую `PROPOSED` в очереди M10 и в `harness.artifacts` навсегда.
- **Почему дефект:** спека §5.1 шаг 3 (demo-сценарий) требует «`ACCEPT` одной, `REJECT` другой с причиной» для 2 гипотез одного run; §3.7 — «одно решение на артефакт (повтор → 409)», т.е. решение принимается по каждой карточке; `0045.append_gate_result` (`0045_harness_schema.py:852-864`) уникальность финального решения проверяет именно по `artifact_id`, а не по run. Текущий код делает `ACCEPT`/`REJECT` первой карточки терминальным для всего run и лишает остальные карточки установленного решения — гейт H1 для них недостижим, ни `ACCEPTED`, ни `REJECTED` с причиной в feedback/аудите не получить.
- **Конкретный фикс:** не переводить run из `WAITING_HUMAN/H1` на первом решении, пока есть неразрешённые `PROPOSED` карточки текущего раунда: накапливать решения по `artifact_id` (definer уже это поддерживает), после каждого решения пересчитывать, остались ли `PROPOSED`-карточки; при `ACCEPT` — разрешить охоту по принятой карточке, `REJECT` — закрыть только при отсутствии других `PROPOSED`-карточек (или переводить run в S6 при первом `ACCEPT` и оставлять H1-решения для оставшихся карточек, пока они не решены); лимит кругов `REQUEST_CHANGES` считать по раунду/артефакту, а не «первое решение = конец H1». Добавить тест: 2 карточки → `ACCEPT` #1, `REJECT` #2 → оба 200, карточка #1 `ACCEPTED`, #2 `REJECTED` + feedback, run `S6` после разрешения обеих.

### P1-2. S4 читает Sigma/Splunk-вложения не из пиненной ревизии отчёта, а из самого свежего feed item

- **Где:** `backend/app/modules/harness/orchestrator.py:1756-1760` — `read_report_attachments(self.session, customer_id=customer_id, report_id=context.reportId)`; `backend/app/modules/hunting/generation_service.py:172-208` — `SELECT raw FROM intel.authorized_feed_items(...) WHERE report_id = :report_id ORDER BY fetched_at DESC, id DESC`, без фильтра по `reportRevisionId`/`content_digest`; пиненный отчёт читается в `intake.load_pinned_report` (`stages/intake.py:79-111`), но для вложений не используется.
- **Сценарий (проба `attach`):** S0 пиннит `REPORT_A/REVISION_A/DIGEST_A`; после S0 (и после S1/S2) в `intel.feed_items` приходит новый item по тому же `report_id` с другим Sigma (`Image|endswith: explorer`, `ParentImage|contains: WINWORD`, `fetched_at +1h`). S4 → **200/PASS**, оба draft-запроса становятся `SELECT * FROM events WHERE (Image LIKE '%explorer' AND ParentImage LIKE '%WINWORD%')` — из НЕпиненного вложения; исходное вложение (`powershell/svchost`) не использовано, карточек 2.
- **Почему дефект:** §5.5 п.1 «каждая стадия… следующая читает только `artifact_id + digest`», S4 §4.2 «извлечённые из отчёта Sigma/Splunk-запросы»; S0 пиннит ревизию отчёта, но S4 берёт содержимое, не покрытое пином и не прошедшее G0–G3. Это TOCTOU/trust-boundary: внешний feed item, пришедший после S0, переписывает AQL, который ревьюер увидит в карточке (static-check по пиненной inventory при этом проходит — поля `Image/ParentImage` в inventory есть).
- **Конкретный фикс:** читать вложения только для пиненной ревизии: фильтровать feed item по `content_digest = context.reportDigest` (и/или `report_revision_id = context.reportRevisionId`, если связь добавлена), при несовпадении — `HarnessAdvanceBlocked("REPORT_PIN_MISMATCH")` fail-closed; либо пиннить digest вложений в `RunContext`/S0 и проверять его перед S4. Тест: новый feed item после S0 не меняет draft-запросы; удаление/подмена вложения пиненной ревизии → отказ, не PASS из чужого контента.

### P1-3. M10-маршрут решения обходит H1 harness: гипотеза `ACCEPTED` без H1-строки, артефакт `PROPOSED`, run застревает в `WAITING_HUMAN/H1`

- **Где:** `backend/app/interfaces/analyst_api/hunt_routes.py:75-97` — `POST /customers/{customer_id}/hunting/hypotheses/{hypothesis_id}/decisions` вызывает `decide_hunt_hypothesis` напрямую; H-05 пишет harness-карточки в ту же `hunting.hunt_hypotheses` (`orchestrator._persist_card_views` → `SqlHuntCardStore.save`), а H1-путь (`human_gates.decide_h1`) единственный, кто пишет H1 `gate_results`, CAS артефакта, `HUMAN_DECISION`/`GATE_RESULT` и переводит run.
- **Сценарий (проба `m10route`):** после S4 (`WAITING_HUMAN/H1`, 2 карточки) `REVIEWER_A` шлёт `POST /api/analyst/v1/customers/{CUSTOMER_A}/hunting/hypotheses/{card.id}/decisions` `{expectedRevisionId, decision: ACCEPT}` → **200**, `hunting.hunt_hypotheses.status=ACCEPTED`, но card artifact остаётся `PROPOSED`, run — `WAITING_HUMAN/H1`, H1 `gate_results = []`; последующий `POST …/h1/decisions` по этой карточке → **409** (`Hunt hypothesis is already decided`). Run навсегда застревает в ожидании H1 по уже принятой гипотезе, привязка к `(artifact.id, digest)` и H1-аудит/события обойдены.
- **Почему дефект:** §3.7 «Пропустить гейт нельзя: попытка → 409/403 + аудит», §5.5 п.3 «одно решение на артефакт»; H1 должен быть привязан к `(artifact.id, digest)` + `(hunt_hypothesis.id, revision_id)`. Для harness-гипотез M10-маршрут даёт второй путь решения без этих инвариантов (двойной control plane).
- **Конкретный фикс:** закрыть M10-маршрут для harness-карточек (если `hypothesis_id` связан с `harness.artifacts` типа `HUNT_HYPOTHESIS_CARD_VIEW` — 409/404 с указанием идти через `…/harness/runs/{run_id}/h1/decisions`), либо не показывать harness-гипотезы в M10-очереди и переключить UI на H1-маршрут; тест: решения по harness-карточке через M10-маршрут не меняют статус и не ломают run.

## 3. P2 — advisory (не блокируют по отдельности, но рекомендуются к исправлению)

### P2-1. Self-review не проверяет requester (`REVIEWER ≠ requester/author` по спеке)

- **Где:** `backend/app/modules/harness/human_gates.py:327-335` — `assert_not_self_review` сравнивает только `artifact.created_by` с `identity.user_id`; `requested_by` (`run_service.create_run`, `run_service.py:402`) не проверяется; `review_service.decide_hunt_hypothesis` (`review_service.py:758-772`) тоже проверяет только записанного автора гипотезы.
- **Сценарий (проба `requester`):** `SELF_A` (роли `ANALYST+REVIEWER`) создаёт run (`201`, `requested_by=SELF_A`); `ANALYST_A` проходит S0→S4 (автор артефактов/карточек — `ANALYST_A`); `SELF_A` как `REVIEWER` делает `ACCEPT` → **200**, `hypothesisStatus=ACCEPTED`. Спека §3.7/§4.2: H1 — «`REVIEWER` (≠ requester/author)».
- **Фикс:** в `decide_h1` дополнительно сравнивать `identity.user_id` с `run_row["requested_by"]` (и с автором гипотезы в M10), отказ 403 + `HARNESS_SELF_REVIEW_DENIED` до записей; синхронизировать формулировку тикета (§H-05 сейчас говорит только `REVIEWER ≠ author`).

### P2-2. `REQUEST_CHANGES`: заметка ревьюера теряется (хранится только hash), rework её не видит

- **Где:** `backend/app/modules/harness/human_gates.py:355-371` (ветка `REQUEST_CHANGES` не вызывает M10 decide и не пишет feedback/аудит с текстом), `:393-404` (`h1_gate_details` → только `noteDigest`); definer `0045_harness_schema.py:879-888` пишет в `governance.audit_events` только `gate/outcome/reasonCode/artifactId/artifactDigest`; S2-rework (`orchestrator._advance_s2`) детерминированно перегенерирует предложения, не читая заметку.
- **Сценарий (проба `note`):** `REQUEST_CHANGES` с note `"please clarify benign baseline"` → **200**, `details.noteDigest = sha256("please clarify benign baseline")`; подстрока заметки отсутствует в `harness.gate_results.details`, `governance.audit_events.payload`, `harness.run_events`. Спека §3.7/§4.2: «`REQUEST_CHANGES` → новая ревизия артефактов с заметкой» — заметка нигде не восстановима, следующий круг не может её исполнить.
- **Фикс:** сохранять текст заметки (bounded, audit-safe — как это делает M10 `HuntDecisionRequest` для `ACCEPT`/`REJECT`) в append-only строке (M10 feedback с новым kind/отдельная harness-таблица или `gate_results.details.note` после проверки `assert_safe_value`) и передавать её в S2/S3/S4 rework; хэш оставить как digest для целостности.

## 4. P3 — advisory

- **P3-1 (`gates.py:636-655`):** `evaluate_g4` проверяет, что `storyId` каждого draft ∈ `expected_story_ids`, но не требует, чтобы каждая story плана имела draft: batch с 1 draft из 2 stories пройдёт `G4 PASS` (штатный код всегда даёт по draft на story, но защита гейта неполна). Фикс: `set(storyId) == set(expected_story_ids)`.
- **P3-2 (`gates.py:583-584`):** для `CONDITIONAL` проверяется только непустота `plan.conditions`, но не соответствие условий `telemetryGaps` (`PROVIDE_TELEMETRY:<gap>`). Фикс: сверять множество ожидаемых условий.
- **P3-3 (`contracts.py:653-670`, `human_gates.py:372-391`):** `REJECT`/`REQUEST_CHANGES` допускают `note=None`; спека §3.7 требует для `REJECT` «причина в feedback/аудит». Фикс: требовать непустую заметку для `REJECT` и `REQUEST_CHANGES` (422) либо явно зафиксировать это в тикете.

## 5. Adversarial interrogation — что ещё спрашивал

- **10x нагрузка / гонка:** `decide_h1` берёт advisory-lock run (`human_gates.py:262`), повторно читает run и артефакты, CAS run по `revision_id`, definer `append_gate_result` дополнительно лочит artifact + advisory по `(customer, artifact, H1)` и запрещает второй финальный decision — двойное решение по одному артефакту исключено. Но при 2 карточках гонка двух ревьюеров на разные карточки столкнётся с run-transition после первого — та же P1-1.
- **Malformed input:** `H1DecisionRequest.note` ≤4000, strip→None; `details` проходит `assert_safe_value`; `decide_h1` не принимает пустой `note` для `REJECT` (заметка не обязательна — спека требует «причина в feedback/аудит», т.е. формально `REJECT` без заметки допустим; advisory: требовать непустую причину для `REJECT`/`REQUEST_CHANGES`).
- **Backward compatibility:** миграций нет, 0043/0044/0045 не тронуты; `review_service.py` изменены только комментарии; OpenAPI additive; `generated.ts` byte-stable; M10-контракт `HuntHypothesisCard` без diff.
- **Rollback:** revert docs-коммита и `bf1094e` (CLEAN `dd7cf4a` поведение не меняет); `0044`/`0045`, H-03, H-04 не затронуты.

## 6. Итог

**BLOCK**: P1-1 (H1 «одно решение хоронит весь run», остальные карточки неразрешимы; demo-сценарий §5.1 «ACCEPT одной, REJECT другой» невыполним), P1-2 (S4 читает непиненные вложения отчёта — TOCTOU), P1-3 (M10-маршрут обходит H1 и застревает run). P2/P3 — advisory. Код не правился; после исправления P1 нужен re-review дельты + регресс H-05/H-04/H-03/P-3.
