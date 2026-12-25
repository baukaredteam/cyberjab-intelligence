# M11 H-03 — REVIEW rework 2 (round 3): проверка дельты `a7aabab..57c06e8`

- **Вердикт:** **PASS** — P0 = 0, **P1 = 0**, P2 = 2 advisory (не блокируют).
- **Подтверждено:** P1-гонка бюджета `PolicyGate.authorize` закрыта транзакционной сериализацией (независимая конкурентная проба 8 потоков + rollback + mixed advance/authorize); P2-1…P2-4 закрыты; регрессий и обхода бюджета не найдено.
- **Ветка / tip:** `m11-03-core @ 57c06e8970dcc959d95765d0d91d30a287ee1018` (`3b5b18c` fix → `3acf657` evidence → `57c06e8` docs verify) поверх `a7aabab` (BLOCK round 2); код не правился, добавлен только этот evidence-коммит.
- **База / refs:** `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` не тронут; `m11-integration @ 57b8445240c6181d5532ab30c1eca2dba4b1f910` (merge P-3, не Reviewer) не тронут; ветка не мержилась/не ребейзилась, push/merge/deploy не выполнялись.
- **Дата:** 2026-12-23.
- **Метод:** чтение дельты `a7aabab..57c06e8` (`policy_gate.py`, `gates.py`, `orchestrator.py`, тесты, evidence), целевой pytest, ruff/mypy/lint-imports, статический diff замороженных файлов/контрактов, собственный HTTP/DB/threading-пробник на disposable `cyberjab_test @ 0045` (временный скрипт вне репозитория; БД после пробников очищена: `harness.* = 0/0/0/0`, `alembic_version=0045`, advisory-локов в `pg_locks` = 0).

---

## 1. Закрытие P1 round 2 (гонка бюджета `PolicyGate.authorize`)

### Что изменено

- `backend/app/modules/harness/policy_gate.py:432-435` — до чтения `authorized_run`, событий и расчёта `spent` берётся `pg_advisory_xact_lock(hashtextextended('harness.policy:<customer_id>:<run_id>', 0))`; блокировка транзакционная и живёт до `commit`/`rollback`.
- Только после неё читаются run/события (`:436-466`) и вызывается `_record` (`:469-477`), который пишет `TOOL_DECISION` + аудит в той же транзакции; DDL/миграций нет (`0045` не менялся).

### Независимые конкурентные пробы (собственные, не тесты Engineer/Verifier)

| Проба | Результат |
| --- | --- |
| **8 потоков, `maxToolCalls=1`** (8 отдельных `Session`, `threading.Barrier(8)`) | **1 `ALLOW/ALLOWED` + 7 `STOP/budget_stopped`**; ошибок/зависших потоков 0; в БД 8 `TOOL_DECISION` (1 ALLOW + 7 STOP), 8 аудитов (1 ALLOW), `seq=[1..9]` без пропусков; advisory-локов после commit — **0** |
| **8 потоков, `maxToolCalls=2`** | **2 `ALLOW/ALLOWED` + 6 `STOP/budget_stopped`**; в БД 2 ALLOW + 6 STOP; advisory-локов — **0** |
| **Rollback во время удержания lock** | Поток A в незакоммиченной транзакции получает `ALLOW` и держит advisory-lock; поток B блокируется (`blocked_while_held=true`, `pg_locks` показывает 2 advisory-записи: granted+waiting); после `rollback` A поток B проходит → `ALLOW`; в БД ровно 1 ALLOW-event и 1 аудит (откатившийся ALLOW не сохранился и бюджет не списал); advisory-локов после — **0** |
| **Смешанная нагрузка: `advance` + `authorize` на одном run, 5/5 прогонов** | Все 5 раз: advance `ok S1`, authorize `ALLOW/ALLOWED`, ошибок/зависших потоков/deadlock нет; в БД `(artifact=1, gate=1, events=4, tool_audit=1)`; advisory-локов после — **0** |
| **Два параллельных `advance` на одном run** | Ровно один `ok S1`, второй `STALE_RUN_REVISION`; в БД `(runs=1, artifacts=1, gates=1, events=3)`; advisory-локов — **0** |

**Вывод:** гонка round 2 (8/8 `ALLOW` при `maxToolCalls=1`) больше не воспроизводится; бюджет не переполняется, lock освобождается на commit и rollback, текущие пути `advance`/`authorize` не дают взаимной блокировки.

---

## 2. P2 round 2 — подтверждение закрытия

| Пункт | Проверка | Результат |
| --- | --- | --- |
| **P2-1** клиентские `relevance.factors` | Поддельные factors на `UNKNOWN`-отчёте; честный запрос | Закрыт: fake → **409**; в артефакте и `gateResult.details.factors` только серверные `["geography:MATCH","platform:UNKNOWN","sector:MATCH","siem_inventory:UNKNOWN"]`. Код: `orchestrator.py:83-88,492-500`; `gates.py:122-143`. |
| **P2-2** `ANALYST_QUESTION`/`PRIOR_OUTCOME` без report-пина | Оба триггера без report-пинов | Закрыт: **200**, `NEEDS_CONTEXT`, run `WAITING_HUMAN/S0`, `reportId=null`; при этом `REPORT_REVISION` с null-пинами по-прежнему отклоняется контрактом (422). Код: `orchestrator.py:416-459`. |
| **P2-3** `actor_kind='ROOT'` в DB-пути | Прямой `PolicyGate(session).authorize(... actor_kind="ROOT")` | Закрыт: `DENY/UNKNOWN_ACTOR_KIND`, `event_id=None`, событий `TOOL_DECISION` в `run_events` — 0, в аудите 1 запись `DENY/UNKNOWN_ACTOR_KIND`. Код: `policy_gate.py:326-329,256-257`. |
| **P2-4** ранний run-lock в `advance` | Параллельные `advance` + порядок SQL | Закрыт: `orchestrator.py:237-244,393-406` берёт `harness.next_run_event_seq` (внутри `FOR UPDATE`) до повторного чтения run/событий; два параллельных advance сериализуются, один получает `S1`, второй `STALE_RUN_REVISION`, дублей артефактов/гейтов/событий нет. |

---

## 3. Advisory P2 (не блокируют PASS; важно для H-04)

### P2-1 — Потенциальная инверсия порядка блокировок при вызове `PolicyGate` из стадии внутри `advance` (H-04)

- **Где:** `orchestrator.py:240,393-406` — `advance` теперь держит row-lock `runs` (`next_run_event_seq`) до конца транзакции; `policy_gate.py:432-435` — `authorize` сначала берёт advisory-lock, а row-lock (`next_run_event_seq` в `_record`, `:338-341`) — позже.
- **Сценарий (пока не в H-03, но станет актуальным в H-04):** если стадия внутри `advance` (уже держащего row-lock) вызовет `PolicyGate.authorize`, а параллельно другой вызов `authorize` для того же run успеет взять advisory-lock и будет ждать row-lock в `_record`, получится цикл ожидания (row→advisory против advisory→row) и PostgreSQL deadlock (40P01). В H-03 `advance` не вызывает `PolicyGate`, поэтому в текущих 5 смешанных прогонах deadlock не наблюдался.
- **Фикс до H-04:** унифицировать порядок — брать тот же advisory-lock (`harness.policy:<customer>:<run>`) в `_lock_run`/`advance` **до** `next_run_event_seq`, либо не удерживать row-lock при вызове `PolicyGate`; покрыть тестом «advance со стадией, вызывающей PolicyGate» + параллельный `authorize`. Это не дефект текущего H-03, но обязательный контур для H-04.

### P2-2 — Отложенные scope-хвосты H-03 без изменений

- Атомарный token/cost-бюджет и фактические вызовы `PolicyGate` стадиями S1–S7 — H-04 (в H-03 нет LLM/стадий; явно отложено в `M11-H-03-rework2.md`).
- `H3 REQUEST_CHANGES → S7` — H-07 + аддитивная миграция `cas_run_state`; сейчас registry не рекламирует запрещённый БД переход.
- Bounded-пагинация timeline — H-04/H-08; контракт не менялся.

---

## 4. Что проверено статически/тестами

| Проверка | Результат |
| --- | --- |
| `pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py` (disposable `cyberjab_test @ 0045`) | exit **0**, **42 passed, 1 warning** (29 H-03 + 13 H-02) |
| `ruff check .` / `mypy app` / `lint-imports` | exit **0**: `All checks passed!`, `Success: no issues found in 181 source files`, `Contracts: 2 kept, 0 broken` |
| `git diff --check a7aabab..57c06e8` | exit **0** |
| Замороженные `0043/0044/0045`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/{definitions,runs,sessions}.py` против `1074973` | exit **0**, diff пуст |
| Контракты `contracts/analyst/openapi.json` / `generated.ts` относительно `a7aabab` | exit **0**, не менялись; структурный diff OpenAPI базы `1074973` → HEAD: `removed 0 added 18 changed 0` (`+5 paths`, `+13 schemas`) |
| AST-скан импортов `harness/*.py` + `harness_routes.py` | 9 файлов, 98 импортов; `socket/requests/httpx/urllib/aiohttp/openai/anthropic/http/ssl/subprocess` — **0** |
| Состояние БД после пробников | `harness.runs/run_events/artifacts/gate_results = 0/0/0/0`, `alembic_version=0045`, advisory-локов 0 |

## 5. Не проверялось / ограничения

- Полный `scripts/test.ps1 -DbTests -E2E` Reviewer не перезапускал; опираемся на `docs/evidence/M11-H-03-rework2-verify.md` (exit 0, 1178 pytest / 85 vitest / 15 Playwright).
- Живые LLM/Threadlinqs/QRadar/Vault и P-4 не проверялись (вне scope H-03); remote CI/push/merge/deploy не выполнялись.
- Сценарий deadlock из P2-1 не воспроизведён в H-03, потому что `PolicyGate` ещё не вызывается из `advance`; это проектная проверка для H-04, не блокер текущей дельты.

## 6. Итог

**PASS**: P0/P1 = 0; P1-гонка бюджета закрыта и подтверждена независимой конкурентной пробой (8 потоков, rollback, смешанный advance/authorize); P2-1…P2-4 round 2 закрыты; новых P1/регрессий в дельте `a7aabab..57c06e8` не найдено. Merge/push/deploy не выполнялись.
