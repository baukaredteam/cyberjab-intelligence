# M12 H-07 — независимая VERIFY (Retention purge CLI): READY

- **Вердикт:** **READY** — **P0 = 0, P1 = 0, P2 = 2 (advisory, non-blocking), P3 = 1 (accounting note)**. Функциональный контракт H-07 подтверждён независимыми CLI/DB-пробами: dry-run 0 удалений и не вызывает `copilot.purge_expired`, `--apply` батчами удаляет только `last_message_at < before` (включая `ARCHIVED`, строгая граница соблюдена), `LIMIT` соблюдается, повторы идемпотентны, ошибка батча откатывается, `cyberjab_app` не имеет `EXECUTE`, masked DSN/PII-инварианты на рабочих путях выполнены.
- **Проверенный HEAD:** `0a777ace8f18eb939ff355d58d2b4bc711316bd5` (`refactor(M12-H-07): strip test section banners (CLEAN)`) = `origin/m12-07-purge`; коммиты `596321e` (feat+tests), `cd85194` (evidence), `0a777ac` (CLEAN). База: `m12-integration` @ `e6add9d94fc9f12b8aac821c388a15eff0ccdec6`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-07`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`, `m12-integration = e6add9d...` не изменялись; код/тесты не правились; merge/push в `main` не выполнялись. В этом коммите добавлен только `docs/evidence/M12-purge-verify.md`, push — fast-forward в `origin/m12-07-purge`.
- **Дата:** 2026-12-25.
- **БД:** disposable `cyberjab_test` (`localhost:5432`), head `0047` после `node scripts/m3-e2e-prepare.mjs` (**exit 0**). После всех проб: `alembic_version=0047`, `copilot.sessions/messages/suggestions` total = `0/0/0`, blocker отсутствует, строки verify-тенанта = 0.
- **Артефакты проб (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-07-verify\` — `probe_contract.py` (SHA-256 `B8F6649C7034BB63198BB17E7EB3605287B21A87C9122169F46F1594F6E35D56`), `probe_db.py` (`DA9DCB18AF44BD70059F138E4FA34C6AB8A06415D754E868727D766F10050735`), JSON-отчёты `dry-run*.json`, `apply*.json`, лог first-fail прогона `test_m12_purge.py` — `m12-07-verify-nopass-pytest.log`.

## 1. Гейты и статика (фактические exit codes)

| # | Команда | Exit | Факт |
| --- | --- | ---: | --- |
| P0 | `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0047`, disposable `cyberjab_test`) | **0** | `alembic current 0047 (head)`; `M3 test database prepared at head 0047.` |
| T1 | `uv run pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` (пароли из `pgpass.conf` в `TEST_DATABASE_URL(_MIGRATOR)`) | **0** | **`29 passed, 1 warning in 26.12s`** |
| T2 | та же команда с URL **без пароля** (`postgresql+psycopg://cyberjab_{app,migrator}@localhost:5432/cyberjab_test`, подключение через `pgpass.conf`) | **1** | **`1 failed, 28 passed, 1 warning in 25.44s`**; падение на `test_m12_purge.py:599` `assert ":***@" in captured.out` (см. §2, P2-1) |
| S1 | `uv run ruff check .` (backend) | **0** | `All checks passed!` |
| S2 | `uv run mypy app` (backend) | **0** | `Success: no issues found in 206 source files` |
| S3 | `uv run mypy scripts/purge_copilot.py` (backend) | **0** | `Success: no issues found in 1 source file` |
| S4 | `uv run lint-imports` (backend) | **0** | `Analyzed 206 files, 819 dependencies. Contracts: 2 kept, 0 broken.` |
| S5 | `rg -n 'DELETE FROM\|UPDATE ' backend/scripts/purge_copilot.py` | **1** | вывод пуст → **0 совпадений**; прямых DELETE/UPDATE в CLI нет |
| S6 | `rg -n '\b(httpx\|requests\|aiohttp\|smtplib\|ftplib\|socket)\b\|urllib\.request\|https?://\|urlopen\|create_connection' backend/scripts/purge_copilot.py` | **1** | вывод пуст → **0 сетевых импортов/токенов** |
| S7 | `git diff --exit-code e6add9d -- contracts apps/analyst-web/src/api/generated.ts backend/alembic/versions backend/app/modules/copilot scripts/test.ps1 backend/tests/sql docs/evidence/M12-0047.md` | **0** | пустой diff: OpenAPI/generated, миграции `0043–0047`, `modules/copilot` (включая `retention.py`), `test.ps1`, SQL не менялись |
| S8 | `git diff --exit-code e6add9d -- <frozen: cloud_model_adapter.py, vault_writer.py, relevance/engine.py, modules/agents, modules/hunting, modules/harness, customers/field_onboarding.py, analyst_api, …>` | **0** | пустой diff: замороженные файлы не тронуты |
| S9 | `git diff --check e6add9d..HEAD` | **0** | whitespace OK |
| S10 | `git diff --name-status e6add9d..HEAD` (до этого файла) | **0** | 4 добавленных файла, 0 изменённых существующих; см. §2, P3-1 |
| H1 | `uv run python scripts/purge_copilot.py --help` (backend) | **0** | usage с `[--before ISO8601] [--limit N] [--apply] [--json-report PATH]`, описание dry-run по умолчанию |

## 2. Находки (advisory, не блокируют H-07)

### P2-1 — `test_m12_purge.py:599` безусловно требует `:***@` в выводе (хрупкость теста, не дефект CLI/маскировки)

- **Репродукция:** `TEST_DATABASE_URL=postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test` (без пароля; libpq берёт пароль из `pgpass.conf`) → `1 failed, 28 passed` (exit 1), как в T2. Полный текст падения — `m12-07-verify-nopass-pytest.log`.
- **Причина:** `backend/tests/test_m12_purge.py:599` — `assert ":***@" in captured.out`. `mask_dsn` (`backend/scripts/purge_copilot.py:148-152`) добавляет `:***@` только если в `userinfo` есть `:` (пароль). Для беспарольного `cyberjab_migrator@localhost:5432/cyberjab_test` маскировать нечего — CLI печатает `target=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test` (без `***`), что корректно.
- **Доказательство, что CLI исправен:** независимый прогон dry-run с беспарольным URL через `pgpass.conf` — **exit 0**, отчёт `candidates=3/6/3`, stdout содержит `cyberjab_migrator@localhost:5432/cyberjab_test`, `:***@` отсутствует, пароль/секреты не печатаются (§4).
- **Оценка:** **P2 (advisory)** — не продуктовый дефект и не утечка, но локальный/CI-гейт по документированному README-сценарию (URL без пароля + `pgpass`) краснеет; тест зависит от наличия пароля в URL.
- **Предлагаемый фикс (не применялся, код не правился):** в `test_m12_purge.py:599` проверять форму target в зависимости от наличия пароля:
  ```python
  password = _password(MIGRATOR_URL or "")
  if password:
      assert "cyberjab_migrator:***@" in captured.out
      assert password not in captured.out
  else:
      assert "cyberjab_migrator@localhost:5432/cyberjab_test" in captured.out
      assert ":***@" not in captured.out
  ```
  и добавить pure-кейсы `mask_dsn` для URL без пароля, пустого пароля (`user:@host`), `@`/`:` в пароле и query-секретов.

### P2-2 — `sanitize_error` оставляет query-секрет при полном raw DSN в тексте ошибки (латентная щель маскировки)

- **Где:** `backend/scripts/purge_copilot.py:177` и `:186`. Сначала `_CREDENTIALS_IN_TEXT.sub(r"\1:***@", text_value)` маскирует userinfo-пароль и меняет строку, поэтому последующий `cleaned.replace(raw_url, mask_dsn(raw_url))` уже не находит исходный `raw_url`; значения чувствительных query-параметров (и standalone-значения) не заменяются.
- **Репродукция (dummy-данные):**
  ```python
  raw = "postgresql+psycopg://user:UserPw@db.example/x?password=QueryPw&sslmode=require"
  sanitize_error("boom " + raw, raw)
  # -> "boom postgresql+psycopg://user:***@db.example/x?password=QueryPw&sslmode=require"
  ```
  Userinfo-пароль скрыт, `password=QueryPw` — нет. В `probe_contract.py` это воспроизведено как `[GAP-CONFIRMED] ... leaked_count=3` (для URL с userinfo-паролем и тремя чувствительными query-ключами).
- **Что проверено и безопасно:** реальные CLI-ошибки (connection refused/timeout, `connect_timeout=abc`, `foo=...`, permission denied под `cyberjab_app`, malformed DSN) и специальные символы в userinfo-пароле (`P%40ss%3Aw%2Ford%23%21%25`) **не печатают** пароль/секреты; stdout-target маскирует и userinfo, и query (`%2A%2A%2A` или `***`), `mask_dsn` для query-only URL корректен. Для query-only URL без userinfo-пароля `sanitize_error("boom "+raw, raw)` также скрывает весь URL.
- **Оценка:** **P2 (advisory, defense-in-depth)** — на испытанных драйверных путях утечки нет, но docstring `sanitize_error` обещает не эхоить сырой DSN, а при комбинации «userinfo-пароль + query-секрет + исключение с полным DSN в тексте» query-секрет попадает в stderr.
- **Предлагаемый фикс (не применялся):**
  1. Сначала `cleaned = text_value.replace(raw_url, mask_dsn(raw_url))`, затем `_CREDENTIALS_IN_TEXT.sub(...)`.
  2. Дополнительно вытащить значения чувствительных query-пар (`parse_qsl(urlsplit(raw_url).query)`) и заменять их (raw/decoded/percent-encoded) на `***`.
  3. Добавить тест `sanitize_error(f"boom {raw}", raw)` с `raw`, содержащим одновременно userinfo-пароль и `password/sslpassword/token` в query.

### P3-1 — учёт файлов относительно `e6add9d`

- На `cd85194` дельта к `e6add9d` — ровно 3 тикетных файла: `backend/scripts/purge_copilot.py`, `backend/tests/test_m12_purge.py`, `docs/evidence/M12-purge.md`.
- На проверенном HEAD `0a777ac` дельта к `e6add9d` — **4 добавленных файла**: к трём выше добавлен `docs/evidence/M12-purge-clean.md`; коммит `0a777ac` также удалил 9 строк баннеров из теста (`+0/-9`). Существующие отслеживаемые файлы не изменялись. После этого evidence-файла станет 5 добавленных файлов, 0 изменённых существующих. Не блокер; важно для формулировки «ровно 3 файла».

## 3. Независимые CLI-пробы контракта (`probe_contract.py`)

| Проверка | Факт |
| --- | --- |
| `--help` | exit **0**; usage и все 4 флага + `--help`; `dry-run` в описании |
| Обязательный `DATABASE_URL_MIGRATOR` | unset / только `DATABASE_URL` / пустая строка / пробелы → exit **1**, stdout пуст, stderr `error: ... DATABASE_URL_MIGRATOR ...` |
| `--limit` | `0`, `-1`, `1001`, `100000`, `abc`, `1.5`, отсутствие значения → exit **1**; `error:`/`limit`, секрет не печатается; `validate_limit(1/100/1000)` OK, default `100` |
| `--before` invalid | `not-a-date`, `""`, пробелы, `2026-13-01`, `2001-01-01T25:00:00Z` → exit **1**, `error:`, `before`; без утечки DSN |
| `parse_before` | default = `now - 180d` UTC; naive `2001-01-01T00:00:00` → `2001-01-01T00:00:00Z` + warning UTC; `+05:00` → тот же UTC без warning |
| Неизвестный флаг `--bogus` | exit **1** |
| Недоступная БД (dry-run и `--apply`) | exit **1**; stdout `mode=dry-run/apply`, `target=cyberjab_migrator:***@127.0.0.1:1/nodb`; `error:` в stderr; пароль отсутствует |
| Спецсимволы в пароле (`P%40ss%3Aw%2Ford%23%21%25`) + query-секреты (`sslpassword`, `token`, `sslmode=require`) | exit **1**; ни encoded/decoded пароль, ни query-секреты не найдены в stdout/stderr; masked target сохранён |
| `mask_dsn` pure | encoded-спецсимволы, raw `@`, raw `:`, пустой пароль (`user:@host`), беспарольный URL (без `***`), query-секреты скрыты (`%2A%2A%2A`), `sslmode=require` сохранён, query-only URL, `not a url` → `***` |
| Malformed DSN `not-a-url` | exit **1**, строка `not-a-url` в выводе отсутствует (заменена на `***`) |

## 4. Независимые DB-пробы (`probe_db.py`): disposable `cyberjab_test` @ 0047

Сид (собственный, не из тестов Engineer): 5 диалогов × (1 session, 2 message, 1 suggestion) = `5/10/5`: `old_open` `2000-01-01`, `old_archived` `2000-01-02` + `ARCHIVED`, `just_before` `2000-12-31T23:59:59.999999Z`, `boundary_equal` ровно `2001-01-01T00:00:00Z`, `fresh` = `now()`. Во всех title/content/body — sentinel-строки `VERIFY-SECRET-*`.

| Шаг | Exit | Факт |
| --- | ---: | --- |
| Dry-run in-process (SQLAlchemy event capture) | **0** | statements = 2: `SET TRANSACTION READ ONLY` + `SELECT count(...)`; **0** `purge_expired`, **0** `DELETE/UPDATE/INSERT`, **0** `app.copilot_purge`/CAS-GUC; предикат `s.last_message_at <` встречается **3×**; строки в БД до/после = `5/10/5`, по каждому диалогу без изменений; отчёт: keys = 13 (`mode, before, limit, batches, 3×candidates_*, 3×*_deleted, started_at, finished_at, duration_ms`), `candidates=3/6/3`, `deleted=0/0/0`, `batches=0`, `limit=100` |
| Dry-run subprocess (пароль в URL) | **0** | `--json-report` записан; `candidates=3/6/3`, `deleted=0/0/0`, `batches=0`; stdout содержит `cyberjab_migrator:***@`, `sessions_deleted=0 ...`; sentinel/PII/пароль не найдены; БД не изменилась |
| Dry-run subprocess **без пароля** в URL (pgpass) | **0** | target = `postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test` (без `:***@`); `candidates=3/6/3`, `deleted=0/0/0`; DB не изменилась → **CLI исправен**, T2 — хрупкость теста (P2-1) |
| Naive `--before 2001-01-01T00:00:00` | **0** | stderr `warning: --before has no timezone; interpreting it as UTC`; report `before=2001-01-01T00:00:00Z`; `candidates=3/6/3` — совпадает с aware `2001-01-01T05:00:00+05:00` (exit 0, stderr пуст, тот же before/3-6-3) |
| Default `--before` (без флага) | **0** | report `before=2026-06-28T13:07:37.765138Z` в окне `now - 180d ± 5s`; `candidates=4/8/4` (все, кроме `fresh`; `boundary_equal` 2001 года старше 180d относительно 2026) |
| `--limit 1` и `--limit 1000` (dry-run) | **0** | оба приняты, `limit` в отчёте эхом; dry-run считает всех кандидатов `3/6/3` независимо от размера батча |
| `--apply --limit 1 --before 2001-01-01T00:00:00Z` | **0** | отчёт: `mode=apply`, `limit=1`, `batches=4`, `sessions_deleted=3`, `messages_deleted=6`, `suggestions_deleted=3`; keys = 10 (без `candidates_*`); `old_open`, `old_archived`, `just_before` удалены (`0/0/0`); `boundary_equal` и `fresh` целы (`1/2/1` каждый) — строгое `<`, `ARCHIVED` удалён, FK-ошибок нет; sentinel/PII/пароль отсутствуют |
| Повторный `--apply --limit 1` | **0** | `batches=1`, `deleted=0/0/0`; `boundary_equal` и `fresh` по-прежнему `1/2/1`; идемпотентно |
| Привилегии | **0** | запрос: `has_function_privilege('cyberjab_app', purge_expired, EXECUTE)=false`, `migrator=true`, owner=`cyberjab_migrator`, `has_table_privilege('cyberjab_app', copilot.*, SELECT)=false`; прямой вызов от `cyberjab_app` → SQLSTATE **42501**; CLI с `DATABASE_URL_MIGRATOR=<app URL>` (dry-run и apply) → exit **1**, `error: ... permission denied ...`, target masked, пароль не найден, БД не изменилась |
| `expiresAt` (проекция сервиса) | **0** | независимый вызов `service._session_out(...)`: `retentionDays=180`, `expiresAt == lastMessageAt + timedelta(days=180)`; `retention.expires_at` и `MESSAGE_RETENTION_DAYS=180` также проверены pure-пробами |
| Ошибка транзакции | **0** (retry) | временная FK-таблица `public.verify_m12_purge_blocker` блокирует `DELETE sessions`: apply → exit **1**, stderr `error: ... foreign key ...`, JSON-отчёт не создан, строки `1/2/1` целы (rollback всего батча, несмотря на удаление suggestions/messages до сбоя); после `DROP TABLE` retry → exit **0**, `deleted=1/2/1` |
| Финальная очистка | **0** | `alembic_version=0047`, blocker `NULL`, `copilot.*` total `0/0/0`, verify-тенант `0/0/0` |

### Что именно доказывают тесты Engineer (`test_m12_purge.py`, 860 строк после CLEAN)

- `test_dry_run_counts_candidates_without_deleting_or_calling_purge` (`:522-622`) — event-capture: только `SET TRANSACTION READ ONLY` + count, нет `purge_expired`, нет прямых DELETE/UPDATE/INSERT, нет GUC; строки целы; dry-run отчёт/subprocess; **но `:599` хрупок (P2-1)**.
- `test_apply_deletes_only_expired_including_archived_respects_limit_and_is_idempotent` (`:625-702`) — два старых (OPEN + ARCHIVED) при `--limit 1` → `batches=3`, `2/4/2`, свежая цела, повтор → `0/0/0`; независимая проба дополнительно проверила 3 старых → `batches=4` и точную границу `last_message_at == before` (остаётся).
- `test_failed_batch_rolls_back_without_partial_deletions` (`:705-749`) — временный FK-blocker: CLI exit 1, `1/2/1` целы, retry удаляет; воспроизведено независимо.
- `test_direct_delete_without_purge_guc_is_rejected` (`:752-765`) — прямой `DELETE` от migrator без GUC → SQLSTATE `42501`.
- `test_app_role_cannot_execute_purge_expired` (`:768-794`) — `cyberjab_app` EXECUTE=false, migrator=true, owner=migrator; прямой вызов app → `42501`.
- `test_default_before_is_now_minus_180_days_and_naive_override_is_utc` (`:797-860`) — default в окне `now-180d ±10с`, naive → warning UTC + тот же before/счётчики, что aware; независимая проба подтвердила.
- `test_retention_contract_is_180_days` (`:205-235`) — `MESSAGE_RETENTION_DAYS=180`, `expires_at(now)=now+180d`, `CopilotSessionOut.retentionDays=180`; независимо проверена реальная проекция `service._session_out` (`service.py:485`: `expiresAt=last_message_at + MESSAGE_RETENTION`).
- Порядок `suggestions → messages → sessions` — в `0047_copilot_schema.py:1149-1154`; независимый `--apply` с 3 сессиями и FK-blocker-тест подтверждают отсутствие FK-ошибок при штатном порядке и атомарный откат при сбое.

## 5. Ограничения / что осталось непроверенным

- Проверялась только disposable `cyberjab_test` на `localhost`; реальный cron/ops, продовая БД, удалённый CI и полный гейт `scripts/test.ps1 -DbTests -E2E` (H-08) не запускались.
- Живые внешние сервисы (QRadar, Threadlinqs, LLM, Vault) не затрагивались; CLI сети не использует (S6).
- P2-1 и P2-2 не исправлялись по условию независимой проверки; предложенные фиксы — в §2.
- Merge/push в `main`/`m12-integration` не выполнялись; единственный новый файл этого коммита — `docs/evidence/M12-purge-verify.md`, push — fast-forward в `origin/m12-07-purge`.
