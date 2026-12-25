# M12 H-07 — независимое двухосевое ревью и `/interrogate` (Retention purge CLI)

- **Вердикт:** **PASS** — **P0 = 0, P1 = 0, P2 = 1 (advisory, test-only, принят Chief в backlog), P3 = 5 (advisory)**. Контракт §H-07 / H-01 §5.3 / O-01 выполнен; скрытых блокеров в коде, тестах и эксплуатации нет. Round 2 rework (`d65089c`) закрыл P2-2 (санитайзер) и P2-1 для URL с паролем и без пароля (pgpass); остаётся только test-only дефект для явно пустого пароля `user:@host`.
- **Проверенный HEAD:** `d7817a83c05b49f8e8c9c9c9bca61f5b5f7a0bc0` = `origin/m12-07-purge` (`docs(M12-H-07): add independent re-verification round 2 evidence`). База: `m12-integration @ e6add9d94fc9f12b8aac821c388a15eff0ccdec6`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-07`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`, `m12-integration = e6add9d...` не изменялись; код и тесты не правились; merge/deploy не выполнялись. В этом коммите добавлен только `docs/evidence/M12-H-07-review.md`; push — fast-forward в `origin/m12-07-purge`.
- **Дата:** 2026-12-25.
- **Проверялось против:** `M12-tickets.md` §H-07 (строки 158–168), §0 п.8, §1/§5; `M12-H-01-copilot-schema-design.md` §1.4 (`purge_expired`), §5.3, §7.3, O-01; `M12-purge.md`, `M12-purge-verify.md`, `M12-purge-rework.md`, `M12-purge-reverify.md`; бриф Chief of Staff; код `0047_copilot_schema.py:569–606,1106–1160,1163–1170`.
- **БД:** disposable `cyberjab_test @ 0047` после `node scripts/m3-e2e-prepare.mjs` (**exit 0**). После всех прогонов: `copilot.sessions/messages/suggestions` total = `0/0/0`, blocker удалён, тестовые identity-строки удалены, `git status --porcelain` чист.

## 1. Двухосевая сводка

| Ось | Проверено | Итог |
|---|---|---|
| **Axis 1 — Correctness & Architecture** | CLI-контракт (env, `--before`, `--limit`, dry-run/`--apply`, `--json-report`, `--help`, exit codes); тот же предикат `last_message_at < :before` в dry-run и в definer-функции; батч-цикл до `sessions_deleted==0`; граница `== before`; `ARCHIVED`/свежие; идемпотентность; per-batch транзакции и rollback; `engine.dispose()` в `finally`; отсутствие планировщика (O-01); отсутствие изменений существующих файлов | PASS; 1 P2 advisory (test-only) + P3-2, P3-4, P3-5 |
| **Axis 2 — Security & Performance** | Параметризация SQL (bind-параметры + `CAST`, нет интерполяции); CLI не делает прямых `DELETE/UPDATE`, не вызывает GUC и не импортирует сеть; гранты `EXECUTE`/`SELECT`; dev-роль `cyberjab_app` → отказ; маскировка DSN/пароля/query-секретов в stdout/stderr/JSON; PII/title/content/body не попадают в вывод и отчёт; сложность `sanitize_error` (ReDoS/квадратичный regex); работа с pgpass/URL без пароля | PASS; P3-1 (квадратичный regex), P3-3 (fragment в `mask_dsn`, принятый residual) |

## 2. Находки

### P2-1 (residual, advisory, test-only; принят Chief в backlog) — явно пустой пароль `user:@host` роняет тест

- **Где:** `backend/tests/test_m12_purge.py:87–90` (`_password` возвращает `""`), `:704–714` (ветка `else`), падение на `:710` `assert masked_target == migrator_url`. CLI исправен: `backend/scripts/purge_copilot.py:163–168` видит `:` в userinfo и печатает `user:***@host`.
- **Сценарий (воспроизведён):** `TEST_DATABASE_URL=postgresql+psycopg://cyberjab_app:@localhost:5432/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator:@localhost:5432/cyberjab_test` → `uv run pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` → **exit 1**, `1 failed, 32 passed, 1 warning in 25.40s`, `tests/test_m12_purge.py:710: AssertionError`. Для URL с паролем (T1) и без пароля/pgpass (T2) — `33 passed`, exit 0.
- **Оценка:** дефект только тест-ассерта; валидный SQLAlchemy URL с пустым паролем (подключение через pgpass) даёт красный гейт, продуктовая логика и маскировка корректны. Не блокирует merge по решению Chief (backlog).
- **Фикс (не применялся):** ветвиться по факту маскировки (`masked_target != migrator_url`), а не по истинности `password`; параметризовать тест тремя URL (с паролем / без пароля / `user:@host`).

### P3-1 (новое, advisory, hardening) — квадратичная сложность `sanitize_error` на длинном тексте ошибки

- **Где:** `backend/scripts/purge_copilot.py:55–59` (`_SENSITIVE_PAIR_IN_TEXT`), `:52–54` (`_USERINFO_IN_TEXT`), `:241–247` (`sanitize_error`).
- **Сценарий:** `sanitize_error` вызывается на тексте исключения БД. Оба regex содержат ведущие/хвостовые `[...]*` вокруг альтернативы без якоря; на длинной alphanumeric-строке без `=`/`@` движок перебирает старты и длины. Измерено (`probe_redos.py`, Python 3.12, backend venv): `_SENSITIVE_PAIR_IN_TEXT` на `"pass"+"a"*n`: n=1000 → 0.054 c, 2000 → 0.204 c, 4000 → 0.793 c, 8000 → 3.158 c, 16000 → 12.652 c (≈4× на удвоение, O(n²)); `sanitize_error("connection refused "+"a"*8000+" end")` → 3.197 c. `_USERINFO_IN_TEXT` на `"http://"+"a"*n`: n=16000 → 0.444 c, n=64000 → 7.134 c. При 64–200 KB текста ошибки CLI зависает на минуты/часы.
- **Оценка:** P3 (не блокер): вход — сообщение драйвера/сервера БД на error-path, типично <1 KB, удалённо не контролируется в штатном потоке; но защитная функция имеет предсказуемый DoS-профиль на аномально длинном DSN/сообщении.
- **Фикс:** ограничить длину sanitize-входа (например, первые 8–16 KB + пометка об усечении); убрать ведущий `*` из ключевого паттерна — искать токены `[A-Za-z0-9_.\-]+(?:=|%3D)` без бэктрекинга (или possessive/atomic-квантификаторы Python 3.11+), проверять ключ на sensitive-подстроку в коде; для userinfo — тот же приём или разбор без regex. Тест: 64 KB benign-строки обрабатываются за <0.5 c.

### P3-2 (новое, advisory) — `--before` с экстремальным смещением даёт traceback `OverflowError` вместо чистого `error:`

- **Где:** `backend/scripts/purge_copilot.py:149–152` (`parsed.astimezone(UTC)`), `:340–344` (ловится только `ValueError`).
- **Сценарий (воспроизведён):** `python scripts/purge_copilot.py --before 9999-12-31T23:59:59-05:00` с недоступной БД → `OverflowError: date value out of range`, traceback в stderr; процесс завершается с кодом 1, DSN не утекает. Контрактный «exit 1» по коду соблюдён, но сообщение не `error:` и не отвалидировано до подключения.
- **Фикс:** ловить `(ValueError, OverflowError)` вокруг `parse_before`/`astimezone` (или ограничить год диапазоном `timestamptz`) и печатать `error: --before ...`; тест на `9999-12-31T23:59:59-05:00` → exit 1 без `Traceback`.

### P3-3 (подтверждённый residual из backlog Chief) — `mask_dsn` не маскирует fragment

- **Где:** `backend/scripts/purge_copilot.py:169–189` (`urlunsplit(..., parts.fragment)` без обработки).
- **Сценарий (воспроизведён):** `mask_dsn("postgresql://u:UrlPw@host/db?connect_timeout=1#password=FragQuerySecret&token=FragTok")` → `postgresql://u:***@host/db?connect_timeout=1#password=FragQuerySecret&token=FragTok`; CLI печатает это в `target=...` (stdout). `sanitize_error` для той же строки маскирует `password=***&token=***`. SQLAlchemy трактует `#...` после `?` как часть query (подтверждено Verifier). Path/fragment без `key=value` и quoted/spaced/dict-формы пароля в чужом DSN — ранее принятые P3-residuals; overmask `monkey=banana` — безвреден.
- **Оценка:** P3 (уже в backlog Chief); credentials в fragment не стандартная позиция DSN, но fragment с sensitive-парой рекомендуется маскировать.
- **Фикс:** маскировать fragment теми же парами, что query (или отклонять `#` во входном DSN / печатать `***` для fragment).

### P3-4 (новое, advisory, test coverage) — граница `last_message_at == before` и ошибки отчёта не закреплены в repo-тестах

- **Где:** `backend/tests/test_m12_purge.py:623–735` (dry-run: `2000-01-01`, `2000-01-02`, fresh), `:737–815` (apply: те же), `:817–861` (rollback без `--json-report`).
- **Что не покрыто тестами Engineer:** сессия ровно на `before` (строгое `<` проверено только моими и Verifier пробами — она выживает); `--json-report` с недоступным путём → exit 1; отсутствие файла отчёта после проваленного apply.
- **Оценка:** P3; поведение подтверждено независимо, но регресс-защита в repo неполная. Фикс: добавить в seed сессию `last_message_at == before` (ожидается `1/2/1` после apply), тест `--json-report <directory>` → exit 1 с `cannot write --json-report`, и проверку `not report.exists()` в FK-тесте.

### P3-5 (новое, advisory, эксплуатация) — при сбое отчёта/позднего батча частичные удаления не попадают в отчёт

- **Где:** `backend/scripts/purge_copilot.py:273–289` (каждый батч — отдельная транзакция), `:292–306`, `:358–370`, `:406–407`.
- **Сценарий:** `--apply --json-report` с 4 батчами: батчи 1–2 закоммичены, батч 3 падает по FK → exit 1, JSON-отчёт не пишется (stdout тоже не печатает частичные суммы), хотя удаления уже применены; либо все батчи прошли, но запись отчёта упала (например, путь — каталог) → exit 1 после фактического удаления. Повторный запуск идемпотентен и дочищает остаток; это per-batch rollback by design, не потеря данных.
- **Оценка:** P3 (операционный нюанс для cron/ops runbook). Фикс: в `except` печатать/писать частичные итоги (или писать отчёт до финального exit-кода и включать `status: error`); в runbook описать, что гранулярность rollback — батч, а повторный запуск безопасен.

## 3. Соответствие контракту §H-07 / H-01 §5.3 / O-01

| Требование | Факт |
|---|---|
| Обязательный `DATABASE_URL_MIGRATOR`, иное → exit 1 | unset / пустой / пробелы / только `DATABASE_URL` → exit 1, stdout пуст, stderr `error: ... DATABASE_URL_MIGRATOR ...` |
| `--before` ISO-8601, default `now-180d` UTC; naive → UTC + warning | default `now-180d` (константа `MESSAGE_RETENTION_DAYS=180` импортируется из `retention.py`); naive → `warning: ... UTC` в stderr, значение `Z`; aware `+05:00` нормализуется в UTC без warning; невалидные строки → exit 1 |
| `--limit 1..1000`, default 100; вне диапазона exit 1 | `0/-1/1001/100000/abc/1.5/отсутствует` → exit 1 до подключения; секрет из URL не печатается; `validate_limit(1/100/1000)` OK |
| Dry-run по умолчанию: 0 удалений, не вызывает `purge_expired`, тот же предикат | event-capture: ровно 2 statement (`SET TRANSACTION READ ONLY` + count), 0 `purge_expired`, 0 GUC, 0 `DELETE/UPDATE/INSERT`; предикат `s.last_message_at < :before` 3× в SQL; строки `5/10/5` до/после; отчёт `candidates=3/6/3`, `deleted=0`, `batches=0` |
| `--apply`: батчи `SELECT * FROM copilot.purge_expired(%s,%s)` до `sessions_deleted==0`, сумма счётчиков | `PURGE_BATCH_SQL` — `SELECT * FROM copilot.purge_expired(CAST(:before AS timestamptz), CAST(:limit AS integer))`; `--limit 1`: 3 старых сессии → `batches=4`, `deleted=3/6/3`; повтор → `batches=1`, `0/0/0`; `ARCHIVED` удаляется, `boundary_equal` и fresh целы |
| `--json-report`: только счётчики/время/параметры | dry-run — ровно 13 ключей (`mode,before,limit,batches,candidates_*,*_deleted,started_at,finished_at,duration_ms`), apply — 10 ключей без `candidates_*`; title/content/body/DSN/пароль отсутствуют |
| exit 0 при успехе/0 кандидатов; exit 1 при ошибке | help 0; dry-run/apply 0; пустой apply 0; отсутствие env/невалидные before/limit/неизвестный флаг/недоступная БД/нет прав/незаписываемый отчёт 1; `OverflowError`-край → код 1 с traceback (P3-2) |
| CLI только вызывает definer, без прямых DELETE/UPDATE, без сети | `rg 'DELETE FROM|UPDATE '` → 0 совпадений; `rg` сетевых токенов → 0; импорты только stdlib + SQLAlchemy + `retention`; `SET TRANSACTION READ ONLY` в dry-run |
| Работает как `cyberjab_migrator`; `app.copilot_purge` ставит функция | `has_function_privilege`: app EXECUTE=false, migrator=true, owner=`cyberjab_migrator`, app table SELECT=false; прямой вызов app → SQLSTATE `42501`; CLI с app URL (dry-run/apply) → exit 1, строки целы, пароль не утёк |
| Внешний cron/ops, без планировщика (O-01) | в диффе нет воркера/расписания/route; только CLI + тесты + evidence |
| `retention.py`, 0043–0047, `test.ps1`, `tests/sql`, OpenAPI/`generated.ts`, frozen не менялись | `git diff --exit-code e6add9d -- contracts apps/analyst-web/src/api/generated.ts backend/alembic/versions backend/app/modules/copilot scripts/test.ps1 backend/tests/sql backend/app/modules/{harness,hunting,agents} backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/relevance/engine.py backend/app/modules/customers/field_onboarding.py backend/app/interfaces/analyst_api` → exit 0 (пусто) |

## 4. Целостность тестов после rework

- Дифф `231ac2e..d7817a8` по `test_m12_purge.py`: `+114/-2` — только **усиление** существующего DB-теста (добавлены `target={masked_target}`, `migrator_url not in stdout`, `password not in stdout`; ветка password/passwordless) и 4 новых pure-теста санитайзера; ни один ассерт не ослаблен. CLEAN-коммиты (`0a777ac`, `1a0849e`) — снятие баннеров/evidence, логику не меняли.
- В файле **23** теста (14 pure + параметризация `--limit` ×5 → 18, + 6 DB; с `test_0047_copilot_schema.py` — 33). Покрыто: help; missing env; limit; validate_limit; naive/aware/default `--before`; `mask_dsn` (passwordless/empty/raw `@`/colon/query-only); `sanitize_error` (raw URL, other host/port, encoded-значения, `%3D`, standalone, benign); connection error; отсутствие DELETE/UPDATE/GUC/сети; retention 180d; dry-run (SQL-capture, отчёт, PII-sentinels, subprocess); apply (`ARCHIVED`, limit, batches, идемпотентность); FK-rollback + retry; запрет прямого DELETE без GUC; привилегии app/migrator; default/naive `--before` на БД.
- **Не покрыто repo-тестами** (подтверждено моими/Verifier пробами): граница `== before`, ошибка записи `--json-report`, отсутствие отчёта после сбоя apply, CLI с app-ролью (в repo только прямой вызов функции), SIGINT/прерывание. → P3-4.

## 5. Фактические прогоны и exit codes

| # | Команда | Exit | Факт |
|---|---|---:|---|
| P0 | `node scripts/m3-e2e-prepare.mjs` | **0** | `alembic current 0047 (head)`; `M3 test database prepared at head 0047.` |
| T1 | `uv run pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` (URL с паролями из pgpass) | **0** | `33 passed, 1 warning in 26.24s` |
| T2 | то же с URL без пароля (`postgresql+psycopg://cyberjab_{app,migrator}@localhost:5432/cyberjab_test`, pgpass) | **0** | `33 passed, 1 warning in 26.24s` |
| T3 | то же с явно пустым паролем (`cyberjab_{app,migrator}:@localhost`) | **1** | `1 failed, 32 passed, 1 warning in 25.40s`; `tests/test_m12_purge.py:710` (P2-1) |
| S1 | `uv run ruff check .` (backend) | **0** | `All checks passed!` |
| S2 | `uv run mypy app` | **0** | `Success: no issues found in 206 source files` |
| S3 | `uv run mypy scripts/purge_copilot.py` | **0** | `Success: no issues found in 1 source file` |
| S4 | `uv run lint-imports` | **0** | `Analyzed 206 files, 819 dependencies. Contracts: 2 kept, 0 broken.` |
| S5 | `rg -n 'DELETE FROM\|UPDATE ' backend/scripts/purge_copilot.py` | **1** (нет совпадений) | прямой SQL DELETE/UPDATE отсутствует |
| S6 | `rg -n '\b(httpx\|requests\|aiohttp\|smtplib\|ftplib\|socket)\b\|urllib\.request\|https?://\|urlopen\|create_connection' backend/scripts/purge_copilot.py` | **1** (нет совпадений) | сетевых токенов нет |
| S7 | `git diff --exit-code e6add9d -- <contracts/generated/0043–0047/modules/copilot/test.ps1/tests/sql/frozen>` | **0** | пустой diff; замороженные и общие файлы не тронуты |
| S8 | `git diff --check e6add9d..HEAD`; `git diff --name-status e6add9d..HEAD` | **0** | whitespace OK; до этого файла ровно 8 `A` (2 кодовых/тестовых + 6 evidence), изменённых существующих файлов 0 |
| S9 | `uv run python <temp>\probe_pure.py` (SHA-256 `76149037…DAFA418`) | **0** | все pure/CLI-проверки PASS, `{"failures": []}`; см. §5.1 |
| S10 | `uv run python <temp>\probe_db.py` (SHA-256 `D89A885F…96BAF5C5`) | **0** | все DB-проверки PASS, `{"failures": []}`, финал `0/0/0`; см. §5.2 |
| S11 | `probe_redos.py` (SHA-256 `1C16D5ED…A82378C`) | — | тайминги квадратичного regex; см. P3-1 |
| H1 | `uv run python scripts/purge_copilot.py --help` | **0** | usage с `--before/--limit/--apply/--json-report`, `dry-run` в описании |
| G1 | `git rev-parse HEAD origin/m12-07-purge main m12-integration` | **0** | `d7817a8 / d7817a8 / f0d87f3 / e6add9d` |

Артефакты проб (вне repo): `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-07-review\{probe_pure.py,probe_db.py,probe_redos.py,probe_pure.log,probe_db.log}`.

### 5.1. Независимый `probe_pure.py` (exit 0)

- `--help` 0 + все флаги; env missing/blank/only-`DATABASE_URL` → 1 (stdout пуст); `--limit 0/-1/1001/100000/abc/1.5` → 1 без утечки dummy-секрета; `--before not-a-date/2026-13-01/25:00` → 1; `--bogus` → 1.
- Недоступная БД dry-run и apply со спецсимволами в пароле (`P%40ss%3Aw%2Ford`) и query-секретами → 1, пароль/query-секреты отсутствуют в stdout+stderr, `sslpassword=%2A%2A%2A`, `sslmode=require` сохранён; malformed DSN `not-a-url` → 1, в выводе `target=***`.
- `parse_before`: default = `now-180d` UTC; naive → UTC + warning; aware → UTC; `validate_limit` границы.
- `mask_dsn`: password URL, encoded+query, passwordless (без `***`), empty password, raw `@`, colon, malformed → `***`. `sanitize_error`: exact raw URL скрывает userinfo+query; чужой URL/encoded значения/`%3D`/standalone/benign — PASS.
- **OBSERVE:** `--before 9999-12-31T23:59:59-05:00` → rc=1, `traceback=True`, `OverflowError: date value out of range` (P3-2); fragment URL → `mask_dsn` печатает `#password=FragQuerySecret&token=FragTok` (P3-3); `sanitize_error` на benign 2000 символов — 0.200 c (P3-1).

### 5.2. Независимый `probe_db.py` (exit 0; свой seed: 5 диалогов `old_open` 2000-01-01, `old_archived` 2000-01-02 `ARCHIVED`, `just_before` 2000-12-31T23:59:59.999999Z, `boundary_equal` ровно `2001-01-01T00:00:00Z`, `fresh` = now; по 1 session/2 message/1 suggestion; sentinel-строки в title/content/body)

| Проверка | Exit/факт |
|---|---|
| dry-run in-process (event capture, парольный URL) | exit 0; statements=2: `SET TRANSACTION READ ONLY` + count; 0 `purge_expired`/GUC/`DELETE/UPDATE/INSERT`; предикат `<` 3×; отчёт 13 ключей, `candidates=3/6/3`, `deleted=0`, `batches=0`; строки `5/10/5` целы; в stdout `cyberjab_migrator:***@`, пароль/PII/отчёт без секретов |
| dry-run subprocess passwordless (pgpass) | exit 0; target `cyberjab_migrator@localhost:5432/cyberjab_test` без `***`, `candidates_sessions=3`, без PII |
| dry-run subprocess с паролем | exit 0; target `cyberjab_migrator:***@`, raw URL/пароль отсутствуют |
| `--apply --limit 1 --before 2001-01-01T00:00:00Z --json-report` | exit 0; `batches=4`, `deleted=3/6/3`; отчёт 10 ключей без `candidates_*`; удалены `old_open/old_archived/just_before` (`0/0/0`); `boundary_equal` и `fresh` целы (`1/2/1`) — строгий `<`; PII/пароля нет |
| повторный `--apply --limit 1` | exit 0; `batches=1`, `0/0/0`; `boundary_equal`/`fresh` целы `1/2/1` |
| FK-blocker на `DELETE sessions` (`public.review_m12_purge_blocker`) | apply → exit 1, stderr `error: IntegrityError ... ForeignKeyViolation`, JSON-отчёт **не создан**, victim `1/2/1` цел (полный rollback батча, включая уже удалённые в нём suggestions/messages), пароля нет; после `DROP TABLE` retry → exit 0, `deleted=1/2/1`, victim `0/0/0` |
| `--json-report <existing dir>` | exit 1, stderr `error: cannot write --json-report: PermissionError: Permission denied`, stdout содержит результат |
| привилегии | `has_function_privilege(app, purge_expired, EXECUTE)=false`, `migrator=true`, owner=`cyberjab_migrator`, `has_table_privilege(app, sessions, SELECT)=false`; прямой вызов app → SQLSTATE `42501`; CLI с app URL dry-run/apply → exit 1 (`permission denied table/function`), target masked, пароля/PII нет, строки целы |
| финальная очистка | `copilot.*` = `0/0/0`, blocker удалён, identity-строки удалены |

## 6. `/interrogate`: предположения, failure modes, rollback safety

1. **«Dry-run и apply видят одно и то же множество»** — подтверждено: оба используют `last_message_at < :before`; строгая граница проверена на сессии ровно `== before` (остаётся); `ARCHIVED` входит; fresh остаётся. Расхождений счётчиков dry-run/apply нет (`3/6/3`).
2. **«Цикл батчей всегда завершится»** — каждый вызов удаляет ≤`p_limit` сессий (`FOR UPDATE SKIP LOCKED` в SQL) и возвращает счётчики; при `sessions_deleted==0` цикл выходит; пустая БД → 1 вызов (`batches=1`). При конкурентном purge `SKIP LOCKED` может вернуть 0, пока другой процесс держит строки, и CLI завершится с 0 — оставшиеся истёкшие сессии удалит следующий запуск (идемпотентно, не бесконечный цикл). Бесконечный цикл возможен только при непрерывном появлении новых просроченных сессий извне — вне контракта CLI.
3. **«Ошибка не оставляет частичных удалений»** — в пределах батча: да (одна транзакция `engine.begin()` на вызов функции; проверено FK-blocker). Между батчами: коммит каждого батча — by design; уже удалённые батчи не откатываются, повторный запуск дочищает (P3-5 — операционное примечание).
4. **«Привилегия не обходится»** — CLI не делает прямых DELETE/UPDATE; definer-функция требует `EXECUTE`, которого у `cyberjab_app` нет; CLI с app-ролью падает на `SELECT`/`EXECUTE` с exit 1 и ничего не удаляет. Проверка `current_user='cyberjab_migrator'` остаётся в guard-триггерах.
5. **«Секреты не утекают»** — на штатных путях (успех dry-run/apply, ошибка подключения, permission denied, FK-ошибка, malformed DSN) пароль/query-секреты не попадают в stdout/stderr/JSON; passwordless URL печатается без `***`; `--json-report` не содержит DSN и PII. Остаточные щели: fragment в `mask_dsn` (P3-3, принят в backlog) и квадратичный regex (P3-1).
6. **«Malformed input не ломает CLI»** — невалидные `--before`/`--limit`/флаги/env/DSN дают exit 1 с `error:`/usage; исключение — экстремальный tz-offset `--before` (P3-2, traceback, но код 1 и без утечки). Naive `--before` → UTC + warning (решение Chief).
7. **«10× нагрузка»** — dry-run делает 3 count-запроса (sessions/messages/suggestions по индексу `last_message_at` + join по session); apply ограничен `--limit ≤1000` на батч и делает финальный пустой вызов. Узкое место — не CLI-цикл, а стоимость count/удаления в БД; CLI не держит соединение между батчами (новый `engine.begin()` на батч, пул SQLAlchemy) и освобождает engine в `finally`. Сетевых вызовов нет.
8. **«Сигнал/исключение»** — `except Exception` → `sanitize_error` → exit 1; `finally: engine.dispose()`; `KeyboardInterrupt` не перехватывается (текущая транзакция откатывается контекстным менеджером, engine закрывается в `finally`, код выхода ненулевой); отдельный runtime-тест SIGINT не запускался.
9. **«Отчёт всегда соответствует удалениям»** — на успехе да; при сбое позднего батча или записи отчёта — нет (P3-5); отчёт не содержит `status/error`, писать его до завершения батчей нельзя без изменения контракта.
10. **Rollback safety фичи:** внешний cron/ops не настроен; revert коммитов ветки удаляет CLI/тесты/evidence, схема `0047` и definer `copilot.purge_expired` остаются безвредными без вызовов; `main`/`m12-integration` не затронуты. Revert не требует миграции данных.

## 7. Ограничения / что осталось непроверенным

- Проверялась только disposable `cyberjab_test` на `localhost`; продовая БД, реальный cron/ops, удалённый CI и полный гейт `scripts/test.ps1 -DbTests -E2E` (H-08) не запускались.
- SIGINT/обрыв соединения в середине батча отдельно не воспроизводились (поведение выведено из кода и per-batch транзакций); `KeyboardInterrupt`-путь не тестировался.
- P2-1 (empty-password тест) и P3-1…P3-5 не исправлялись по условию ревью (код не правится); фиксы — в §2. P2-1 и P3-3 — уже принятые Chief residuals в backlog.
- `main` и `m12-integration` не изменялись; merge/deploy не выполнялись. Единственный новый файл этого коммита — `docs/evidence/M12-H-07-review.md`; push — fast-forward в `origin/m12-07-purge`.
