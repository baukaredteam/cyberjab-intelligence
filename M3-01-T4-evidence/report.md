# M3-01 T4 — бюджет 0024, sync drain, operator surfaces

**Ветка:** `m3-01-004-budget` от `m3` = `be7a7c9`
**Worktree:** `.../m3-01-004/cyberjab-004`
**Push/merge/deploy:** не выполнялись. `main` = `dcc826a`, `m3` = `be7a7c9` не двигались.

## Итог

- AC 1–6 закрыты; полный gate `.\scripts\test.ps1 -DbTests -E2E` — **exit 0**.
- 268 pytest, 43 vitest, 2 Playwright passed.
- `alembic current` = `0024 (head)`; downgrade base → upgrade 0024 прошёл дважды (в prepare и в gate).
- SQL-пробы 0018–0024 — все exit 0; denylist по operator- и analyst-контрактам — 0 hits / 5 terms.
- Analyst OpenAPI и `generated.ts` не изменились (`git diff --exit-code` = 0).

## Команды и exit-коды

| Команда | Exit |
| --- | --- |
| `uv run ruff check .` | 0 |
| `uv run mypy app` | 0 (80 files) |
| `uv run lint-imports` | 0 (2 kept, 0 broken) |
| `uv run pytest tests/test_operator_budget.py tests/test_operator_drain.py -q` | 0 (13 passed) |
| `uv run pytest -q` | 0 (268 passed) |
| `uv run python export_operator_openapi.py` | 0 |
| `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | 0 |
| `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0024`) | 0 |
| SQL probes 0018, 0019, 0020, 0021, 0022, 0023, 0024 | 0 (см. `sql-probes.log`) |
| `node scripts/denylist-scan.mjs --require-all contracts/operator/openapi.json` | 0 (0 hits) |
| `.\scripts\test.ps1 -DbTests -E2E` | 0 (см. `full-gate.log`) |

## AC evidence

Числа из `ac-evidence.json` (реальная `cyberjab_test`, `mock-intelligence`).

### AC1 — резерв, финализация и REVERSAL

Успешный POST `R1`: `used_units=1`, ledger `total=1` (`RESERVATION=1`, `REVERSAL=0`), `invoke_count_sum=1`, revisions=1. Пока адаптер заблокирован в `fetch`, job уже `QUEUED`, call `RESERVED`, `used_units=1` — резерв закоммичен до платного вызова, финализация идёт в отдельной TX.

Явный отказ адаптера: HTTP 503, `used_units=0`, ledger `total=0` (`RESERVATION=1`, `REVERSAL=1`), `invoke_count_sum=0`, revisions=0, job `FAILED/ADAPTER_UNAVAILABLE`. Во всех сценариях `sum(delta_units) = used_units`.

### AC2 — исчерпанный бюджет

Лимит 1: первый POST `SUCCEEDED` (`used=1`, `invoke=1`), второй POST `R2` → 202 `FAILED/BUDGET_EXHAUSTED`, `invoke_count_sum` остаётся 1, адаптер вызван ровно 1 раз (`adapter_calls_made=1`). Для `R2` создана `FAILED` adapter-call с `invoke_count=0`, outbox не создан.

### AC3 — 20 параллельных при лимите 1

20 независимых `submit()` с разными ключами, один реальный account lock: `SUCCEEDED=1`, `FAILED/BUDGET_EXHAUSTED=19`, `RESERVATION=1`, `used_units=1`, `sum(delta)=1`, `adapter_calls_made=1`, `invoke_count_sum=1`, jobs=20, adapter_calls=20 (у 19 отказов `invoke_count=0`). HTTP-контракт допускает только три document key, поэтому гонка исполнена на том же сервисе, который вызывает роут; HTTP-дубли `R1` отдельно проверены T3-тестом (1 job, 1 call, 1 revision).

### AC4 — drain и reconciliation

- Первый `POST /ingestions/drain`: `QUEUED` job с `RESERVED` call → `NEEDS_RECONCILIATION`, event остаётся `PENDING`, `invoke_count=0`, адаптер не вызывается.
- Второй drain: digest пересчитан из сохранённого outbox payload, revision записана через тот же SECURITY DEFINER helper, job/call `SUCCEEDED`, `invoke_count` **не вырос** (0), event `DONE`.
- Третий drain: `{processed:0,succeeded:0,failed:0,skipped:0}`.
- Job `QUEUED` без outbox (падение до TX1) помечается по возрасту и не угадывается; повторный drain не вызывает адаптер.
- Восстановленный job без резерва получает ровно `COMMIT +1`; `sum(delta)=used_units`.

### AC5 — контракты и отсутствие роста revisions

- Повторный POST не создаёт вторую revision: T3-тест `test_repeat_same_document_key_is_one_call_and_one_revision` (1 revision), drain-тесты проверяют один revision.
- `/jobs`, `/budget`, `/adapter-calls`, `/ingestions/drain` есть только в `contracts/operator/openapi.json`; аналитический снимок и `generated.ts` байт-в-байт прежние (`git diff` = 0).
- Denylist по operator-контракту: 0 hits / 5 terms.

### AC6 — миграции

- `alembic current` = `0024 (head)`.
- `m3-e2e-prepare.mjs` с `EXPECTED_HEAD=0024` зелёный; полный `downgrade base → upgrade 0024` с owner-waiver прошёл в gate дважды.
- 0024 probe не вакуумный: на 0023 он падает с `relation "operations.budget_accounts" does not exist` (см. `nonvacuity-0024.log`), на 0024 — `ALL 0024 BUDGET CHECKS PASSED`.

## Закрытые P2 Reviewer'а по T3

| P2 | Закрытие |
| --- | --- |
| P2-3 | `test_finalization_failure_is_recovered_and_never_retries_the_adapter` (revoke EXECUTE → `NEEDS_RECONCILIATION/CONFIGURATION_ERROR`) |
| P2-4 | тест утечки GUC переписан на соединения из `app.state.engine` (пул запросов), проверяет и `current_setting`, и 0 строк |
| P2-5 | `CONFIGURATION_ERROR` отделён от `AMBIGUOUS_RESULT` для 42501/42704/42883/3F000/42P01/42703 |
| P2-6 | drain: stale `QUEUED` → `NEEDS_RECONCILIATION`, повторный drain реконсилирует из payload без роста `invoke_count`; job без payload не угадывается |

P2-1 (порядок платного вызова / `invoke_count`), P2-2 (5-сек polling) и P2-7 (общая роль `cyberjab_app`) — в `docs/evidence/M3-01-T4-waivers.md` как ограничения T4 / waiver T5. Порядок изменён: durable job + budget reservation теперь коммитятся до `fetch`; `invoke_count` по-прежнему считает коммиты, а не попытки.

## Non-vacuity

- 0024 probe: на 0023 — ошибка отсутствующей таблицы (exit ≠ 0), на 0024 — все PASS.
- `used_units <= limit_units`, `delta_units <> 0`, закрытый `reason` проверены SQLSTATE 23514.
- Append-only ledger: UPDATE/DELETE → 42501; account без DELETE.
- RLS: без `app.operator` — 0 строк и 42501 на INSERT; ENABLE+FORCE и 2+2 политики.
- 20-параллельный сценарий: 19 отказов, а не «все прошли»; adapter_calls у отказов имеют `invoke_count=0`.

## Откат

`alembic downgrade -1` удаляет 0024 только при `app.allow_budget_history_drop=true` (с T5-P2 guard блокирует при `used_units>0` или любой ledger-строке; иначе восстановление из бэкапа). Код T4 удалить, operator-снимок вернуть к T3. 0023 и analyst-контракт не трогаются.
