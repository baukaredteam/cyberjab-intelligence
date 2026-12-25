# M12 H-07 — Retention purge CLI: evidence

- **Дата:** 2026-12-25
- **Ветка:** `m12-07-purge` (от `m12-integration` @ `e6add9d94fc9f12b8aac821c388a15eff0ccdec6`, H-06 уже слит)
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-07`
- **Коммиты:** `596321e` (`feat(M12-H-07): add copilot retention purge CLI with tests` — скрипт + тесты), затем `docs(M12-H-07): add purge evidence` (этот файл) — HEAD ветки.
- **`main` / `m12-integration`:** не изменялись; merge/push в `main` не выполнялись. Запушена только ветка `m12-07-purge` в `origin`.
- **Внешний запуск:** только cron/ops (O-01 H-01); встроенный планировщик/воркер не добавлялся.

## Область изменений (ровно 3 новых файла)

| Файл | Назначение |
|---|---|
| `backend/scripts/purge_copilot.py` (new, 351 строка) | CLI: dry-run по умолчанию / `--apply`; обязательный `DATABASE_URL_MIGRATOR`; `--before` ISO-8601 (default `now - 180d` UTC); `--limit 1..1000` (default 100); `--json-report`; батчи через `copilot.purge_expired` до `sessions_deleted == 0`; маскировка DSN и ошибок. |
| `backend/tests/test_m12_purge.py` (new, 869 строк) | 19 тестов: pure-контракт CLI + DB-тесты на disposable БД (`TEST_DATABASE_URL(_MIGRATOR)`), skip при отсутствии URL. |
| `docs/evidence/M12-purge.md` (new) | этот файл. |

Не трогались: `backend/app/modules/copilot/*` (включая `retention.py`), `backend/alembic/versions/*` (0043–0047), `backend/tests/sql/*`, `scripts/test.ps1`, `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, замороженные файлы.

## TDD RED → GREEN (фактические exit codes)

- **RED:** `uv run --directory backend pytest -q tests/test_m12_purge.py` → **exit 1**:
  `18 failed, 1 passed, 1 warning in 3.65s`.
  Причина: `backend/scripts/purge_copilot.py` отсутствовал (`[Errno 2] No such file or directory` / `missing ...purge_copilot.py`); единственный прошедший тест — `test_retention_contract_is_180_days` (константа H-03 уже есть).
- **Промежуточный GREEN после минимальной реализации:** тот же targeted run → **exit 0**: `19 passed, 1 warning in 20.04s` (плюс исправление совместимости helper-вызова `create_suggestion` в тесте — untyped `NULL` под сигнатуру 0047).
- **REFACTOR:** ruff SIM300 в тесте (Yoda condition) исправлен заменой на проверку `.days == 180` / `.seconds == 0`; поведение не менялось.
- **Финальный GREEN (после `node scripts/m3-e2e-prepare.mjs`, EXPECTED_HEAD=0047):**
  `uv run --directory backend pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` → **exit 0**:
  `29 passed, 1 warning in 27.21s` (19 purge + 10 schema/0047).

## Принятые решения по контракту CLI

1. **Naive `--before`:** трактуется как **UTC с предупреждением** в stderr
   (`warning: --before has no timezone; interpreting it as UTC`); значение нормализуется в UTC. Тест
   `test_default_before_is_now_minus_180_days_and_naive_override_is_utc` доказывает, что naive
   `2001-01-01T00:00:00` даёт `before=2001-01-01T00:00:00Z` и те же счётчики кандидатов, что и
   aware `2001-01-01T00:00:00Z`. Невалидная строка → `error:` + exit 1.
2. **Default `--before`:** `now(UTC) - MESSAGE_RETENTION_DAYS` (константа 180 импортируется из
   `app.modules.copilot.retention`); проверено в pure-тесте и DB-тесте (окно ±10 c от `now - 180d`).
3. **`--limit`:** валидация `1..1000` до подключения к БД; `0`, `-1`, `1001`, `100000`, `abc` → `error:` + exit 1.
   `argparse`-ошибки (включая нечисловой `--limit`) также возвращают exit 1 (переопределён `error()`).
4. **Dry-run:** ровно один read-only SELECT (`SET TRANSACTION READ ONLY`) с предикатом
   `s.last_message_at < :before` для sessions/messages/suggestions; `copilot.purge_expired` не вызывается,
   GUC `app.copilot_purge` не выставляется (в исходнике нет строк `app.copilot_purge`/`copilot_suggestion_cas`/`set_config`).
   В `--json-report` dry-run попадают `candidates_*` и нулевые `*_deleted`, `batches=0`.
5. **`--apply`:** батч-цикл `SELECT * FROM copilot.purge_expired(CAST(:before AS timestamptz), CAST(:limit AS integer))`;
   каждый батч — отдельная транзакция `engine.begin()`; цикл идёт до `sessions_deleted == 0` и суммирует счётчики.
   `batches` считает и финальный пустой вызов (2 старые сессии при `--limit 1` → `batches=3`).
   В apply-отчёте `candidates_*` отсутствуют; есть только счётчики/параметры/время.
6. **Маскировка:** stdout печатает `target=<scheme>://<user>:***@host:port/db`; пароль (включая
   percent-encoded и query-параметры `password/secret/token/key`) в вывод не попадает; текст ошибок
   очищается (`sanitize_error`). JSON-отчёт не содержит DSN.
7. **`--json-report`:** только `mode`, `before`, `limit`, `batches`, `*_deleted` (`candidates_*` в dry-run),
   `started_at`, `finished_at`, `duration_ms`; title/content/body не попадают (проверено sentinel-строками).
8. **Сеть:** не используется; импорты только stdlib + SQLAlchemy + `app.modules.copilot.retention`.

## Верификация (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
|---|---|---|---|
| V1 | `uv run --directory backend pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` | **0** | `29 passed, 1 warning in 27.21s` |
| V2 | `uv run --directory backend python scripts/purge_copilot.py --help` | **0** | usage: `purge_copilot.py [-h] [--before ISO8601] [--limit N] [--apply] [--json-report PATH]`; все 4 флага описаны |
| V3 | `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0047`, disposable `cyberjab_test`) | **0** | `0047 (head)`; `M3 test database prepared at head 0047.` |
| V4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| V5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| V6 | `uv run --directory backend mypy scripts/purge_copilot.py` (доп.) | **0** | `Success: no issues found in 1 source file` |
| V7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| V8 | `rg -n 'DELETE FROM|UPDATE ' backend/scripts/purge_copilot.py` | **1** (нет совпадений) | вывод пустой → **0 совпадений**; CLI не делает прямых DELETE/UPDATE |
| V9 | `git diff --exit-code e6add9d -- contracts apps/analyst-web/src/api/generated.ts backend/alembic/versions backend/app/modules/copilot scripts/test.ps1 backend/tests/sql` | **0** | пустой diff: OpenAPI/generated/миграции/`modules/copilot`/`test.ps1`/SQL не менялись |
| V10 | `git diff --stat e6add9d HEAD` (после коммита evidence) | **0** | только 3 новых файла: `backend/scripts/purge_copilot.py`, `backend/tests/test_m12_purge.py`, `docs/evidence/M12-purge.md` |

## CLI на disposable БД (свежий prepare 0047)

Сид: 2 просроченные сессии (`2000-01-01` OPEN и `2000-01-02` ARCHIVED) и 1 свежая (`now()`), у каждой
2 сообщения + 1 suggestion; `cyberjab_migrator` через `DATABASE_URL_MIGRATOR`.

| Шаг | Команда | Exit | Вывод (факт) |
|---|---|---|---|
| C0 | seed helper (вне репозитория) | **0** | `rows: {'old': {sessions:1,messages:2,suggestions:1}, 'archived': {...}, 'fresh': {...}}` |
| C1 | `python scripts/purge_copilot.py --before 2001-01-01T00:00:00Z --json-report ...` | **0** | `mode=dry-run ... candidates_sessions=2 candidates_messages=4 candidates_suggestions=2 sessions_deleted=0 messages_deleted=0 suggestions_deleted=0` |
| C2 | `python scripts/purge_copilot.py --apply --limit 1 --before 2001-01-01T00:00:00Z --json-report ...` | **0** | `mode=apply ... batches=3 sessions_deleted=2 messages_deleted=4 suggestions_deleted=2` |
| C3 | `python scripts/purge_copilot.py --apply --limit 1 --before 2001-01-01T00:00:00Z` (повтор) | **0** | `mode=apply ... batches=1 sessions_deleted=0 messages_deleted=0 suggestions_deleted=0` |
| C4 | cleanup helper (вне репозитория) | **0** | `cleaned` |

Вывод CLI показывает маскированный DSN: `target=postgresql+psycopg://cyberjab_migrator:***@localhost:5432/cyberjab_test`.

## Что доказывают тесты `tests/test_m12_purge.py`

- **Pure (13):** `--help` → 0; отсутствие/пустой `DATABASE_URL_MIGRATOR` → 1; `--limit` вне `1..1000` и нечисловой → 1
  без подключения к БД; границы `validate_limit`; naive `--before` → UTC + warning, aware offset → UTC, default → `now-180d`;
  маскировка DSN/ошибок (пароль и query-секреты); ошибка подключения → 1 без утечки пароля; исходник без прямых
  DELETE/UPDATE, без GUC-строк и сетевых импортов; `MESSAGE_RETENTION_DAYS == 180`, `expires_at(now) == now + 180d`,
  `CopilotSessionOut.retentionDays == 180`, `expiresAt == lastMessageAt + 180d`.
- **DB (6):**
  - `test_dry_run_counts_candidates_without_deleting_or_calling_purge` — через SQLAlchemy event capture в процессе CLI:
    выполнялись только SELECT-подобные statements (`count`, `SET TRANSACTION READ ONLY`), **ни одного** `purge_expired`,
    `DELETE/UPDATE/INSERT`, `copilot_purge`; счётчики `2/4/2`, удалений 0; все строки трёх сессий на месте; GUC
    `app.copilot_purge` не установлен; `--json-report` и stdout/stderr без sentinel-title/content/body; subprocess dry-run exit 0.
  - `test_apply_deletes_only_expired_including_archived_respects_limit_and_is_idempotent` — `--apply --limit 1`:
    `batches=3`, `sessions_deleted=2 messages_deleted=4 suggestions_deleted=2`; удалены только `last_message_at < before`,
    включая ARCHIVED; свежая сессия, её 2 сообщения и suggestion целы; порядок `suggestions → messages → sessions`
    отработал без FK-ошибок; повторный `--apply` → 0/0/0, exit 0; пароль и PII-маркеры не в выводе/отчёте.
  - `test_failed_batch_rolls_back_without_partial_deletions` — временная FK-таблица-блокер в `public` (drop в `finally`)
    заставляет `DELETE sessions` упасть после удаления suggestions/messages в том же батче: CLI → exit 1, stderr `error:`,
    ни одна из таблиц не потеряла строки (атомарный rollback батча); после снятия блокера retry → exit 0, `1/2/1`, всё удалено.
  - `test_direct_delete_without_purge_guc_is_rejected` — прямой `DELETE FROM copilot.sessions` от `cyberjab_migrator`
    без `app.copilot_purge` → SQLSTATE `42501`; строки целы (значит, CLI полагается на definer-функцию, а dry-run её не вызывает).
  - `test_app_role_cannot_execute_purge_expired` — `has_function_privilege('cyberjab_app', 'copilot.purge_expired(timestamp with time zone, integer)', 'EXECUTE') = false`,
    у `cyberjab_migrator` — `true`, владелец функции `cyberjab_migrator`; вызов от `cyberjab_app` → SQLSTATE `42501`.
  - `test_default_before_is_now_minus_180_days_and_naive_override_is_utc` — default `--before` в окне `now - 180d (±10 c)`;
    старая сессия попадает в кандидаты (+1/+2/+1 к baseline), свежая не удаляется; naive `--before` даёт warning `UTC`,
    `before=2001-01-01T00:00:00Z` и счётчики, совпадающие с aware-запуском.

## Отклонения / примечания

- Отклонений от scope нет: только 3 новых файла; `retention.py` и SQL `purge_expired` не менялись.
- Naive `--before` выбран вариант «UTC + предупреждение» (разрешён тикетом; зафиксировано выше).
- `batches` включает финальный пустой вызов функции (так устроен цикл «до `sessions_deleted == 0`»).
- Один seed-скрипт и JSON-отчёты для ручного CLI-прогона лежат во временной папке
  `C:\Users\b.tole\AppData\Local\Temp\2\opencode\` и в репозиторий не входят; disposable-БД после прогона очищена.

## Что осталось непроверенным

- Реальный cron/ops-запуск и продовая БД не проверялись (только disposable `cyberjab_test` на localhost).
- Удалённый CI и полный гейт `scripts/test.ps1 -DbTests -E2E` — вне scope H-07 (H-08).
- Живые внешние сервисы не затрагивались (CLI сети не использует).

## Rollback

Revert коммитов ветки `m12-07-purge` удаляет скрипт, тест и evidence; схема `0047` и definer-функция
`copilot.purge_expired` остаются безвредными без CLI; внешний cron не настроен.
