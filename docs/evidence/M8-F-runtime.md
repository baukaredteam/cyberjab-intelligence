# M8-F — tenant-safe report revision projection (0042, фикс P2-3)

Статус: **реализовано в изолированной ветке; проверки выполнены; merge/PR/push не выполнялись.**
Дата: 2026-12-10, America/Los_Angeles (UTC-08:00). Код и идентификаторы — английские, отчёт — русский.
Rework перед merge: добавлен индекс `ix_intel_link_report_digest_status` по finding'у Reviewer P2-B1
(seq-scan в ветке `NOT EXISTS … LINKED`); см. §1.3.

## 0. Ветка, база, SHA

- Worktree: `C:\Users\b.tole\.openmausbot\task-workspaces\f16bafc7-e02c-4127-a28a-b085d17583c5\f6baa646-b460-4dfb-9718-4605e4b78779\cyberjab-m8-f-tenant`
- Ветка: `m8-f-tenant-report-revision`
- База: `m8-integration` @ `594f1601c9a467379a9b8e7f39a4968b3cb3a9ea` (head 0041)
- Реализация: `40821a3ac41ee84ee877fa93c340fbbf29c8bb89` (`feat(M8-F): tenant-scoped report revision projection (0042)`)
- Rework P2-B1: `b6731f7249c4d23c0ab129586660c344a6eed310` (`feat(M8-F): index the LINKED lookup on the link journal (P2-B1)`)
- Migration head: **0042**
- `main` (remote, `git ls-remote origin refs/heads/main`): `69ac34a2dfce9a3ce6e8ee929985265ea734227f` — **не тронут**
- Спека: `M8-F-tenant-report-revision-spec.md` (locked, вариант c), решения владельца OQ-1..OQ-4 от 2026-12-10.

## 1. Что реализовано

| Файл | Действие |
| --- | --- |
| `backend/alembic/versions/0042_m8_f_tenant_report_revision.py` | new — единственный DDL-юнит |
| `backend/tests/test_m8f_tenant_report_revision.py` | new — 17 тестов (tenant A/B, аномальный порядок, 404, grants, индекс, guard, recovery) |
| `backend/tests/test_m8c_report_link.py` | edit — `HEAD_REVISION=0042`; OPEN-тест снят, заменён tenant-scoped проекцией |
| `backend/tests/sql/0042_tenant_report_{seed,probe,cleanup}.sql` | new — SQL-пробы A/B/404 |

Не тронуто (diff = 0, см. §5): `reassessment_service.py`, `feed_ingestion.py`, `report_link.py`, `0003/0023/0034/0035/0039/0040/0041`, `main.py`, `operator_main.py`, контракты OpenAPI, `generated.ts`, `App.tsx`, `ci.yml`, `test.ps1`, `m3-e2e-prepare.mjs`, M8-D файлы.

### 1.1 Контракт 0042

- `intelligence.authorized_latest_report(p_report_id uuid, p_customer_ids uuid[])` — каноническое тело.
  Ревизия авторизуется revision-level: по `(report_id, content_digest)` есть `LINKED`-событие в
  `intel.feed_report_link_events` с `customer_id` из `p_customer_ids ∩ app.current_customer_ids()`.
- Fallback только для ревизий без `LINKED`-события (operator 0023 / legacy): report-level гейт
  `relevance.matches`, как в 0017.
- `intelligence.authorized_latest_report(report_id uuid)` — обёртка, имя аргумента сохранено
  (`report_id`, тело через `$1`), `SELECT * FROM ...($1, app.current_customer_ids())`; M7-вызовы
  не изменены ни на байт.
- `RETURNS TABLE` — те же 10 колонок; `LANGUAGE sql STABLE SECURITY DEFINER`;
  `SET search_path = intelligence, relevance, intel, pg_catalog`; `ORDER BY revision_no DESC LIMIT 1`.
- `REVOKE ALL ... FROM PUBLIC` + `GRANT EXECUTE ... TO cyberjab_app` для обеих сигнатур.
- `p_customer_ids IS NULL` или пустой `app.customer_ids` → 0 rows (fail-closed).
- Никаких `ALTER TABLE` на `intelligence.reports/report_revisions/source_refs`,
  `intel.feed_items`, `intel.feed_report_link_events`; никаких `UPDATE`/backfill.

### 1.2 Guard и откат

- Guard — **первое выражение** `downgrade()`, до любого DDL:
  `app.allow_m8_f_drop=true` требуется, если в журнале есть строки `LINKED`.
- Downgrade после waiver: `DROP FUNCTION IF EXISTS ...(uuid, uuid[])`, `DROP INDEX IF EXISTS
  intel.ix_intel_link_report_digest_status` + восстановление тела 1-арг функции verbatim из 0017;
  строки БД не удаляются.
- Повторный `upgrade head` идемпотентен (`CREATE OR REPLACE` для обеих сигнатур,
  `CREATE INDEX IF NOT EXISTS` для индекса).

### 1.3 Индекс журнала (P2-B1, rework перед merge)

Finding Reviewer P2-B1: обе ветки проекции фильтруют журнал по
`(report_id, report_digest, status)`, а в 0041 индексов на эту тройку нет (там только
`(customer_id, created_at DESC, id)` и `(customer_id, feed_item_digest)`), поэтому
`NOT EXISTS … LINKED` шёл seq-scan'ом по всему журналу.

DDL — первое выражение `upgrade()`, до функций:

```sql
CREATE INDEX IF NOT EXISTS ix_intel_link_report_digest_status
    ON intel.feed_report_link_events (report_id, report_digest, status);
```

- Имя детерминированное, в стиле 0041 (`ix_intel_link_*`).
- `IF NOT EXISTS` → повторное или частичное применение 0042 идемпотентно.
- Обычный `CREATE INDEX`, не `CONCURRENTLY`: последний не работает внутри транзакции
  Alembic. Журнал append-only, поэтому DDL — короткий metadata lock (запись стоит на
  время сборки индекса); для текущего объёма приемлемо. При росте журнала вынести в
  отдельную миграцию с `CONCURRENTLY` — вне M8-F.
- `downgrade()`: guard `app.allow_m8_f_drop` остаётся **первым** выражением; после него
  `DROP INDEX IF EXISTS intel.ix_intel_link_report_digest_status`, затем
  `DROP FUNCTION ...(uuid, uuid[])` и восстановление тела 0017 дословно. Без waiver
  downgrade отказывает до любого DDL — индекс, функции и строки не двигаются.

Покрытие: `test_link_lookup_index_is_added_idempotently_and_dropped` (DDL в исходнике,
порядок guard → DROP INDEX) и `test_link_lookup_index_exists_and_a_waived_downgrade_drops_it`
(каталог: точный набор колонок; повторный `CREATE INDEX IF NOT EXISTS` → ровно 1 индекс;
waived downgrade → индекса нет; `upgrade head` → снова есть). Проба S2 проверяет индекс
через `pg_indexes` от лица `cyberjab_app`.

`EXPLAIN`, честно:

- На пустом/крошечном журнале план остаётся `Seq Scan on feed_report_link_events` —
  планировщик справедливо игнорирует индекс на пустой таблице; «индекс ускорил пустой
  журнал» не утверждается.
- Тот же предикат на scratch-таблице той же формы с тем же составным индексом, 50 000
  строк: `Index Only Scan using tmp_link_report_id_report_digest_status_idx`,
  `Index Cond: (report_id = … AND report_digest = … AND status = 'LINKED')`. То есть при
  реальном объёме журнала ветка `LINKED` идёт по индексу.

## 2. SQL-пробы (disposable `cyberjab_test`)

Команды (psql 18, `-v ON_ERROR_STOP=1` для seed/cleanup):

| # | Команда | Exit | Итог |
| --- | --- | --- | --- |
| S1 | `psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0042_tenant_report_seed.sql` | **0** | `0042 seed: rows, functions and head are in place` |
| S2 | `psql "$APP_URL" -f backend/tests/sql/0042_tenant_report_probe.sql` | **0** | `ALL 0042 TENANT REPORT CHECKS PASSED` (18 PASS, 0 FAIL) |
| S3 | `psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0042_tenant_report_cleanup.sql` | **0** | `0042 cleanup: synthetic fixtures removed` |

Смысл проб (все PASS):

- **tenant A/B, один report** (`42101`): A видит только `revision_no=1` / digest `a…a`, B — только
  `revision_no=2` / digest `b…b`; чужая строка не возвращается (`bool_and(content_digest = …)`).
- **аномальный порядок fetch** (`42102`): B получил `revision_no=1`, A — `2`; каждый видит только
  свой digest (`d…d` / `c…c`).
- **чужой report** (`42104`, линк только у B): у A — `0 rows`.
- **поддельный scope**: `app.customer_ids=A`, аргумент `{B}` → `0 rows`; `NULL` → `0 rows`;
  пустой `app.customer_ids` → `0 rows`.
- **legacy/operator** (`42103`, без `LINKED`, match только у A): A видит `e…e` через match-гейт,
  B — `0 rows`.
- **1-арг форма (M7)**: A получает свой digest на shared report; на чужом report — `0 rows`.
- **ACL/definer**: обе сигнатуры существуют, `SECURITY DEFINER`, `search_path` содержит `intel`,
  10 OUT-колонок, у `cyberjab_app` есть EXECUTE, у `PUBLIC` — нет.
- **индекс (rework)**: `ix_intel_link_report_digest_status` есть в `pg_indexes` и покрывает
  `(report_id, report_digest, status)` — проверено от лица `cyberjab_app`.

## 3. Pytest (exit codes — реальные)

Окружение: `TEST_DATABASE_URL(_MIGRATOR)` → `cyberjab_test`, роли `cyberjab_app` / `cyberjab_migrator`.

| # | Команда | Exit | Итог |
| --- | --- | --- | --- |
| P1 | `EXPECTED_HEAD=0042 node scripts\m3-e2e-prepare.mjs` | **0** | `M3 test database prepared at head 0042.`; в логе `0039 -> 0040 -> 0041 -> 0042` |
| P2 | `uv run --directory backend pytest -q -k "m8f or 0042"` | **0** | `17 passed, 806 deselected, 1 warning` |
| P3 | `uv run --directory backend pytest -q tests/test_m8c_report_link.py` | **0** | `21 passed, 1 warning` |
| P4 | `uv run --directory backend pytest -q tests/test_reassessment.py tests/test_match_override.py` | **0** | `26 passed, 1 warning` (M7 blast radius) |
| P5 | `uv run --directory backend pytest -q -k "m8c or 0041"` | **1** | `2 failed, 21 passed, 798 deselected` — см. §3.1 |
| P6 | `uv run --directory backend pytest -q -k "reassessment or match_override or m7 or relevance"` | **1** | `147 passed, 638 deselected, 36 errors` — см. §3.2 |

### 3.1 Единственный red по существу задачи: stale head-pin 0041

Падают ровно два теста в `backend/tests/test_0041_downgrade_guard.py`:

- `test_journal_history_blocks_the_downgrade_until_the_owner_waives`
- `test_a_repeated_upgrade_does_not_duplicate_the_journal`

Причина — не поведение 0041, а константа файла `HEAD_REVISION = "0041"`:
`assert '0042' == '0041'` в `_ensure_head` (строка 71). Файл **не менялся** в M8-F: обновление
head-pin'ов 0041 → 0042 — зона **M8-E** (по спеке §6 и M8-tickets §6).

Что 0041-guard при этом жив (ручная проверка на disposable DB):

1. downgrade 0042 → 0041 с waiver `app.allow_m8_f_drop=true`: exit **0**, `alembic current = 0041`.
2. `alembic downgrade -1` **без** waiver: exit **1**,
   `0041 downgrade drops feed report link audit history; set app.allow_m8_c_drop=true with an owner waiver`;
   `alembic current` остался `0041`, схема не сдвинулась.
3. `alembic upgrade head`: exit **0**, `0042 (head)`.

### 3.2 Pre-existing red: head-pins 0040 в 23 модулях

36 errors — все `ERROR at setup ... assert '0042' == '0040'`. На базе `594f160` эти же модули уже
были красными: head был 0041, а `HEAD_REVISION = "0040"` (например `test_m7a_feed.py`,
`test_m8a_egress_policy.py`, `test_0023..0040_downgrade_guard.py`). M8-F не меняет эти файлы;
их обновление — M8-E. Регрессия M7/L7 по существу проверена отдельно (P4, 26 passed).

## 4. Guard 0042: отказ / waiver / восстановление

| # | Действие (при наличии `LINKED`-строк) | Exit | Наблюдение |
| --- | --- | --- | --- |
| G1 | `uv run alembic downgrade -1` без waiver | **1** | `0042 downgrade restores the cross-tenant function; set app.allow_m8_f_drop=true with an owner waiver`; `alembic current = 0042` |
| G2 | `PGOPTIONS=-c app.allow_m8_f_drop=true uv run alembic downgrade -1` | **0** | `downgrade 0042 -> 0041`; `to_regprocedure(...(uuid,uuid[])) IS NULL` → `t`; индекс снят (`pg_indexes` = 0); ревизии на месте (`1`) |
| G3 | `uv run alembic upgrade head` | **0** | `upgrade 0041 -> 0042`; `0042 (head)`; `ix_intel_link_report_digest_status` снова есть (`pg_indexes` = 1) |

То же покрыто тестом `test_downgrade_guard_refuses_then_waives_and_recovers` (P2).

## 5. Статические проверки и границы

| # | Команда | Exit | Итог |
| --- | --- | --- | --- |
| C1 | `git status --short --branch` | **0** | ветка без посторонних файлов (до коммита evidence) |
| C2 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C3 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 151 source files` |
| C4 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C5 | `git diff --check` | **0** | whitespace-ошибок нет |
| C6 | `git diff --exit-code 594f160...HEAD -- <protected>` | **0** | 0 изменений |
| C7 | `git ls-remote origin refs/heads/main` | **0** | `69ac34a2dfce9a3ce6e8ee929985265ea734227f` |
| C8 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 2 text file(s)` |

C6 охватывает: `0003`, `0023`, `0035`, `0039`, `0040`, `0041`, `reassessment_service.py`,
`feed_ingestion.py`, `report_link.py`, `main.py`, `operator_main.py`, `contracts/analyst/openapi.json`,
`contracts/operator/openapi.json`, `router.py`, `generated.ts`, `App.tsx`, `ci.yml`, `test.ps1`,
`m3-e2e-prepare.mjs`.

Denylist-оговорка: при сканировании `backend/tests/test_m8c_report_link.py` скан даёт 5 hit'ов —
столько же, сколько в версии этого файла на базе `594f160` (проверено сканом `git show 594f160:…`);
все они в унаследованных synthetic-строках, ни одна не добавлена M8-F. Артефактный гейт
(контракты) — 0 hits.

## 6. Frozen-контракт для M8-D (bridge не тронут)

```python
rows = session.execute(
    text(
        "SELECT report_id, report_revision_id, revision_no, title, summary, "
        "affected_platforms, applicability, sectors, geography, content_digest "
        "FROM intelligence.authorized_latest_report(:report_id, CAST(:ids AS uuid[]))"
    ),
    {"report_id": link.reportId, "ids": [link.customerId]},
).mappings().all()
if not rows:
    raise NotFoundError("No authorized report")   # 404 до ModelPort
if rows[0]["content_digest"] != link.reportDigest:
    raise NotFoundError("No authorized report")   # digest-сверка до ModelPort
```

- `customer_id` и `report_id` — только из server-авторизованного `FeedReportLinkOut`; definer
  пересекает `p_customer_ids` с `app.current_customer_ids()`.
- Сверка `content_digest == link.reportDigest` обязательна до вызова `ModelPort`; при несовпадении —
  404, модель не вызывается.
- 1-арг форма остаётся только для M7/legacy.
- Проверено: проекция возвращает ревизию **без** строк `relevance.matches` (AC-9, P2/S2), и 404
  возникает в `reassessment_service.authorized_report_row` для чужого report (P2).

## 7. Известное ограничение OQ-1 (зафиксировано, не баг M8-F)

Operator-ревизии (0023, без `LINKED`-события) остаются **tenant-neutral** и видимы любому тенанту,
у которого есть report-level `relevance.matches` (M7-совместимость). Решение владельца от
2026-12-10: это ограничение текущего этапа; полная привязка operator-ревизий к тенанту —
отдельный тикет **M8-G** (mapping-таблица + миграция данных, затрагивает 0003/M7), не входит в M8-F.

OQ-2 (404 единственный ответ на чужую ревизию) — соблюдено. OQ-3 (2-арг форма) — реализовано.
OQ-4 (RLS на `intelligence.report_revisions`) — **не делалось**, отдельный **M8-H**; доступ закрыт
`REVOKE ALL` + definer.

## 8. Diff

`git diff --stat 594f160...b6731f7 -- backend` (код и тесты, до evidence-коммитов):

```
 .../versions/0042_m8_f_tenant_report_revision.py   | 201 +++++++
 backend/tests/sql/0042_tenant_report_cleanup.sql   |  68 +++
 backend/tests/sql/0042_tenant_report_probe.sql     | 285 ++++++++++
 backend/tests/sql/0042_tenant_report_seed.sql      | 119 ++++
 backend/tests/test_m8c_report_link.py              |  35 +-
 backend/tests/test_m8f_tenant_report_revision.py   | 620 +++++++++++++++++++++
 6 files changed, 1323 insertions(+), 5 deletions(-)
```

Rework-diff `4ce1e43...b6731f7`: 3 файла, `+93 −2` (миграция 19, проба 13, тесты 63).

## 9. Что не проверялось и что остаётся

- **M8-E**: обновить head-pin `0041/0040 → 0042` в `scripts/m3-e2e-prepare.mjs`, `ci.yml`,
  `test.ps1`, `test_0041_downgrade_guard.py` и 23 модулях с pin 0040; добавить `0042` в evidence-
  матрицу; E2E и UI — не запускались в M8-F (нет `node_modules`/`dist` в этом worktree).
- **Полный `pytest`** не запускался: 36 pre-existing setup-errors от pin 0040 (см. §3.2) не связаны
  с M8-F; прогон полного набора — на гейте M8-E/CI.
- **M8-D** интеграция (bridge + CloudModelAdapter) — отдельный тикет на frozen-контракте §6.
- **Live-вызовы**: 0. Сетевые сокеты не открывались, ключи провайдеров не использовались.
- **merge / PR / push / deploy**: не выполнялись. `main` = `69ac34a2…`.

## 10. Команды для воспроизведения

```powershell
# из cyberjab-m8-f-tenant
$env:TEST_DATABASE_URL_MIGRATOR="postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
$env:TEST_DATABASE_URL="postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
$env:EXPECTED_HEAD="0042"; node scripts\m3-e2e-prepare.mjs
uv run --directory backend pytest -q -k "m8f or 0042"
uv run --directory backend pytest -q tests/test_m8c_report_link.py
uv run --directory backend pytest -q tests/test_reassessment.py tests/test_match_override.py
uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports
psql "postgresql://cyberjab_migrator@localhost:5432/cyberjab_test" -v ON_ERROR_STOP=1 -f backend\tests\sql\0042_tenant_report_seed.sql
psql "postgresql://cyberjab_app@localhost:5432/cyberjab_test" -f backend\tests\sql\0042_tenant_report_probe.sql
psql "postgresql://cyberjab_migrator@localhost:5432/cyberjab_test" -v ON_ERROR_STOP=1 -f backend\tests\sql\0042_tenant_report_cleanup.sql
git diff --check
git ls-remote origin refs/heads/main
```
