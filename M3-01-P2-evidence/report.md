# M3-01 — финальный пакет P2 перед T5

**Ветка:** `m3-01-005-p2-fix` от `m3` = `ec97019`
**Worktree:** `.../m3-01-005-fix/cyberjab-005`
**Push/merge/deploy:** не выполнялись. `main` = `dcc826a`, `m3` = `ec97019` не двигались.

## Итог

- Закрыт P1-1: REVERSAL теперь проверяется по `adapter_call_id`, два неудачных retry дают `used=0`, `reservations=3`, `reversals=3`.
- Закрыты P2-1 (retry FAILED), P2-2 (audit реконсиляции), P2-3 (guard downgrade 0024), P2-4 (post-race reconcile).
- Добавлена идемпотентная **0025** с колоночным грантом; 0024 оставлена как в `m3`, поэтому фикс применяется и к уже мигрированным БД.
- Закрыты дешёвые P3: grant, denylist operator в CI, санитизация evidence, битая ссылка waiver-дока, starvation, post-race `job.dedupe_key`.
- `pytest` 281 passed; vitest 43 passed; Playwright 2 passed; полный gate exit 0.
- `alembic current=0025`; SQL-пробы 0018–0025 exit 0; analyst/`generated.ts`/`main.py` — нулевой diff; operator-контракт перегенерирован (+retry path).

## P1 / P2 evidence (`p2-evidence.json`)

### P1-1 — REVERSAL per attempt

Три подряд `ADAPTER_UNAVAILABLE` (initial + 2 retry): все 503, `used_units=0`, ledger `total=0`, `reservations=3`, `reversals=3`, adapter_calls `total=3`, все `FAILED`, `invoked=0`, revisions=0, retry-audit=2. Раньше `reversals` застревал на 1, а `used` рос до 3.

### P2-1 — retry после FAILED

Лимит 1: `R1` SUCCEEDED, `R2` → `FAILED/BUDGET_EXHAUSTED`. Лимит поднят до 2, `POST /ingestions/{job_id}/retry` → тот же job `SUCCEEDED`.
- `used_units=2`, ledger: `total=2`, `reservations=2`, `reversals=0`.
- adapter_calls по job: `total=2`, `failed=1`, `succeeded=1`, `invoked=1` (старый FAILED сохранён).
- `OPERATOR_INGESTION_RETRY` audit: 1 строка.
- Retry при всё ещё исчерпанном лимите → 202 `FAILED/BUDGET_EXHAUSTED`, адаптер не вызван; retry `SUCCEEDED`/`NEEDS_RECONCILIATION` → 409.

### P2-2 — audit реконсиляции

После первого drain job `NEEDS_RECONCILIATION`, после второго — `SUCCEEDED`:
- revisions=1, `MOCK_INGESTION_COMMIT` audit=1, actor = operator, `revision_id` совпадает с job, `correlation_id=p2-audit-correlation`, payload `reconciled=true`.
- `invoke_count=0`: реконсиляция не считается вторым платным вызовом.

### P2-3 — guard downgrade 0024 + идемпотентная 0025

`used_units=3` + одна ledger-строка; head 0025 сначала опущен до 0024 с security waiver:
- `alembic downgrade -1` (0024→0023) без budget waiver → exit 1, сообщение `budget history`, version остаётся `0024`, `used=3`, ledger не удалён.
- с `app.allow_budget_history_drop=true` → exit 0, version `0023`, таблицы удалены.
- `upgrade head` → `0025`, новый счёт `used=0`, ledger=0.
- Отдельные тесты: ledger-only при `used=0` тоже блокирует; 0025 идемпотентна и на уже применённой 0024 меняет гранты `table_update/table_insert/col_limit` `t/t/t` → `f/f/f`, `col_used=t`.

### P2-4 — post-race после TX2

Смоделировано состояние «stale-sweep пометил job, а TX2 уже закоммитил revision»: job `NEEDS_RECONCILIATION/AMBIGUOUS_RESULT`, `result_revision_id=NULL`, call `SUCCEEDED`, event `DONE`.
- drain → `SUCCEEDED`, revision остаётся та же, `revisions_before=after=1`, audit_before=after=1, `invoke_count=1`.
- `job.dedupe_key` восстановлен из payload и совпадает с digest revision (в пробе job был сброшен на `f*64`).
- Повторный drain → все нули; второго helper-вызова и второй audit-строки нет.

## P3 evidence

| P3 | Результат |
| --- | --- |
| P3-1 self-raisable limit | `UPDATE limit_units` → 42501; `UPDATE used_units` → 1 row (rolled back); SQL-проба 4c/4d/4e PASS |
| P3-2 starvation | 20 «ядовитых» job без payload + 1 восстановимый: drain `limit=20` → восстановимый SUCCEEDED |
| P3-3 post-race digest | `_finish_recovered_commit` пишет digest из payload; job.dedupe совпадает с revision |
| P3-4 old FAILED rename | удалено: nonce делает новый provisional уникальным, история call'ов не переписывается |
| P3-3 evidence hygiene | в evidence нет username/hostname/абсолютных путей; `run-sql-probes.ps1` использует `$PSScriptRoot` |
| P3-4 waiver doc | битая ссылка `ARCHITECTURE.md:124` убрана; добавлен статус P2-1..P2-4 и dead-end'ов |
| P3-5 CI denylist | `contracts/operator/openapi.json` добавлен в CI denylist target, `--require-all` сохранён |
| P3-6 processed | до 3×limit задокументировано в `drain_once`; семантика не менялась |
| P3-7 period | lifetime units/без месячного reset — документированное ограничение, семантика не менялась |
| dead-ends | `NEEDS_RECONCILIATION` без payload и `INVALID_PAYLOAD` явно задокументированы в waiver-доке |

## Команды / exit-коды

| Команда | Exit |
| --- | --- |
| `uv run ruff check .` | 0 |
| `uv run mypy app` | 0 (80 files) |
| `uv run lint-imports` | 0 (2 kept, 0 broken) |
| `uv run pytest -q` | 0 (281 passed) |
| `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0025`) | 0 |
| SQL probes 0018–0025 | 0 (см. `M3-01-T4-evidence/sql-probes.log`) |
| `denylist-scan --require-all` operator + analyst | 0 hits / 5 terms |
| `git diff --exit-code ec97019 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend/app/main.py` | 0 |
| `.\scripts\test.ps1 -DbTests -E2E` | 0 (281 pytest, 43 vitest, 2 Playwright) |
| P2 probe (`probe_p2.py`) | 0 |

## Non-vacuity

- P2-1: старый FAILED call остаётся (`failed=1`) рядом с новым SUCCEEDED; повторный POST без retry по-прежнему возвращает FAILED.
- P2-2: audit=1 именно после реконсиляции; до неё revisions=0/audit=0; actor и correlation проверены.
- P2-3: отказ реальный (exit 1), состояние БД не изменилось; waiver — единственный путь.
- P2-4: revision/audit не растут, `invoke_count` не меняется; повторный drain пуст.
- P3-2: без фильтра страница из 20 poison-job не дошла бы до восстановимого; тест фиксирует успех.

## Остатки / waiver

- P2-2 (T3) — 5-секундный polling дублей: waiver до async/poll-only API.
- P2-7 (T3) — общая роль `cyberjab_app` и `app.operator` GUC: owner-level решение T5.
- P3-7 — бюджет lifetime, не месячный reset: дизайн абстрактных units.
- `processed` до 3×limit — dev-drain, задокументировано.

## Откат

- Код P2-пакета удалить; operator-снимок вернуть к `ec97019`.
- 0024 downgrade теперь требует `app.allow_budget_history_drop=true`; без него rollback блокируется.
- 0023 и analyst-контракт не трогаются.
