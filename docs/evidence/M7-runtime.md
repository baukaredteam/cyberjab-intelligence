# M7-D — контракты, UI и evidence (M7 join, head 0039)

- Тикет: **M7-D** (`M7-tickets.md` §5; join M7-A/B/C, additively), затем **M7-D hardening** по отчётам Reviewer `4b8dd478` и Verifier `0b588886`.
- Integration base: `m7-ab-integration` = `73735a36f16581583427871fb560697c5ceed0cb`.
- Hardening base: `m7-d-contract-evidence` = `fe88ff15554f54dac14d313f2bb4bbf049ada0b6` (включает unslop); от него создан `m7-d-hardening`.
- Parent chain: `main` = `4ae7cc6b425963e31aa8b7eb82339ee2d5229bb9` — **не изменён**; PR не открывался, push в `main` не выполнялся.
- Ветка: `m7-d-hardening`; worktree `C:\Users\b.tole\.openmausbot\task-workspaces\f16bafc7-e02c-4127-a28a-b085d17583c5\f6baa646-b460-4dfb-9718-4605e4b78779\cyberjab-m7d-hardening`.
- Migration head: **0039** (`0034 -> 0035 -> 0036 -> 0037 -> 0038 -> 0039`, одна голова). 0039 добавляет только `CHECK` на `intel.feed_items.raw` и три id-scoped проекции onboarding; 0035/0036 не редактировались.
- Hardening diff от `fe88ff1`: **34 files, +1047 / −231** (последний коммит ветки `m7-d-hardening`; SHA — в отчёте Chief of Staff).
- Дата: 2026-12-09, America/Los_Angeles (UTC-08:00). Hardening — отдельный проход после M7-D.
- Окружение: Windows, PostgreSQL 18 (running), Python 3.12.13 (`.venv` из `uv.lock`), uv 0.11.26, Node `v22.23.1`, pnpm `12.26.0`, Playwright Chromium, Windows PowerShell 5.1 для гейта.
- БД: disposable `cyberjab_test` (роли `cyberjab_migrator` / `cyberjab_app`), пересобрана: reset → `downgrade base` (явные waiver'ы) → `upgrade 0039` → seed → fixtures → relevance.
- **Verdict: M7-D hardening локально завершён и зелёный — GO на ревью.** Merge/PR/push = **NO-GO** до зелёного CI на head SHA и отдельного письменного GO владельца. CI run URL — pending за Chief of Staff (см. §8).

## 1. Что выполнено в join

1. **Регистрация роутеров.** `backend/app/interfaces/analyst_api/router.py`: `feed_routes`, `onboarding_routes`, `agent_routes` подключены через `include_router` под единственным префиксом `/api/analyst/v1`. Роутеры несут абсолютные customer-пути без своего префикса, поэтому двойного префикса нет; `main.py` не менялся.
2. **Аддитивный контракт.** `contracts/analyst/openapi.json` перегенерирован `backend/export_openapi.py`; `apps/analyst-web/src/api/generated.ts` — через `pnpm generate:api`. Operator-контракт и `operator_main.py` не тронуты.
3. **UI.** `App.tsx` получил маршруты `/feed` (Feed triage), `/onboarding` (Field onboarding), `/agents` (Agent Studio, заменяет отключённый `AI Studio`); навигация — 9 пунктов, отключён только «Обзор работы». Панели: `features/feed/FeedTriagePanel.tsx`, `features/customers/FieldOnboardingPanel.tsx`, `features/agent-studio/AgentStudioPanel.tsx`, страница `pages/AgentStudioPage.tsx`.
4. **Тесты UI.** Три vitest-набора на ключевые панели + обновлённый `App.test.tsx` (маршруты, human-gate, бюджет, diff версий).
5. **E2E.** `apps/analyst-web/e2e/m7-feed-onboarding-agents.spec.ts`: MCP-конфиг → `enabled=false` → fetch через mock-порт → идемпотентный повтор → proposal → 403 аналитику → 201 ревьюеру; upload лога → suggestion → preview → approve → inventory revision + ADEF declaration (+SQL-артефакт); agent version → approve → worker с лимитами → test-run → `completed`; отдельный кейс `budget_stopped`.
6. **Head-pins 0039.** `scripts/m3-e2e-prepare.mjs` (default `EXPECTED_HEAD=0039` + GUC `app.allow_m7_{a,b,c}_drop=true`), `.github/workflows/ci.yml` (`EXPECTED_HEAD: "0039"` + три waiver-флага downgrade), `scripts/test.ps1` (пробы `0035/0036/0037`, диапазон «0027–0039»), `HEAD_REVISION="0039"` во всех `test_00xx_downgrade_guard`, `test_m6r4*`, `test_m7*`. Для 0035/0036/0037 добавлен шаг на собственную guard-ревизию перед `downgrade -1` (как в 0034), иначе с head 0039 проверялся бы не тот guard. 0039 собственного guard'а не требует: её downgrade только удаляет добавленные constraint/функции, данные не теряет.

## 2. Контракт: аддитивно, без переименований

Регенерация вскрыла коллизию имён: новый `app.modules.intel.admiralty.RatingOut` и существующий `app.modules.assessment.schemas.RatingOut` заставили FastAPI переименовать **оба** (`app__modules__…__RatingOut`), то есть выкинуть прежний `RatingOut` из контракта. Это не аддитивно. Новый DTO переименован в **`AdmiraltyRatingOut`** (только `admiralty.py` + `feed_routes.py`), старый `RatingOut` и `ClaimDetail.ratings` остались байт-в-байт. Это единственное отклонение от «только регистрация» в тикете и требует подтверждения Reviewer (§6, P2-2).

| Класс изменения | Кол-во | Деталь |
| --- | --- | --- |
| Удалённые operations | **0** | — |
| Изменённые operations | **0** | байт-равны |
| Добавленные operations | **26** | 7 feed, 7 onboarding, 12 agents |
| Удалённые схемы | **0** | — |
| Изменённые схемы | **0** | `RatingOut` / `ClaimDetail` не двигались |
| Добавленные схемы | **34** | `FeedItemOut`, `AdmiraltyProposalOut`, `AdmiraltyRatingOut`, `RatingDecisionRequest`, `FieldSuggestionOut`, `RevisionProposalRequest`, `AgentDefinitionOut`, `AgentRunOut`, `WorkerIn` и др. |

Проверено программно на паре `73735a3 → HEAD`: paths 50 → 76 (+26, −0), schemas 88 → 122 (+34, −0), изменённых paths/schemas — 0. Канонический JSON-diff: **0 удалённых строк**, +5695. Текстовый `git diff` показывает удаления только из-за выравнивания повторяющихся строк (артефакт Myers), семантически их нет.

`generate:api` байт-стабилен: повторный прогон + `git diff --exit-code generated.ts` = **0**; SHA-256 `generated.ts` = `2B28229415DBB6172D9CB27CEB9437C5A98359433AC73B9B472CE52051E77F0C`.

Operator surface: `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json backend/alembic/versions/0034_environment_hypothesis_generation.py` = **0**. Ни одного `/api/operator` пути и ни одного operator-only поля (`dedupe_key`, `adapter_key`, `invoke_count`, `budget`, `usage`, `spend`, `raw_error`) в analyst-контракте и M7 DTO.

## 3. Static checks и гейт (exit codes — собственные коды команд)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| 1 | `$env:EXPECTED_HEAD="0038"; node scripts\m3-e2e-prepare.mjs` | **0** | `alembic current = 0038 (head)`; 0034→0038 применены |
| 2 | `uv run --directory backend pytest -q -k "m7 or 0035 or 0036 or 0037"` (после prepare) | **0** | `121 passed, 514 deselected` |
| 3 | `uv run --directory backend pytest` | **0** | `635 passed, 1 warning` (394.72 s) |
| 4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 5 | `uv run --directory backend mypy app` | **0** | `141 source files`, no issues |
| 6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken` |
| 7 | `uv run --directory backend python export_openapi.py` → `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code generated.ts` / `openapi.json` | **0 / 0 / 0 / 0** | идемпотентно, byte-stable |
| 8 | `pnpm --dir apps/analyst-web vitest run` | **0** | `13 passed (13)`, `64 passed (64)` |
| 9 | `pnpm --dir apps/analyst-web build` | **0** | tsc + vite (dist собран) |
| 10 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` (terms из `.denylist-terms` основного чекаута) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)` |
| 11 | `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json backend/alembic/versions/0034_…py` | **0** | protected диффов нет |
| 12 | SQL-пробы `0035/0036/0037` seed→probe→cleanup через `psql -v ON_ERROR_STOP=1` (9 файлов) | **0** каждый | `ALL 0035/0036/0037 … CHECKS PASSED` |
| 13 | `apps/analyst-web`: `playwright test e2e/m7-feed-onboarding-agents.spec.ts` | **0** | `3 passed`; `summary.json`: `verdict=PASS`, console errors 0, network failures 0, http 5xx 0 |
| 14 | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` (**без редиректа**, явный `$LASTEXITCODE`) | **0** | `All requested test suites passed.`; pytest + vitest + **6 Playwright**, включая M7; SQL-пробы 0027–0037; БД пересобрана перед pytest и ещё раз перед Playwright |
| 15 | `git status --short --branch` | **0** | чисто на момент прогона гейта |

Примечание по окружению: первый worktree был создан по длинному пути (`…\cyberjab-m7-d-contract-evidence`), и Node ESM не смог разрешить пакетный `#imports` внутри vitest (`ERR_PACKAGE_IMPORT_NOT_DEFINED`, путь >280 символов). Работа перенесена в `C:\Users\b.tole\Desktop\cyberjab-m7-d`; venv/node_modules пересозданы. Это ограничение окружения, не изменение кода.

### 3.1 M7-D hardening — собственные exit codes (head 0039)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| H1 | `EXPECTED_HEAD=0039 node scripts\m3-e2e-prepare.mjs` | **0** | `alembic current = 0039 (head)`; downgrade 0039→base, upgrade до 0039, seed, fixtures, relevance |
| H2 | `uv run --directory backend pytest -q tests/test_m7a_feed.py tests/test_m7b_onboarding.py tests/test_m7c_agents.py tests/test_m7d_contract.py` | **0** | `116 passed, 1 warning` |
| H2b | `uv run --directory backend pytest -q -k "m7 or 0035 or 0036 or 0037"` | **0** | `150 passed, 514 deselected, 1 warning` |
| H3 | `uv run --directory backend pytest` (на пересобранной БД) | **0** | `664 passed, 1 warning` (399.02 s) |
| H4 | SQL-пробы `0035/0036/0037` seed→probe→cleanup через `psql -v ON_ERROR_STOP=1` | **0** каждый | `ALL 0035 FEED CHECKS PASSED`, `ALL 0036 ONBOARDING CHECKS PASSED`, `ALL 0037 AGENT CHECKS PASSED` |
| H5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| H6 | `uv run --directory backend mypy app` | **0** | `143 source files`, no issues |
| H7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken` |
| H8 | `git diff --check` | **0** | whitespace-ошибок нет |
| H9 | `git status --short --branch` | **0** | чисто после коммита |
| H10 | `git ls-remote origin refs/heads/main` | **0** | `4ae7cc6b425963e31aa8b7eb82339ee2d5229bb9` (не изменён) |
| H11 | `git diff --exit-code fe88ff1...HEAD -- 0035…0038 миграции` | **0** | 0035–0038 байт-равны, ни одна не редактировалась |
| H12 | `git diff --exit-code fe88ff1...HEAD -- main.py operator_main.py contracts/operator/openapi.json contracts/analyst/openapi.json` | **0** | public/operator контракт не менялся (новых query-параметров нет) |

## 4. AC / INV-M7

| AC | Статус | Доказательство |
| --- | --- | --- |
| **AC-01 / INV-M7-01** — 0 live calls/egress, port + mock | **PASS** | Mock-порты (`MockMcpSourcePort`, `MockFieldSuggestionPort`, `MockModelPort`); E2E `network.log` — 0 failed; provider SDK не импортируется; приёмка в `test_m7a/b/c`. |
| **AC-02 / INV-M7-02** — immutable feed_items, digest-дедуп, идемпотентный импорт | **PASS** | SQL-проба `0035_feed_probe.sql` exit 0; E2E: повторный fetch → `stored=0`, `duplicates>0`; UPDATE/DELETE запрещены триггером. |
| **AC-03 / INV-M7-03** — Admiralty 2D, source детерминирован, credibility rule+AI, финальное решение человек, ADR-009 read-only | **PASS** | `test_m7a_feed.py`; E2E: proposal (`proposedBy ∈ {rule, ai}`) → 403 аналитику → 201 ревьюеру → `feed-ratings`; ADR-009 не менялся. |
| **AC-04 / INV-M7-04** — relevance v2 и digest ключа не меняются; связь с отчётами по digest | **PARTIAL** | Relevance-таблицы/key не тронуты (0035–0039 их не меняют). Но `intel.feed_items.report_id` нигде не пишется (`feed_ingestion.fetch_source`, 445–470: INSERT без `report_id`), поэтому «связь с отчётами по digest» не реализована; `FeedItemOut.reportId` всегда `null`. Линк по digest — отдельная работа (>1 дня), в M7-D hardening не делался. |
| **AC-05 / INV-M7-05** — bounded upload, детерминированные парсеры, LLM только после redaction за портом | **PASS** | `test_m7b_onboarding.py` (лимиты размера/типа, redaction, отказ порта на нередактированный секрет); E2E upload → suggestion. |
| **AC-06 / INV-M7-06** — поля `{name,type,examples,aliases}` + PII; human approve; 0 прямых записей ИИ | **PASS** | `FieldSuggestionOut`/`SuggestedField` (extra=forbid); E2E: approve только ревьюером, автор ≠ ревьюер. |
| **AC-07 / INV-M7-07** — новая inventory-ревизия (ADR-007) + ADEF-декларация (0034), digest пересчитан; 0034 не правится | **PASS** | E2E: `inventoryRevisionId`/`declarationRevisionId` ≠ null, оба digest 64-hex; SQL: inventory_revisions/declarations/approvals > 0; `git diff 0034` = 0. |
| **AC-08 / INV-M7-08** — AgentDefinition immutable версии + Skill review-state | **PASS** | `test_m7c_agents.py`; E2E: create → `PROPOSED` v1 → approve; версия не перезаписывается. |
| **AC-09 / INV-M7-09** — Worker (триггер+очередь+лимиты) + AgentRun (digest/промпт/модель/tool calls/токены/статус) | **PASS** | E2E worker c `limits`; run: `inputDigest`, `model`, `promptVersion`, `tokens`, `toolCalls`, `status`; журнал растёт ровно на 1. |
| **AC-10 / INV-M7-10** — AgentExecutor порт, бюджеты, human gate на мутации, customer_scope | **PASS** | `InProcessAgentExecutor`/`QueueAgentExecutor` за портом; E2E: `budget_stopped` при `maxTokens=16` (0 токенов, 0 tool calls); чужой scope → 404. |
| **AC-11 / INV-M7-11** — RLS ENABLE+FORCE, definer ∩ `app.current_customer_ids()`, `extra="forbid"`, denylist 0 | **PASS** | Пробы 0035/0036/0037 exit 0; denylist 0 hits; `test_m7d_contract.py` проверяет `additionalProperties=false` у всех 34 M7-схем; E2E foreign scope → 404. |
| **AC-12 / INV-M7-12** — additive контракты/UI/evidence, operator/main diff = 0, owner gate, merge только по GO | **PARTIAL** | Локальный гейт зелёный (row 14 §3), operator/main/0034 diff = 0, контракт аддитивен. **CI run URL pending** — запускает Chief of Staff на head SHA; до него merge = NO-GO. |
| **AC-13 / INV-M7-13** — generic MCP-слой внутри продукта, threadlinqs как первый конфиг, CIMD-OAuth/токен из Vault, 0 egress по умолчанию | **PARTIAL** | Конфиг, `enabled=false`, Vault-ссылка и mock-страница есть (E2E/тесты). Но `FeedItemRef` не имеет потребителя: `agents/executor.py:28` только объявляет `read_feed_item`/`propose_hypothesis`, run не читает фид. «Агенты потребляют репорты для гипотез» не реализовано; live-коннект не выполнялся. |

## 5. Frozen holdout (состав, который повторяет Verifier)

```json
{
  "feedDigest": "sha256(0035 mock page) — stable mock items, second fetch stored=0 duplicates>0",
  "redactedLogDigests": ["sha256(UploadedFileOut.digest) — srcip/dstport/action sample"],
  "agentDefinitionVersion": 1,
  "foreignCustomerProbe": true,
  "humanDecisionCases": 3,
  "budgetStopCases": 1,
  "egressCalls": 0,
  "denylistHits": 0,
  "operatorDiff": 0,
  "mainDiff": 0,
  "generatedTsDiffAfterRegenerate": 0
}
```

## 6. P0–P3 и открытые item'ы

- **P0:** нет.
- **P1:** нет.

### 6.1 Закрыто в M7-D hardening

| ID | Было | Исправление | Тест |
| --- | --- | --- | --- |
| **P2-1** | >500 полей в парсере → pydantic `ValidationError` → **500** | `build_suggestion` отвергает >`MAX_FIELDS` с `OnboardingParseError("FIELD_LIMIT")`; `suggest_from_text` превращает `FIELD_LIMIT` и pydantic `ValidationError` в `app.core.errors.ValidationError` (422). `field_onboarding.py:575-613, 949-985` | `test_m7d_hardening.py::test_six_hundred_fields_are_a_422_not_a_500`, `::test_the_field_limit_accepts_exactly_the_bound` |
| **P2-2** | `_decisions()`/`_latest_decision` читались без блокировки; два ревьюера могли записать два решения | `app/core/locking.lock_decision()` — `pg_advisory_xact_lock(hashtextextended(...))` по `(customer, kind, object)` + повторное чтение под локом в `decide_definition` и `decide_suggestion` | `test_m7b_onboarding.py::test_two_reviewers_cannot_append_two_decisions`, `test_m7c_agents.py::test_two_reviewers_cannot_append_two_definition_decisions` (2 потока, ровно 1 решение) |
| **P2-3** | evidence врал: AC-04/AC-13 PASS без реализации | AC-04 и AC-13 переведены в **PARTIAL** с причиной (§4). Реализация линка `report_id` и потребления `FeedItemRef` — >1 дня, вынесена за срез | evidence-ревью |
| **P2-4** | OOM: чтение payload всех upload'ов, `raw` JSONB без limit, все ratings | 0039: `authorized_upload(ids, upload_id)`, `authorized_upload_meta(ids, thread_id, message_id)`, `authorized_suggestion(ids, suggestion_id)`; сервис больше не сканирует thread ради одной строки. `list_items`/`list_ratings` получили `LIMIT/OFFSET` (1..200). `field_onboarding.py:672-737, 932-946`; `feed_ingestion.py:519-531`; `admiralty.py:461` | `test_m7a_feed.py::test_feed_list_is_one_bounded_page`; все onboarding-тесты проходят через новые проекции |
| **P2-5** | `0035` `raw jsonb` без CHECK; адаптер не проверял размер страницы | 0039: `ck_intel_item_raw_size CHECK (pg_column_size(raw) <= 65536) NOT VALID`; `MockThreadlinqsFeedPort.list_since` отвергает `len(items) > limit` с `FeedAdapterUnavailableError`. 0035 не редактировался | `test_m7a_feed.py::test_feed_raw_above_64_kib_is_refused_by_the_database`, `test_m7d_hardening.py::test_adapter_refuses_a_page_wider_than_the_requested_limit` |
| **P2-6** | `validate_url` принимал loopback/link-local/private/reserved | `mcp_source/config.py`: `ipaddress` + внутренние суффиксы (`.local`, `.internal`, `.home.arpa`, `.lan`, `.corp`, `.intranet`) + integer/hex IP формы; запрещены не-`is_global` адреса, включая IPv4-mapped IPv6 | `test_m7d_hardening.py` (16 запрещённых URL, 3 публичных) |
| **P3-1** | повторный feed-source → 500 | `create_source` ловит `IntegrityError` → `ConflictError("Feed source already exists")` (409) | `test_m7a_feed.py::test_a_repeated_feed_source_is_a_409_not_a_500` |
| **P3-2** | 500 на unique/FK в propose/decide/analyze/append | единый `app/core/db_errors.integrity_error`: `23503` → 404, иначе 409; применён в `admiralty.propose_ratings`/`decide`, `field_onboarding.analyze_upload`/`append_message`, `feed_ingestion.create_source` | `test_m7d_hardening.py::test_a_unique_race_is_a_409_and_a_vanished_parent_is_a_404` + P2-2 concurrency-тесты |
| **P3-3** | ACCEPT падал 403, если автор загрузки не `CUSTOMER_STEWARD` | решение: запрещать `analyze_upload` не-стюардам сразу, со специфичным `StewardRoleRequired` (403, «Only a CUSTOMER_STEWARD…»); проверка в `decide_suggestion` оставлена как defense-in-depth | `test_m7b_onboarding.py::test_a_non_steward_cannot_propose_a_field_suggestion` |

### 6.2 Перенесено, не исправлялось

| ID | Статус | Причина |
| --- | --- | --- |
| **P3-4 … P3-12** | **OPEN, carried** | Из отчёта Reviewer `4b8dd478`; в M7-D hardening не входили и не менялись. Детали и file:line — в самом отчёте Reviewer. Следующий срез решает, какие из них блокируют V1. |

Открытые item'ы владельца (переносятся, не закрываются):

| # | Вопрос | Статус в M7-D |
| --- | --- | --- |
| 1 | threadlinqs/MCP: auth-режим, лимиты, право хранить отчёты | generic-слой готов; `enabled=false`, 0 egress; live — отдельный тикет после GO |
| 2 | Data policy на сырые логи и модель | mock + redaction; реальные логи не отправлялись |
| 3 | Выбор модели для агентов | нейтральное имя в DTO, `ModelPort` mock |
| 4 | Приоритет вех V1/V2/V3/V4 | технический порядок A→B→C→D соблюдён |
| 5 | Кто REVIEWER новых артефактов | не назначен; все проверки предполагают `author ≠ reviewer` |
| 6 | Список источников клиента | принят (12), реальные логи — за data policy |
| 7 | **GO на merge/push/deploy** | **нет**; merge/PR/push не выполнялись |
| 8 | TLP/лицензия на перепубликацию | правила владельца неизвестны; restricted TLP отбрасывается |
| 9 | pgvector / vector-RAG | anti-goal v1 |
| 10 | Внешний runner/очередь (B2), MCP/CLI runtime | non-scope; `QueueAgentExecutor` — stub |
| 11 | M6-R4/0034 в репозитории | **закрыт**: 0034 присутствует, цепочка 0034→0039 |
| 12 | Точная таблица импорта отчётов | **PARTIAL**: `intel.feed_items.report_id` существует, но не заполняется; нужен digest-линк отдельным тикетом |

## 7. Воспроизведение

```powershell
# из C:\Users\b.tole\.openmausbot\task-workspaces\f16bafc7-e02c-4127-a28a-b085d17583c5\f6baa646-b460-4dfb-9718-4605e4b78779\cyberjab-m7d-hardening
$env:TEST_DATABASE_URL_MIGRATOR="postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
$env:TEST_DATABASE_URL="postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
$env:EXPECTED_HEAD="0039"
node scripts\m3-e2e-prepare.mjs
uv run --directory backend pytest
uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports
git diff --check
git status --short --branch
git ls-remote origin refs/heads/main  # 4ae7cc6…

$env:DENYLIST_FILE="<основной чекаут>\.denylist-terms"
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json
```

## 8. No-merge / no-push

- `main` = `4ae7cc6b425963e31aa8b7eb82339ee2d5229bb9`; не изменён, PR не открыт, `git push` в `main`/ветку не выполнялся.
- Ветка `m7-d-hardening` — только локальный worktree; `git ls-remote origin refs/heads/main` = `4ae7cc6…`.
- Merge в `main` — только после зелёного CI на head SHA этой ветки и отдельного письменного GO владельца.
- 0034–0038 не редактировались на месте; новые изменения схемы — только аддитивная **0039** (`CHECK` + три SECURITY DEFINER проекции). M5/M6-таблицы и immutable-строки не тронуты.
