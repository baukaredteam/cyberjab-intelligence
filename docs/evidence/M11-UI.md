# M11 H-08 — UI: Run, форма итогов охоты, очередь H1–H3, черновик отчёта

- **Ветка:** `m11-08-ui`; база `786a689` (`m11-integration`, после merge H-07).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08`.
- **Коммиты:**
  - `7e254f9` — `test(M11-H-08): add RED E2E demo for Run, outcome and report` (RED).
  - `307a874` — `feat(M11-H-08): add Run sheet, outcome form, H1-H3 review UI and S0 pins` (GREEN).
  - этот файл — `docs(M11-H-08): add UI evidence`.
- `main` (`b52a1cc`) и `m11-integration` (`786a689`) не тронуты; push/merge не выполнялись.

## RED → GREEN

- **RED:** `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts` на `7e254f9` → **exit 1**: `getByTestId('hunt-run-page')` не найден (страница `/run` отсутствовала). Лог: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m11-08-red.log`.
- **GREEN:** реализация + регенерация `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts`; итоговый прогон на `307a874` → **exit 0**, `2 passed (29.0s)`.

## Что реализовано

- **Run:** новый лист `/run` (`HuntRunPage.tsx`, `features/harness/*`):
  - запуск run по выбранному MATCH-отчёту с серверными S0-пинами (аддитивный `GET /customers/{customer_id}/harness/report-run-context`; G0 повторно проверяет авторитетность);

  - список run'ов, таймлайн S0–S7 / G0–G5 / H1–H3, immutable-артефакты с id/digest, append-only события с allowlisted-полями;
  - кнопки запуска, advance и отмены; `idempotency_key` фиксируется, повторный запуск того же отчёта возвращает существующий run;
  - явные подписи: «аналитическая гипотеза» (`analysis.hypotheses`) vs «хант-гипотеза» (`hunting.hunt_hypotheses`), статус `ACCEPTED` — «Принята к охоте».
- **S6 outcome:** форма ручного ввода ANALYST: выполненные запросы, окно ISO 8601 с TZ, что реально запрошено, покрытие, hits с диспозициями (`TP/FP/BENIGN/UNDETERMINED`, untriaged → `UNDETERMINED`), exclusions, notes, 4 MVP typed outcomes. AQL можно только скопировать кнопкой «Копировать AQL»; кнопки/надписи исполнения в SIEM отсутствуют. Вердикт и эскалация вычисляются сервером; блок эскалации и `SUSPICIOUS_SECURITY_EVENT` отображаются первыми.
- **Очередь ревью:** `HuntReviewQueuePage.tsx` получил вкладки H1/H2/H3 и общие панели из `features/harness/*`:
  - H1 harness-карточек сопоставляются с `HUNT_HYPOTHESIS_CARD_VIEW` и решаются через `POST .../h1/decisions`; поддержаны ACCEPT / REJECT / REQUEST_CHANGES (с обязательной заметкой), показ автора и текущего ревьюера, объяснение self-review (403 показывается как ошибка, не успех), обновление состояния после решения;
  - H2 — `POST .../h2/decisions`; H3 — `POST .../h3/decisions`; M10-контракт `HuntHypothesisCard` не менялся.
- **Черновик отчёта S7:** `HarnessReportDraftPanel.tsx` показывает тезисы с `artifactRef` (id + digest), дисклеймер, `MemoryCandidate[]`, метки «Черновик · 0 доставок» и «Память — только после ручного H3», форму H3 (ACCEPT/REJECT, заметка ≤500, опциональный ручной `memoryRevisionId`) и `MEMORY_CANDIDATE_DEFERRED` при отсутствии ревизии.
- **DOM/PII:** в DOM выводятся только allowlisted метаданные, id, digest'ы, счётчики и тексты, предусмотренные контрактами; сырые логи, ключи, токены и PII не рендерятся. Проверка canary в E2E: `CANARY_M11_PII_*`, `CANARY_M11_SECRET_*`, `vault://`, `Run in QRadar` — 0 вхождений.
- **360px:** Run и очередь ревью без горизонтального скролла; замеры в E2E: `doc=360, body=360, client=360` на обеих страницах.
- **Advisory H-07:**
  - **P3-5:** `release.create_export` отклоняет `HUNT_REPORT` (`product_type != "ANALYSIS_BRIEF"` / `hypothesis_id is None`) до `session.get(Hypothesis, None)` → 409 `NOT_APPROVED`, без `SAWarning`; тест добавляет проверку `warnings` и `GET .../exports` = 200 `[]`.
  - **P3-6:** тест denial-аудита проверяет через runtime-роль под RLS: tenant A видит 2 строки `HARNESS_ACCESS_DENIED` / `MEMORY_REVISION_SCOPE` с `actor_id=REVIEWER_A`, `customer_id=CUSTOMER_A`, `object_id=run_id`, `correlation_id=run_id`, `attempted_customer_id IS NULL`; tenant B — 0 строк.

## Демо §5.1 — матрица E2E

Сценарий: `apps/analyst-web/e2e/m11-demo.spec.ts` (синтетические tenant/отчёт/профиль/инвентарь; живой стек `startAll`, disposable `cyberjab_test`). Итог: **`2 passed (29.0s)`**, evidence summary `PASS`: 13/13 шагов, unexpected errors 0, network failed/4xx/5xx = 0/0/0.

| Шаг §5.1 | Проверка в E2E | Итог |
|---|---|---|
| 1. Запуск run по отчёту | UI `/run`, выбор отчёта, «Запустить run», S0-пины, `idempotency_key` | PASS |
| 2. S0–S4 | UI advance: G0–G4, `INTEL_BRIEF`, 2 гипотезы, `HUNT_PLAN`, `QUERY_DRAFT`; таймлайн 7 артефактов | PASS |
| 3. H1 | `/hunt-reviews`: REVIEWER ≠ author, ACCEPT одной карточки и REJECT другой с заметкой; «Принята к охоте» | PASS |
| 4. Ручная охота | ANALYST копирует AQL, вводит hits/диспозиции, окно/покрытие/typed outcomes формой | PASS |
| 5. S6 | `SUPPORTED`, `TP=1`, `UNDETERMINED=1`, эскалация первой строкой, `SUSPICIOUS_SECURITY_EVENT` первым | PASS |
| 6. H2 | вкладка H2 очереди: REVIEWER ≠ автор, ACCEPT | PASS |
| 7. S7 | ANALYST advance S7: `HuntReportDraft` с artifactRefs, дисклеймер, `MemoryCandidate[]` (2) | PASS |
| 8. H3 | REVIEWER публикует с ручной `memoryRevisionId`: `memory.accept` (2 записи), `HUNT_REPORT` DRAFT, 0 доставок; повторный запуск — без дублей; чужой tenant — 404 | PASS |
| 9. Отмена | второй отчёт: запуск и отмена run из UI → `CANCELLED` | PASS |
| 10. 360px | Run и очередь ревью: `scrollWidth <= clientWidth` на 360px | PASS |

SQL-срезы E2E (артефакты запуска `test-results/2026-12-24T04-38-07-821Z/sql/`):
`m11-demo-final.txt` → `1 | 1 | 1 | 0 | 0 | 2 | 1 | 1 | 0` (demo run=1, cancelled=1, HUNT_REPORT=1, deliveries=0, exports=0, memory=2, H1 ACCEPT=1, H1 REJECT=1, неверных гейтов=0);
`m11-demo-gates.txt` → `1 | 1 | 1 | 1 | 1` (G5 ESCALATE, H3 ACCEPT/HUNT_PUBLISHED, report artifact=1, candidate artifact=1, match=1).

## Гейты (exit codes)

| Команда | Exit | Результат |
|---|---|---|
| `pnpm --dir apps/analyst-web generate:api` | 0 | `generated.ts` перегенерирован; SHA-256 до/после совпал |
| `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | 0 | diff 0 (byte-stable) |
| `uv run --directory backend python export_openapi.py` (повторно) | 0 | `openapi.json` SHA-256 до/после совпал |
| `pnpm --dir apps/analyst-web lint` | 0 | eslint clean |
| `pnpm --dir apps/analyst-web test` | 0 | `19` файлов, `90 passed` |
| `pnpm --dir apps/analyst-web build` | 0 | `tsc --noEmit && vite build` |
| `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts` | 0 | `2 passed (29.0s)`; summary `PASS` |
| `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` (`DENYLIST_FILE`) | 0 | `0 hits` (5 terms, 6 files) |
| `node scripts/denylist-scan.mjs --require-all` по новым/изменённым коду, контрактам, тестам и этому evidence (`DENYLIST_FILE`) | 0 | `0 hits` (5 terms) |
| `uv run --directory backend pytest -q tests/test_m11_report_memory.py tests/test_m11_outcome.py tests/test_m11_s3_s4_h1.py tests/test_openapi_contract.py` (TEST_DATABASE_URL/…_MIGRATOR) | 0 | `76 passed, 1 warning in 41.70s` |
| `uv run --directory backend ruff check .` | 0 | `All checks passed!` |
| `uv run --directory backend mypy app` | 0 | `Success: no issues found in 193 source files` |
| `uv run --directory backend lint-imports` | 0 | `Contracts: 2 kept, 0 broken.` |
| `pnpm --dir apps/analyst-web exec playwright test e2e/m10-demo.spec.ts` (регресс M10) | 0 | `3 passed (21.3s)` |
| `rg -n -i 'qradar|requests|httpx|urllib|socket|run_query|execute_query|run in qradar' apps/analyst-web/src/features/harness apps/analyst-web/src/pages/HuntRunPage.tsx` | 1 (0 совпадений) | новых SIEM/сетевых вызовов и `qradar` в новых UI-файлах нет |
| `rg -n 'fetch\(|XMLHttpRequest|axios|WebSocket|siem\.execute' apps/analyst-web/src/features/harness apps/analyst-web/src/pages/HuntRunPage.tsx` | 1 (0 совпадений) | сетевых/SIEM-вызовов в UI нет; HTTP идёт через общий `api/client` |
| `git diff --exit-code 786a689..307a874 -- backend/alembic/versions/0043_agent_control.py … 0046_hunt_report_product.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents backend/app/modules/harness/contracts.py backend/app/modules/memory/contracts.py` | 0 | замороженные файлы без diff |
| `node scripts/m3-e2e-prepare.mjs` (финально) | 0 | `0046 (head)`; `harness.runs=0`, `HUNT_REPORT=0`, `memory.records=0` |

OpenAPI additive: E2E-ассерт `removed=0` (список удалённых путей пуст; `contracts/openapi-removed.txt` = `0`). Добавлен только `GET /api/analyst/v1/customers/{customer_id}/harness/report-run-context` и схема `RunContextDraft`.

## Инварианты

- Новых миграций нет; head `0046`; `0043`–`0046` заморожены (diff 0).
- `cloud_model_adapter.py`, `vault_writer.py`, `agents/*`, `HuntHypothesisCard` (M10-контракт), `memory.*` CHECK/ENTITY_TYPES/LINK_TYPES — без diff.
- Сетевых/SIEM-вызовов нет; `EXTERNAL_EXECUTE=DENY`; роли только `ANALYST`/`REVIEWER`.
- `main` и `m11-integration` не тронуты; push/merge/deploy не выполнялись.
- Дисклеймер и `HuntReportDraft.status='DRAFT'` сохранены; доставок 0.

## Изменённые файлы (GREEN)

- Backend: `backend/app/interfaces/analyst_api/router.py` (аддитивный контекст S0), `backend/app/modules/products/release.py` (P3-5), `backend/tests/test_m11_report_memory.py`, `backend/tests/test_m11_s3_s4_h1.py`.
- Контракты: `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`.
- UI: `apps/analyst-web/src/App.tsx`, `App.test.tsx`, `pages/HuntRunPage.tsx`, `pages/HuntReviewQueuePage.tsx`, `features/hunt-hypotheses/HuntReviewDetail.tsx` (+ test), `features/harness/{api,hooks,labels,mappers,harness.css,HarnessTimeline,HarnessOutcomeForm,HarnessOutcomeResult,HarnessH2Panel,HarnessH3Result,HarnessReportDraftPanel,HarnessReviewPanels}.tsx`, `features/harness/harness.test.tsx`.
- E2E: `apps/analyst-web/e2e/m11-demo.spec.ts`.
- Evidence: `docs/evidence/M11-UI.md`.

## Не выполнялось / ограничения

- Полный `scripts/test.ps1 -DbTests -E2E` не запускался (по тикету — зона Verifier); как запас прочности прогнан M10 demo-регресс (`3 passed`).
- Remote CI, push, merge и deploy не выполнялись (нужен отдельный письменный GO).
- Живые SIEM/LLM/Vault/реальные данные не использовались; все данные синтетические (P-4).
