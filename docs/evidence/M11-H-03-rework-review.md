# M11 H-03 — REVIEW rework (two-axis + interrogate): проверка дельты `458cb61..3cf28fd`

- **Вердикт:** **BLOCK** — P0 = 0, **P1 = 1** (новая гонка бюджета в `PolicyGate.authorize`), P2 = 4.
- **Подтверждено:** прежние блокеры **P1-1…P1-4 закрыты**; P2-1/P2-2/P2-5 закрыты; изменения не ломают контракты и замороженные файлы.
- **Ветка / tip:** `m11-03-core @ 3cf28fd918fef7508b628deb4a4ec9cddfcd2c9f` (`e9b5eb3` fix → `7272d95` evidence → `3cf28fd` docs verify) поверх `458cb61` (review BLOCK).
- **База ревью:** `m11-integration @ 1074973` (на момент старта ревью; в ходе ревью ref `m11-integration` обновлён другим процессом до `57b8445` — merge P-3; Reviewer его не менял); `main @ b52a1cc` не тронут. Наш `HEAD` и `m11-03-core` не менялись.
- **Дата:** 2026-12-23.
- **Метод:** чтение диффа `458cb61..3cf28fd` (8 файлов + evidence), целевой pytest, ruff/mypy/lint-imports, статический diff замороженных файлов/контрактов, собственный HTTP/DB/threading-пробник на disposable `cyberjab_test @ 0045` (временный скрипт вне репозитория, не коммитился; после пробников `harness.runs/run_events/artifacts/gate_results = 0/0/0/0`, `alembic_version = 0045`).

---

## 1. Блокирующая находка (P1)

### P1-1 — Гонка `PolicyGate.authorize`: бюджет `maxToolCalls` переполняется параллельными вызовами

- **Где:** `backend/app/modules/harness/policy_gate.py:429-452` — `authorize` читает `authorized_run` и `fetch_events`, затем считает `spent` и вызывает `_decide` **без блокировки run**; `:462-470` вызывает `_record`. Блокировка строки run появляется только внутри `_record` при `harness.next_run_event_seq` (`:334-341`), то есть **после** того, как решение `ALLOW` уже принято по старому снимку событий.
- **Сценарий отказа:** run с `maxToolCalls=1`; два и более одновременных вызова `PolicyGate.authorize` (например, параллельные `advance`/tool-calls одной стадии) читают `spent.maxToolCalls=0`, каждый получает `ALLOW`; затем `next_run_event_seq` лишь сериализует запись событий, но не пересчитывает бюджет. В результате число разрешённых вызовов и событий `TOOL_DECISION/ALLOW` превышает лимит run. Для `GENERATE` это означает превышение разрешённого числа обращений к модели до того, как оркестратор увидит перерасход.
- **Доказательство (runtime, без monkeypatch):** создан run с `maxToolCalls=1`; 8 потоков с отдельными `Session`, синхронизированные барьером перед вызовом `PolicyGate(session).authorize(...)`, все получили `ALLOW/ALLOWED` (8/8); в БД записано **8** событий `TOOL_DECISION` с `verdict=ALLOW` и **8** аудитов `HARNESS_TOOL_DECISION/ALLOW`. Последовательный контроль на таком же run: первый вызов `ALLOW`, второй `STOP/budget_stopped`.
- **Почему это P1:** прямое нарушение инварианта бюджета из §0.3/§3.8 спеки и критерия ревью «бюджет/счётчики и лимиты (нельзя обойти/переполнить)»; исправление P1-1 сделало `authorize` авторитетным, но его проверка бюджета осталась read-compute-write без сериализации.
- **Конкретный фикс:** сериализовать решение по run до чтения событий: взять транзакционную блокировку строки run (например, `harness.next_run_event_seq` или отдельный definer `lock_run` / advisory xact lock по `(customer_id, run_id)`) в начале `authorize` после проверки tenant/наличия run и удерживать до commit; затем читать события и считать `spent` под этой блокировкой. Альтернатива — единый DB-definer, который атомарно проверяет бюджет и вставляет `TOOL_DECISION`. Дополнительно: в `Orchestrator.advance` брать run-level lock до стадий (как требует §3.2/§3.8 и H-03), чтобы будущие побочные эффекты стадий H-04 не выполнялись до CAS. Добавить тест с 2–8 параллельными сессиями на `maxToolCalls=1` (ожидается 1 `ALLOW` + остальные `STOP`).

---

## 2. Подтверждение закрытия прежних P1/P2

| Прежний пункт | Проверка | Результат |
| --- | --- | --- |
| **P1-1** `PolicyGate.authorize` fail-open | Терминальный `CANCELLED` run, вызов без доверенных аргументов; `session=None`; pure `evaluate`; DB-путь | Закрыт: `authorize` требует session (`RuntimeError` при None), сам читает `authorized_run`/события/бюджет; на `CANCELLED` → `DENY/RUN_TERMINAL`, `audit_id` есть, `TOOL_DECISION` events = 0. В коде нет прежних optional trusted-параметров. |
| **P1-2** поддельные пины profile/inventory | `profileDigest="f"*64`, `inventoryDigest="e"*64`, чужой `PROFILE_B`, затем честный `RunContext` | Закрыт: 409 `PROFILE_DIGEST_MISMATCH`, 409 `INVENTORY_DIGEST_MISMATCH`, 403 `ARTIFACT_PIN_FORBIDDEN` с аудитами; 0 артефактов/гейтов; честный advance → 200 `S1`. Проверка идёт до `append_artifact` через `revision_state` + `authorized_latest_report` (`orchestrator.py:382-492`). |
| **P1-3** клиентский relevance | Отчёт `UNKNOWN`, клиентский `MATCH`; затем честный `UNKNOWN` | Закрыт по outcome/ruleVersion: 409 `RELEVANCE_MISMATCH` + аудит; честный → 200 `NEEDS_CONTEXT`. Сервер считает `gate_relevance` (`orchestrator.py:432-458`), `evaluate_g0` сверяет authoritative outcome/ruleVersion (`gates.py:121-136`). Остаточный P2 по `factors` — ниже. |
| **P1-4** сырой `arg_digest` в аудите | `arg_digest="api_key=SYNTHETIC_REVIEW_RAW_SECRET"`; валидный 64-hex digest | Закрыт: невалидный → `DENY/INVALID_ARG_DIGEST`, canary отсутствует в `run_events`/`audit_events`; валидный → `ALLOW`, сохранён только `argDigest`. `_safe_payload` (`policy_gate.py:189-208`) эхо-пишет только allowlisted значения. |
| **P2-1** FK 23503 → 500 | `artifact_store.py:138-143` + HTTP-путь с чужим пином | Закрыт: `23503` мапится в `HarnessAdvanceBlocked("ARTIFACT_PIN_NOT_FOUND")`; HTTP-путь с чужим/несуществующим пином → 403 + аудит (pre-check), 500 нет. |
| **P2-2** kill-switch vs stale CAS | `HARNESS_KILL_SWITCH=true` + случайный `expectedRevisionId` | Соответствует согласованному rework-поведению: 200 `FAILED` + `KILLED` + аудит как независимый emergency stop; обычный stale без kill-switch → 409 (проверено тестами/Verifier). |
| **P2-3** H3→S7 в registry | `registry.py:115-121` | Registry больше не рекламирует запрещённый `0045` переход (`H3 REQUEST_CHANGES` → `InvalidTransition`); полноценный возврат отложен до H-07 с аддитивной миграцией — принято как scope-ограничение H-03. |
| **P2-4** бюджет/PolicyGate | `orchestrator.py:303-319,335-380`; `compute_budget_spent` учитывает только `ALLOW` | Частично закрыт: `stop_for_budget` → `FAILED/budget_stopped` + аудит; DENY/STOP не списывают `maxToolCalls`; `advance` ловит перерасход `>` и stage-бюджет. Token/cost-учёт и вызов PolicyGate стадиями явно отложены в H-04 (в H-03 нет LLM/стадий) — приемлемо для H-03, но гонка из P1-1 выше должна быть закрыта в H-03. |
| **P2-5** N+1 `list_runs` | `run_service.py:118-149,245-253,380-392` | Закрыт на уровне round-trip: список считается одним SQL с `LEFT JOIN LATERAL` по `authorized_run_events`, без per-run Python-запросов. Bounded-пагинация timeline отложена в H-04/H-08 (контракт не менялся) — принято. |

---

## 3. P2 / наблюдения (не блокируют сами по себе, но требуют решения)

### P2-1 — `relevance.factors` остаётся клиентским и сохраняется в артефакте без сверки

- **Где:** `orchestrator.py:448-454` и `gates.py:123-129` сверяют только `outcome` и `ruleVersion`; `contracts.py:204-217` принимает `factors` как свободные строки; `gate_eval.details` factors не содержит, а `RunContext.body.relevance.factors` пишется как прислал клиент.
- **Сценарий/доказательство:** при реальном `UNKNOWN` клиент передаёт `factors=["totally-fake-factor"]` с корректными `outcome/ruleVersion` → HTTP **200**, `NEEDS_CONTEXT`, в сохранённом артефакте `factors` = `["totally-fake-factor"]`. Это не обходит исход G0, но загрязняет аудит/артефакт и будущие объяснения/входы стадий.
- **Фикс:** вычислять канонические factors сервером из `gate_out.factors` (или нормализованный список кодов) и либо перезаписывать `RunContext.relevance.factors` перед `append_artifact`, либо отклонять несовпадение `409`; в `G0 details` включать только серверные значения.

### P2-2 — `ANALYST_QUESTION`/`PRIOR_OUTCOME` без report-пина теперь всегда 409 `REPORT_PIN_REQUIRED`

- **Где:** `orchestrator.py:390-397` безусловно требует `reportId/reportRevisionId/reportDigest`; при этом `contracts.py:267-278` разрешает все три `None` для любого trigger kind, кроме `REPORT_REVISION`.
- **Сценарий/доказательство:** создан run `ANALYST_QUESTION` без report-пина (валидный по контракту `RunContext`), `advance` → **409**, аудит `REPORT_PIN_REQUIRED`.
- **Оценка:** если по дизайну S0 всегда обязан пинить отчёт (даже для T2/T3), нужно синхронизировать контракт/валидатор, чтобы невалидный RunContext отсекался на 422, а не проходил модели и падал 409 на gate. Если T2/T3 могут идти без отчёта — это регрессия для этих триггеров, требующая отдельного relevance-пути без report. Сейчас поведение задокументировано только в rework evidence, не в контракте.

### P2-3 — DB-путь `PolicyGate.authorize` подменяет `UNKNOWN_ACTOR_KIND` на `RUN_TERMINAL`

- **Где:** `policy_gate.py:326-328` разрешает запись `TOOL_DECISION` для активного run даже при невалидном `actor_kind`; `:342-357` передаёт `actor_kind='ROOT'` в `append_run_event`, CHECK `0045:1521` даёт `23514`; `:359-366` трактует любой `23514` как `DENY/RUN_TERMINAL`.
- **Сценарий:** прямой `authorize` с `actor_kind="ROOT"` → итог `DENY/RUN_TERMINAL` и аудит, хотя `evaluate` даёт `UNKNOWN_ACTOR_KIND`; поведение fail-closed, но reason code в аудите неточен. Verifier это уже отметил как observation.
- **Фикс:** не пытаться писать run-event при заведомо невалидном `actor_kind`/payload (`can_emit_event` с проверкой `actor_kind in _ACTOR_KINDS`), либо различать 23514 по constraint/контексту; в аудит сохранять исходный `UNKNOWN_ACTOR_KIND`.

### P2-4 — `Orchestrator.advance` не берёт ранний `SELECT ... FOR UPDATE`; сериализация остаётся только на записях/CAS

- **Где:** `orchestrator.py:230-333` читает run/events и проходит kill-switch/бюджет/stage-проверки без блокировки; первые блокирующие операции — внутри `append_artifact`/`next_run_event_seq`/`cas_run_state`. Это не дало порчи данных в H-03 (CAS/rollback), но именно отсутствие ранней блокировки делает возможной гонку P1-1, когда H-04 добавит вызовы PolicyGate/LLM до записи артефакта.
- **Фикс:** взять run-level lock в начале `advance` (через definer/lock-функцию, т.к. прямой SELECT к `harness.runs` запрещён runtime-роли) и удерживать до commit; после получения блокировки перечитать estado/события. Это также соответствует §3.2/§3.8 и формулировке H-03 «`advance` с `SELECT ... FOR UPDATE` и CAS».

---

## 4. Проверено (команды/результаты)

| Проверка | Результат |
| --- | --- |
| `pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` (disposable `cyberjab_test @ 0045`) | exit **0**, `35 passed, 1 warning` (22 H-03 + 13 H-02) |
| `ruff check .` / `mypy app` / `lint-imports` | exit **0**: `All checks passed!`, `Success: no issues found in 181 source files`, `Contracts: 2 kept, 0 broken` |
| `git diff --check 458cb61..3cf28fd`; `git diff --exit-code 458cb61..3cf28fd -- openapi.json generated.ts` | exit **0**: контракты rework не менялись |
| Замороженные `0043/0044/0045`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/{definitions,runs,sessions}.py` против `1074973` | exit **0**, diff пуст |
| AST-скан импортов `harness/*.py` + `harness_routes.py` | 9 файлов, 98 импортов; `socket/requests/httpx/urllib/aiohttp/openai/anthropic/http/ssl/subprocess` = **0** |
| Собственный пробник (HTTP/DB): P1-1..P1-4, forged factors, `ANALYST_QUESTION` без report, kill-switch stale, race | результаты в §2–§3; БД после пробников очищена (`0/0/0/0`, `0045`) |
| Полный `scripts/test.ps1 -DbTests -E2E` | не перезапускался Reviewer; опираемся на `M11-H-03-rework-verify.md` (exit 0, 1171 pytest / 85 vitest / 15 Playwright). |

## 5. Что осталось непроверенным / отложенным

- Полный E2E/Playwright и remote CI Reviewer не перезапускал; живые LLM/Threadlinqs/QRadar/Vault и P-4 не проверялись (вне scope H-03).
- Конкурентный сценарий **двух параллельных advance** с реальным CAS/rollback не прогонялся; гонка бюджета в `PolicyGate.authorize` воспроизведена 8 потоками. После исправления P1-1 нужен отдельный тест на параллельный `authorize` + стресс `advance`.
- Отложено и принято как scope H-03: атомарный token/cost-бюджет и вызов PolicyGate стадиями (H-04), H3 `REQUEST_CHANGES→S7` с аддитивной миграцией (H-07), bounded-пагинация timeline (H-04/H-08).

## 6. Итог

**BLOCK**: P1-1…P1-4 закрыты, но новая гонка `PolicyGate.authorize` (P1-1 в этом документе) позволяет превысить `maxToolCalls` и выпустить больше `ALLOW`-решений, чем разрешено бюджетом run. До сериализации выдачи разрешений (lock/атомарный definer) ветка `m11-03-core` не готова к PASS. Merge/push/deploy не выполнялись.
