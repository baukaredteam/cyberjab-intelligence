# M15 — Вертикальные tracer-bullet тикеты (/to-tickets)

- **База:** `main @ b659fe1`; спецификация `M15-multiagent-grill-spec.md`; ADR `docs/adr/ADR-010-multiagent-hypothesis-generation.md` (ветка `m15-multiagent`).
- **Статус:** PROPOSED; **OQ-01 = A подтверждено владельцем (2026-12-30)**; **OQ-11…OQ-16 (второй раунд вопросов владельца) зафиксированы в `M15-multiagent-grill-spec.md` §7.1 и §16**; **GO на план P0 демо-критического пути (2026-12-31)** — добавлены подтикеты §2A и scope amendments §6, см. `M15-multiagent-grill-spec.md` §17; код/ветки этим документом не меняются; реализация и merge — только после письменного GO владельца и GO на ★-изменения (0049 / `EXPECTED_HEAD`, additive OpenAPI). GO на Later (M15-07…M15-10) — после проверки MVP на mock/synthetic и отдельного письменного GO.
- **Количество тикетов:** 10 (`M15-01…M15-10`) + подтикеты `M15-01b` (sync head-pins 0048→0049), `M15-02a`, `M15-02b`, `M15-02c`, `M15-02d`, `M15-02e`, `M15-SVC-01` (фоновый sync, ★ GO `0050`), `M15-SVC-01b` (sync head-pins `0049`→`0050`), `M15-SVC-01c` (проводка существующего generator/H1 в SVC-01, AC4 «existing path»), `M15-03a`, `M15-04a`, `M15-05a`, `M15-05b`, `M15-06a`, `M15-DEMO-01`, `M15-AUTH-01`, `M15-OPS-01` (2026-12-31; обновлено 2026-01-01); **MVP = M15-01, M15-01b, M15-02…M15-06** + демо-критический путь §2A (даёт LLM-кандидат → детерминированная проверка → promoted v2-пакет → воспроизводимый прогон), **Later = M15-07…M15-10, M15-AUTH-01** (API/UI, гарнесс-вход, финальный гейт, OIDC).
- **Формат каждого тикета:** Scope · Depends on · Files touched · Type contracts · AC · TDD RED→GREEN · Verification command · Rollback condition · Collision owner.

---

## 0. Жёсткие правила (входят в контракт КАЖДОГО тикета)

1. **Не удалять существующее.** 48 миграций 0001–0048, RLS ENABLE+FORCE, definer-проекции, multi-tenant, H1–H3, G0–G5, `CloudModelAdapter` 4 поля ≤2048 B, `VaultWriter`, `socket_guard`, denylist, 1269 backend + 366 frontend тестов сохраняются без изменений. ★ Изменения границы только по отдельному GO.
2. **OQ-01 = A (решение владельца):** LLM работает через **in-contour OpenAI-совместимый gateway** (vLLM/Ollama/self-hosted) отдельным портом; `cloud_model_adapter.py`, `vault_writer.py`, `mcp_source/egress_policy.py` не меняются; отчёт/YAML/PIR/цитаты в облако не уходят; ключи провайдеров per-user через Vault/secure card как в M9. Вариант B зафиксирован как альтернатива в отдельном ADR+GO, **в M15 не закладывается**.
3. **OQ-04B:** LLM-текст живёт в `multiagent.hypothesis_candidates`; `HypothesisProposalV2`, `HypothesisAssessment`, `hypothesis_evaluation.py`, `hypothesis_v2.py`, `harness/contracts.py`, `human_gates.py` **не меняются**. Код — единственный владелец цитат, atoms, coverage, novelty, score, PASS/FAIL.
4. **Флаг по умолчанию выключен:** `HARNESS_HYPOTHESIS_MULTIAGENT` default `0`, fail-safe на неизвестные значения; default v1/v2 (`HARNESS_HYPOTHESIS_V2`) не затрагивается.
5. **HITL и tenant-first:** агент предлагает, человек решает (только существующий H1 `REVIEWER ≠ author`); все чтения через `multiagent.authorized_*` definer + `app.current_customer_ids()`, все записи с `customer_id` и составными FK; 0 межклиентских агрегатов.
6. **Никакого исполнения и сети в домене:** `EXTERNAL_EXECUTE = DENY`, AQL только static-check, 0 `subprocess/eval/exec/socket` в `modules/multiagent/**`, 0 новых runtime-зависимостей, 0 реальных сокетов в тестах; `codegraph` — dev-only.
7. **Секреты:** только `SecretStr → VaultWriter → vault:// ref + ************` в `multiagent.provider_keys`; audit `{apiKeyRef, keyMask}` без производных; runtime читает только ключ вызывающего аналитика, нет server-side fallback.
8. **Один Engineer на общий файл.** Карта коллизий §1 обязательна; пайплайн тикета: `Engineer → CLEAN → Verifier → Reviewer`, свой `docs/evidence/M15-XX.md`.
9. **OpenAPI (OQ-02A, ★ GO):** только аддитивная регенерация; golden-subset против `b659fe1` = 0 изменений существующих путей/схем; `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` в CI.
10. **Merge/push/deploy** — только по отдельному письменному GO; живые Threadlinqs/Vault/OIDC/LLM не блокер, тесты synthetic/mock + egress-spy + `socket_guard`.

---

## 1. Граф зависимостей, параллельность и карта коллизий

```text
GO владельца (OQ-01=A, ★ DDL 0049, ★ additive OpenAPI; GO P0 демо 2026-12-31)
  │
  ├─ M15-OPS-01 [in-contour endpoint: владелец/модель/стенд/срок/GPU, ADR-011 + runbook] (старт сразу, вне кода)
  │
  ├─ M15-01 [0049 multiagent: 8 append-only таблиц, RLS/definer, SQL-пробы, EXPECTED_HEAD]
  │    └─ M15-01b [sync head-pins 0048→0049]
  │         ├─ M15-02a [Threadlinqs v9 read-only adapter, ГЛОБАЛЬНЫЙ кэш, кредиты/account, fail-closed]  ∥ M15-02b
  │         │    ├─ M15-02e [бесплатный discovery feed.json → free/locked, дедуп по external_id, 0 кредитов]  ∥ M15-02a
  │         │    └─ M15-SVC-01 [фоновый sync: Threadlinqs → глобальный кэш → per-client детерминированные гипотезы → H1; cron; ★ GO 0050]
  │         └─ M15-02b [fixture MIGRATOR_URL: pure без БД, DB skip]  ∥ M15-02a
  │              └─ M15-02 [доменные контракты, tenant scope LLM-схем, TenantYamlSnapshot, provider_keys/Vault]
  │                   ├─ M15-03 [InContourLlmGateway, APPROVED skills-контекст, egress/budget audit, kill-switch]  (OQ-01A)
  │                   │    └─ M15-03a [Live in-contour LLM transport под флагом, budget per run/client] ← M15-OPS-01
  │                   ├─ M15-04 [Tool Broker: 5 typed tools + pinned chokepoints_v1]   ∥ M15-03
  │                   │    └─ M15-04a [AQL checker: расширенный read-only SELECT, окно+LIMIT, inventory] → до M15-05; ↑ выше M15-03 (порядок MVP)
  │                   └─ M15-08 [UI: agent grid / stream / candidates, скриншоты до/после] ∥ M15-03..07
  │                        │
  │                   M15-05 [оркестратор, роутинг, worker_tasks, per-agent memory] ← M15-03, M15-04(+04a)
  │                        ├─ M15-05a [positive control + 5 closures] → до M15-06
  │                        ├─ M15-05b [общая memory + retention сырых логов, 0051] → до DEMO-01
  │                        └─ M15-06 [candidate → assess_proposal → promotion в v2 + golden/eval + консолидация]
  │                             └─ M15-06a [QRadar CSV-импорт результатов и closures]
  │                                  └─ M15-SVC-01c [проводка существующего deterministic generator/H1 в SVC-01 (AC4 «existing path»); seam HypothesisFanoutPort; ← M15-SVC-01(merged)+M15-05; **блокер M15-DEMO-01**]
  │                                       └─ M15-DEMO-01 [воспроизводимый прогон: dev-CLI, 2 клиента, live/mock, скриншоты]
  │                                       └─ M15-07 [API-роуты + additive OpenAPI/generated.ts]   (★ GO OQ-02)
  │                                            │
  └── merge M14-04…08 в main ──► M15-09 [env-вход в harness S2 + Copilot handoff]
                                     └─ M15-10 [финальный гейт, 7 категорий, пилот, evidence]
                                          └─ M15-AUTH-01 [OIDC, группы→роли, identity.customer_access, запрет X-Dev-User] (Later, блокер пилота)
```

**Основная цепочка (сохранена):** `M15-02 → M15-03 ∥ M15-04 → M15-05 → M15-06`; `M15-09` **по-прежнему после merge M14-08**.

**Параллельность:**
- `M15-02a ∥ M15-02b` сразу после GO P0 (до `M15-02`); `M15-02a ∥ M15-02`, `M15-02b ∥ M15-02`.
- `M15-03 ∥ M15-04` после `M15-02` (непересекающиеся файлы); `M15-03a` после `M15-03` и `M15-OPS-01`.
- `M15-04a` после `M15-04`, **до `M15-05`**; `M15-05a`/`M15-05b` после `M15-05`, **до `M15-06`/`DEMO-01`**; `M15-06a` после `M15-06` и `M15-05a`.
- **Порядок MVP (2026-01-01):** `M15-04a` **выше** `M15-03`/`M15-03a` — MVP = фоновый сервис (`M15-SVC-01`) + валидный AQL (`M15-04a`); `M15-03`/`M15-03a` ждут `M15-OPS-01` (in-contour endpoint) и в MVP-критический путь не входят. `M15-02e` ∥ `M15-02a` (до `M15-SVC-01`).
- **Демо-критический путь (2026-01-02):** `M15-SVC-01c` (проводка существующего deterministic generator/H1 в воркер `M15-SVC-01`, закрывает AC4 «existing path») — **блокер `M15-DEMO-01`**; зависит от `M15-SVC-01` (merged) + `M15-05` + `report.body` из job-контекста; тот же владелец `feed_sync/**`, что `M15-SVC-01` (строгая очередь).
- `M15-08` (UI) параллелен любому backend-тикету после `M15-02`: пишет только `apps/analyst-web/**`, кроме `generated.ts` ( его трогает только `M15-07`).
- `M15-09` и `M15-10` **строго после merge M14-04…08** (общие `orchestrator.py`, `gates.py`, `stages/*`).

**Карта коллизий с M14-04…08 и между тикетами M15:**

| Общий ресурс | Владелец / порядок | Конфликт с M14 |
|---|---|---|
| `backend/alembic/versions/0049_multiagent.py`, `backend/tests/sql/0049_multiagent_probe.sql`, `.github/workflows/ci.yml:31`, `scripts/test.ps1:52,155`, `scripts/m3-e2e-prepare.mjs:26` | **только M15-01** | M14 freeze = head 0048; **разработка M15-01 разрешена сразу на `m15-multiagent` от `b659fe1` (OQ-13), merge в main — только после merge M14-04…08** (M14 не меняет head; 0049 не попадает в main до M14-08) |
| `backend/app/modules/multiagent/contracts.py` | **только M15-02**; остальные импортируют | нет (новый файл) |
| `backend/app/modules/multiagent/{yaml_snapshot.py,keys.py}` | **только M15-02** | нет |
| `backend/app/modules/multiagent/model_gateway.py`, `tests/test_m15_model_gateway.py` | **только M15-03** | нет; `cloud_model_adapter.py` заморожен |
| `backend/app/modules/multiagent/{tool_broker.py,data/chokepoints_v1.json}`, `tests/test_m15_tool_broker.py` | **только M15-04** | нет; только импорт `hunting/attack_catalog.py`, `harness/hypothesis_evaluation.py` |
| `backend/app/modules/multiagent/{orchestrator.py,routing.py,memory.py,store.py}`, `tests/test_m15_orchestrator.py` | **только M15-05** |-agent_pool.py` только импортируется |
| `backend/app/modules/multiagent/{candidate_promotion.py,consolidation.py}`, `tests/test_m15_promotion.py` | **только M15-06** | `hypothesis_v2.py`/`hypothesis_evaluation.py`/`contracts.py` только импортируются |
| `backend/app/interfaces/analyst_api/multiagent_routes.py`, `router.py` (1 строка include), `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, `scripts/check-openapi-additive.mjs` | **только M15-07** | ★ GO на OQ-02; M14-06 freeze `generated.ts` действует до GO M15 |
| `apps/analyst-web/src/features/multiagent/**`, `src/App.tsx` (1 пункт навигации), `src/features/multiagent/*.css` | **только M15-08** | M14-06 правит `features/harness/**` и `features/hunt-hypotheses/**` — пересечений нет |
| `backend/app/modules/harness/orchestrator.py`, `gates.py`, `stages/hypothesis.py`, `harness_routes.py`, `copilot/*` | **только M15-09, после M14-08** | прямая коллизия с M14-03/04/05/07 → строгая очередь |
| `backend/app/integrations/threadlinqs_feed_port/{v9_mapping.py,live_adapter.py}`, `backend/app/integrations/mcp_source/egress_policy.py` | **только M15-02a** (scope exception §6) | `cloud_model_adapter.py`/`vault_writer.py` 0 diff |
| `backend/app/integrations/threadlinqs_feed_port/feed_discovery.py` (new), `backend/app/integrations/mcp_source/egress_policy.py` (только новая pinned-запись бесплатного `feed.json` рядом с платным `/mcp`; общий файл с M15-02a/02d — один Engineer, строгая очередь), `backend/app/modules/intel/**` (объём discovery) | **только M15-02e** (scope exception §6) | нет; `cloud_model_adapter.py`/`vault_writer.py`/frozen v2 0 diff |
| `backend/app/modules/feed_sync/**` (new), `scripts/m15_sync_worker.py` (new), `backend/alembic/versions/0050_*.py` (new) + `backend/tests/sql/0050_*` (new), `backend/tests/test_m15_sync_worker.py` (new) | **только M15-SVC-01** (scope exception §6) | `0001–0049` 0 diff; frozen v2 (`harness/contracts.py`, `human_gates.py`, `gates.py`, правило `contentDigest`) 0 diff; глобальный кэш без клиентских данных; tenant — только из job-контекста; additive wrapper не меняет сигнатуры/поведение M14-пути |
| `backend/tests/test_m13_feedback_triage.py` | **только M15-02b** (scope exception: tests) | нет |
| `backend/app/modules/multiagent/{tool_schemas.py,skills_context.py,hunt_control.py,closures.py,qradar_csv_import.py,closure_mapping.py}` | по одному владельцу на файл: M15-02 / 03 / 05a / 06a | нет (новые файлы) |
| `backend/app/modules/multiagent/model_gateway.py`, `audit.py` | M15-03 (база), затем **M15-03a** (live transport под флагом) | строгая очередь, один Engineer |
| `backend/app/modules/hunting/aql_static_check.py` | **только M15-04a** (scope exception §6); `hunting/contracts.py` 0 diff | нет |
| `backend/app/modules/memory/**`, `backend/app/modules/onboarding/**`, `backend/alembic/versions/0051_*.py` | **только M15-05b** (объём retention, §6) | 0001–0049 не редактировать |
| `docs/adr/ADR-011-in-contour-llm-deployment.md`, ops-runbook | **только M15-OPS-01** (docs-only) | нет |
| `docs/evidence/M15-*.md`, `tests/test_m15_*.py`, `fixtures/multiagent/*` | каждый тикет — свои новые файлы | пересечений нет |

**Заморожено для всех тикетов M15:** `backend/alembic/versions/0001..0048*`, `backend/app/integrations/**`, `backend/app/modules/agents/**`, `backend/app/modules/harness/**` (кроме M15-09 по очереди), `backend/app/modules/copilot/**`, `backend/app/modules/memory/**`, `backend/app/modules/products/**`, `backend/app/modules/hunting/**`, `contracts/operator/openapi.json`, `apps/analyst-web/src/api/generated.ts` (кроме M15-07). **Точечные исключения для демо P0 (2026-12-31) — см. §6.**

---

## 2. Тикеты

### M15-01 — Миграция `0049_multiagent`: append-only схема, RLS/definer, SQL-пробы, pin head ★

- **Scope:** Новая схема `multiagent` с 8 таблицами (`agent_profiles`, `agent_memory`, `provider_keys`, `candidate_runs`, `worker_tasks`, `hypothesis_candidates`, `model_calls`, `consolidations`), `ENABLE+FORCE RLS`, `app.forbid_mutation()`, составные FK, 8 definer-проекций `authorized_*`, `downgrade()` с waiver `app.allow_m15_drop`; обновление `EXPECTED_HEAD` `0048 → 0049` в 3 файлах; SQL-проба tenant-изоляции.
- **Depends on:** письменный GO на MVP и ★ GO на 0049/`EXPECTED_HEAD`; **разработка — сразу на `m15-multiagent` от `b659fe1` параллельно M14-04…08 (OQ-13); merge в main — только после merge M14-04…08** (M14-04 @ 4df7011 ждёт GO; M14-05/07/08 не начаты; их DDL нет, head остаётся 0048). Риск конфликта: только `EXPECTED_HEAD`/пробы, которые M14 не меняет; минимизация — один коммит `0048 → 0049`, `git merge-tree` + rebase перед merge.
- **Files touched:** `backend/alembic/versions/0049_multiagent.py` (new), `backend/tests/sql/0049_multiagent_{seed,probe,cleanup}.sql` (new), `.github/workflows/ci.yml:31`, `scripts/test.ps1:52,155`, `scripts/m3-e2e-prepare.mjs:26`, `docs/evidence/M15-01.md` (new). **0001–0048 не трогать.**
- **Type contracts:** см. §5 спеки; `CHECK` на `role_specialty`, `provider_alias`, `status`, `entry_type`, `validation_status`, `hypothesis_class`,digest `^[0-9a-f]{64}$`, `api_key_ref ~ '^vault://[A-Za-z0-9._/-]{1,200}$'`; definer `authorized_*(p_customer_ids uuid[])` с `search_path = multiagent, pg_catalog` + двойной фильтр `app.current_customer_ids()`.
- **AC:**
  1. `alembic upgrade head` → `0049`; `alembic downgrade base` проходит только с `PGOPTIONS=-c app.allow_m15_drop=true`.
  2. `cyberjab_app` не имеет `UPDATE`/`DELETE` на `multiagent.*`; триггер `app.forbid_mutation()` отклоняет попытку.
  3. Кросс-tenant `INSERT` и `SELECT` через definer при `p_customer_ids={B}`, `app.current_customer_ids()={A}` → 0 строк / ошибка RLS.
  4. Составной FK запрещает `worker_tasks`/`agent_profiles` ссылаться на `agents.agent_definitions` другого `customer_id`.
  5. Не-`vault://` в `provider_keys.api_key_ref` → CHECK violation.
  6. `git diff --exit-code b659fe1 -- backend/alembic/versions/00{01..48}*` = 0.
- **TDD RED→GREEN:** RED: SQL-проба падает на отсутствии таблиц/политик → GREEN: 0049 создаёт схему, все 5 проб проходят.
- **Verification command:**
  ```powershell
  uv run --directory backend alembic upgrade head
  uv run --directory backend alembic current
  psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0049_multiagent_probe.sql
  git diff --exit-code b659fe1 -- backend/alembic/versions/0037_agent_studio_runner.py backend/alembic/versions/0048_intel_notification.py
  ```
- **Rollback condition:** любая ошибка RLS/definer/downgrade или отличие 0001–0048 → `git revert` M15-01, `alembic downgrade -1` с waiver, вернуть `EXPECTED_HEAD=0048`.

---

### M15-01b — Синхронизация head-pin'ов `0048 → 0049` в существующих тестах и SQL-seed'ах

- **Scope:** механическая замена ожидаемого head `0048` на `0049` в существующих тестах (51 файл) и SQL-seed'ах (7 файлов), которые падают после `EXPECTED_HEAD=0049`; **без изменения логики тестов/сидов и без правки 0001–0048**. Выделено из M15-01 решением Chief of Staff (2026-12-31), чтобы не расширять DDL-тикет.
- **Depends on:** `M15-01`; выполняется сразу после него на ветке `m15-multiagent`, до `M15-02` и до любого полного гейта/merge.
- **Files touched:** только константы/строки pin-head в затронутых `backend/tests/test_*.py` (51) и `backend/tests/sql/*seed*.sql` (7) + `docs/evidence/M15-01b.md` (new). Точный список фиксируется в evidence M15-01.
- **AC:** (1) `git diff --stat b659fe1` не содержит изменений `backend/alembic/versions/0001..0048*` и прод-кода; (2) полный backend-набор на seeded БД — 1269+ passed, 0 failed (или больше); (3) ruff/mypy/lint-imports exit 0; (4) в diff только head-pin константы (проверка grep: `0048` → `0049`, без иных изменений логики).
- **Rollback condition:** если синхронизация требует изменения логики теста, а не константы → Stop, вернуть в тикет-владелец; revert M15-01b возвращает 0048-пины.
- **Evidence:** `docs/evidence/M15-01b.md` (diffstat, список 51+7, exit codes, counts).

---

### M15-02 — Доменные контракты, `TenantYamlSnapshot` и `provider_keys` (Vault)

- **Scope:** Закрытые Pydantic-модели M15 (`extra="forbid"`, `frozen=True`), чистая функция рендера YAML-снимка из пинных ревизий (OQ-09, без второго источника истины), per-user provider-ключи через `VaultWriter` с `SecretStr`, `vault://`-CHECK и аудитом `{apiKeyRef, keyMask}`.
- **Depends on:** `M15-01`.
- **Files touched:** `backend/app/modules/multiagent/{contracts.py,yaml_snapshot.py,keys.py,__init__.py}` (new), `backend/tests/test_m15_contracts_yaml_keys.py` (new), `docs/evidence/M15-02.md` (new). **Дополнение 2026-12-31:** предпочтительно новый `backend/app/modules/multiagent/tool_schemas.py`; `agents/guardrails.py`/`agents/hypothesis_bridge.py` — только при необходимости и в объёме scope exception §6; серверные сигнатуры/frozen-контракты не менять.
- **Type contracts:**
  ```python
  AgentSpecialty = Literal["cti_analyst","threat_hunter","detection_engineer","soc_lead"]
  ProviderAlias  = Literal["in_contour","opencode","openrouter","openai","anthropic"]
  class TenantYamlSnapshot(BaseModel):
      yaml: str; digest: str; customerId: uuid.UUID
      reportRevisionId: uuid.UUID; inventoryRevisionId: uuid.UUID; pirRevisionId: uuid.UUID
  class ProviderKeyIn(BaseModel):
      providerAlias: ProviderAlias; apiKey: SecretStr
  ```
- **AC:**
  1. Неизвестные поля в любой модели → `ValidationError` (`extra="forbid"`); `LlmCandidateDraft.techniqueId` / `quoteSpans` / длины соблюдаются.
  2. `render_yaml_snapshot()` детерминирован: одинаковые пинные ревизии → байт-идентичный YAML и `digest`; смена `inventoryRevisionId` меняет digest; 0 чтений `memory.*`, 0 сетевых вызовов.
  3. `write_provider_key()` пишет только `vault://cyberjab/customers/{cid}/analysts/{uid}/{alias}-key`, аудит ровно 2 поля `{apiKeyRef, keyMask}`; `repr()` DTO не содержит значение ключа; нет server-side fallback при отсутствии строки → `ForbiddenError 403`.
  4. Запрещённые ключи из `guardrails.FORBIDDEN_KEYS` в `routingPolicy`/`memoryPolicy` → `ValidationError`.
  5. **OQ-11:** `LlmCandidateDraft` расширен `able: LlmAbleDraft {behavior, evidenceToLookFor}`, `why` (80..420), `discriminator: LlmDiscriminatorDraft {code ∈ 9 closed-list, statement 1..300, quoteIndexes 1..10}`; `extra="forbid"`; ответ с любым из `assessment/evidence/evidenceAtoms/coverage/novelty/score/quality/admiraltyProposal/rubric/contentDigest/reportDigest/customerId/runId/profileRevisionId/modelScoreAudit` → `ValidationError` (`SCHEMA_REFUSED`); `discriminator.code` вне closed-list → `ValidationError`.
  6. **Дополнение 2026-12-31 (tenant scope в LLM-facing схемах):** в **всех** схемах, уходящих в LLM (`tool_schemas.py`, LLM-контекст/промпт-сборка), отсутствуют `customer_id`, `customerId`, `tenant_id`; `customer_id` подставляется сервером из сессии/run + `app.current_customer_ids()`/RLS и не может быть задан моделью. Рекурсивный тест обходит все Pydantic-модели LLM-поверхности и проверяет отсутствие tenant-полей; injection-fixture с попыткой передать чужой tenant → `SCHEMA_REFUSED`/`DENIED`, 0 кросс-tenant чтений. Серверные сигнатуры/frozen v2 (`harness/contracts.py`, `hypothesis_evaluation.py`, правило `contentDigest`) — 0 diff.
- **TDD RED→GREEN:** RED: тесты на `extra=forbid`, детерминизм YAML, маскирование `SecretStr`, рекурсивный tenant-scope → GREEN: модели и чистые функции.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m15_contracts_yaml_keys.py
  uv run --directory backend ruff check . ; uv run --directory backend mypy app
  ```
- **Rollback condition:** любое_change в `agents/analyst_keys.py`/`vault_writer.py` или утечка значения ключа в дамп/аудит → revert тикета, секрет не вычищается из Vault (ротация по отдельному действию).

---

### M15-03 — In-contour LLM Gateway: порт, pin endpoint, kill-switch, egress/budget аудит (OQ-01A) ★

- **Scope:** `MultiAgentModelPort`, `InContourLlmGateway` (OpenAI-совместимый pinned host+path внутри контура), `MockLlmGateway` для тестов; проверка закрытой схемы `LlmCandidateDraft`, отказ structured/tool output; `MULTIAGENT_LLM_KILL_SWITCH` до чтения секрета и транспорта; запись `multiagent.model_calls` (digest/токены/стоимость/статус/ref+mask). **`cloud_model_adapter.py` не меняется.**
- **Depends on:** `M15-02`; решение владельца OQ-01 = A (2026-12-30), отдельный OpenAI-совместимый in-contour порт. **Дополнение 2026-01-01:** в порядке MVP `M15-03`/`M15-03a` идут **после** `M15-04a` (MVP = фоновый сервис `M15-SVC-01` + валидный AQL) и ждут `M15-OPS-01` (in-contour endpoint).
- **Files touched:** `backend/app/modules/multiagent/model_gateway.py`, `backend/app/modules/multiagent/audit.py` (new), `backend/tests/test_m15_model_gateway.py` (new), `backend/tests/m15_llm_spy.py` (new), `docs/evidence/M15-03.md`. **Дополнение 2026-12-31:** новый `backend/app/modules/multiagent/skills_context.py` (загрузка текста APPROVED pinned skills в runtime-контекст); `agents/**` не менять без необходимости (scope exception §6).
- **Type contracts:**
  ```python
  class MultiAgentModelPort(Protocol):
      def complete_candidates(self, *, context: TenantYamlSnapshot,
          report_quotes: Sequence[str], specialty: AgentSpecialty, count: int,
          budget: BudgetLimits, customer_id: uuid.UUID, api_key_ref: str
      ) -> tuple[LlmCandidateDraft, ...]: ...
  ```
- **AC:**
  1. `MULTIAGENT_LLM_KILL_SWITCH=1` → `0` обращений к `SecretResolver` и транспорту, 1 аудит-строка `KILLED`, bounded refusal.
  2. Нет ключа у вызывающего аналитика → `403`, без server-side fallback.
  3. endpoint вне pin-списка / не проходит `validate_url` → `DENIED`, 0 сокетов.
  4. ответ с `tool_calls`/`function_call`/`arguments`,未知 полем, >32768 B или <3 кандидатов → `FAILED/SCHEMA_REFUSED`, 0 кандидатов в БД.
  5. `request_bytes ≤ 262144`; `model_calls` содержит только digest/счётчики/ref/mask; `socket_guard()` в каждом тесте; egress-spy подтверждает **0 вызовов** `CloudModelAdapter` с расширенным payload.
  6. `budget.maxTokens`/`maxCost` останавливают до следующего вызова (`BUDGET_STOPPED`); при исчерпании — `worker_task.status=BUDGET_STOPPED`, `reason_code=BUDGET_STOPPED`, событие аудита, вызов не делается, уже полученные PASS-кандидаты сохраняются; `maxCost` считается по pinned `MULTIAGENT_LLM_PRICE_TABLE` (для локальной модели допускается 0 → работают maxTokens/maxDurationSeconds/maxToolCalls); дневного/месячного tenant-лимита в MVP нет (OQ-15).
  7. **OQ-14 (запрет облачных провайдеров для отчёта/YAML/PIR):** `tests/test_m15_model_gateway.py::test_m15_cloud_alias_with_report_context_is_denied_before_secret_and_transport`, параметризовано `opencode/openrouter/openai/anthropic`: профиль с таким `provider_alias` + `reportRevisionId`/`YamlSnapshot`/PIR → `PROVIDER_NOT_ALLOWED_FOR_REPORT_CONTEXT` (422/403) **до** `SecretResolver` и транспорта; spy `SecretResolver.calls == 0`, spy transport `.calls == 0`, `socket_guard()` 0, аудит `DENIED`; `in_contour` + mock transport → разрешён; `in_contour` без `MULTIAGENT_LLM_BASE_URL` → fail-closed `DENIED`, 0 сокетов; `cloud_model_adapter.py`/`vault_writer.py` diff 0. `multiagent/model_gateway.py` вызывает `assert_provider_allowed(provider_alias, context)` первой строкой `complete_candidates` и в валидации `CandidateRunIn` (M15-05/07).
  8. **Дополнение 2026-12-31 (APPROVED pinned skills в runtime-контексте):** `skills_context.py` загружает только текст skills со статусом `APPROVED`, pinned `version`/`digest` и тем же `customer_id`; лимит объёма/токенов контекста, `digest` каждого загруженного skill пишется в аудит; неодобренный (`PROPOSED`/`PENDING`), чужой tenant или отсутствующий skill → fail-closed ошибка, 0 вызовов LLM; 0 исполняемого кода из текста skill.
- **TDD RED→GREEN:** RED: kill-switch/egress-spy/schema refuse → GREEN: gateway + аудит.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m15_model_gateway.py
  git diff --exit-code b659fe1 -- backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py
  ```
- **Rollback condition:** любой исходящий сокет в тесте, любая строка ключа в аудите или изменение `cloud_model_adapter.py` → revert M15-03, оставить VARIANT A выключенным.

---

### M15-04 — Типизированный Tool Broker и pinned каталог chokepoints

- **Scope:** 5 детерминированных инструментов (`extract_ttps`, `map_to_attck`, `check_telemetry_coverage`, `draft_aql`, `find_chokepoints`), закрытые JSON-схемы, per-`role_specialty` allowlist, digest входа/выхода, pinned `chokepoints_v1.json` (17 chokepoints: objective/variations/invariant points), 6 текстовых seed-скиллов в `agents.skills` (только APPROVED через `REVIEWER`).
- **Depends on:** `M15-02` (∥ `M15-03`).
- **Files touched:** `backend/app/modules/multiagent/{tool_broker.py,tool_schemas.py}`, `backend/app/modules/multiagent/data/chokepoints_v1.json` (new), `backend/tests/test_m15_tool_broker.py`, `docs/evidence/M15-04.md`.
- **Type contracts:**
  ```python
  ToolName = Literal["extract_ttps","map_to_attck","check_telemetry_coverage","draft_aql","find_chokepoints"]
  class ToolCallRequest(BaseModel):
      model_config = ConfigDict(extra="forbid")
      tool: ToolName; args: Mapping[str, Any]; customerId: uuid.UUID; expectedResultDigest: str | None = None
  class ToolCallResult(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      tool: ToolName; argsDigest: str; resultDigest: str; payload: Mapping[str, Any]
  ```
- **AC:**
  1. `HUMAN_ONLY_TOOLS` и `EXTERNAL_EXECUTE_TOOLS_V1` (`policy_gate.py:125-130`) отклоняются 403 с denial-аудитом, даже при наличии в `args`.
  2. `draft_aql` возвращает только static-check результат; `siem.execute_query` недостижим ни из одного инструмента.
  3. `find_chokepoints` читает только pinned JSON, версия каталога в `payload`; 17 записей, каждая с `objective`, `variations`, `invariantPoint`.
  4. `check_telemetry_coverage` вызывает `hypothesis_evaluation.assess_coverage` с pinned inventory; не читает другие `customer_id`.
  5. Неизвестный tool / схема с `additionalProperties != false` / PENDING skill → ошибка (`ValidationError`/`ForbiddenError`), без записи в БД.
  6. 0 `subprocess`/`eval`/`exec`/`socket` в модуле; `socket_guard()` зелёный.
- **TDD RED→GREEN:** RED: negative fixtures на `approve`, `siem.execute_query`, PENDING skill → GREEN: broker + каталог.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m15_tool_broker.py
  uv run --directory backend lint-imports
  ```
- **Rollback condition:** любая попытка исполнить код/запрос к SIEM или изменить `guardrails.py`/`policy_gate.py` → revert M15-04.

---

### M15-05 — Оркестратор, роутинг по роли/отделу/нагрузке, worker tasks и per-agent память

- **Scope:** `Orchestrator` на `AgentPool` (переиспользование, без правки `agent_pool.py`), детерминированный `routing.py`, идемпотентные `worker_tasks`, append-only `agent_memory` (per-agent, per-tenant, дайджесты/факты, 180 дней), `ExecutionEvent` для UI-потока.
- **Depends on:** `M15-03`, `M15-04`, `M15-02`.
- **Files touched:** `backend/app/modules/multiagent/{orchestrator.py,routing.py,memory.py,store.py}` (new), `backend/tests/test_m15_orchestrator.py` (new), `docs/evidence/M15-05.md`.
- **Type contracts:**
  ```python
  class RoutingDecision(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      profileId: uuid.UUID; definitionVersion: int; roleSpecialty: AgentSpecialty
      profileVersion: int  # ревизия профиля (`profile.version`), ОТДЕЛЬНО от `definitionVersion` (версии agent-definition)
      reasonCode: str; inputDigest: str
  class WorkerTaskOut(BaseModel):
      id: uuid.UUID; candidateRunId: uuid.UUID; roleSpecialty: AgentSpecialty
      status: Literal["QUEUED","RUNNING","COMPLETED","BUDGET_STOPPED","FAILED","DENIED"]
      tokens: int; cost: float; resultDigest: str | None; reasonCode: str | None
  ```
- **AC:**
  1. Роутинг детерминирован при одинаковых `(PIR, inventory, профили, активная нагрузка)`; профиль с чужим `customer_id` → 404; не-APPROVED definition version → 409.
  2. Идемпотентность: повтор `submit` с тем же `(customer_id, candidate_run_id, profile_id, version, input_digest)` возвращает существующую задачу, 0 дублей.
  3. Бюджет останавливает задачу до превышения `maxTokens/maxCost/maxToolCalls/maxDurationSeconds`; `AgentPool` ограничивает параллелизм (settings из `load_pool_limits`).
  4. Память пишется только через definer-проекцию, содержит digest/факт, **не** raw-отчёт/PII/ключи; 0 записей в `memory.*`, `analysis.hypotheses`, `products.*`.
  5. `ExecutionEvent` упорядочен по `(created_at, id)`, не содержит текста отчёта.
- **TDD RED→GREEN:** RED: тесты на роутинг/идемпотентность/бюджет/tenant-память → GREEN: оркестратор.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m15_orchestrator.py
  ```
- **Rollback condition:** дубли задач, утечка в `memory.*` или рост сверх `BudgetLimits` → revert M15-05.

---

### M15-06 — Детерминированная проверка LLM-кандидатов, promotion в v2 и консолидация (ядро MVP)

- **Scope:** `candidate_promotion.validate()` (точные цитаты из пинного отчёта → `assess_proposal` / `assess_coverage` / `assess_novelty` / `score_assessment` → `seal_hypothesis_proposal_v2`), `HypothesisProposalBatch` v2 из PASS-кандидатов, `consolidation` (`DEDUP_RANK` / `ROLE_MERGE`), FAIL-кандидаты с `reason_codes`. **Frozen M14-ядро только импортируется.**
- **Depends on:** `M15-05`; использует `hypothesis_evaluation` (M14-02) и `hypothesis_v2` (M14-03) как есть, без изменений.
- **Files touched:** `backend/app/modules/multiagent/{candidate_promotion.py,consolidation.py}`, `backend/tests/test_m15_promotion.py` (new), `fixtures/multiagent/*` (new), `scripts/m15_mvp_demo.py` (new; dev-CLI для демонстрации MVP на mock/synthetic, не HTTP/UI), `docs/evidence/M15-06.md`. **Дополнение 2026-12-31 (golden set & eval):** `backend/tests/golden/` (5–8 кейсов), grader цитат/ATT&CK/изоляции/пары AQL, E2E-прогон демо, baseline согласия аналитика; Fixed owners: Verifier + Engineer.
- **Type contracts:**
  ```python
  class CandidateValidationOut(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True)
      status: Literal["PENDING","PASS","FAIL","PROMOTED","REJECTED"]
      reasonCodes: tuple[str, ...]
      assessmentDigest: str | None = None
      promotedArtifactId: uuid.UUID | None = None
      promotedProposalDigest: str | None = None
  ```
- **AC:**
  1. `quoteSpans`, отсутствующие в пинном отчёте точной подстрокой → `FAIL/QUOTE_NOT_VERIFIED`, 0 promoted-артефактов.
  2. PASS-кандидат → `HypothesisProposalV2` с `schemaVersion=2`, валидным `contentDigest`, `assessment` от `assess_proposal`, `evidence` только из verified quotes; `HypothesisProposalBatch` v2 проходит G2 v2 (`evaluate_g2_v2`).
  3. v1/v2 golden fixtures из M14 читаются и дают те же дайджесты; `hypothesis_evaluation.py`/`contracts.py`/`hypothesis_v2.py` = 0 diff к `b659fe1`.
  4. `score` — workflow priority (dedup/rank), **не** PASS/FAIL; FAIL не попадает в H1-очередь, но виден с `reason_codes`.
  5. Один `candidate_run` → не более одного promoted batch; `consolidations` уникален по `(customer_id, candidate_run_id)`.
  6. **OQ-11 (mapping LLM candidate → v2, §7.1):** LLM-текст заполняет только `statement`, `assessment.why`, `assessment.legitimateContrast`, `assessment.able.behavior`, `assessment.able.evidenceToLookFor`, `assessment.discriminators[].statement` (плюс выбор `techniqueId`/`discriminator.code`, валидируемый кодом); `evidence` строится кодом из verified `quoteSpans`, `assessment.evidenceAtoms`/`discriminators[].atomIndexes`/`dataRequired`/`coverage`/`tenantFeasibility`/`novelty`/`quality`/`score`/`modelScoreAudit=None`/`precedentDigests=()`/`admiraltyProposal`/`rubric`/все ID/`contentDigest` — только код. `test_m15_promotion_llm_text_never_overwrites_code_fields`: (a) `evidence` побайтово = `extract_verified_evidence`; (b) `coverage/novelty/score/admiraltyProposal/rubric/contentDigest` = независимый пересчёт `assess_proposal`/`seal_hypothesis_proposal_v2`; (c) «score=100» в LLM-тексте не меняет `score.value/band/components`; (d) изменение любого LLM-текстового поля меняет `contentDigest`; (e) «злые» кандидаты → `FAIL` (`SCHEMA_REFUSED`/`QUOTE_NOT_VERIFIED`/`TECHNIQUE_UNKNOWN`/`UNSAFE_TEXT`/`UNGROUNDED_ABLE`/`WEAK_WHY`) и 0 promoted; (f) `hypothesis_evaluation.py`/`harness/contracts.py`/`hypothesis_v2.py` — `git diff --exit-code b659fe1` = 0.
  7. **OQ-16 (MVP demo):** `scripts/m15_mvp_demo.py` на `MockLlmGateway` + synthetic fixtures печатает JSON-сводку (кандидаты → PASS/FAIL + `reason_codes`, `score`/band, `assessmentDigest`, `promotedProposalDigest`, результат `evaluate_g2_v2`); `docs/evidence/M15-06.md` содержит этот вывод; без БД — in-memory/fixtures, с БД — через `TEST_DATABASE_URL`. Продуктового HTTP/UI-запуска в MVP нет (M15-07/08 — Later).
  8. **Дополнение 2026-12-31 (golden set & eval, Verifier + Engineer):** в `backend/tests/golden/` 5–8 зафиксированных кейсов; grader проверяет точность цитат, корректность ATT&CK, tenant-изоляцию и пару hunt/control AQL; E2E-демо воспроизводимо; фиксируется baseline согласия аналитика (решение человека не подменяется метрикой); 0 изменений frozen v2.
- **TDD RED→GREEN:** RED: фикстура «выдуманная цитата» и «LLM подменил score» → GREEN: промоушен + консолидация.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m15_promotion.py tests/test_m14_s2_g2.py tests/test_m14_assessment_core.py
  git diff --exit-code b659fe1 -- backend/app/modules/harness/contracts.py backend/app/modules/harness/hypothesis_evaluation.py backend/app/modules/harness/hypothesis_v2.py
  ```
- **Rollback condition:** любое изменение frozen v2-контрактов/дайджестов или прохождение непроверенной цитаты в promoted batch → revert M15-06.

---

### M15-07 — API-роуты `/api/multiagent/*` и аддитивная регенерация контракта ★ (OQ-02)

- **Scope:** 11 операций (9 путей) из §6.2 спеки под **`/api/analyst/v1/customers/{customer_id}/multiagent/*`** (tenant — только из пути, `require_customer_access`), 1 строка include в `router.py`, `scripts/check-openapi-additive.mjs` (golden-subset против `b659fe1`), аддитивная регенерация `contracts/analyst/openapi.json` + `apps/analyst-web/src/api/generated.ts`.
- **Depends on:** `M15-01…M15-06`; ★ письменный GO на OQ-02.
- **Files touched:** `backend/app/interfaces/analyst_api/{multiagent_routes.py,router.py}`, `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, `scripts/check-openapi-additive.mjs`, `backend/tests/test_m15_api.py`, `docs/evidence/M15-07.md`.
- **Type contracts:** `AgentProfileIn/Out`, `ProviderKeyIn`, `CandidateRunIn/Out/Detail`, `PromoteIn/Out`, `AgentMemoryOut`, `ToolDescriptor`, `ExecutionEvent` (см. §6.2/§6.3 спеки); все `extra="forbid"`.
- **Уточнения grill (Architect, 2027-01-02, docs-only; сверено с кодом `m15-multiagent @ 65363af`; бриф — `Temp\2\opencode\m15-07\ARCHITECT-BRIEF.md`):**
  - **Пути (фикс префикса):** `/api/multiagent/*` в §6.2 — сокращение; фактические пути — **`/api/analyst/v1/customers/{customer_id}/multiagent/*`** (общий analyst-роутер `prefix="/api/analyst/v1"`; абсолютные customer-пути, как `agent_routes.py`), монтируются 1 строкой `router.include_router(multiagent_router)`. Tenant-scope — из пути (`require_customer_access`); ни один DTO §6.2 не несёт `customerId`.
  - **Число операций:** §6.2 — **11 операций на 9 путях** (не 10): profiles (POST/GET), profiles/{id}:decide, provider-keys (POST/GET), tools, runs (POST), runs/{id}, runs/{id}/stream, memory, runs/{id}:promote.
  - **DTO:** уже есть — `AgentProfileIn`/`ProviderKeyIn`/`ProviderKeyOut` (`multiagent/contracts.py`), `ExecutionEvent`/`WorkerTaskOut` (`multiagent/store.py`), `CandidateValidationOut` (`candidate_promotion.py`), `BudgetLimits` (`agents/workers.py`; **уже компонент OpenAPI** — импортировать, не переопределять). Доопределить: `AgentProfileOut` (собранная read-модель: строка + `agents.agent_definitions.name` + approval из `governance.audit_events`), `ProfileDecisionIn`, `CandidateRunIn/Out`, `CandidateRunDetailOut`, `CandidateOut`, `PromoteIn`, `PromotionOut`, `AgentMemoryOut`, `ToolDescriptor`, `ProviderKeyEntry/ProviderKeysOut`.
  - **Порядок регенерации:** `export_openapi.py` → `check-openapi-additive.mjs` → `generate:api` (генератор `generated.ts` читает `openapi.json`, сам его не пишет).
  - **Идемпотентность `POST /runs`:** `candidate_runs` (0049) не имеет `input_digest`/unique-ключа → app-level (advisory-lock + read-then-insert по `(customer_id, report_revision_id, yaml_snapshot_digest)`); DB-constraint — будущая миграция, **вне scope**. **0 DDL подтверждён** (8 таблиц + 9 definer-функций уже в 0049; head `0050`).
  - **`scripts/check-openapi-additive.mjs`** создаётся этим тикетом; в CI не подключается (`ci.yml` заморожен head-pin'ом M15-01) — вызывается вручную.
- **AC:**
  1. `node scripts/check-openapi-additive.mjs` → 0 изменений существующих `paths`/`components.schemas` относительно `b659fe1` (127 путей / 218 схем), только добавления: новые 9 путей **`/api/analyst/v1/customers/{customer_id}/multiagent/*`** (11 операций).
  2. `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` → exit 0.
  3. Tenant-scope — только из пути `{customer_id}` (`require_customer_access`); ни один роут не возвращает `apiKey`, `rawError`, `prompt`, `reportBody`, `customer_id`/`customerId` чужого tenant; `SecretStr` в OpenAPI не светит значение.
  4. Нет `POST /execute`, `POST /siem/*`, `PATCH/DELETE` на профили/кандидатов/память, нет `approve` для агентов; 403 на `EXTERNAL_EXECUTE` и `HUMAN_ONLY`.
  5. `REVIEWER ≠ author` на `:decide`, CAS по `expectedVersion`, denial-аудит.
  6. `denylist-scan` по `openapi.json`, `dist` и логам → 0 hits: в описаниях роутов/схем и UI-строках использовать нейтральные имена («внешний MCP-фид», «pinned destination»), не включать приватные термины из `.denylist-terms` (markdown-документация CI-сканером не покрывается).
- **TDD RED→GREEN:** RED: тесты на запрещённые поля/роуты и golden-subset → GREEN: роуты + additive контракт.
- **Verification command:**
  ```powershell
  uv run --directory backend python export_openapi.py
  node scripts/check-openapi-additive.mjs
  pnpm --dir apps/analyst-web generate:api
  git diff --exit-code -- apps/analyst-web/src/api/generated.ts
  uv run --directory backend pytest -q tests/test_m15_api.py tests/test_openapi_contract.py
  ```
- **Rollback condition:** любое изменение существующего пути/схемы, denylist hit, утечка секрета → `git revert` M15-07 (generated.ts откатывается вместе).

---

### M15-08 — UI: сетка агентов, поток выполнения, витрина кандидатов и аудит (OQ-10)

- **Scope:** Новая страница «Мультиагентная генерация» в группе «Агенты» с вкладками Агенты / Запуски / Кандидаты / Память / Аудит; карточки 4 specialty с approval-баром (`REVIEWER ≠ author`); execution stream; просмотр PASS/FAIL кандидатов и `reason_codes`; ссылка на promoted-артефакт в существующей H1-очереди; скриншоты **до/после** 1440×900 и 360×800.
- **Depends on:** `M15-02` (API-типы из `M15-07` подключаются на интеграционном шаге, UI работает на локальных контрактах/mock).
- **Files touched:** `apps/analyst-web/src/features/multiagent/*` (new), `apps/analyst-web/src/App.tsx` (1 пункт навигации), `apps/analyst-web/src/features/multiagent/multiagent.css` (new), `docs/evidence/M15-08.md`, `org-screens/m15/{before,after}/*.png` (new; вне репо или по решению владельца).
- **Type contracts:** `AgentProfileView`, `CandidateView`, `CandidateRunDetail` из §6.3 спеки; только plain text/React-экранирование, без `dangerouslySetInnerHTML`.
- **AC:**
  1. 1440×900 и 360×800: 0 горизонтального скролла, все интерактивные элементы с `data-testid`, русские подписи, dark theme из существующей дизайн-системы.
  2. FAIL-кандидаты показывают `reason_codes` и **не** появляются в H1-очереди; PASS-кандидат ведёт к promoted `artifactId`.
  3. Нет кнопок «Execute», «Approve hypothesis», «Publish», «Delete»; approval agent profile доступен только `REVIEWER`, не автору.
  4. Скриншоты «до» и «после» 1440×900 + 360×800 приложены к evidence; `pnpm lint/test/build` зелёные; 366 frontend-тестов без просадок.
- **TDD RED→GREEN:** RED: тесты рендера 360px, отсутствия HTML-инъекции, FAIL-витрины → GREEN: компоненты.
- **Verification command:**
  ```powershell
  pnpm --dir apps/analyst-web lint
  pnpm --dir apps/analyst-web test
  pnpm --dir apps/analyst-web build
  ```
- **Rollback condition:** горизонтальный скролл на 360px, `dangerouslySetInnerHTML`, просадка frontend-тестов → revert UI-файлов.

---

### M15-09 — Вход в существующий harness по env-флагу и Copilot handoff (строго после M14-08)

- **Scope:** Минимальная точка входа: при `HARNESS_HYPOTHESIS_MULTIAGENT=1` и явном `candidateRunId` S2 получает promoted `HypothesisProposalBatch` v2 из M15 вместо детерминированного `build_hypothesis_batch_v2`;默认 `0`; rework/повторный запуск сохраняет версию первого S2-артефакта; после H1 ACCEPT — существующий `HARNESS_RUN`-поток в Copilot без новых consumer-определений.
- **Depends on:** `M15-07`, `M15-08`, **merge M14-04…08 в main** (общие `harness/orchestrator.py`, `gates.py`, `stages/*`, `copilot/*`).
- **Files touched:** `backend/app/modules/harness/orchestrator.py` (только точка чтения источника S2), `backend/app/modules/harness/stages/hypothesis.py` (guard), `backend/app/interfaces/analyst_api/harness_routes.py` (опциональный `candidateRunId`), `backend/tests/test_m15_harness_entry.py`, `docs/evidence/M15-09.md`. **`gates.py`, `human_gates.py`, `contracts.py`, `copilot/policy.py` не трогать.**
- **Type contracts:** `hypothesis_schema_version` (`hypothesis_v2.py:75-86`) не меняется; новый `multiagent_enabled(env, request)` — fail-safe; promoted batch = существующий `HypothesisProposalBatch` (`schemaVersion=2`).
- **AC:**
  1. При `HARNESS_HYPOTHESIS_MULTIAGENT` unset/0/неизвестном значении поведение Run байт-идентично `main` (v1/v2 по `HARNESS_HYPOTHESIS_V2`).
  2. При включённом флаге promoted-батч проходит **те же** G0–G5 и H1; обход гейтов/артефакт-дайджеста невозможен.
  3. Rework не меняет source-флаг первого S2-артефакта Run; `expectedArtifactDigest` H1 покрывает promoted-артефакт.
  4. H1 ACCEPT не публикует клиенту, не пишет `memory.*`/`products.*`, не вызывает SIEM; Copilot работает с принятой карточкой через `BUILTIN_TOOL_ALLOWLIST`.
  5. Регресс 1269 backend + 366 frontend, v1/v2 golden, `OpenAPI/generated` additive-only.
- **TDD RED→GREEN:** RED: тест «флаг off = байт-идентичный путь», «флаг on → G2 v2 + H1» → GREEN: подключение.
- **Verification command:**
  ```powershell
  uv run --directory backend pytest -q tests/test_m15_harness_entry.py tests/test_m14_s4_g4_h1.py tests/test_m14_cutover_v1.py
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
  ```
- **Rollback condition:** изменение default v1/v2, обход G0–G5/H1 или просадка M14-регресса → мгновенно `HARNESS_HYPOTHESIS_MULTIAGENT=0`, затем `git revert` M15-09.

---

### M15-10 — Финальный гейт: 7 категорий угроз, egress/budget/denylist, пилот 3×3, evidence

- **Scope:** Сводный security/pilot gate по §11–12 спеки: негативные фикстуры на все 7 категорий Zenodo, egress-spy + `socket_guard`, budget/kill-switch/denial-аудит, пилот 3 отчёта × 3 inventory (full/partial/empty), v1/v2 regression, additive OpenAPI, denylist 0, финальные скриншоты и `docs/evidence/M15-pilot.md`. **Не чинит прод-код** — дефект возвращается в тикет-владелец.
- **Depends on:** `M15-01…M15-09`, merge M14-04…08.
- **Files touched:** `backend/tests/test_m15_threat_model.py`, `backend/tests/test_m15_pilot_matrix.py`, `fixtures/multiagent/pilot_*.json`, `docs/evidence/M15-pilot.md` (new).
- **Type contracts:** тестовые фикстуры соответствуют `contracts.py`/`tool_schemas.py` M15 и v2-контрактам M14; 0 живых внешних сервисов.
- **AC:**
  1. T-1…T-7 из §11 спеки: по ≥1 негативному тесту на категорию, все зелёные; 0 tool_calls из текста отчёта, 0 `EXTERNAL_EXECUTE`, 0 кросс-tenant чтений, 0 утечек ключа.
  2. `socket_guard = 0`, `denylist = 0 hits` (openapi.json, generated.ts, dist, evidence), `ruff/mypy/lint-imports/uv pip check/pip-audit/pnpm audit` exit 0.
  3. 1269 backend + 366 frontend (или больше), `alembic current = 0049`, `EXPECTED_HEAD = 0049`, `OpenAPI/generated` additive-only, `git diff 0001–0048 = 0`.
  4. Пилот 3×3: PASS/FAIL reason_codes воспроизводимы; promoted-батчи проходят G2 v2 → G3 → G4 → H1; v1 golden не изменился; 0 реальных вызовов Threadlinqs/Vault/OIDC/LLM.
  5. Скриншоты 1440×900 и 360×800 до/после и таблица метрик (доля FAIL, reason_codes, токены/стоимость) в `M15-pilot.md`.
- **TDD RED→GREEN:** RED: матрица угроз и пилота фиксирует отказы → GREEN: полный проход после исправлений в тикетах-владельцах.
- **Verification command:**
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
  uv run --directory backend ruff check .
  uv run --directory backend mypy app
  uv run --directory backend lint-imports
  node scripts/check-openapi-additive.mjs
  node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist
  ```
- **Rollback condition:** любой P0/P1/P2 от Reviewer/Verifier, denylist hit, сокет в тесте или просадка базовых тестов → NO GO на merge M15; `HARNESS_HYPOTHESIS_MULTIAGENT=0` оставляет main полностью на M14-пути.

---

## 2A. Подтикеты демо-критического пути (GO P0, 2026-12-31)

> Добавлено по письменному GO владельца на план P0; детали и риски — `M15-multiagent-grill-spec.md` §17, точечные исключения из frozen-списка §1 — §6 настоящего файла. Код, `main`, worktree `wt-m15-multiagent` и ветки этим документом не затрагиваются.

### M15-02a — Threadlinqs v9 read-only adapter (P0)

- **Scope:** Адаптер v9 поверх существующего `ThreadlinqsFeedPort`: `v9_mapping.py`, расширение `live_adapter.py` и `egress_policy.py`; только read-only `get_threat` / `search_detections` / `get_detection`; **ГЛОБАЛЬНЫЙ общий кэш ответов Threadlinqs (не по `customer_id`)** — фид является общим CTI, не данными клиента; каждый threat покупается и кэшируется один раз (ключ `source_id+external_id+payload_digest`, TTL + digest), все клиенты читают одну копию; по `customer_id` изолируются только производные (гипотезы, инвентарь, AQL); **без авто-платного `unlock`**; fail-closed при неизвестном методе/вне pinned destination/без ключа; egress-аудит. **Учёт кредитов:** перед вызовом — проверка остатка через tool `account`; собственный дневной бюджет с запасом (лимит провайдера Purple — 450 credits/день на API+MCP, 3 credits за threat → ориентир ≤150 threats/день на весь сервис, бюджет с reserve); обработка `credits_required` / `api_cap_reached` / `rate_limited` — стоп до следующего окна, ретраи с backoff (bounded), аудит; **one-command smoke** для запуска сразу после покупки Purple.
- **Depends on:** GO P0; **до `M15-02`**; `∥ M15-02b`; `→ M15-SVC-01` (после). Исполнители: Engineer + Refactor Specialist.
- **Files touched:** `backend/app/integrations/threadlinqs_feed_port/{v9_mapping.py (new),live_adapter.py,credits.py (new, если нужен)}`, `backend/app/integrations/mcp_source/egress_policy.py` (+ смежные read-only, `account` в allowlist), `backend/tests/test_m15_threadlinqs_v9.py` (new), `scripts/m15_threadlinqs_smoke.py` (new, one-command smoke), `docs/evidence/M15-02a.md` (new). **Scope exception на `integrations/**` (§6).**
- **Type contracts:** закрытые DTO (`extra="forbid"`, `frozen=True`) для `v9` mapping; `FeedItemRaw` и `ThreadlinqsFeedPort` не меняются; `api_key_ref` только `vault://`; учёт кредитов — `CreditBudget`/`CreditLedger` без секретов; глобальный кэш не содержит `customer_id`-зависимых данных.
- **AC:** (1) whitelist ровно 3 read-only метода + `account` (read-only), любой иной (включая `unlock`) → `DENIED`, 0 сокетов/0 списаний; (2) **кэш ГЛОБАЛЬНЫЙ, не по `customer_id`**: hit не делает сетевой вызов; клиенты A и B читают одну копию threat; повторная загрузка A/B → 0 дублей и 0 повторных списаний; в кэше нет клиентских данных; (3) pinned destination + egress-аудит, 0 ключей в логах; (4) отсутствие ключа / невалидный ответ → fail-closed; (5) `cloud_model_adapter.py`/`vault_writer.py` — `git diff --exit-code b659fe1` = 0; (6) кредиты: перед платным вызовом `account`-проверка остатка; при остатке ниже reserve / `credits_required` / `api_cap_reached` / `rate_limited` — вызов не делается (или bounded backoff-retry), стоп до следующего окна, аудит причины; дневной бюджет сервиса (≤150 threats/день при 450 credits, reserve) не превышается; тест: 20 клиентов на один threat = 1 списание (3 credits), не 20; (7) one-command smoke (`scripts/m15_threadlinqs_smoke.py`) выполняет `account` + один read-only вызов в пределах квоты и печатает результат/расход; без кредов/сети — честный отказ без имитации.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_threadlinqs_v9.py`; `uv run --directory backend lint-imports`; smoke — по явному GO после покупки Purple.
- **Rollback condition:** любой платный/запрещённый вызов, клиентские данные в глобальном кэше, превышение дневного бюджета или изменение `cloud_model_adapter.py` → revert M15-02a, default mock.
- **Collision owner:** Refactor Specialist (`integrations/**`), один Engineer на общие файлы.

### M15-02b — Fixture `MIGRATOR_URL` в `test_m13_feedback_triage.py`

- **Scope:** Разделить pure и DB-тесты: pure проходят **без БД**, DB-зависимые помечены skip при отсутствии `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR`; прод-код не трогается.
- **Depends on:** GO P0; **сразу, `∥ M15-02a`**. Исполнитель: Engineer.
- **Files touched:** только `backend/tests/test_m13_feedback_triage.py`, `docs/evidence/M15-02b.md` (new). **Scope exception на tests только (§6).**
- **AC:** (1) без переменных БД pure-тесты pass, DB-тесты skip; (2) с seeded БД — весь файл pass; (3) `git diff --exit-code b659fe1 -- backend/app/**` = 0.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m13_feedback_triage.py` (два прогона: без DB-env и с `TEST_DATABASE_URL*`).
- **Rollback condition:** требуется правка прод-кода или падение pure-тестов без БД → revert файла, вернуть исходный skip-маркер.

### M15-02c — Бюджет Threadlinqs по дневной норме `account` (C1) — as-built

- **Статус (as-built):** РЕАЛИЗОВАНО + REWORK r2 (P2-1/2/3) + REWORK r3 (P1-1 закрыт) в изолированной ветке `m15-02c-daily-norm`; pure-проверки без сети (`socket_guard()`); живые вызовы провайдера **не выполнялись** (нет кредов/GO; не имитировались). База `a9f7141` (код `f40595e`); `main = bbf618e` не тронут; push/merge/DDL/облако не выполнялись.
- **Scope:** `backend/app/integrations/threadlinqs_feed_port/credits.py` (только бюджет/окно), `backend/tests/test_credits_daily_norm.py`, `docs/evidence/M15-02c.md`, строка §6 в `M15-tickets.md` (scope exception §6). Frozen (`harness/contracts.py`, сигнатуры `hypothesis_evaluation.py`, `gates.py`, `human_gates.py`, `cloud_model_adapter.py`, `vault_writer.py`) — `git diff --exit-code a9f7141` = 0.
- **Depends on:** `M15-02a` (адаптер/учёт кредитов); вход для `M15-02e`/`M15-SVC-01`.
- **Files touched:** `backend/app/integrations/threadlinqs_feed_port/credits.py` (new), `backend/tests/test_credits_daily_norm.py` (new), `docs/evidence/M15-02c.md` (new). Общий файл `backend/app/integrations/mcp_source/egress_policy.py` — строгая очередь с `M15-02a/02d/02e` (один Engineer).
- **Type contracts (as-built):** `CreditBudget`/`CreditLedger`/`CreditGuard` без секретов; `effective_cap = min(daily_cap, account.daily_limit)`; `_NORM_KEYS = ("daily_limit",)` (generic `cap` и алиасы убраны → fail-closed).
- **AC / инварианты (as-built):** бюджет = дневная норма из read-only `account` (точный ключ `daily_limit`); `450` (`THREADLINQS_DAILY_CREDIT_CAP`, clamp 1..450) — настраиваемый **потолок**, норму не поднимает; отсутствие нормы → fail-closed `ACCOUNT_UNAVAILABLE`, 0 списаний/0 резерва; `effective_cap` пиннится к окну на первом `authorize` (смена нормы посреди окна не расширяет, следующее окно берёт свежую норму); preflight в `CreditGuard` только при пиннутом cap (фид восстанавливается в новом окне **без рестарта**); `planned_threats = max(0, (effective_cap - reserve) // 3)`; сброс — полночь `America/Toronto`; `_settle` уменьшает `reserved_today`/начисляет `spent_today` только в своём окне; типы нормы коэрсятся (`int`/целый `float`/числовая строка), `bool`/нецелый/нечисловая/`None`/отрицательное → детерминированный `ValueError` (fail-closed).
- **TDD RED→GREEN (as-built):** RED r1 `ImportError: cannot import name 'CREDIT_RESET_TIMEZONE'` (exit 2) → GREEN; RED r2 `6 failed, 16 passed` (exit 1) → GREEN `79 passed, 1 skipped`; RED r3 (P1-1) `3 failed, 22 passed` (exit 1) → GREEN `82 passed, 1 skipped` (exit 0).
- **Verification command (as-built):** `uv run --directory backend pytest -q tests/test_credits_daily_norm.py tests/test_m15_threadlinqs_v9.py` → `82 passed, 1 skipped` (exit 0); полный backend на чистой disposable БД `cyberjab_test` @ head `0049` → `2535 passed` (exit 0); ruff/mypy (221 файл)/lint-imports exit 0; frozen diff 0; `socket_guard()` зелёный.
- **Rollback condition:** бюджет поднимается сам, норма из generic `cap`, cap расширяется посреди окна, залипание фида при `reserve ≥ норма` без восстановления в новом окне или правка frozen → revert M15-02c.
- **Collision owner:** Engineer Budget — `integrations/threadlinqs_feed_port/credits.py`; `mcp_source/egress_policy.py` — строгая очередь с `M15-02a/02d/02e`.

### M15-02d — ID-запросы `get_threat`/`get_detection` без таксономии (C4) — as-built

- **Статус (as-built):** РЕАЛИЗОВАНО + REWORK r2 (live-путь закрыт) в изолированной ветке `m15-02d-id-requests`; TDD RED→GREEN; pure-проверки без сети (`socket_guard()`), DB-проверки — без провайдерской сети (`transport.connects=0`); живые вызовы провайдера **не выполнялись** (нет кредов/GO; не имитировались). База `821b539` (ветка `m15-multiagent`, C1 = M15-02c); `main = 4f02d38` не тронут; push/merge/DDL/облако не выполнялись.
- **Scope:** `backend/app/modules/intel/egress_policy.py`, `backend/app/modules/intel/live_fetch.py` (rework r2), `backend/app/integrations/mcp_source/egress_policy.py`, `backend/tests/test_m15_id_requests.py` (new), `docs/evidence/M15-02d.md` (new), строка §6 в `M15-tickets.md` (scope exception §6). Frozen (`harness/contracts.py`, сигнатуры `hypothesis_evaluation.py`, `gates.py`, `human_gates.py`, `cloud_model_adapter.py`, `vault_writer.py`, OpenAPI/`generated.ts`) — `git diff --exit-code 821b539` = 0.
- **Depends on:** `M15-02c` (C1 — бюджет по дневной норме); вход для `M15-02e`/`M15-SVC-01`.
- **Files touched:** `backend/app/modules/intel/egress_policy.py`, `backend/app/modules/intel/live_fetch.py` (`live_fetch.py:219`), `backend/app/integrations/mcp_source/egress_policy.py`, `backend/tests/test_m15_id_requests.py` (new), `docs/evidence/M15-02d.md` (new). Общий файл `mcp_source/egress_policy.py` — строгая очередь с `M15-02a/02c/02e`.
- **Type contracts (as-built):** `canonical_identifier()` — единая валидация ID (вынесена из `build_wire`, поведение то же); `canonical_request_terms(tool, terms)` — `id`-инструменты → `(id,)`, иначе `canonical_terms`; `canonical_request_digest(tool, terms)`; `_terms_digest()` вынесен, `canonical_query_digest` = тот же хеш по `canonical_terms`; `build_wire`/`authorize` поведение не меняют; публичная JSON-схема `EgressQueryArguments` (`query`/`q`, `additionalProperties:false`) не меняется → frozen OpenAPI byte-stable.
- **AC / инварианты (as-built):** tool-aware канонизация/дайджест на всех рантайм-путях: для `id`-инструментов (`get_threat`/`get_detection`) валидируется один ID (форма `[A-Za-z0-9._:-]{1,300}`), для текстового поиска (`q`/`query`) сохранён `QUERY_TERM_ALLOWLIST`; `run_egress` использует `canonical_request_terms`/`canonical_request_digest`; **`fetch_source_live`** (`live_fetch.py:219`) при заданных `global_cache`/`credit_guard` использует `build_wire(policy.tool, canonical_request_terms(policy.tool, terms))` (иначе ID падал `EgressPolicyError` до сети и AC C4 не выполнялся); невалидный ID отклоняется до создания транспорта (0 сокетов); `preview_query` не тронут (замороженная схема `additionalProperties:false`); allowlist/pinned destination/audit/kill-switch сохранены.
- **TDD RED→GREEN (as-built):** RED r1 (collection, `ImportError canonical_request_digest`) exit 2 → RED r1 `2 failed, 20 passed` exit 1 → GREEN `22 passed`; RED r2 (live-путь, `2 failed, 12 passed`) → GREEN `36 passed` (exit 0).
- **Verification command (as-built):** `uv run --directory backend pytest -q tests/test_m15_id_requests.py` → `36 passed` (exit 0); targeted регресс (6 файлов) → `328 passed`; полный backend на чистой disposable БД `cyberjab_test` @ head `0049` → `2571 passed` (exit 0); ruff/mypy (221 файл)/lint-imports exit 0; frozen и OpenAPI/`generated.ts` diff 0; `transport.connects=0`, `transport.wires=[]` на отказе.
- **Rollback condition:** ID-запрос падает на live-пути при `global_cache`/`credit_guard`, текстовый поиск обходит таксономию, невалидный ID проходит до сети или правка frozen/OpenAPI → revert M15-02d.
- **Collision owner:** Engineer Budget — `modules/intel/egress_policy.py`; `mcp_source/egress_policy.py` — строгая очередь с `M15-02a/02c/02e`.

### M15-02e — Бесплатный discovery Threadlinqs `feed.json` (free/locked, дедуп, 0 кредитов)

- **Scope:** Бесплатный discovery-путь поверх `ThreadlinqsFeedPort`: новый `feed_discovery.py` читает `https://intel.threadlinqs.com/feed.json` (≈50 последних записей, **без списания кредитов**) → нормализация и **дедуп по `external_id`** → статус `free`/`locked`; **`locked:true` НИКОГДА не кэшируется как полный threat** (в глобальный кэш уходят только метаданные/дельта, без тела threat); полный `get_threat` выполняет **только воркер `M15-SVC-01`** через `run_egress` и `CreditGuard` в пределах дневного бюджета `≤150` threats (450 credits); платный `unlock`/`get_threat` из discovery-пути **недостижим**. Только read-only, pinned destination, egress-аудит.
- **Depends on:** `M15-02c`/`M15-02d` (C1/C4 — бюджет по дневной норме и tool-aware канонизация ID-запросов), `M15-02a` (глобальный кэш/`CreditGuard`); база `m15-multiagent`; вход для `M15-SVC-01`.
- **Files touched:** `backend/app/integrations/threadlinqs_feed_port/feed_discovery.py` (new), `backend/app/integrations/mcp_source/egress_policy.py` (+5 строк: новая pinned-запись `THREADLINQS_FEED_DESTINATION = "intel.threadlinqs.com/feed.json"` рядом с платным `/mcp`; scope exception §6), `backend/app/modules/intel/**` в объёме discovery (scope exception §6), `backend/tests/test_m15_feed_discovery.py` (new), `fixtures/multiagent/feed.json` (new, обезличенный образец реального фида), `docs/evidence/M15-02e.md` (new). **`cloud_model_adapter.py`/`vault_writer.py`/frozen v2 — 0 diff.**
- **Type contracts:** закрытые DTO (`extra="forbid"`, `frozen=True`): `FeedDiscoveryItem {externalId: str, title: str, publishedAt: datetime, locked: bool, metadata: Mapping[str, Any]}`; `DiscoveryResult {items: tuple[FeedDiscoveryItem, ...], fetchedAt: datetime, sourceDigest: str}`; `ThreadlinqsFeedPort`/`FeedItemRaw` не меняются; ключ дедупа — `external_id`.
- **AC:**
  1. discovery `feed.json` = **0 списаний кредитов** (0 обращений к платному транспорту/`unlock`); повторный вызов без новых записей → **0 дублей** (дедуп по `external_id`).
  2. `locked:true` **не** попадает в глобальный кэш как полный threat — только метаданные/дельта; полное тело доступно только через `M15-SVC-01`.
  3. платный `unlock`/`get_threat` **недостижим** из discovery (whitelist), 0 сокетов к платному endpoint.
  4. фикстура `fixtures/multiagent/feed.json` — из реального образца `feed.json` (обезличенная); табличные тесты free/locked/дедуп/повтор.
  5. `socket_guard()` = 0; pinned destination + egress-аудит, 0 ключей в логах.
  6. `cloud_model_adapter.py`/`vault_writer.py`/frozen v2 — `git diff --exit-code m15-multiagent` = 0.
- **TDD RED→GREEN:** RED: фейк-`feed.json` со смешанными free/locked → повтор даёт 0 дублей, locked не в кэше как full, платный вызов `DENIED` → GREEN: discovery + дедуп.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_feed_discovery.py`; `git diff --exit-code m15-multiagent -- backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py`.
- **Rollback condition:** любое списание кредитов из discovery, `locked` как полный threat в кэше, достижимость платного вызова из discovery или изменение `cloud_model_adapter.py`/`vault_writer.py`/frozen v2 → revert M15-02e.
- **Collision owner:** Engineer 2 (Engineer Budget) — `integrations/threadlinqs_feed_port/**` + `modules/intel/**` (объём discovery), один Engineer на общие файлы.

### M15-SVC-01 — Фоновый сервис синхронизации Threadlinqs → глобальный кэш → детерминированные гипотезы и AQL → H1 (после M15-02a)

- **Оценка:** 5–7 д. **Owner:** Engineer (+ `db-delegation` для миграции/RLS).
- **Scope:** фоновый воркер по расписанию (внешний cron/Task Scheduler, entrypoint `scripts/m15_sync_worker.py` + новый модуль `backend/app/modules/feed_sync/`): инкрементальная синхронизация Threadlinqs (курсор/дельта, глобальный общий кэш `M15-02a`, кредиты/`account`/backoff/kill-switch) → для каждого клиента (список клиентов из контекста job, **не из данных фида**) существующая детерминированная генерация гипотез по его approved inventory → существующая H1-очередь; фиксировать sync-run, курсор, расход кредитов и результаты по клиентам; аудит. **Не зависит от LLM, UI, M15-07/08, M15-09**; не трогает frozen v2 (`contracts.py`, сигнатуры `hypothesis_evaluation.py`, правило `contentDigest`) и не меняет M14-путь по умолчанию.
- **Depends on:** `M15-02a` (глобальный кэш, кредиты, `account`, allowlist), `M15-02e` (бесплатный discovery `feed.json`), `M15-01` (схема `multiagent`), существующий детерминированный генератор M14 в `b659fe1`; новая линейная миграция **`0050` = M15-SVC-01** (**★ GO на `0050` дан владельцем в рамках SVC-01**; персистентный глобальный кэш/курсор sync-run/кредит-леджер/очередь задач по клиентам) + head-pin sync отдельным подтикетом `M15-SVC-01b`, без редактирования `0001–0049`. Не зависит от `M15-02…06`, `M15-03a`, `M15-07/08`.
- **Files touched:** `backend/app/modules/feed_sync/**` (new: worker, cursor/store, per-client fan-out, schedule entrypoint), `scripts/m15_sync_worker.py` (new), новая миграция `backend/alembic/versions/0050_*.py` (linear after 0049, RLS ENABLE+FORCE, definer-проекции, append-only), SQL-пробы, `backend/tests/test_m15_sync_worker.py` (new), `docs/evidence/M15-SVC-01.md` (new); точечный additive wrapper для вызова существующего deterministic generator/H1 (без правки `human_gates.py`, `gates.py`, `contracts.py`).
- **Type contracts:** `SyncRun {id, startedAt, cursorBefore, cursorAfter, threatsFetched, creditsSpent, status, reasonCode}`; `ClientFanout {customerId из job-контекста, reportRevisionId, inventoryRevisionId, artifactId/queueRef}`; ошибки/стопы `api_cap_reached`/`rate_limited`/`credits_required`/`budget_stop` — fail-closed с аудитом; глобальный кэш не содержит клиентских данных.
- **AC:** (1) один threat покупается один раз (global cache), N клиентов получают гипотезы из одной копии, 0 повторных списаний; (2) клиент берётся только из job-контекста (список клиентов/их inventory), не из полей фида; подмена tenant в данных фида не меняет адресата; (3) инкрементальный курсор: повторный запуск без новых данных → 0 покупок/0 дублей; новые/обновлённые threat → дельта; (4) для каждого клиента создаётся детерминированная гипотеза (v2/H1-queue артефакт существующим путём), PASS/FAIL и reason_codes/score по коду; 0 вызовов LLM/облака; (5) `account`-проверка и дневной бюджет/резерв соблюдаются; `credits_required`/`api_cap_reached`/`rate_limited` → стоп до следующего окна, bounded backoff, аудит; (6) kill-switch останавливает до секрета/транспорта; (7) **`0050` = M15-SVC-01** линейная, RLS ENABLE+FORCE, definer; `0001–0049` diff 0; head-pin sync (`0050`) — отдельным подтикетом `M15-SVC-01b`; (8) запуск по расписанию (cron/Task Scheduler) документирован и воспроизводим без UI/API `M15-07/08`.
- **TDD RED→GREEN:** RED: фейк-фид с 2 клиентами → 2 списания/дубли/tenant из фида → GREEN: 1 списание, per-client fan-out из job-контекста, H1-очередь.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_sync_worker.py`; `uv run --directory backend pytest -q tests/test_m15_threadlinqs_v9.py`; SQL-пробы 0050; `alembic current`; `git diff --exit-code b659fe1 -- backend/app/modules/harness/contracts.py backend/app/modules/harness/human_gates.py`.
- **Rollback condition:** платный вызов вне бюджета, клиентские данные в глобальном кэше, обход H1/гейтов, зависимость от LLM/UI или правка frozen v2 → revert M15-SVC-01 (+0050 downgrade с waiver), worker off; M14-путь не затронут.

### M15-SVC-01b — Синхронизация head-pin'ов `0049 → 0050` в существующих тестах и SQL-seed'ах

- **Scope:** механическая замена ожидаемого head `0049` на `0050` в существующих тестах и SQL-seed'ах, которые падают после `EXPECTED_HEAD=0050`; **без изменения логики тестов/сидов и без правки `0001–0049`**. Выделено из `M15-SVC-01` (2026-01-01) по образцу `M15-01b`, чтобы не расширять DDL-тикет.
- **Depends on:** `M15-SVC-01`; выполняется сразу после него на ветке `m15-multiagent`, до `M15-05b` и до любого полного гейта/merge.
- **Files touched:** только константы/строки pin-head в затронутых `backend/tests/test_*.py` и `backend/tests/sql/*seed*.sql` + `docs/evidence/M15-SVC-01b.md` (new). Точный список фиксируется в evidence M15-SVC-01.
- **AC:** (1) `git diff --stat b659fe1` не содержит изменений `backend/alembic/versions/0001..0049*` и прод-кода; (2) полный backend-набор на seeded БД — 1269+ passed, 0 failed (или больше); (3) ruff/mypy/lint-imports exit 0; (4) в diff только head-pin константы (проверка grep: `0049` → `0050`, без иных изменений логики).
- **Rollback condition:** если синхронизация требует изменения логики теста, а не константы → Stop, вернуть в тикет-владелец; revert M15-SVC-01b возвращает 0049-пины.
- **Evidence:** `docs/evidence/M15-SVC-01b.md` (diffstat, список файлов, exit codes, counts).

### M15-SVC-01c — Проводка существующего deterministic generator/H1 в воркер SVC-01 (AC4 «existing path»)

- **Scope:** Additive-адаптер, реализующий seam `HypothesisFanoutPort` из `M15-SVC-01`, который для каждого клиента из job-контекста вызывает **существующий** детерминированный путь `build_hypothesis_batch_v2` / H1-enqueue (`harness/hypothesis_v2.py` + `human_gates.py`), заменяя заглушку-`HypothesisFanoutPort` реальной проводкой; per-client, tenant — только из job-контекста, 0 LLM/облака/сокетов. Закрывает AC4 M15-SVC-01 «existing path», вынесенный waiver'ом (2026-01-02) вне scope SVC-01: воркер не может вызвать существующий generator/H1 без `report.body` + `RunContext` + `model`. `human_gates.py`/`gates.py`/`contracts.py` и frozen v2 **не правятся** — только вызов существующих сигнатур.
- **Depends on:** `M15-SVC-01` (merged; seam `HypothesisFanoutPort`, store/курсор, миграция `0050`), `M15-05` (`RunContext`/model-контекст для существующего generator), `report.body` из job-контекста (существующий отчёт клиента). Выполняется на ветке `m15-multiagent` до `M15-DEMO-01`.
- **Blocks:** `M15-DEMO-01`.
- **Files touched:** `backend/app/modules/feed_sync/fanout.py` (адаптер: реальная реализация `HypothesisFanoutPort` → `build_hypothesis_batch_v2`/H1-enqueue, per-client), `backend/tests/test_m15_sync_worker.py` (+1 тест: гипотезы попадают в существующую H1-очередь существующим путём), `docs/evidence/M15-SVC-01c.md` (new). **`human_gates.py`/`gates.py`/`contracts.py`/frozen v2 — 0 diff; `0001–0050` — 0 diff.**
- **Type contracts:** реализует существующий Protocol `HypothesisFanoutPort` (сигнатура из `M15-SVC-01` не меняется); вход — `ClientFanout` (tenant из job-контекста) + `report.body`/`RunContext`/`model`; выход — существующий `HypothesisProposalBatch` v2 / H1-enqueue-ref. Новых контрактов, новых tenant-полей и второго генератора не вводится.
- **AC:**
  1. Гипотезы попадают в **существующую** H1-очередь именно существующим путём (`build_hypothesis_batch_v2` + существующий H1-enqueue); 0 параллельного/дублирующего генератора и 0 обхода гейтов.
  2. 0 вызовов LLM/облака; 0 сокетов; `socket_guard()` зелёный.
  3. Tenant берётся **только из job-контекста** (не из полей фида/`report.body`); подмена tenant в данных не меняет адресата.
  4. Seam `HypothesisFanoutPort` заменён реальным адаптером (в проде нет no-op/заглушки); тест `tests/test_m15_sync_worker.py` подтверждает попадание гипотезы в H1-очередь.
  5. `human_gates.py`/`gates.py`/`contracts.py`/frozen v2 — `git diff --exit-code` = 0; `0001–0050` — 0 diff.
- **TDD RED→GREEN:** RED: заглушка-`HypothesisFanoutPort` → 0 строк в H1-очереди, тест ожидает гипотезу существующим путём и падает → GREEN: адаптер вызывает `build_hypothesis_batch_v2`/H1-enqueue.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_sync_worker.py`; `git diff --exit-code m15-multiagent -- backend/app/modules/harness/human_gates.py backend/app/modules/harness/gates.py backend/app/modules/harness/contracts.py`.
- **Rollback condition:** обход/дублирование H1-очереди, вызов LLM/облака, tenant из данных фида или правка frozen v2 (`human_gates.py`/`gates.py`/`contracts.py`) → revert M15-SVC-01c, вернуть заглушку seam (merge `M15-SVC-01` не откатывается).
- **Collision owner:** Engineer — `feed_sync/**` (тот же владелец, что `M15-SVC-01`, строгая очередь), один Engineer на общий файл.

### M15-SVC-01d — Прод-проводка `HarnessHypothesisFanout` в entrypoint `scripts/m15_sync_worker.py` (закрытие AC4 SVC-01 «existing path» на прод-пути)

- **Scope:** Заменить в прод-entrypoint `scripts/m15_sync_worker.py` инстанцирование заглушки `DeterministicHypothesisFanout()` (строки 260 и 299) на реальный `HarnessHypothesisFanout` из `M15-SVC-01c`, снабдив его на **каждого клиента из job-контекста** существующими входами генератора: `RunContext` (S0), pinned `report` с `report.body`, S1-`brief`, `inventory_content`, `metadata_registry`, `model`, `ledger_rows` и реальный H1-publish (`enqueue` → существующий `ArtifactStore.append` + `_record_stage_gate`/`evaluate_g2_v2`). Входы брать только существующей проводкой harness-оркестратора (`backend/app/modules/harness/orchestrator.py`: `load_pinned_report`, `self._model or InContourHypothesisModel()`, `self._metadata_registry or SqlMetadataRegistry(session)`, `self._pinned_inventory_content`, `read_novelty_ledger`); **не** вводить второй генератор, **не** обходить гейты. `JobContext` (runId + `ClientTarget`) этих входов не несёт — аддитивное расширение job-контекста/загрузчика отчёта входит в этот тикет. Seam `HypothesisFanoutPort` и frozen v2 не меняются.
- **Depends on:** `M15-SVC-01c` (реализация seam, merged), `M15-SVC-01` (merged), `M15-05` (`RunContext`/model — merged). Выделен 2026-01-02: `M15-SVC-01c` по §6 ограничен `fanout.py` + тест + evidence, а его Type contracts запрещают новые контракты, поэтому переключение прод-entrypoint вынесено отдельным тикетом.
- **Blocks:** — (**НЕ блокер** `M15-DEMO-01`; решение @Chief of Staff 2026-01-02). Маршрут демо `scripts/m15_mvp_demo.py` идёт harness-путём (`candidate_promotion`/`consolidation`/`evaluate_g2_v2`/`MockLlmGateway`), sync-воркер и его fan-out не вызывает — H1 в демо берётся из harness, не из прод-воркера. `M15-SVC-01d` — **advisory follow-up** (до пилота / live-режима sync-воркера); демо и MVP им не блокируются.
- **Files touched:** `scripts/m15_sync_worker.py` (переключение fan-out + сборка входов на клиента), `backend/app/modules/feed_sync/**` (аддитивное расширение `JobContext`/`ClientTarget` либо новый загрузчик `report.body`/pins + адаптер H1-`enqueue`), `backend/tests/test_m15_sync_worker.py` (+1 прод-проводочный тест), `docs/evidence/M15-SVC-01d.md` (new). **`human_gates.py`/`gates.py`/`contracts.py`/`hypothesis_v2.py`/frozen v2 — 0 diff; `0001–0050` — 0 diff.**
- **Type contracts:** `HypothesisFanoutPort` (сигнатура) не меняется; `HarnessHypothesisFanout` (сигнатура `M15-SVC-01c`) не меняется. Аддитивное расширение job-контекста несёт на клиента недостающие pins для сборки `RunContext` (`reportId`, `reportDigest`, `profileRevisionId`, `profileDigest`, `trigger`, `budget`) и `report.body` (или ссылку на pinned-отчёт); `extra="forbid"`, frozen. H1-`enqueue` — существующий `ArtifactStore.append` (или существующий H1-publish seam), без нового генератора и без tenant-полей из фида.
- **AC:**
  1. Прод-entrypoint `scripts/m15_sync_worker.py` инстанцирует `HarnessHypothesisFanout` (0 вхождений `DeterministicHypothesisFanout()` в прод-путях live/kill-switch).
  2. На каждого клиента из job-контекста гипотеза попадает в существующую H1-очередь именно существующим путём (`build_hypothesis_batch_v2` + `seal_stage_artifact("HYPOTHESIS_PROPOSAL","S2")` + существующий `store.append`/G2); 0 второго генератора, 0 обхода гейтов.
  3. Tenant — только из job-контекста; подмена tenant в данных фида не меняет адресата.
  4. 0 LLM/облака; 0 сокетов; `socket_guard()` зелёный.
  5. `human_gates.py`/`gates.py`/`contracts.py`/`hypothesis_v2.py`/frozen v2 — `git diff --exit-code` = 0; `0001–0050` — 0 diff.
- **TDD RED→GREEN:** RED: прод-entrypoint собирает воркер с заглушкой `DeterministicHypothesisFanout` → 0 строк в H1-очереди от прод-пути, тест ожидает H1-публикацию и падает → GREEN: прод-проводка зовёт `HarnessHypothesisFanout` существующим путём.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_sync_worker.py`; статическая проба прод-проводки (grep: в `scripts/m15_sync_worker.py` нет `DeterministicHypothesisFanout(`; есть `HarnessHypothesisFanout(`); `git diff --exit-code m15-multiagent -- backend/app/modules/harness/human_gates.py backend/app/modules/harness/gates.py backend/app/modules/harness/contracts.py backend/app/modules/harness/hypothesis_v2.py`.
- **Rollback condition:** прод-путь остаётся на заглушке `DeterministicHypothesisFanout` (0 публикаций в H1), вводится второй генератор/обход гейтов или правится frozen v2 → revert M15-SVC-01d, вернуть заглушку seam; merge `M15-SVC-01`/`M15-SVC-01c` не откатывается.
- **Collision owner:** Engineer — `scripts/m15_sync_worker.py` + `feed_sync/**` (тот же владелец, что `M15-SVC-01`/`M15-SVC-01c`, строгая очередь).
- **Evidence:** `docs/evidence/M15-SVC-01d.md` (diffstat, exit codes, статическая проба проводки, counts).

### M15-03a — Live in-contour LLM transport под feature flag

- **Scope:** Подключаемый OpenAI-совместимый транспорт (vLLM/Ollama) к `InContourLlmGateway` под явным feature flag, отдельный порт; строгая валидация `LlmCandidateDraft`; timeout / 5xx / невалидный JSON / инъекция `score`/`contentDigest` → fail closed **без облачного fallback**; `mock` по умолчанию; Engineer Budget лимиты per run / per client, тест A не расходует лимит B; месячные квоты и планировщик — M16.
- **Depends on:** `M15-03`, `M15-OPS-01` (pinned endpoint/модель/квоты). Исполнитель: Engineer.
- **Files touched:** `backend/app/modules/multiagent/{model_gateway.py (live transport под флагом),audit.py}`, новый модуль budget per client/run, `backend/tests/test_m15_live_llm_transport.py` (new), `docs/evidence/M15-03a.md` (new). **`cloud_model_adapter.py` не менять.**
- **Type contracts:** `LlmCandidateDraft` (`extra="forbid"`, OQ-11) без изменений; бюджетный DTO с `customerId`, `runId`, `maxTokens/maxCost/maxToolCalls/maxDurationSeconds`; spy-транспорт в тестах.
- **AC:** (1) флаг off = `MockLlmGateway`, 0 сокетов; (2) флаг on → только pinned in-contour URL, 0 облачных alias; (3) timeout/5xx/невалидный JSON/инъекция `score`/`contentDigest` → `FAILED`/`SCHEMA_REFUSED`, 0 кандидатов, 0 fallback; (4) изоляция бюджетов: исчерпание A не блокирует/не списывает B; (5) 0 секретов в аудите, `socket_guard()` 0 вне live-режима.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_live_llm_transport.py tests/test_m15_model_gateway.py`; `git diff --exit-code b659fe1 -- backend/app/integrations/model_port/cloud_model_adapter.py`.
- **Rollback condition:** любой облачный fallback, сокет в тесте или утечка ключа → выключить флаг (default mock) + revert M15-03a.

### M15-04a — Расширенный AQL checker (static-only)

- **Scope:** После `M15-04`, до `M15-05`: новый парсер/checker **одного** read-only `SELECT ... FROM events` со списком полей, `LAST`, `START/STOP`, `GROUP BY`, `ORDER BY`, bounded `LIMIT`, `QIDNAME`/`LOGSOURCETYPENAME`/`COUNT`, custom properties в двойных кавычках; сверка всех полей с approved inventory клиента; обязательны окно и `LIMIT`; табличные тесты; лимиты глубины/токенов.
- **Depends on:** `M15-04`. Исполнители: Refactor Specialist + Engineer.
- **Files touched:** `backend/app/modules/hunting/aql_static_check.py` + новый парсер (scope exception §6), `backend/tests/test_m15_aql_checker.py` (new), `docs/evidence/M15-04a.md` (new). **`hunting/contracts.py` не трогать.**
- **AC:** (1) разрешённая грамматика проходит табличные тесты и даёт `PASS`; (2) без окна или без bounded `LIMIT` → `FAIL`; (3) поле вне approved inventory клиента → `FAIL`, 0 кросс-tenant чтений; (4) `UNION`/subquery/неизвестные функции/инъекции/несколько выражений → `FAIL`; (5) глубина и число токенов ограничены; 0 сокетов; `hunting/contracts.py` — 0 diff.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_aql_checker.py`; `git diff --exit-code b659fe1 -- backend/app/modules/hunting/contracts.py`.
- **Rollback condition:** прохождение не-read-only/неинвентарного поля, рост лимитов или правка `hunting/contracts.py` → revert M15-04a, остаётся базовый `static_check_aql`.

### M15-05a — Positive control и 5 closure-кодов

- **Scope:** После `M15-05`, до `M15-06`: новый модуль `hunt = selector AND discriminator`, `control = selector` с тем же source/window; checker пары; closures `closed_findings` / `closed_negative` / `blocked_telemetry` / `negative_unverified` / `unfeasible` + маппинг на старые вердикты; пустой hunt без control **не** `closed_negative`; покрытие считается только по `closed_findings`/`closed_negative`.
- **Depends on:** `M15-05` (+ `M15-04a` для пары AQL). Исполнитель: Engineer.
- **Files touched:** новые модули в `backend/app/modules/multiagent/` (`hunt_control.py`, `closures.py`), `backend/tests/test_m15_positive_control.py` (new), `docs/evidence/M15-05a.md` (new). **`harness/stages/outcome.py`, `hunting/contracts.py:674-703` не менять.**
- **Type contracts:** `ClosureCode` = closed-list из 5 кодов; `HuntControlPair {huntAql, controlAql, sourceId, window}` с проверкой равенства source/window.
- **AC:** (1) `control` = `selector` того же source/window; (2) пустой hunt без control → `negative_unverified`, не `closed_negative`; (3) coverage 평가 только на `closed_findings`/`closed_negative`; (4) маппинг на legacy-вердикты детерминирован; (5) `outcome.py` и `hunting/contracts.py:674-703` — 0 diff.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_positive_control.py`; `git diff --exit-code b659fe1 -- backend/app/modules/harness/stages/outcome.py backend/app/modules/hunting/contracts.py`.
- **Rollback condition:** завышенное покрытие, `closed_negative` без control или правка frozen-файлов → revert M15-05a.

### M15-05b — Общая memory и retention сырых логов (db-delegation)

- **Scope:** К демо — минимальные tenant-scoped ограничения общей памяти (без кросс-tenant); до пилота — `retention_until` + очистка `onboarding.uploaded_files.payload` с сохранением структуры/digest/аудита (OQ-1 из `0042_m8_f_tenant_report_revision.py`); новая **линейная** миграция после `0049` (`0051` = M15-05b, после `0050` = M15-SVC-01), `0001–0049` не редактировать; sync head-pins — отдельным подтикетом по образцу `M15-01b`.
- **Depends on:** `M15-05` / `M15-01`; до `M15-DEMO-01`; ★ GO на `0051`. Исполнитель: Engineer (db-delegation).
- **Files touched:** scope exception `backend/app/modules/memory/**`, `backend/app/modules/onboarding/**` (только в объёме retention), `backend/alembic/versions/0051_*.py` (new), `backend/tests/sql/0051_*` (new), `backend/tests/test_m15_retention.py` (new), `docs/evidence/M15-05b.md` (new).
- **AC:** (1) `git diff --exit-code b659fe1 -- backend/alembic/versions/00{01..49}*` = 0; (2) на новых таблицах/политиках `ENABLE+FORCE RLS`, 0 кросс-tenant чтений; (3) очистка `payload` сохраняет структуру строки, digest и audit-запись; (4) `EXPECTED_HEAD` и head-pin sync вынесены отдельно; (5) `alembic downgrade -1` проходит только с явным waiver и возвратом прежнего `EXPECTED_HEAD`.
- **Verification command:** `uv run --directory backend alembic upgrade head`; `psql $env:TEST_DATABASE_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0051_retention_probe.sql`; `uv run --directory backend pytest -q tests/test_m15_retention.py`.
- **Rollback condition:** правка `0001–0049`, потеря digest/аудита, кросс-tenant доступ → `alembic downgrade -1`, revert M15-05b, вернуть прежний head-pin.

### M15-06a — CSV-импорт результатов QRadar и closures

- **Scope:** После `M15-06`: новый CSV-парсер результатов QRadar + closure-коды/маппинг (из `M15-05a`); backpressure — Later; **в критическом пути демо**.
- **Depends on:** `M15-06`, `M15-05a`. Исполнитель: Engineer.
- **Files touched:** `backend/app/modules/multiagent/{qradar_csv_import.py,closure_mapping.py}` (new), `backend/tests/test_m15_qradar_csv.py` (new), `fixtures/multiagent/*.csv` (new), `docs/evidence/M15-06a.md` (new).
- **AC:** (1) только read-only CSV, явная схема колонок и кодировка, размер строки/файла ограничен; (2) неизвестный closure-код или колонка → fail-closed, ни одна строка не загружается; (3) tenant scope и маппинг на legacy-вердикты детерминированы; (4) 0 сокетов, 0 `subprocess/eval/exec`.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_qradar_csv.py`.
- **Rollback condition:** невалидный CSV проходит, кросс-tenant утечка или неверный closure-маппинг → revert M15-06a; демо работает на fixtures.

### M15-DEMO-01 — Воспроизводимый прогон демо (dev-CLI)

- **Scope:** После `M15-06a` + `M15-03a` + `M15-05b`: выбранный маршрут — dev-CLI `scripts/m15_mvp_demo.py`; реальный отчёт Threadlinqs → гипотеза с цитатами → H1 → synthetic/обезличенный raw log → инвентарь → hunt+control AQL; изоляция 2 клиентов; явная метка `live`/`mock`; скриншоты 1440×900 и 360×800; evidence.
- **Depends on:** `M15-06a`, `M15-03a`, `M15-05b`. Исполнители: Verifier + Engineer.
- **Files touched:** `scripts/m15_mvp_demo.py`, `fixtures/multiagent/demo_*` (new), `docs/evidence/M15-demo.md` (new), `org-screens/m15/demo/*.png` (new).
- **AC:** (1) повторный прогон даёт идентичную JSON-сводку/дайджесты при одинаковых входах; (2) 2 клиента полностью изолированы (0 кросс-tenant строк); (3) метка `live`/`mock` видна в выводе и evidence, при отсутствии endpoint — fail-closed; (4) скриншоты обоих разрешений приложены; (5) 0 сокетов в mock-режиме, `socket_guard()` зелёный.
- **Verification command:** `uv run --directory backend python scripts/m15_mvp_demo.py --mode mock`; `uv run --directory backend pytest -q tests/test_m15_promotion.py`.
- **Rollback condition:** кросс-tenant утечка, скрытая метка live/mock или невоспроизводимый вывод → NO GO на демо, revert CLI/evidence.

### M15-AUTH-01 — Dev-only auth / OIDC (Later, блокер пилота)

- **Scope:** OIDC, детерминированный маппинг групп → ролей, `identity.customer_access`; **запрет `X-Dev-User` вне `development`**; обязательный блокер пилота, в демо-критический путь не входит.
- **Depends on:** `M15-07+` или `M16`, отдельный ★ GO.
- **Files touched:** `backend/app/core/auth.py`, `backend/app/modules/identity/**`, `backend/tests/test_m15_oidc.py` (new), `docs/evidence/M15-AUTH-01.md` (new).
- **AC:** (1) вне `development` заголовок `X-Dev-User` → 403, 0 обходов; (2) группы → роли детерминированно и без эскалации; (3) `identity.customer_access` ограничивает домен до разрешённых `customer_id`; (4) RLS/definer-проекции не обходятся.
- **Verification command:** `uv run --directory backend pytest -q tests/test_m15_oidc.py`.
- **Rollback condition:** любой обход аутентификации/tenant-scope → revert M15-AUTH-01, пилот заблокирован.

### M15-OPS-01 — Организационный ops-тикет in-contour endpoint (вне кода)

- **Scope:** Зафиксировать in-contour OpenAI-совместимый endpoint: владелец, модель, стенд, срок, GPU/квоты, кто платит; оформить `ADR-011-in-contour-llm-deployment.md` + ops-runbook (включая fail-closed без endpoint); старт сразу, вне кодовых тикетов.
- **Depends on:** нет (старт сразу; блокирует live-режим `M15-03a` и live-метку `M15-DEMO-01`).
- **Files touched:** docs-only: `docs/adr/ADR-011-in-contour-llm-deployment.md`, ops-runbook; **код/БД/ветки не трогать**.
- **AC:** (1) в ADR/runbook заполнены владелец, модель, pinned host+path, стенд, срок, GPU/квоты, оплата; (2) описан fail-closed без endpoint и запрет облачного fallback; (3) 0 изменений кода/миграций.
- **Verification command:** проверка наличия/полноты документов (docs-only).
- **Rollback condition:** документ откатывается отдельно, без влияния на код/БД.

---

## 3. Сводка AC и оценок

| Тикет | Слой | Новых файлов (оценка) | Ключевой AC | ★ GO |
|---|---|---:|---|---|
| M15-01 | DDL / RLS | 5 | `0049`, SQL-пробы, 0001–0048 = 0 diff | DDL + `EXPECTED_HEAD` |
| M15-02 | Контракты / YAML / Vault | 4 | детерминизм YAML, `SecretStr`, 0 производных ключа | — |
| M15-03 | In-contour LLM | 4 | kill-switch до секрета, 0 сокетов, `cloud_model_adapter` 0 diff | OQ-01=A |
| M15-04 | Tool Broker | 4 | `EXTERNAL_EXECUTE`/`HUMAN_ONLY` 403, 17 chokepoints | — |
| M15-05 | Оркестратор / память | 4 | идемпотентность, бюджет, 0 `memory.*` | — |
| M15-06 | Promotion / консолидация | 4 | точные цитаты, v2 golden 0 diff, FAIL вне H1 | — |
| M15-07 | API / OpenAPI | 4 | golden-subset additive, CI generated diff 0 | OQ-02=A |
| M15-08 | UI | ~12 | 1440×900 / 360×800, скриншоты до/после | — |
| M15-09 | Harness entry / Copilot | 2 | флаг off = байт-идентично, G0–G5/H1 не обходятся | после M14-08 |
| M15-10 | Security / pilot gate | 4 | T-1…T-7, 1269+366, denylist 0, socket_guard 0 | — |
| M15-01b…06a, M15-02c/02d/02e, M15-SVC-01, M15-SVC-01b, M15-SVC-01c, DEMO-01, AUTH-01, OPS-01 | Демо-критический путь (2026-12-31, §2A) | по тикету | см. AC §2A; `0001–0049` и frozen v2 = 0 diff | `0050` (SVC-01) / `0051` (05b), OIDC, live endpoint — отдельные GO |

---

## 4. Универсальные команды проверки (после GO на реализацию; сейчас НЕ запускались)

```powershell
# Backend targeted
uv run --directory backend pytest -q tests/test_m15_*.py

# Полный гейт (M15-10)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports

# UI
pnpm --dir apps/analyst-web lint
pnpm --dir apps/analyst-web test
pnpm --dir apps/analyst-web build

# Заморозка / добавление / секреты
node scripts/check-openapi-additive.mjs
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist
git diff --exit-code b659fe1 -- backend/alembic/versions/0037_agent_studio_runner.py backend/alembic/versions/0048_intel_notification.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/modules/harness/human_gates.py
```

**Откат на уровне вех:** до `M15-09` мультиагентный слой не подключён к harness (`HARNESS_HYPOTHESIS_MULTIAGENT=0`), любой тикет `M15-01…M15-08` откатывается `git revert` без влияния на M14-путь; `M15-01` дополнительно требует `alembic downgrade -1` с waiver `app.allow_m15_drop` и возврат `EXPECTED_HEAD=0048`. После `M15-09` сначала `HARNESS_HYPOTHESIS_MULTIAGENT=0`, затем revert `M15-09`. Реальные Threadlinqs/Vault/OIDC/LLM в гейтах не проверяются (OQ-14A).

---

## 5. Применённые Clarifications OQ-11…OQ-16 (2026-12-30, до GO на MVP)

| OQ | Ответ (кратко) | Где в тикетах |
|---|---|---|
| OQ-11 | Mapping LLM → v2 §7.1: LLM-текст только в `statement`, `assessment.{why,legitimateContrast,able.behavior,able.evidenceToLookFor,discriminators[].statement}` + проверяемый выбор `techniqueId`/`discriminator.code`; `evidence/evidenceAtoms/atomIndexes/dataRequired/coverage/novelty/quality/score/admiraltyProposal/rubric/IDs/contentDigest` — только код; `LlmCandidateDraft` расширен (`able`, `why`, `discriminator`), forbidden-поля отклоняются | M15-02 AC5; M15-06 AC6 + `test_m15_promotion_llm_text_never_overwrites_code_fields` |
| OQ-12 | In-contour endpoint сейчас отсутствует; развёртывание — отдельный ops/ADR (`M15-OPS-01`, `ADR-011-in-contour-llm-deployment`), не код M15; MVP проверяется на `MockLlmGateway` + synthetic, без реальной LLM; без endpoint — fail-closed `503/DENIED`, без облачного fallback; пилот без endpoint = «integration proof, not quality proof» | M15-03; M15-06 AC7; M15-08/M15-10 — Later |
| OQ-13 | M14-04 @ 4df7011 — Reviewer PASS + Verifier PASS, ждёт GO на merge; M14-05/07/08 не начаты; M14-06 в main (`ad80b15`), main `b659fe1`. **M15-01 стартует сразу** на `m15-multiagent` от `b659fe1` параллельно M14-04…08; merge в main — после merge M14-04…08 (0049 не вливать до M14-08); риск только `EXPECTED_HEAD`, минимизация: один коммит, `git merge-tree`, rebase | M15-01 Depends on; §1 карта коллизий |
| OQ-14 | `provider_alias != in_contour` + report/YAML/PIR → 422/403 `PROVIDER_NOT_ALLOWED_FOR_REPORT_CONTEXT` до `SecretResolver` и транспорта, 0 чтений секрета, 0 сокетов, аудит `DENIED`; `model_gateway.py::assert_provider_allowed` первым в `complete_candidates` и в `CandidateRunIn`; облачный metadata-only путь — только существующий `CloudModelAdapter`, M15 его не вызывает | M15-03 AC7 + `test_m15_model_gateway.py::test_m15_cloud_alias_with_report_context_is_denied_before_secret_and_transport` |
| OQ-15 | Бюджет — лимит потребления платформы; платит владелец инфраструктуры/клиент (self-hosted) или аккаунт клиента (in-contour шлюз к провайдеру); `cost_estimate` по pinned `MULTIAGENT_LLM_PRICE_TABLE` (локальная модель: 0 → maxTokens/maxDurationSeconds/maxToolCalls); исчерпание → fail-closed `BUDGET_STOPPED` + аудит до вызова, фактические токены/стоимость списываются после ответа; автопополнения нет; дневного/месячного tenant-лимита в MVP нет (Later, отдельная `0052+`), `maxCost` после старта не поднимается | M15-03 AC6; M15-05 |
| OQ-16 | MVP = M15-01…M15-06: рабочий серверный поток mock LLM → детерминированная проверка → promoted `HypothesisProposalBatch` v2 → готов к G2 v2/H1; без API/UI. Результат руководству: `docs/evidence/M15-06.md` + зелёные тесты + dev-CLI `scripts/m15_mvp_demo.py`; аналитик из UI/HTTP в MVP запустить не может (M15-07/08 — Later, M15-09 — после M14-08); M15-07…10 не начинаются до проверки MVP на mock/synthetic и отдельного GO; качество реальных LLM-гипотез MVP не доказывает | M15-06 AC7 + Files touched; §1 граф |

**Вне кодовых тикетов M15:** `M15-OPS-01` — развернуть in-contour OpenAI-совместимый LLM endpoint (vLLM/Ollama/self-hosted) с pinned host+path, моделью, TLS/сетью, GPU/квотами и ответственным со стороны инфраструктуры/клиента; оформляется отдельным ADR-011 (`ADR-011-in-contour-llm-deployment.md`) + ops-runbook. Не входит в MVP-код; без него MVP проверяется на `MockLlmGateway`, реальная LLM-генерация и качественный пилот не запускаются (OQ-12).

---

## 6. Scope amendments (2026-12-31)

Точечные исключения из frozen-списка §1, утверждённые планом P0 демо-критического пути. Каждое исключение действует **только** в объёме соответствующего подтикета §2A и не распространяется на остальные тикеты M15.

| Тикет | Исключение из frozen-списка §1 | Граница |
|---|---|---|
| `M15-02a` | `backend/app/integrations/threadlinqs_feed_port/{v9_mapping.py,live_adapter.py}`, `backend/app/integrations/mcp_source/egress_policy.py` + смежные read-only | только read-only `get_threat`/`search_detections`/`get_detection`, кэш, pinned destination; без авто-платного `unlock`; `cloud_model_adapter.py`/`vault_writer.py` 0 diff |
| `M15-02c` | `backend/app/integrations/threadlinqs_feed_port/credits.py` (только бюджет/окно) | бюджет = дневная норма из `account`; `450` — настраиваемый потолок (не поднимает бюджет сам); нет нормы → fail-closed; сброс — полночь `America/Toronto`, резерв закрывается в своём окне; `cloud_model_adapter.py`/`vault_writer.py`/frozen v2 0 diff |
| `M15-04a` | `backend/app/modules/hunting/aql_static_check.py` + новый парсер | только static-check одного read-only `SELECT`; `hunting/contracts.py` не трогать |
| `M15-02` | `backend/app/modules/agents/guardrails.py`, `agents/hypothesis_bridge.py` **только при необходимости**; предпочтительно новый `backend/app/modules/multiagent/tool_schemas.py` | убрать tenant-поля из LLM-схем; серверные сигнатуры и frozen v2 не менять |
| `M15-03` | новый `backend/app/modules/multiagent/skills_context.py` (загрузка APPROVED pinned skills в runtime-контекст) | `agents/**` не менять без необходимости; лимит + digest в аудит; fail-closed |
| `M15-05b` | `backend/app/modules/memory/**`, `backend/app/modules/onboarding/**` **только в объёме retention** (`retention_until`, очистка `uploaded_files.payload`) | структура/digest/аудит сохраняются; `0001–0049` не редактировать; миграция `0051` (после `0050` = SVC-01); head-pin sync — отдельным подтикетом |
| `M15-02b` | `backend/tests/test_m13_feedback_triage.py` (только тесты) | 0 изменений `backend/app/**` |
| `M15-02d` | `backend/app/modules/intel/egress_policy.py` (runtime `run_egress`), `backend/app/modules/intel/live_fetch.py` (`request_digest` глобального кэша/кредитов, `live_fetch.py:219`), `backend/app/integrations/mcp_source/egress_policy.py` (tool-aware канонизация/дайджест запроса) | **tool-aware канонизация** запроса на всех рантайм-путях: ID для id-tools (`get_threat`/`get_detection`) — включая `fetch_source_live` при заданных `global_cache`/`credit_guard` (без правки `live_fetch.py:219` запрос падает `EgressPolicyError` до сети и AC C4 не выполняется); текстовый поиск — только `QUERY_TERM_ALLOWLIST`; allowlist/pinned destination/audit/kill-switch сохранены; `preview_query` не тронут (замороженная схема ответа `additionalProperties:false`, нужен additive OpenAPI GO); `cloud_model_adapter.py`/`vault_writer.py`/frozen v2/OpenAPI `git diff --exit-code 821b539` = 0 |
| `M15-02e` | `backend/app/integrations/threadlinqs_feed_port/feed_discovery.py` (new), `backend/app/integrations/mcp_source/egress_policy.py` (только новая pinned-запись `THREADLINQS_FEED_DESTINATION = "intel.threadlinqs.com/feed.json"` рядом с платным `/mcp`), `backend/app/modules/intel/**` (объём discovery) | бесплатный `feed.json` discovery (≈50, 0 кредитов), дедуп по `external_id`, `locked:true` не кэшируется как полный threat; полный `get_threat` — только воркером `M15-SVC-01` через `run_egress`/`CreditGuard` ≤150 threats/день; **allowlist/audit/kill-switch не ослаблять**; `cloud_model_adapter.py`/`vault_writer.py`/frozen v2 0 diff |
| `M15-SVC-01` | новый `backend/app/modules/feed_sync/**`, новый `scripts/m15_sync_worker.py`, новая миграция `backend/alembic/versions/0050_*.py` + `backend/tests/sql/0050_*` (linear after `0049`, RLS ENABLE+FORCE, definer, append-only; **★ GO `0050` дан владельцем в рамках SVC-01**), `backend/tests/test_m15_sync_worker.py` (new) | `0001–0049` = 0 diff; **frozen v2** (`harness/contracts.py`, `human_gates.py`, `gates.py`, правило `contentDigest`) = 0 diff; глобальный кэш без клиентских данных; tenant — **только из job-контекста** (не из полей фида); точечный additive wrapper для вызова существующего deterministic generator/H1 **не меняет сигнатуры/поведение M14-пути**; `cloud_model_adapter.py`/`vault_writer.py` 0 diff |
| `M15-SVC-01c` | `backend/app/modules/feed_sync/fanout.py` (реальная реализация seam `HypothesisFanoutPort` → существующий `build_hypothesis_batch_v2`/H1-enqueue), `backend/tests/test_m15_sync_worker.py` (+1 тест), `docs/evidence/M15-SVC-01c.md` (new) | additive-адаптер вызывает **существующий** deterministic generator/H1-очередь (без второго генератора и обхода гейтов); `human_gates.py`/`gates.py`/`contracts.py`/frozen v2 — 0 diff; tenant — только из job-контекста; 0 LLM/0 сокетов; `0001–0050` = 0 diff; закрывает AC4 `M15-SVC-01` «existing path» (waiver 2026-01-02); блокер `M15-DEMO-01` |
| `M15-05` | контрактное дополнение `RoutingDecision` (`backend/app/modules/multiagent/routing.py`) — **аддитивно, в рамках `M15-05`** | добавлено поле `profileVersion: int` (ревизия профиля `profile.version`, **отдельно** от `definitionVersion` — версии agent-definition), чтобы решения/задачи не коллапсировали по разным ревизиям одного `profile_id`; другие тикеты не затрагивает (Reviewer P2 @ `11a364e`, закрыт `27def22`) |
| `M15-SVC-01d` | `scripts/m15_sync_worker.py` (переключение прод-entrypoint с заглушки `DeterministicHypothesisFanout` на `HarnessHypothesisFanout`), `backend/app/modules/feed_sync/**` (аддитивное расширение job-контекста/загрузчика `report.body`/pins + H1-`enqueue`), `backend/tests/test_m15_sync_worker.py` (+1), `docs/evidence/M15-SVC-01d.md` (new) | закрывает AC4 `M15-SVC-01` «existing path» **на прод-пути**; вызывает существующий `build_hypothesis_batch_v2`/H1-publish без второго генератора и обхода гейтов; `human_gates.py`/`gates.py`/`contracts.py`/`hypothesis_v2.py`/frozen v2 — 0 diff; tenant — только из job-контекста; 0 LLM/0 сокетов; `0001–0050` = 0 diff; вынесено из `M15-SVC-01c` (его Files touched/Type contracts запрещают правку скрипта и новые контракты); advisory follow-up до пилота/live, **НЕ** блокер `M15-DEMO-01` (@Chief of Staff 2026-01-02) |

**Примечание (2026-01-02, граница AC4 `M15-SVC-01c`):** AC4 `M15-SVC-01c` («Seam `HypothesisFanoutPort` заменён реальным адаптером; в проде нет no-op/заглушки») удовлетворяется в границах `M15-SVC-01c` **только на уровне seam-модуля** (`feed_sync/fanout.py`: реальный `HarnessHypothesisFanout` + тест, доказывающий H1-публикацию существующим путём). Переключение **прод-entrypoint** `scripts/m15_sync_worker.py` с заглушки `DeterministicHypothesisFanout()` (стр. 260, 299) на `HarnessHypothesisFanout` **вне scope** `M15-SVC-01c` (его Files touched = `fanout.py` + тест + evidence; Type contracts запрещают новые контракты) и вынесено в `M15-SVC-01d`. До `M15-SVC-01d` прод-путь публикует в H1 через заглушку (0 гипотез в H1 от прод-воркера). Решение @Chief of Staff (2026-01-02): `M15-SVC-01d` — advisory follow-up до пилота/live, **не** блокер `M15-DEMO-01` (демо-H1 идёт harness-путём).

**Безусловные ограничения (действуют поверх всех amendments):**
1. **Frozen v2 не трогать:** `harness/contracts.py`, сигнатуры `hypothesis_evaluation.py`, правило `contentDigest`, `hypothesis_v2.py`, `gates.py`, `human_gates.py`, `cloud_model_adapter.py`, `vault_writer.py` — `git diff --exit-code b659fe1` = 0.
2. **`main` и M14 не трогать:** development идёт на отдельной ветке; merge в `main` — только после письменного GO и после merge `M14-04…08`; `M15-09` по-прежнему после `M14-08`.
3. **Миграции:** `0001–0049` не редактировать; новые миграции — только линейные после `0049` (`0050` = M15-SVC-01, `0051` = M15-05b), с `ENABLE+FORCE RLS`, definer-проекциями и SQL-пробами; синхронизация `EXPECTED_HEAD`/head-pin'ов оформляется **отдельным подтикетом** по образцу `M15-01b`.
4. **Контур и секреты:** 0 реальных сокетов вне явного live-флага, 0 облачного fallback для отчёта/YAML/PIR/цитат, 0 секретов в аудите/логах, `EXTERNAL_EXECUTE = DENY`, denylist 0 hits, additive-only OpenAPI (`generated.ts` — только `M15-07`).
