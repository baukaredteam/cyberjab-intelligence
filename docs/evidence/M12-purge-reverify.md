# M12 H-07 — независимая re-verify round 2 (rework round 1): READY

- **Вердикт:** **READY** — **P0 = 0, P1 = 0, P2 = 1 (advisory, test-only), P3 = 1 (advisory, edge-форматы санитайзера)**. P2-2 закрыт для всех требуемых векторов (raw URL/userinfo/query-секреты/encoded/other host/port/benign); P2-1 закрыт для URL с паролем и URL без пароля по `pgpass`, но **остаётся красным для явно пустого пароля** (`user:@host`) — дефект только тест-ассерта, CLI исправен. Регресс ключевых фактов H-07 и все гейты зелёные.
- **Проверенный HEAD:** `1a0849e94f604f6a0a108f403cecf64d33686a1b` (`docs(M12-H-07): add CLEAN round 2 evidence (no comment changes)`) = `origin/m12-07-purge`; до него `d65089c` (fix+tests), `973065c` (rework evidence). База прошлой проверки / rework: `231ac2e` (мой `M12-purge-verify.md`); база ветки: `e6add9d`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-07`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`, `m12-integration = e6add9d...` не изменялись; код/тесты не правились; merge/push в `main` не выполнялись. В этом коммите добавлен только `docs/evidence/M12-purge-reverify.md`; push — fast-forward в `origin/m12-07-purge`.
- **Дата:** 2026-12-25.
- **БД:** disposable `cyberjab_test` @ `0047` после `node scripts/m3-e2e-prepare.mjs` (**exit 0**). После всех проб: `alembic_version=0047`, blocker `NULL`, `copilot.sessions/messages/suggestions` total = `0/0/0`, verify-тенант = `0/0/0`.
- **Артефакты проб (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-07-reverify\probe_sanitizer.py` (SHA-256 `904BE2DB50E9EA27843400CC9B9ECB931DD085DEF7EB519916C988146D491BFB`), `probe_contract2.py` (`29996B4491969B0F0B92E1BE72366A5F5096C865589807F5BEC8BD7A8A0F5C3B`); регресс БД — `m12-07-verify\probe_db.py` (`DA9DCB18AF44BD70059F138E4FA34C6AB8A06415D754E868727D766F10050735`) + JSON-отчёты `m12-07-verify\*.json`.

## 1. Гейты и статика (фактические exit codes)

| # | Команда | Exit | Факт |
| --- | --- | ---: | --- |
| P0 | `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0047`) | **0** | `alembic current 0047 (head)`; `M3 test database prepared at head 0047.` |
| T1 | `uv run pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` (пароль в `TEST_DATABASE_URL(_MIGRATOR)`) | **0** | **`33 passed, 1 warning in 26.18s`** |
| T2 | то же с URL **без пароля** (`postgresql+psycopg://cyberjab_{app,migrator}@localhost:5432/cyberjab_test`, подключение через `pgpass`) | **0** | **`33 passed, 1 warning in 26.31s`** — прежний P2-1 для passwordless URL закрыт |
| T3 | то же с **явно пустым паролем** (`postgresql+psycopg://cyberjab_{app,migrator}:@localhost:5432/cyberjab_test`) | **1** | **`1 failed, 32 passed, 1 warning in 25.50s`**; `test_m12_purge.py:710` `assert masked_target == migrator_url` (см. §2, P2-1) |
| S1 | `uv run ruff check .` (backend) | **0** | `All checks passed!` |
| S2 | `uv run mypy app` | **0** | `Success: no issues found in 206 source files` |
| S3 | `uv run mypy scripts/purge_copilot.py` | **0** | `Success: no issues found in 1 source file` |
| S4 | `uv run lint-imports` | **0** | `Analyzed 206 files, 819 dependencies. Contracts: 2 kept, 0 broken.` |
| S5 | `uv run python scripts/purge_copilot.py --help` (backend) | **0** | usage с `[--before ISO8601] [--limit N] [--apply] [--json-report PATH]`, `dry-run` в описании |
| S6 | `rg -n 'DELETE FROM\|UPDATE ' backend/scripts/purge_copilot.py` | **1** | вывод пуст → **0 совпадений** |
| S7 | `rg -n '\b(httpx\|requests\|aiohttp\|smtplib\|ftplib\|socket)\b\|urllib\.request\|https?://\|urlopen\|create_connection' backend/scripts/purge_copilot.py` | **1** | вывод пуст → **0 сетевых токенов** |
| S8 | `git diff --exit-code e6add9d -- contracts apps/analyst-web/src/api/generated.ts backend/alembic/versions backend/app/modules/copilot scripts/test.ps1 backend/tests/sql backend/app/modules/{harness,hunting,agents} backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/relevance/engine.py backend/app/modules/customers/field_onboarding.py backend/app/interfaces/analyst_api` | **0** | пустой diff: OpenAPI/generated/миграции/`modules/copilot`/frozen не менялись |
| S9 | `git diff --exit-code 231ac2e -- docs/evidence/M12-purge.md docs/evidence/M12-purge-verify.md docs/evidence/M12-purge-clean.md` | **0** | старые evidence не менялись |
| S10 | `git diff --check e6add9d..HEAD` | **0** | whitespace OK |
| S11 | `git diff --name-status e6add9d..HEAD` (до этого файла) | **0** | ровно 7 `A`: `backend/scripts/purge_copilot.py`, `backend/tests/test_m12_purge.py`, `docs/evidence/M12-purge{,-clean,-clean2,-rework,-verify}.md`; существующие файлы не менялись |
| P-C | `uv run python probe_contract2.py` (temp) | **0** | `CONTRACT2_PROBE_OK`: `--help` 0; missing/blank/only-`DATABASE_URL` → 1; `--limit` 0/-1/1001/100000/abc/1.5/missing → 1; invalid `--before`/unknown flag → 1; parse_before default/naive/aware OK; unreachable DB dry-run/apply → 1 с masked target и без утечки; special-char/query DSN → 1 без утечки; malformed DSN → `***` |
| P-S | `uv run python probe_sanitizer.py` (temp) | **0** | `SANITIZER_PROBE_DONE`: 21 required hide-кейс PASS, 8 benign PASS, 6 `mask_dsn` PASS; residuals — `[OBSERVE]` в §2 P3-1 |
| P-D | `uv run python probe_db.py` (temp, регресс) | **0** | `DB_PROBE_OK`: все 12 независимых DB-проверок PASS (см. §4) |

## 2. Находки

### P2-1 (residual, advisory, test-only) — явно пустой пароль в URL всё ещё ломает тест

- **Статус:** для URL с паролем (`T1`) и URL без пароля/`pgpass` (`T2`) **закрыт**; для явно пустого пароля (`user:@host`, `T3`) **не закрыт**. Это по-прежнему хрупкость теста, **не** дефект CLI/маскировки.
- **Репродукция:** `TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app:@localhost:5432/cyberjab_test'`, `TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator:@localhost:5432/cyberjab_test'`, затем `uv run pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` → **exit 1**, `1 failed, 32 passed`.
- **Точная причина:** `_password()` (`backend/tests/test_m12_purge.py:87-90`) возвращает `""` для пустого пароля, поэтому тест уходит в `else` (`:708-715`), где ждёт `masked_target == migrator_url` и `"***" not in captured.out`. Но `mask_dsn` (`purge_copilot.py:155-189`) видит `:` в userinfo (`user:@host`) и корректно печатает `user:***@host`; CLI с этим URL: **exit 0**, `target=postgresql+psycopg://cyberjab_migrator:***@localhost:5432/cyberjab_test`, `candidates=0`.
- **Оценка:** **P2 (advisory)** — валидный SQLAlchemy URL с пустым паролем (подключение через `pgpass` работает) даёт красный тест; продуктовая логика исправна. Ранее падавший passwordless-вариант (`user@host`) и парольный вариант теперь зелёные.
- **Предлагаемый фикс (не применялся):** ветвиться не по истинности `password`, а по факту маскировки/наличию `:` в userinfo, например:
  ```python
  if masked_target != migrator_url:
      assert "cyberjab_migrator:***@" in captured.out
      if password:
          assert password not in captured.out
      assert migrator_url not in captured.out
  else:
      assert "cyberjab_migrator@localhost:5432/cyberjab_test" in captured.out
      assert ":***@" not in captured.out and "***" not in captured.out
  ```
  и параметризовать тест тремя URL (с паролем / без пароля / `user:@host`).

### P2-2 — закрыт для требуемых векторов; `sanitize_error` переработан (`purge_copilot.py:52-61, 192-247`)

`probe_sanitizer.py` подтвердил, что скрываются (на dummy-секретах, без утечек):

- точный `raw_url` с userinfo-паролем **и** query-секретами (`password`, `passwd`, `secret`, `token`, `api_key`, `sslpassword`, mixed case `Password`/`TOKEN`, `&sslmode=require` сохраняется);
- другой хост/порт/схема в тексте: `postgresql+psycopg://analyst:OtherHostPw@other.example:6543/otherdb?sslpassword=...&sslmode=require&token=...&password=...` → все секреты скрыты, хост/порт/БД и `sslmode=require` сохранены;
- percent-encoded userinfo-пароль (`p%40ss%3Aw%2Ford@...`) и raw `@`/`:` в пароле; empty userinfo пароль маскируется;
- несколько query-параметров, смешанный регистр ключей (`PASSWORD`, `ToKeN`, `X-Api-Key`, `CLIENT_SECRET`, `passfile`), URL-encoded значения (`Pass%40Word`, `Tok%2FVal`, `Sec%3AVal`), encoded separators `password%3D...`/`token%3d...`, standalone `password=...`, `&token=...`, `secret=...`, `client_key=...`;
- драйверный key=value DSN `host=... port=... user=... password=DriverPw ...` (unquoted), JDBC URL, URL в `<...>`, query-only URL;
- benign-сообщения **не изменены**: `connection refused`, `timeout expired`, `database does not exist`, `sslmode=require`, `host=db.example port=5432 user=analyst`, `connection refused (host=...)`, `FATAL: password authentication failed for user "analyst"`, `could not connect to server: Connection refused`;
- `mask_dsn`: passwordless без `***`, empty `user:***@`, raw `@` / `:` в пароле, encoded-спецсимволы + query-секреты, `not a url` → `***`.

**P3-1 (advisory, residuals вне требуемых векторов; не блокируют):**

| Обход | Факт (dummy) | Оценка |
| --- | --- | --- |
| quoted / spaced / dict представление пароля в другом DSN | `password='Driver Quoted'`, `password = DriverSpaced`, `{'password': 'DictPw'}` остаются сырыми | P3: не URL/query-форма; реальные ошибки драйвера в CLI-путях таких строк не дают; опционально расширить `_SENSITIVE_PAIR_IN_TEXT` на кавычки/пробелы/`:` |
| raw `)` внутри значения password в **другом** URL | `...?password=Sec)ret` → `password=***)ret` (суффикс `ret` сырой); encoded `%29` и точный `raw_url` безопасны | P3: нестандартный неencoded символ; лечится удалением `()` из exclude-класса или разбором значения до `&`/`#` |
| percent-encoded **ключ** в другом URL | `...?pass%5Fword=EncKeyPw` остаётся сырым; точный `raw_url` с таким ключом безопасен через `_known_secrets` | P3: нестандартный encoded-key в чужом URL |
| no-scheme `//user:NoSchemePw@host` / raw `/` в userinfo | пароль остаётся сырым (`postgresql://user:p/ss@host/db`) | P3/вне контракта: DSN требует scheme, `/` в userinfo должен быть `%2F` |
| standalone lowercase-encoded значение из `raw_url` | `q%3dvalue` при `raw_url` с `q%3Dvalue` остаётся сырым | P3: exact-URL и key=value формы безопасны |
| fragment/path | `sanitize_error` маскирует `#password=FragPw&token=FragTok`, но **не** unkeyed `#RawFragSecret` и `/RawPathSecret/`; `mask_dsn` оставляет fragment целиком сырым, включая `#password=FragQuerySecret&token=FragTok`; CLI с dummy-URL печатает это в `target=...` (`frag_leak=True`, `token_leak=True`); SQLAlchemy `make_url` при этом трактует `#` после `?` как часть query (`connect_timeout='1#password=...'`, `token='FragTok'`) | **P3**: fragment/path — не credential-позиции DSN (path — имя БД, печатается в target по назначению); для `#`-fragment с sensitive key=value рекомендуется hardening `mask_dsn` (маскировать fragment-пары/запрещать `#` в DSN) и явно не класть секреты в path/fragment |
| overmask benign `key`-подстрок | `monkey=banana turkey=dinner hockey=stick` → `monkey=*** turkey=*** hockey=***` | Наблюдение P3: следует из токена `key` в `_SENSITIVE_QUERY_PARTS`; требуемые benign-строки не затронуты |

Ни один residual не воспроизведён на реальных ошибках драйвера в CLI (connection refused/timeout, invalid option, permission denied, malformed DSN, special-char password) — нормальные stdout/stderr/JSON-отчёты секретов не содержат.

## 3. Проверка изменений rework и тестов Engineer

- Дифф `231ac2e..HEAD`: `backend/scripts/purge_copilot.py` (`+72/-11`), `backend/tests/test_m12_purge.py` (`+114/-2`), новые `docs/evidence/M12-purge-rework.md` (`+88`) и `docs/evidence/M12-purge-clean2.md` (`+43`); CLEAN round 2 (`1a0849e`) — только добавление `M12-purge-clean2.md` (`git diff --name-status 973065c..1a0849e` — 1 файл, код/тесты не менял).
- Новые pure-тесты `test_m12_purge.py:178-280` осмысленны: `mask_dsn` passwordless/empty/raw `@`/colon/query-only; `sanitize_error` raw URL с userinfo+query, other host/port/encoded значения/`%3D`/standalone/raw `@`, benign-строки. `test_dry_run...` теперь проверяет `masked_target = cli.mask_dsn(url)` и ветвится по паролю; для password и passwordless URL проходит (T1/T2), для явно пустого — падает (T3, P2-1).
- Число тестов: `23` в `test_m12_purge.py` (19 прежних + 4 новых pure) + `10` в `test_0047_copilot_schema.py` = **33** (T1/T2).
- Прежние P2-1/P2-2 в моём round-1 evidence: P2-2 закрыт; P2-1 закрыт частично (см. выше).

## 4. Регресс ключевых фактов H-07 (независимый `probe_db.py`, exit 0 — `DB_PROBE_OK`)

Сид: 5 диалогов × (1 session, 2 messages, 1 suggestion) = `5/10/5`: `old_open` `2000-01-01`, `old_archived` `2000-01-02` `ARCHIVED`, `just_before` `2000-12-31T23:59:59.999999Z`, `boundary_equal` ровно `2001-01-01T00:00:00Z`, `fresh` = `now()`; во всех title/content/body sentinel-строки.

| Проверка | Exit | Факт |
| --- | ---: | --- |
| dry-run in-process event capture | **0** | statements = 2: `SET TRANSACTION READ ONLY` + count; **0** `purge_expired`, **0** `DELETE/UPDATE/INSERT`, **0** `app.copilot_purge`/CAS-GUC; предикат `s.last_message_at <` 3×; БД до/после `5/10/5`; report keys 13, `candidates=3/6/3`, `deleted=0`, `batches=0`, `limit=100` |
| dry-run subprocess (пароль в URL) | **0** | `candidates=3/6/3`, `deleted=0`, target masked `:***@`, sentinel/PII/пароль не найдены, БД не изменилась |
| dry-run subprocess (URL без пароля, pgpass) | **0** | target `cyberjab_migrator@localhost:5432/cyberjab_test` без `:***@`; `candidates=3/6/3`, `deleted=0` |
| naive / aware `--before` | **0** | naive `2001-01-01T00:00:00` → warning UTC, report `2001-01-01T00:00:00Z`, `3/6/3`; aware `2001-01-01T05:00:00+05:00` — тот же before и `3/6/3`, stderr пуст |
| default `--before` | **0** | `before=2026-06-28T13:28:35.095870Z` в окне `now-180d ±5s`; `candidates=4/8/4` (все кроме fresh) |
| `--limit 1` и `--limit 1000` (dry-run) | **0** | оба приняты, `limit` эхом, `candidates=3/6/3` |
| `--apply --limit 1 --before 2001-01-01T00:00:00Z` | **0** | `batches=4`, `sessions_deleted=3`, `messages_deleted=6`, `suggestions_deleted=3`; `old_open/old_archived/just_before` → `0/0/0`; `boundary_equal` и `fresh` целы `1/2/1`; FK-ошибок нет; report без `candidates_*`, без PII/пароля |
| повторный `--apply --limit 1` | **0** | `batches=1`, `deleted=0/0/0`; boundary/fresh целы — идемпотентно |
| привилегии | **0** | `cyberjab_app` `EXECUTE=false`, migrator `true`, owner=`cyberjab_migrator`, table SELECT app `false`; прямой вызов app → SQLSTATE **42501**; CLI с app URL (dry-run/apply) → exit **1**, `permission denied`, masked target, без утечки, БД не изменилась |
| `expiresAt` | **0** | `service._session_out(...)`: `retentionDays=180`, `expiresAt == lastMessageAt + 180d` |
| FK-сбой | **0** (retry) | blocker на `DELETE sessions`: apply → exit **1**, stderr `foreign key`, JSON-отчёт не создан, строки `1/2/1` целы (rollback батча); после `DROP TABLE` retry → exit **0**, `deleted=1/2/1` |
| cleanup | **0** | `alembic_version=0047`, blocker `NULL`, `copilot.*` total `0/0/0`, verify-тенант `0/0/0` |

## 5. Ограничения / что осталось непроверенным

- Только disposable `cyberjab_test` на `localhost`; реальный cron/ops, продовая БД, удалённый CI и полный H-08 гейт `scripts/test.ps1 -DbTests -E2E` не запускались.
- Живые внешние сервисы не затрагивались; CLI сети не использует (S7).
- P2-1 (empty-password тест) и P3-1 (санитайзер residuals) не исправлялись по условию независимой проверки; фиксы/оценки — в §2.
- Merge/push в `main`/`m12-integration` не выполнялись; единственный новый файл этого коммита — `docs/evidence/M12-purge-reverify.md`, push — fast-forward в `origin/m12-07-purge`.
