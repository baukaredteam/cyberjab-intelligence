# M11 H-04 — REVIEW (two-axis + interrogate): дельта `afa7e96..0f1c234`

- **Вердикт:** **BLOCK** — P0 = 0, **P1 = 2**, P2 = 2 advisory, P3 = 3 advisory.
- **Блокеры:** (1) `PolicyGate STOP` на входе в S1/S2 не переводит run в `FAILED/budget_stopped`: HTTP 500, run остаётся `RUNNING`, аудита и события остановки нет; (2) гонка межrun-дедупа: два параллельных S2 `advance` на разных run одного клиента/отчёта оба получают `G2 PASS` и сохраняют дубликаты гипотез.
- **Ветка / tip:** `m11-04-s0-s2 @ 0f1c234` (`1d47209` feat → `aec79ff` evidence → `1bb634c` CLEAN → `0f1c234` verify docs); дельта `afa7e96..0f1c234`, 17 файлов.
- **База / refs:** `main @ b52a1cc` и `m11-integration @ afa7e96` не тронуты; код Reviewer не правил; добавлен только этот docs-коммит; push/merge не выполнялись.
- **Дата:** 2026-12-23.
- **Метод:** чтение всего диффа (`stages/*`, `contracts.py`, `gates.py`, `orchestrator.py`, `policy_gate.py`, `artifact_store.py`, `run_service.py`, `harness_routes.py`, SQL `0045`), статическая проверка замороженных файлов и контрактов, собственный пробник Reviewer на disposable `cyberjab_test @ 0045` (временный скрипт вне репозитория: `...\Temp\2\opencode\h04-review-probe\probe.py`, вывод `probe-output.json`). После проб: `harness.runs/artifacts/run_events/gate_results = 0/0/0/0`, `pg_locks(advisory)=0`, `alembic_version=0045`.

---

## 1. P1 — блокеры

### P1-1 — `PolicyGate STOP` на входе в S1/S2: HTTP 500, run зависает в `RUNNING`, `budget_stopped` не записывается

- **Где:** `backend/app/modules/harness/orchestrator.py:1059-1071` (`_advance_s1`: стартовый `_authorize("read_authorized_report")` вне `try`), `:1198-1211` (`_advance_s2`: стартовый `_authorize("read_artifact")` вне `try`), `:783-784` (`_authorize` бросает `StageBudgetStopped` на `verdict == "STOP"`). `try/except StageBudgetStopped` охватывает только `build_intel_brief` (`:1099-1117`) и `build_hypothesis_batch` (`:1250-1274`). `advance` до входа в стадию проверяет только `spent.maxToolCalls > budget.maxToolCalls` (`:362-365`), поэтому равенство `spent == budget` пропускает в стадию. `StageBudgetStopped` не входит в `_DENIED` (`backend/app/interfaces/analyst_api/harness_routes.py:57-63`), `advance_run_route` его не ловит (`:229-236`).
- **Сценарий отказа (валидный вход):** run с `budgetLimits = {maxTokens: 2000, maxCost: 1, maxToolCalls: 2, maxStages: 12}`. S0 → G0 PASS → S1: `read_authorized_report` + `propose_intel_brief` = 2 ALLOW, G1 PASS → `RUNNING/S2`. Следующий `POST .../advance` вызывает стартовый `_authorize("read_artifact")`; `PolicyGate` видит `spent.maxToolCalls=2 >= maxToolCalls=2` → `STOP/budget_stopped` → `StageBudgetStopped` вылетает из `_advance_s2` (`orchestrator.py:1198` → `_authorize:784`) необработанным. Транзакция откатывается, HTTP 500 `INTERNAL`; run остаётся `RUNNING/S2`, `STAGE_FAILED` = 0, аудит `HARNESS_RUN_BUDGET_STOPPED` = 0, `TOOL_DECISION(STOP)` = 0. Повторный advance снова даёт 500 — run нельзя завершить штатно (только cancel вручную). Аналогично `maxToolCalls=0`: S0 проходит (0 > 0 — false), S1 падает 500 на `orchestrator.py:1059`, run остаётся `RUNNING/S1`.
- **Проба Reviewer (HTTP через `TestClient`, disposable БД):**

| Кейс | HTTP | run в БД / timeline | `STAGE_FAILED` | аудит `HARNESS_RUN_BUDGET_STOPPED` | persisted `TOOL_DECISION STOP` | событий |
| --- | --- | --- | --- | --- | --- | --- |
| `maxToolCalls=2`, STOP на входе в S2 | **500** (`INTERNAL`) | `RUNNING:S2` / `RUNNING:S2` | 0 | 0 | 0 | 7 |
| `maxToolCalls=0`, STOP на входе в S1 | **500** (`INTERNAL`) | `RUNNING:S1` / `RUNNING:S1` | 0 | 0 | 0 | 3 |

  В логе приложения — `Unhandled error: StageBudgetStopped` с трейсбеком `orchestrator.py:1198 → _authorize:784` и `orchestrator.py:1059 → _authorize:784`.
- **Нарушенный инвариант:** бриф/evidence заявляют «превышение → `FAILED`/`budget_stopped` + аудит `HARNESS_RUN_BUDGET_STOPPED`» и «PolicyGate STOP → `budget_stopped` + `FAILED`»; на границе `maxToolCalls` это не выполняется. Существующий тест `test_db_token_cost_budget_stops_run_right_after_first_model_call` проверяет только `maxToolCalls=12` и не покрывает границу входа в стадию.
- **Конкретный фикс:** обернуть весь блок стадии до `store.append` (включая стартовый `_authorize`) в `try/except StageBudgetStopped` → `_fail_run(event_type="STAGE_FAILED", reason="budget_stopped", audit_action="HARNESS_RUN_BUDGET_STOPPED", ...)`, либо централизованно ловить `StageBudgetStopped` в `advance` вокруг диспетчеризации S1/S2 и вызывать `_fail_run`. Дополнительно в `advance` перед входом в стадию проверять `spent.maxToolCalls >= budget.maxToolCalls` (fail-closed), чтобы исчерпанный tool-бюджет не пропускал в стадию. Добавить регрессионные HTTP-тесты: `maxToolCalls=0` на S1 и `maxToolCalls=2` на S2 → ожидаются `200` с `run.status=FAILED`, `currentStage` сохранён, `STAGE_FAILED(budget_stopped)`, аудит `HARNESS_RUN_BUDGET_STOPPED`, без 500 и без зависшего `RUNNING`.

### P1-2 — Гонка межrun-дедупа: параллельные S2 `advance` на разных run оба получают `G2 PASS` и создают дубликаты гипотез

- **Где:** `backend/app/modules/harness/orchestrator.py:1001-1035` (`_existing_hypothesis_keys` читает все run клиента и их артефакты без общей блокировки), `:1306-1316` (снимок `existing_keys` передаётся в `evaluate_g2`), `backend/app/modules/harness/run_service.py:101-113` (advisory-lock только по `(customer_id, run_id)` — у разных run ключи разные), `backend/app/modules/harness/gates.py:395-417` (проверка дублей только по переданному снимку).
- **Сценарий отказа:** два run одного клиента, запиненные на один и тот же отчёт, одновременно доходят до S2 (`ANALYST_QUESTION` run'ы с одинаковыми report-пинами — штатный путь). Оба `advance` берут разные per-run advisory-lock, не блокируют друг друга, каждый до своего commit читает `_existing_hypothesis_keys` и не видит незакоммиченный S2-артефакт другого. Оба формируют одинаковый `contentDigest` (он намеренно не включает `runId`, `contracts.py:411-432`) и оба получают `G2 PASS/HYPOTHESIS_QUALITY_OK`.
- **Проба Reviewer (2 потока, `Session`, `threading.Barrier(2)`, две разные run-сессии; первая же попытка):**

  - результаты: `r0: RUNNING:S3: PASS: HYPOTHESIS_QUALITY_OK`, `r1: RUNNING:S3: PASS: HYPOTHESIS_QUALITY_OK`;
  - `gate_results`: `G2:PASS:HYPOTHESIS_QUALITY_OK` дважды;
  - артефакты `HYPOTHESIS_PROPOSAL`: 4 proposal-строки (2 run × 2 техники), различных ключей `(techniqueId, contentDigest)` — только 2, `duplicate_key_present=true`.
- **Нарушенный инвариант:** заявленный дедуп `(customerId, reportId, techniqueId, contentDigest)` и «дубликаты → `DUPLICATE_HYPOTHESIS`» не выполняются при параллельных run; G2 пропускает дубликаты как валидные. Это не утечка между тенантами, но фактический обход G2-инварианта в штатном многопоточном сценарии.
- **Конкретный фикс:** сериализовать дедуп на уровне `(customer_id, report_id)` (или на уровне ключа дедупа) транзакционным advisory-lock перед чтением `existing_keys` с удержанием до commit, либо (надёжнее) ввести таблицу/уникальный индекс `(customer_id, report_id, technique_id, content_digest)` и вставлять ключ в той же транзакции после `G2 PASS` (конфликт → `DUPLICATE_HYPOTHESIS`). Порядок блокировок зафиксировать: per-run advisory → row lock → dedup advisory (другие пути dedup-lock не берут). Добавить DB-тест: два параллельных S2 `advance` на разных run одного клиента/отчёта → ровно один `PASS`, второй `FAIL/DUPLICATE_HYPOTHESIS` (или детерминированный отказ без дублей).

---

## 2. Advisory P2/P3 (не блокируют сами по себе)

### P2-1 — Полный N+1-скан истории тенанта на каждом S2 `advance`

- **Где:** `backend/app/modules/harness/orchestrator.py:1001-1035`: `SELECT id FROM harness.authorized_runs(:ids)` по всем run клиента, затем `fetch_artifacts` на каждый run и `parse_hypothesis_batch` каждого `HYPOTHESIS_PROPOSAL`. Выполняется под удержанием advisory+row lock текущего run.
- **Сценарий:** при 10x числе run/артефактов клиента каждый S2 `advance` делает `1 + N_runs` запросов и парсит всю историю гипотез; растёт latency и нагрузка на БД под блокировкой run.
- **Фикс:** один SQL-запрос по индексированной таблице дедупа `(customer_id, report_id, technique_id, content_digest)` (см. P1-2) или индекс `(customer_id, artifact_type)` + выборка только ключей, без N+1 и без парсинга всех body.

### P2-2 — `assert_not_self_review` не подключён ни к одному production-маршруту; «self-review → 403» подтверждён только pure-тестом

- **Где:** `backend/app/modules/harness/stages/card_composition.py:31-36` — функция есть; `git grep` по `backend/app` находит её только в этом модуле и в `backend/tests/test_m11_s0_s2.py`; в `harness_routes.py` маршрутов H1/H2/H3 нет. Реальный 403 в тесте Verifier P06 проверен на тестовом FastAPI-маршруте-обёртке, а не на production-пути.
- **Сценарий:** пока H1–H3 не реализованы, HTTP-злоупотребление невозможно; но заявление «self-review → 403» в H-04 описывает только helper/DB-дефинер `append_gate_result` (`0045_harness_schema.py:819-832`). При добавлении review-маршрутов в H-05+ легко забыть вызов helper — тогда self-review обойдётся до DB-ошибки или, для не-DB пути, пройдёт.
- **Фикс:** в H-05 при реализации H1/H2/H3 вызывать `assert_not_self_review(reviewer_id=identity.user_id, author_id=artifact.created_by)` до любых записей; покрыть HTTP-тестом именно production-маршрута. В evidence H-04 формулировать как «helper + DB-ограничение; HTTP-маршруты — H-05+».

### P3-1 — G1/G2: защита в глубину не привязана к brief/pinned report для подделанных артефактов

- **Где:** `backend/app/modules/harness/gates.py:323-368` проверяет evidence quote/revision/digest и поля proposal, но не сверяет `proposal.reportId` и `proposal.reportRevisionId` с загруженным pinned report (`report_id` в `evaluate_g2` вообще не передаётся, `:371-380`), не проверяет, что `proposal.techniqueId` входит в `brief.techniques`. `gates.py:218-293` (G1) не проверяет `brief.admiraltyProposal` на потолок accepted Admiralty (в отличие от G2 `_admiralty_within_weakest:296-305`).
- **Сценарий:** по HTTP сейчас не достижимо: S1/S2 игнорируют клиентский артефакт (`orchestrator.py:387-390`), `validate_artifact_input` принимает только `RUN_CONTEXT` (`artifact_store.py:39-42`), артефакты стадий формирует код, `_parse_body`/`_check_artifact_binding` проверяют digest и привязку (`gates.py:93-143`). Но если в H-05+ появится импорт/другой writer или переиспользование `evaluate_g2`/`evaluate_g1` на внешнем артефакте, подделанный `IntelBrief` с `A/1/HIGH` или proposal с чужим `reportId`/`reportRevisionId`/technique пройдёт G1/G2.
- **Фикс:** передавать в `evaluate_g2` `report_id` и множество допустимых `techniqueId` из S1 brief; проверять `proposal.reportId == report_id`, `proposal.reportRevisionId == report_revision_id`, `techniqueId in allowed`; в `evaluate_g1` передавать weakest accepted Admiralty и применять ту же проверку `confidence <= weakest`, что и в G2.

### P3-2 — G1 `NEEDS_CONTEXT` объявлен в registry/evidence, но никогда не возвращается

- **Где:** `backend/app/modules/harness/gates.py:287-293` возвращает только `FAIL` или `PASS`; `registry.py:61-67` содержит переход `G1 NEEDS_CONTEXT → WAITING_HUMAN/S1`; `docs/evidence/M11-S0-S2.md:17` заявляет этот маппинг. В `orchestrator.py` ветка `NEEDS_CONTEXT` для G1 отсутствует.
- **Сценарий:** заявления в evidence не соответствуют коду; если ожидается парковка S1 при нехватке контекста, она не наступит — будет `FAIL` (и после 3 FAIL `NO_GO`).
- **Фикс:** либо реализовать `NEEDS_CONTEXT` в `evaluate_g1` с конкретным reason-кодом и тестом, либо убрать/исправить заявление в evidence и не рекламировать переход.

### P3-3 — Replay с опущенным артефактом пропускает проверку digest прежнего запроса

- **Где:** `backend/app/modules/harness/orchestrator.py:303-320`: при `incoming_digest is None` блок сверки с prior-событиями полностью пропускается; `_replay` возвращает сохранённый артефакт. Для S0-запроса с `artifact` и явным `idempotencyKey` повтор с тем же ключом без `artifact` вернёт `replayed=true` и исходный артефакт вместо `IDEMPOTENCY_KEY_REUSED`.
- **Сценарий:** авторизация не обходится (тот же пользователь/клиент/run, артефакт уже доступен в timeline), но идемпотентность принимает запрос с другой формой. Фикс: хранить/сверять fingerprint запроса (наличие `artifact` + digest) или отклонять `incoming_digest is None`, если в prior был artifact-digest.

---

## 3. Что подтверждено независимыми пробами и статикой

| Проверка | Результат |
| --- | --- |
| **Egress-spy (инъекция `CloudModelAdapter` + `LLMSpy`, DB-путь S0→S1→S2)** | `RUNNING:S3`, `G2 PASS/HYPOTHESIS_QUALITY_OK`; `attempts=2`, `resolves=2` (per-call `vault://` ref); каждый body — ровно 4 ключа `{fieldNames, logSourceTypes, organizationName, techniqueId}`; `detect_forbidden(sent_text/body)= {}`; `SYNTHETIC_REPORT_BODY_`, `vault://`, canary исходящего текста — отсутствуют; `Authorization: <MASKED>`; в `run_events`/`gate_results`/`audit_events` нет маркеров `SYNTHETIC_REPORT_BODY_`, `203.0.113.77`, `evil.example`, `vault://`, `SYNTHETIC_H04_EGRESS_TEXT`; `budgetSpent = {maxTokens:70, maxCost:0.00014, maxToolCalls:8, maxStages:3}`. |
| **Lock-order: 5 раундов `advance` + 2 параллельных `PolicyGate.authorize`** (3 потока, `Barrier(3)`) | Ни одного deadlock/ошибки/живого потока; advance: `RUNNING:S1`, `RUNNING:S2`, `RUNNING:S3`, `BLOCKED:STAGE_NOT_IMPLEMENTED` ×2; authorize: 10/10 `ALLOW:ALLOWED`; после — `pg_locks(advisory)=0`, run `RUNNING:S3`, 27 событий. |
| **Трест-граница G1/G2** | Клиентские артефакты на S1/S2 отклоняются (`UNEXPECTED_ARTIFACT`, `orchestrator.py:387-390`); S0 принимает только `RUN_CONTEXT` (`artifact_store.py:39-42`); цитаты/Admiralty/rubric/дедуп считаются кодом по pinned report body (`orchestrator.py:1212-1214`, `gates.py:323-433`), `evidence.verified is True` не единственная проверка (есть substring + revision/digest). Gaps — P3-1. |
| **HTTP-путь не вызывает облачный адаптер** | `orchestrator.py:1225` по умолчанию `InContourHypothesisModel()`; `CloudModelAdapter(`/`select_hypothesis_model(` в `backend/app/modules/harness` не встречаются; проводка per-call `vault://` в HTTP — H-05/H-08 (подтверждено evidence Verifier P02). |
| **Frozen / контракты M10** | `git diff --exit-code afa7e96..0f1c234 -- 0043 0044 0045 cloud_model_adapter.py vault_writer.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` → exit **0** (пусто). В дельте 17 файлов, `backend/app/modules/hunting/contracts.py` и `hunt_card_generator.py` не менялись; `compose_hunt_card` возвращает `HuntHypothesisCard` со статусом `PROPOSED` и теми же 16 полями. |
| **Состояние БД после проб** | `harness.runs/artifacts/run_events/gate_results = 0/0/0/0`; `pg_locks(advisory)=0`; `alembic_version=0045`. |
| **Git** | До добавления этого файла рабочее дерево чистое; `main=b52a1cc`, `m11-integration=afa7e96` не тронуты; push/merge не выполнялись. |

## 4. Не проверялось Reviewer'ом

- Полный `scripts/test.ps1 -DbTests -E2E` не перезапускался: опираемся на `docs/evidence/M11-H-04-verify.md` (exit 0, 1230 pytest / 85 vitest / 15 Playwright) и `probe_h04.py` Verifier; Reviewer прогнал собственный ограниченный пробник (egress, lock 5 раундов, budget boundary, dedup race) на `cyberjab_test @ 0045`.
- Живые QRadar/Threadlinqs/LLM/Vault и PII-правила не проверялись (вне scope H-04).
- Полнота `assert_not_self_review` в будущих H1–H3 маршрутах — проверить в H-05+ (P2-2).

## 5. Итог

**BLOCK**: P0 = 0, **P1 = 2** (P1-1 — 500/зависший `RUNNING` при `PolicyGate STOP` на входе в S1/S2 вместо `FAILED/budget_stopped`; P1-2 — воспроизводимая гонка межrun-дедупа, оба G2 PASS с дубликатами). После исправления P1-1/P1-2 и добавления регрессионных тестов (бюджетная граница S1/S2, параллельные S2 на разных run) — повторный review. P2/P3 — advisory. Merge/push/deploy не выполнялись.
