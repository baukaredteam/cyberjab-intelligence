# M11 H-08 — независимое ревью (двухосевое + `/interrogate`)

- **ВЕРДИКТ: PASS** — **P0 = 0, P1 = 0**, P2 = 4 advisory, P3 = 7 advisory. Блокирующих дефектов нет; P2/P3 не блокируют merge, но P2-1 и P2-2 рекомендуется закрыть до merge (минимальные фиксы ниже).
- **Ветка / tip:** `m11-08-ui` @ `779ce5034337748bf31f15463fde82f2d0dfa0c5` (`docs(M11-H-08): add independent re-verify receipt`).
- **Дельта ревью:** `m11-integration @ 786a689 .. 779ce50` — 31 файл, +6615/−100 (`7e254f9` RED E2E → `307a874` feat UI/S0 → `473e29d` UI evidence → `af06b06` CLEAN → `eda5c47` verify BLOCKED → `110789b` seed isolation → `c78a2ef` rework evidence → `779ce50` re-verify READY).
- **База:** `m11-integration = 786a689`, `main = b52a1cc` — не тронуты; push/merge/deploy не выполнялись. Worktree: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08`.
- **Дата:** 2026-12-23 (Pacific) / 2026-12-24 UTC (логи).
- **Проверялось против:** брифа Chief of Staff, `M11-H-08-verify.md`, `M11-H-08-rework.md`, `M11-H-08-rework-verify.md`, `M11-UI.md`, `M11-UI-clean.md`, `M11-tickets.md` §H-08.
- **Код не правился.** В ветку добавлен только этот evidence-файл (docs-коммит поверх `779ce50`); временные пробники удалены, БД пересобрана `scripts/m3-e2e-prepare.mjs` → head `0046`, `harness.runs=0`, `harness.artifacts=0`, `hunting.hunt_hypotheses=0`, `products.products=0`, `deliveries=0`, `memory.records=0`; `git status --porcelain` пуст.
- **Собственные артефакты:** `C:\Users\b.tole\.openmausbot\task-workspaces\cc73495e-9113-4de7-b28c-1939634b00cc\b330575e-7972-43a7-9e74-e6722f698707\review-h08\` (`lint.log`, `vitest.log`, `build.log`, `pytest-targeted.log`, `probe-backend.log`, `probe-ui.log`, `probe-ui\`, `g2rev-1..3.log`, `g2rev-1..3\`, `prepare-*.log`, `final-prepare.log`).

---

## 1. Итог двух осей

| Ось | Что проверено | Результат |
| --- | --- | --- |
| Axis 1 — Correctness & Architecture | S0 context draft (tenant/role/409/идемпотентность/без записей/совпадение с G0-пинами), H3 без ревизии → `MEMORY_CANDIDATE_DEFERRED` (1 HUNT_REPORT, 0 memory, 0 deliveries), H3 с ревизией → memory 2 / HUNT_REPORT DRAFT / 0 deliveries (E2E `m11-demo` 3/3 собственных прогона + Verifier), self-review 403 в UI, 360px, контракты additive/byte-stable, P3-5/P3-6 H-07, регресс M10 | **PASS**; 4 P2 advisory (P2-1…P2-4), 7 P3 |
| Axis 2 — Security & Performance | RLS/tenant-scope, 404 чужой tenant/отчёт, 403 без роли, 401 без auth, 422 malformed, 0 записей при OK-вызовах и 409, `socket_guard` (0 сетевых сокетов), 0 `dangerouslySetInnerHTML`/`innerHTML`/`eval`/`fetch`/`QRadar` в новом UI, canary PII/секрет/vault:// и «Run in QRadar» отсутствуют в DOM, 0 SIEM-execute, аудит отказов (P2-2), инвалидация/нагрузка (P2-1, P3-1), бандл 508.47 kB | **PASS**; 2 P2 advisory (P2-1, P2-2), P3-1/P3-4/P3-7 |

---

## 2. P2 — advisory (не блокируют)

### P2-1 (Axis 1/2 — надёжность ворот + лишняя нагрузка): флейк evidence-gate O-1 — это код H-08, не «pre-existing вне дельты»

- **Где:** `apps/analyst-web/src/features/harness/hooks.ts:59-76` (`invalidateHarness` инвалидирует префикс `["harness-timeline", identity, customerId]` — timeline **всех** run'ов тенанта), `apps/analyst-web/src/pages/HuntReviewQueuePage.tsx:37-40` (очередь подписана на timeline всех run'ов), `apps/analyst-web/e2e/m11-demo.spec.ts:532-542` (после H1 REJECT сразу `page.goto('/run?run=…')`), `apps/analyst-web/e2e/m11-demo.spec.ts:413-422` (`afterAll`), `apps/analyst-web/e2e/support/evidence.ts:102-114` (любой `requestfailed` под `/api/` → `unexpected`). Все четыре файла — новые в дельте H-08 (`786a689..779ce50`), поэтому «pre-existing» относительно rework-коммита `110789b`, но **не** относительно базы `m11-integration`.
- **Факт/частота:** Verifier — 1 провал из 5 совместных прогонов G2 (`GET …/timeline (net::ERR_ABORTED)` через 21 мс после `page.goto`), затем 3/3 и полный гейт 17 passed. Мои 3 прогона G2 (`m10-demo + m10-hunt-ui + m11-demo`, чистый prepare перед каждым): **10 passed** ×3, `summary.json`: `verdict=PASS`, `steps=40`, `gate_failures=0`, `unexpected_errors=0`, `network={total:276/272/276, failed:0, 4xx:0, 5xx:0}`. Итого 7 зелёных из 8.
- **Механизм подтверждён моим `network.log` (`g2rev-1\network.log`):** после каждого `POST …/h1|h2|h3/decisions` идут `GET /harness/runs?limit=50&offset=0` и по `GET …/timeline` на **каждый** run тенанта (в прогоне — 2 run'а, оба перезапрашиваются после каждого решения); при `goto` на следующую страницу in-flight GET отменяется → `ERR_ABORTED` → gate FAIL, хотя все тела тестов и шаги §5.1 прошли.
- **Почему P2, а не P1:** пользовательского дефекта нет — aborted fetch при навигации штатен для SPA, ответы backend 200; падает только `afterAll` evidence-gate после успешных тел; 3/3 моих повтора и полный гейт зелёные; тем не менее это нондетерминизм обязательных ворот (≈1 из 8), и он создан новым кодом H-08 — фиксить нужно, но merge по протоколу не блокирует.
- **Минимальный фикс (детерминированный, 1 строка в тесте + улучшение хука):**
  1. В `m11-demo.spec.ts` в конце шага H1 (после `expect(...QUOTE_B).toHaveCount(0)`, строки 534-536, перед следующим шагом с `page.goto` на 542) добавить `await page.waitForLoadState("networkidle");` — оба refetch timeline успевают завершиться до навигации. Альтернатива той же стоимости — импортировать `drainUnexpected` и вызвать `drainUnexpected("navigation")` сразу после `page.goto` на 542, но это шире (глушит любой console-error около навигации).
  2. В `hooks.ts` сузить инвалидацию до конкретного run'а (`queryKey: ["harness-timeline", context.identity, customerId, variables.runId]`, `runId` уже есть в переменных всех мутаций) — убирает веер на N run'ов; сам по себе этот шаг окно abort'а не закрывает, поэтому нужен и п.1.

### P2-2 (Axis 2 — Security/Audit): новый `GET …/harness/report-run-context` не пишет denial-аудит

- **Где:** `backend/app/interfaces/analyst_api/router.py:272-285` — обработчик сам вызывает `require_tenant`/`require_role` и пробрасывает `HarnessTenantDenied`/`HarnessRoleDenied`, минуя `_record_denial` (`backend/app/interfaces/analyst_api/harness_routes.py:79-131`), который обёрнут вокруг **каждого** из 11 harness-роутов (`harness_routes.py:148-152, 176-178, …, 381-382`).
- **Доказательство (моя HTTP-проба на `cyberjab_test @ 0046`, лог `probe-backend.log`):** `GET /customers/{A}/harness/runs` с `ANALYST_B` → 404 + **1** новая строка `HARNESS_ACCESS_DENIED` (`reason=TENANT_SCOPE`, `endpoint=…/harness/runs`); `GET …/report-run-context` с `ANALYST_B` → 404 + **0** новых строк; пользователь с доступом к tenant A, но без роли ANALYST/REVIEWER → **403** + **0** строк `HARNESS_ACCESS_DENIED` на `/report-run-context`. `REVIEWER_B`/`ANALYST_B` → 404, `missing/foreign report` → 404 — контроль доступа работает, утечки данных нет; страдает только наблюдаемость/forensics отказов на новом эндпоинте.
- **Конкретный фикс:** перенести `report_run_context` в `harness_routes.py` (или в сервис) и обернуть тело в `try: … except _DENIED as exc: _record_denial(request, identity, exc); raise` (добавив `request: Request`); в тест `test_db_report_run_context_draft…` добавить проверку 1 строки `HARNESS_ACCESS_DENIED` для `TENANT_SCOPE` и `ROLE_DENIED` (и 0 для 200). P2, не блокирует.

### P2-3 (Axis 1 — Correctness/терминология UI на ветке H3 REJECT): отказ показывает «HUNT_REPORT DRAFT» и «memory.accept 0»

- **Где:** `apps/analyst-web/src/features/harness/HarnessReviewPanels.tsx:81-86` (ветвление по `out.memoryDeferred`, а не по `out.decision`), `apps/analyst-web/src/features/harness/HarnessReportDraftPanel.tsx:264-268` (текст при любом `status !== "PROPOSED"`), `HarnessReportDraftPanel.tsx:75-78` (локальный notice при `memoryDeferred === false` всегда пишет «H3 ACCEPT · HUNT_REPORT DRAFT создан»), `apps/analyst-web/src/features/harness/HarnessH3Result.tsx:12-21` (строка «memory.accept · записей памяти 0» при `memoryDeferred === false`).
- **Доказательство (живая UI-проба, `probe-ui.log`, SQL):** H3 REJECT через вкладку очереди → notice: **`H3 REJECT: HUNT_REPORT DRAFT · memory.accept 0 · 0 доставок.`**; на `/run?run=…` панель показывает **`Решение H3: REJECTED. Продукт HUNT_REPORT остаётся DRAFT, 0 доставок.`**, тогда как в БД по run'у: `HUNT_REPORT=0`, `memory=0`, `H3 REJECT/HUMAN_REJECTED=1`, артефакт `REJECTED` (SQL `0|0|1|1`). Backend на REJECT память не принимает и продукт не публикует (`human_gates.py:1328-1366`), т.е. тексты UI фактически неверны для REJECT и звучат как успех/«остаётся DRAFT».
- **Конкретный фикс:** ветвить на `out.decision === "REJECT"`: notice «H3 REJECT: отчёт отклонён · HUNT_REPORT не создан · память не записана · 0 доставок»; `HarnessH3Result` показывать memory-строку только при `decision === "ACCEPT" && !memoryDeferred`; `HarnessReportDraftPanel:264-268` для `REJECTED` писать «отчёт отклонён, HUNT_REPORT не создан, 0 доставок». P2 advisory (вводит в заблуждение, данных не портит; путь REJECT не покрыт `m11-demo`).

### P2-4 (Axis 1 — Correctness/устойчивость очереди): ошибка одного timeline навсегда блокирует решения по M10-карточкам

- **Где:** `apps/analyst-web/src/pages/HuntReviewQueuePage.tsx:47-49, 341-342` — `harnessReady = harnessRunsQuery.status !== "pending" && runIds.every((runId) => timelines.has(runId))`; `busy={busy || (!binding && !harnessReady)}`. У `useHarnessTimelines` `retry: false` (`hooks.ts:113`), а `timelines` заполняется только успешными ответами.
- **Сценарий:** любой один `GET …/timeline` завершился ошибкой (404 удалённого run'а, 500, обрыв) → `harnessReady === false` навсегда до перезагрузки страницы → в H1-вкладке **все** обычные M10-карточки (`binding === null`) показывают «Сохранение…» и имеют `disabled` кнопки; решения ревьюера заблокированы без объяснения. В норме (все timeline загрузились) не проявляется; E2E это не покрывает.
- **Конкретный фикс:** не связывать M10-решения с ошибкой harness-загрузки: различать pending и error (например, `harnessReady` считать true, если `harnessRunsQuery.status !== "pending"` и каждый run либо в `timelines`, либо его запрос завершился ошибкой; серверный M10-роут и так запрещает harness-гипотезы), либо отдавать из `useHarnessTimelines` статусы запросов. P2 advisory.

---

## 3. P3 — advisory

- **P3-1 (Performance, веер инвалидаций):** `hooks.ts:59-76` + `HuntReviewQueuePage.tsx:37-40` — после каждого H1/H2/H3-решения перезапрашиваются timeline **всех** run'ов тенанта (до 50 по `limit=50`, тяжёлые тела артефактов); в `g2rev-1\network.log` оба run'а перезапрашиваются после каждого решения. Плюс `useDecideHarnessH1` (`hooks.ts:232-236`) дублирует инвалидацию `["hunt-hypothesis", …]`, уже сделанную в `invalidateHarness` (`hooks.ts:73-75`). Фикс: инвалидировать timeline конкретного `variables.runId`, дубль удалить.
- **P3-2 (Stale S0-пины):** `apps/analyst-web/src/pages/HuntRunPage.tsx:172-179` берёт `runContextQuery.data ?? fetch…`, а `invalidateHarness` (`hooks.ts:59-76`) не инвалидирует `harness-report-context`. Если одобренный профиль/инвентарь изменился при открытой странице, S0-advance отправит устаревшие пины и получит 409 (`PROFILE_DIGEST_MISMATCH`/`RELEVANCE_MISMATCH`, fail-closed, данные целы), но пользователь увидит «Ошибка: Conflict». Фикс: на S0-advance всегда брать свежий draft (`fetchReportRunContext`) или инвалидировать `reportContext`.
- **P3-3 (Generic-тексты ошибок):** `router.py:303-306` бросает `ConflictError(detail)`, но `message` в конверте — класс-дефолт `errors.py:61-70,121-125` → API и UI показывают **`Ошибка: Conflict`** (подтверждено пробой: 409 без approved profile/inventory, `message="Conflict"`); self-review 403 в H3 показывает **`Ошибка: Forbidden`** (подтверждено live-пробой), хотя подсказка над формой говорит про self-review. Фикс: для 409 передавать `message=` (как `release.py:102`), для self-review 403 маппить статус/код в панели на понятный текст, не раскрывая деталей на сервере.
- **P3-4 (Role-гейтинг мутаций в UI):** `HuntRunPage.tsx:221-225, 374-391, 483-491` — кнопки «Запустить run», «Следующий этап», «Отменить run» и форма S6 не отключены для не-ANALYST (REVIEWER видит активные контролы и получает 403 `Forbidden`), тогда как H1/H2/H3 корректно отключаются по `roles`. Фикс: `roles.includes("ANALYST")` + подсказка, по аналогии с H2/H3.
- **P3-5 (OpenAPI неполон по ошибкам):** `router.py:267-270` использует `ERROR_RESPONSES` (`router.py:105-110`: 401/404/500/503); в `contracts/analyst/openapi.json` новый path документирует только `200,401,404,422,500,503`, хотя реально возвращает 403 и 409 (моя проба). Фикс: добавить 403/409 `ErrorEnvelope` (как `harness_routes.py:58-66`), перегенерировать контракт/client — аддитивно.
- **P3-6 (дублирование логики S0):** `router.py:307-345` повторяет расчёт relevance/факторов/`triggerDigest` из `orchestrator.py:644-673` (`_factor_codes` — `orchestrator.py:154-157`). Сегодня совпадение доказано тестом `test_db_report_run_context_draft_matches_s0_pins_and_is_tenant_scoped`, но при любом изменении G0-входа draft разойдётся и все новые run'ы будут падать на G0. Фикс: общий builder для draft и G0-проверки.
- **P3-7 (гигиена/мелочи):** `backend/tests/test_m11_s3_s4_h1.py:3165-3166` — одна пустая строка перед `@db` (стиль; ruff default E3 не ловит); `HuntRunPage.tsx:81-85` делает `GET report-run-context` для выбранного run'а даже когда он не на S0 (completed/cancelled), хотя данные нужны только S0-панели; `HuntRunPage.tsx:489` передаёт `cardBinding={null}` — проп всегда null; бандл `dist/assets/index-BEGUGlzh.js` 508.47 kB (gzip 141.36) с предупреждением >500 kB (с базой не сравнивал; по отчётам Engineer/Verifier предупреждение предсуществовало).

---

## 4. Закрытие advisory H-07 (P3-5, P3-6)

- **H-07 P3-5 — ЗАКРЫТО:** `backend/app/modules/products/release.py:101-102` отклоняет `product_type != "ANALYSIS_BRIEF" or hypothesis_id is None` → `ConflictError(message="NOT_APPROVED")` **до** `session.get(Hypothesis, …)`; тест `backend/tests/test_m11_report_memory.py:1258-1333` (проверка `warnings` — `:1311-1328`) ловит `warnings` и проверяет отсутствие `SAWarning` + `GET …/exports` 200 `[]`. Мой прогон `pytest` (включая `test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500`) — PASS.
- **H-07 P3-6 — ЗАКРЫТО:** `backend/tests/test_m11_report_memory.py:1119-1149, 1212-1232` читает `HARNESS_ACCESS_DENIED`/`MEMORY_REVISION_SCOPE` под runtime-ролью с `apply_identity_scope`: tenant A видит 2 строки с `actor_id=REVIEWER_A`, `customer_id=CUSTOMER_A`, `object_id=correlation_id=run_id`, `attempted_customer_id IS NULL`; tenant B — `[]`. Мой прогон — PASS.

---

## 5. Собственные пробы Reviewer

### 5.1. Статика/контракты/заморозка (все на `779ce50`)

| Проверка | Exit | Результат |
| --- | --- | --- |
| `pnpm --dir apps/analyst-web lint` | **0** | eslint clean |
| `pnpm --dir apps/analyst-web test` | **0** | Test Files 19 passed (19), Tests 90 passed (90) |
| `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; JS 508.47 kB (gzip 141.36), CSS 30.34 kB; warning >500 kB |
| `uv run --project backend python backend/export_openapi.py` + `pnpm generate:api` | **0/0** | SHA-256 до=после: `openapi.json` `2D360B0D…1085BC12`, `generated.ts` `6591E0CB…72ED310A`; `git diff --exit-code -- generated.ts openapi.json` → **0** |
| OpenAPI diff `786a689→779ce50` (свой скрипт) | — | **ADDITIVE**: `paths_added=[/api/analyst/v1/customers/{customer_id}/harness/report-run-context]`, `paths_removed=[]`, `paths_changed=[]`; `schemas_added=[RelevanceAssessment, RunContextDraft, RunContextTrigger, Scope]`, `schemas_removed=[]`, `schemas_changed=[]`; `generated.ts` +173/−0, `openapi.json` +274/−0 |
| `uv run --directory backend ruff check .` / `mypy app` / `lint-imports` | **0/0/0** | `All checks passed!` / `Success: no issues found in 193 source files` / `Contracts: 2 kept, 0 broken.` |
| `git diff --check 786a689..779ce50`; замороженные файлы (`0043`–`0046`, `cloud_model_adapter.py`, `vault_writer.py`, `modules/agents`, `hunting/contracts.py`, `memory/contracts.py`, `harness/contracts.py`) | **0/0** | diff пуст |
| `rg` по новому UI (`features/harness`, `HuntRunPage.tsx`, `HuntReviewQueuePage.tsx`, `HuntReviewDetail.tsx`): `qradar|run in qradar|dangerouslySetInnerHTML|innerHTML|eval(|new Function|WebSocket|XMLHttpRequest|fetch(|axios|execute_query|run_query|siem.` | **1 (0 matches)** | 0 совпадений; `console.|TODO|FIXME|HACK|debugger` — 0 |
| `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **2** | **Не перезапускалось по существу:** «No denylist configured. Set DENYLIST_TERMS, DENYLIST_FILE or create .denylist-terms» — приватные термины в сессии/worktree отсутствуют (как и в H-07). Остаётся на подтверждении Verifier/CI (у Verifier — `0 hits`). Мои `rg`/canary-пробы ниже — замена только для известных маркеров. |

### 5.2. Точечный pytest (disposable `cyberjab_test @ 0046`, runtime/migrator раздельно)

`uv run --directory backend pytest -q tests/test_m11_report_memory.py tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_m11_s0_s2.py tests/test_m11_core.py tests/test_0045_harness_schema.py tests/test_0046_hunt_report_product.py tests/test_review_and_products.py tests/test_m5a_export.py tests/test_openapi_contract.py` → **exit 0, `172 passed, 1 warning in 90.28s`** (H-03…H-07, 0045, 0046, legacy products/export, OpenAPI contract; лог `pytest-targeted.log`).

### 5.3. Backend-проба S0 context draft (временный `tests/test_zz_review_h08_probe.py`, после прогона удалён; лог `probe-backend.log`)

`pytest -q -s` → **exit 0, `1 passed`**.

| # | Проба | Результат |
| --- | --- | --- |
| B-1 | 200 для ANALYST, REVIEWER, ANALYST+REVIEWER; повтор под `socket_guard()` | 200/200/200; повтор байт-в-байт тот же JSON; **0 сетевых сокетов**; ключи ответа: `trigger, reportId, reportRevisionId, reportDigest, profileRevisionId, profileDigest, inventoryRevisionId, inventoryDigest, relevance, scope, stageSetVersion` (ни текста отчёта, ни контента профиля) |
| B-2 | Без побочных записей | counts до/после OK-вызовов идентичны: `runs=0, artifacts=0, run_events=0, gate_results=0, audit_events=110, hunt_hypotheses=0, deliveries=0, memory=0`; `products=11` (baseline) не изменилось |
| B-3 | Матрица доступа | ANALYST 200, REVIEWER 200, ANALYST+REVIEWER 200; чужой REVIEWER/ANALYST → **404**; свой tenant + чужой report → 404; чужой tenant + report A → 404; несуществующий report → 404; без auth → **401**; malformed path/query → **422**; пользователь с доступом к tenant, без роли → **403** |
| B-4 | Denial-аудит | существующий `GET …/harness/runs` (ANALYST_B) → 404 + **1** `HARNESS_ACCESS_DENIED` (`TENANT_SCOPE`); новый `GET …/report-run-context` (ANALYST_B) → 404 + **0**; roleless 403 → **0** (см. P2-2) |
| B-5 | Нет approved profile / inventory | **409 `CONFLICT`**, тело без записей; `message="Conflict"` (см. P3-3); harness/products/memory счётчики не изменились |

### 5.4. Живые UI-пробы Playwright (временный `e2e/zz-review-h08.spec.ts`, после прогона удалён; лог `probe-ui.log`, артефакты `probe-ui\`)

Синтетические 4 отчёта (canary PII/секрет в summary), собственные профиль/инвентарь/field catalog; run доводится API-вызовами ANALYST/REVIEWER до H3, решение H3 — через реальный UI. `pytest`-независимый prepare перед прогоном. Итог: **exit 0, `3 passed (20.6s)`**.

| # | Проба | Результат |
| --- | --- | --- |
| U-1 | H3 ACCEPT **без** memoryRevisionId через `/run?run=…` (REVIEWER) | `harness-h3-result`: «H3 ACCEPT», «MEMORY_CANDIDATE_DEFERRED», «HUNT_REPORT DRAFT создан», «0 доставок»; run `COMPLETED/DONE`; SQL: `HUNT_REPORT=1 | deliveries=0 | memory=0 | H3 ACCEPT MEMORY_CANDIDATE_DEFERRED=1 | SELF_REVIEW=0`; canary/`Run in QRadar`/`vault://` в DOM отсутствуют |
| U-2 | 360px на `/run?run=…` (с H3-панелью/draft) и `/hunt-reviews` | `{"doc":360,"body":360,"client":360}` на обеих; canary/`Run in QRadar` отсутствуют |
| U-3 | Self-review: H3 ACCEPT с `memoryRevisionId` ревизии, автор которой — REVIEWER | баннер `error-banner`: **«Ошибка: Forbidden»**; `harness-h3-result` = 0, `hunt-review-notice` = 0, в тексте нет «memory.accept»/«H3 ACCEPT ·»; run остался `WAITING_HUMAN/H3`, форма на месте; SQL: `H3 gates=0 | memory=0 | HUNT_REPORT(run)=0 | HARNESS_SELF_REVIEW_DENIED=1` |
| U-4 | H3 REJECT через вкладку H3 очереди `/hunt-reviews` | notice: «H3 REJECT: HUNT_REPORT DRAFT · memory.accept 0 · 0 доставок.»; на `/run?run=…`: «Решение H3: REJECTED. Продукт HUNT_REPORT остаётся DRAFT, 0 доставок.»; SQL: `HUNT_REPORT(run)=0 | memory=0 | H3 REJECT HUMAN_REJECTED=1 | report artifact REJECTED=1` (см. P2-3) |

### 5.5. Собственные прогоны G2 (`m10-demo + m10-hunt-ui + m11-demo`), 3 итерации

Перед каждой: `node scripts/m3-e2e-prepare.mjs` → exit 0; `M1_ARTIFACTS_DIR` — вне worktree; `pnpm --dir apps/analyst-web exec playwright test e2e/m10-demo.spec.ts e2e/m10-hunt-ui.spec.ts e2e/m11-demo.spec.ts --reporter=line`:

| Итерация | Exit | Playwright | `summary.json` (m11-demo) |
| --- | --- | --- | --- |
| 1 | **0** | 10 passed (1.1m) | `verdict=PASS`, `steps=40`, `gate_failures=0`, `unexpected_errors=0`, `network={total:276, failed:0, 4xx:0, 5xx:0}` |
| 2 | **0** | 10 passed (1.2m) | `verdict=PASS`, `steps=40`, `gate_failures=0`, `unexpected=0`, `network={total:272, failed:0, 4xx:0, 5xx:0}` |
| 3 | **0** | 10 passed (1.2m) | `verdict=PASS`, `steps=40`, `gate_failures=0`, `unexpected=0`, `network={total:276, failed:0, 4xx:0, 5xx:0}` |

`commit_sha=779ce50`, `branch=m11-08-ui`, `working_tree_dirty=true` (в момент прогонов в worktree лежали мои временные пробники; перед финальным prepare удалены, дерево чистое). Флейк O-1 в моих 3 прогонах не воспроизвёлся (см. P2-1).

**Не перезапускалось Reviewer'ом:** полный `scripts/test.ps1 -DbTests -E2E` (Verifier READY на `779ce50`: exit 0, 801.8s), полный pytest 1308, SQL-пробы `0027–0046`, remote CI, живые SIEM/LLM/Vault/PII, denylist по приватным терминам.

---

## 6. `/interrogate` — вопросы к дельте

1. **Что если у клиента нет approved profile/inventory?** `GET report-run-context` → 409 до любых записей; UI показывает «Ошибка: Conflict» (P3-3). G0 и create_run по-прежнему требуют approved-ревизии; обхода нет.
2. **Что если подменить `report_id` на чужой/несуществующий?** 404 без данных (функция `authorized_latest_report` + `[customer_id]` + RLS-scope); чужой tenant в пути → 404 до чтения (`require_tenant`); ответ не содержит ни текста отчёта, ни контента профиля — только id/digest/факторы.
3. **Что если у пользователя нет роли ANALYST/REVIEWER?** 403; записи не создаются; но denial-аудит не пишется (P2-2) — рекомендуется закрыть.
4. **Что если draft-эндпоинт вызвать 10x/параллельно?** Чистое чтение: 0 записей в БД (счётчики до/после совпали), сеть не используется, ответ детерминирован и идемпотентен; `approved_revision` — 6 SELECT'ов на вызов, для on-demand preflight приемлемо.
5. **Что если G0 пересчитает relevance иначе, чем draft?** G0-authority сверяет outcome/ruleVersion/factors и digest'ы (`orchestrator.py:617-668`); расхождение → 409, run не двигается (fail-closed). Сегодня draft совпадает с G0 (тест `test_db_report_run_context_draft…` + живой S0→S1 `G0 PASS` в 3 прогонах G2 и UI-пробе); риск дрейфа — P3-6.
6. **Что если `page.goto` отменит in-flight запрос?** Продукт не страдает; evidence-gate нового `m11-demo` падает в `afterAll` (P2-1) при ~1/8 совместных прогонов — нужен фикс из P2-1.
7. **Что если timeline одного run'а не загрузился?** Все M10-решения в H1-вкладке блокируются навсегда до перезагрузки (P2-4); серверная защита M10-роута при этом не ослаблена.
8. **Что после H3 REJECT?** Backend корректен: run `COMPLETED/DONE`, `H3 REJECT/HUMAN_REJECTED`, артефакт `REJECTED`, 0 продуктов/памяти/доставок; UI-тексты врут про «HUNT_REPORT DRAFT»/«memory.accept 0» (P2-3).
9. **Что при self-review в H3?** 403 `HARNESS_SELF_REVIEW_DENIED` + 1 аудит, записей 0, run не двигается; UI показывает баннер «Ошибка: Forbidden», результата/успеха нет (U-3). Текст не объясняет причину (P3-3).
10. **10x нагрузка/ресурсы?** Выборка run'ов ограничена `limit=50`; каждый H1/H2/H3-решение перезапрашивает runs + timeline всех run'ов (P2-1/P3-1 — квадратичный по числу run'ов fan-out тяжёлых ответов); `fetchReportRunContext` не кэшируется на сервере, но дёшев; новых таблиц/фоновых задач/сетевых вызовов нет.
11. **Backwards compatibility?** Контракты additive (0 removed/changed), `generated.ts` byte-stable, миграций нет, замороженные файлы без diff; M10-регресс `m10-demo`/`m10-hunt-ui` зелёный в 3/3 моих G2; legacy-экспорт `HUNT_REPORT` теперь 409 `NOT_APPROVED` без SAWarning (P3-5 H-07 закрыт).
12. **Утечки/инъекции?** React-текст без `dangerouslySetInnerHTML`/`innerHTML`; event payload фильтруется allowlist-ключами и regex (`mappers.ts:274-306`); `artifactSummary` — только allowlist-поля; canary PII/секрет/`vault://`/«Run in QRadar» отсутствуют в DOM в E2E и обеих UI-пробах; `report-run-context` не отдаёт контент отчёта.

---

## 7. Итог и ограничения

- **ВЕРДИКТ: PASS.** P0 = 0, P1 = 0. Четыре P2 advisory: P2-1 (флейк evidence-gate O-1 из нового кода H-08: веер инвалидаций timeline + abort при `goto`; НЕ P1 — продукт корректен, 7/8 прогонов зелёные; минимальный фикс `waitForLoadState("networkidle")` перед `goto` + сузить инвалидацию), P2-2 (нет denial-аудита на новом `report-run-context`), P2-3 (неверные тексты UI на H3 REJECT), P2-4 (ошибка одного timeline блокирует M10-решения). Семь P3: P3-1…P3-7. H-07 P3-5 и P3-6 закрыты и подтверждены. Advisory не блокируют merge H-08; P2-1/P2-2/P2-3 рекомендуется закрыть отдельным коротким коммитом (тест/аудит/текст) до merge.
- **Код не изменялся Reviewer'ом**; в ветку `m11-08-ui` добавлен только `docs/evidence/M11-H-08-review.md` docs-коммитом поверх `779ce50`. `main = b52a1cc`, `m11-integration = 786a689` не тронуты; push/merge/deploy не выполнялись.
- **Ограничения:** полный гейт `scripts/test.ps1 -DbTests -E2E`, полный pytest 1308, SQL-пробы 0027–0046 и denylist по приватным терминам Reviewer'ом не перезапускались (см. §5.1, §5.5); remote CI и живые SIEM/LLM/Vault/PII не запускались; бандл с базой не сравнивался.
