# M11 P-3 — REWORK 2 после BLOCK (`M11-P3-rework-review.md`: P1-A…P1-D + P2/P3)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Ветка:** `m11-p3-m10-mediums`; база `317c6b0` (rework-review BLOCK поверх VERIFY-READY `646e3e0`); код/тесты rework-1 = `6e7c3e8`.
- **Коммит с кодом и тестами:** `6e77dd3f1b657203a405a3b022d51f8e7d7a48c2` (`fix(M11-P3): close P3-02 redaction P1-A..D`). Evidence-коммит — HEAD ветки.
- **Роль:** Engineer; CLEAN/Verifier/Reviewer не запускались; push/merge не выполнялись; `main` = `b52a1cc` не тронут.

## 1. Что исправлено

### P1-A — EVENT NAME больше не рвёт JSON и quoted KV

- `backend/app/modules/customers/field_onboarding.py:710` — `_event_name_spans`: quote-aware сканер вместо `_EVENT_NAME_ASSIGN`. Вне строковых литералов распознаёт bare/quoted ключ `eventName`/`EVENT NAME`/`qidname` + `=`/`:`, читает quoted-значение (с `\`-escape) или unquoted до следующего `key=`/разделителя/кавычки/конца строки; внутри `"..."`/`'...'` (message/msg JSON и KV) ничего не матчит. `(?<![A-Za-z0-9_])` для bare-ключа закрывает `someeventName=`.
- `_event_name_spans` + `_redact_event_names` (`:832`): замена по точным спанам значения, кавычка сохраняется; `raw` декодируется для JSON-строк; уже `event-N` и `***` не перенумеровываются.
- Проверено: `{"message": "saw eventName=User Login today", "user": "alice"}` остаётся валидным JSON (`message` цел, `user="***"`); `{"eventName": "User Login", "message": "eventName=Other"}` → `eventName="event-1"`, `message` цел; NDJSON из двух строк валиден; `message="saw eventName=User Login today" srcuser=alice action=success` → `message="saw eventName=User Login today" srcuser=*** action=success` (кавычка и поле `message` целы, `parse_log` видит `message`).

### P1-B — домены без TLD-allowlist

- `field_onboarding.py:276-297,867` — убран `_DOMAIN_TLDS`; `_DOMAIN_FREE` снова матчит любой dotted-token с буквенным последним label (lookbehind + atomic для линейности), а `_redact_free_domain` оставляет только известные файловые расширения (`_FILE_EXTENSIONS`: pdf, md, txt, log, json, csv, zip, png, …).
- Проверено: `web.company.ge`, `api.security`, `host.solutions`, `box.network`, `mail.company`, `dc.office`, `x.pro`, `y.cc`, `z.name`, `host.mobi`, `server.corp.company` → `***`; `report.pdf`, `README.md`, `notes.txt`, `access.log`, `data.json`, `archive.zip`, `image.png` не тронуты.

### P1-C — username перед `:`, `(`, `=`, `invalid`

- `field_onboarding.py:298-316` — `_USER_FREE`: правая граница `(?![A-Za-z0-9_.\\-])` больше не блокирует `:`/`(`/`=`/`)`; group2 допускает `(` и `invalid`/`user`; `_FREE_USER_NAMES` (без голого `login`, чтобы не маскировать прозу `login today`) + `login name`; negative lookahead защищает KV-ключи `_USER_NAMES|_EVENT_NAME_KEY` перед `=`.
- Проверено: `user alice: logged in` → `user ***: logged in`; `login for alice: ok` → `login for ***: ok`; `Failed password for alice: bad` → `for ***: bad`; `user (alice)` → `user (***)`; `for invalid alice` → `for invalid ***`; `user alice=admin` → `user ***=admin`; прежние sshd/KV кейсы (`for alice`, `for invalid user admin`, `for tom/user1`, `eventName=User Login srcuser=alice` → `eventName=event-1 srcuser=***`, `Failed login srcuser=alice` → `srcuser=***`, без `***=***`) сохранены.
- P2 over-redaction: `user id 123 by services` остаётся без изменений (стоп-слова `id`, `service`, `services`).

### P1-D — сжатые IPv4-embedded IPv6

- `field_onboarding.py:245-261` — `_IPV6`: добавлены общие compressed-альтернативы `(?:hex:){1,5}:(?:hex:){0,4}IPv4` и `::(?:hex:){0,5}IPv4` (плюс полная `(?:hex:){6}IPv4`), границы `\w` не трогают `std::vector`/`C::foo`.
- Проверено: `::1:2:192.0.2.1`, `::1:2:3:192.0.2.1`, `::1:2:3:4:5:192.0.2.1`, `::ffff:0:192.0.2.128`, `::ffff:0:0:192.0.2.128`, `1:2::3:4:192.0.2.1`, `1:2:3:4:5:6:192.0.2.1`, `1:2:3:4:5::192.0.2.1`, `2001:db8:0:0:0:0:192.0.2.33`, `2001:db8::192.0.2.33`, `::ffff:192.0.2.128`, `::192.0.2.33`, `64:ff9b::192.0.2.33`, `0:0:0:0:0:ffff:192.0.2.128` → ровно `***`.

### P2/P3 (безопасные/тривиальные)

- **CSV с запятой в кавычках:** `_csv_event_cells`/`_redact_csv_event_names` (`:766,799`) переведены на `csv.reader`/`csv.writer`; `"User, Login",success` → `event-2,success` (лейблы отсортированы: `Password Reset` = event-1, `User, Login` = event-2), хвостов `Login"` нет.
- **`lock_timeout` вне advisory-lock:** `generation_service.py:66` — `_GENERATION_LOCK_TIMEOUT = "70s"` (бюджет модели 60 c + запас); `_lock_generation` (`:218`) запоминает `current_setting('lock_timeout')`, ставит локальный таймаут только на `pg_advisory_xact_lock` и после успешного захвата восстанавливает прежнее значение. Тест `test_generation_lock_restores_previous_lock_timeout` (`tests/test_m10_demo.py:1768`). Маппинг `55P03 → ConflictError(409)` и тест таймаута сохранены (`:1791`).
- **`_PII_FIELDS`:** добавлены `source_user`/`destination_user` (синхронизация с `_HUNT_PII_NAMES`). Осознанно меняет legacy `pii`-флаг `build_suggestion` для этих имён (ранее добавленные `login/userid/user_name/...` — то же намеренное поведение); pure-набор M7-B/onboarding зелёный.
- **P3 boundary:** `someeventName=Foo` не матчится как EVENT NAME (boundary в сканере).
- **P3-6 (отложено, не блокер):** внутренний `agents/hypothesis_bridge.py` usecase по-прежнему вызывает `generate_hunt_card` без `require_passing_aql=True`; HTTP-путь передаёт `True`. Файл не менялся.

## 2. TDD RED → GREEN

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| RED-2 | `pytest -q tests/test_m10_log_onboarding.py -k "keeps_json_and_quoted_kv or masks_free_text_domains or masks_usernames_before_colon or compressed_ipv4 or quoted_csv_event"` (до правок) | **1** | `5 failed, 26 deselected, 1 warning in 0.84s`: JSON `Expecting ',' delimiter`, `web.company.ge` raw, `user alice:` raw, `::1:2:***`, CSV `'event-2, Login",success'` |
| GREEN-2 | та же команда + старые P1/P2-фильтры (`-k` включает long_dotted/sshd/ipv4_embedded/extended_username/normalizes_event_name/over_redact) | **0** | `12 passed, 19 deselected, 1 warning in 1.03s` |
| PURE | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` (без DB env) | **0** | `57 passed, 18 skipped, 1 warning in 2.49s` |
| PROBE | сводный пробник всех кейсов `M11-P3-rework-review.md` + прошлых review (JSON/NDJSON/KV, домены/файлы, username, IPv6/`std::vector`, past cases, P1-1 тайминги) | **0** | `ALL REVIEW CASES PASS`; P1-1: dotted-120K **0.351 c**, hyphen-120K **0.320 c**, dotted-1MiB **2.978 c**, email canary masked |
| LOCK | `pytest -q tests/test_m10_demo.py -k "generation_lock"` на `cyberjab_m5b_test` | **0** | `2 passed, 14 deselected, 1 warning in 1.69s` |

Новые/расширенные тесты: `test_m10_log_onboarding.py:540` (P1-A), `:576` (P1-B), `:605` (P1-C + over-redaction), `:621` (P1-D), `:642` (CSV quoted + key boundary); `test_m10_demo.py:1768` (lock_timeout restore), `:1791` (timeout 409).

## 3. Итоговые проверки

Изоляция: disposable-БД **`cyberjab_m5b_test`** (владелец `cyberjab_migrator`, `alembic_version=0044`), не `cyberjab_test`; H-02/H-03 не затронуты.

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
$env:EXPECTED_HEAD              = "0044"
```

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| T1 | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_demo.py tests/test_m10_sigma_aql.py` (m5b, `0044`) | **0** | `145 passed, 1 warning in 13.10s` |
| G1 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` (m5b, `EXPECTED_HEAD=0044`; порты 8000/5173 были свободны) | **0** | SQL-пробы `0027…0044` все PASS; pytest **1163 passed, 1 warning in 556.16s**; vitest **18 files / 85 passed**; Playwright **15 passed (2.0m)**; `All requested test suites passed.` |
| S1 | `backend/.venv/Scripts/ruff.exe check .` | **0** | `All checks passed!` |
| S2 | `backend/.venv/Scripts/mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| S3 | `backend/.venv/Scripts/lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| S4 | `git diff --exit-code b52a1cc -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py contracts apps/analyst-web/src` | **0** | замороженные файлы/OpenAPI/UI `src` без diff; `agents/hypothesis_bridge.py` — только прежние +19 строк P3-01 |
| S5 | `git diff --exit-code 317c6b0 -- docs/evidence/M11-P3-rework-review.md docs/evidence/M11-P3-review.md docs/evidence/M11-P3-verify.md docs/evidence/M11-P3-rework.md` | **0** | review/verify receipts не изменялись (до evidence-коммита) |

## 4. Diffstat, rollback, отложенное

- Код/тесты (`6e77dd3`): 4 files, **+339/−57** — `field_onboarding.py` (+191/−56), `generation_service.py` (+8/−1), `test_m10_demo.py` (+23/−0), `test_m10_log_onboarding.py` (+117/−0). Этот evidence-файл — отдельный docs-коммит.
- Rollback: revert `6e77dd3` (и docs-коммита); миграции/контракты/UI не затрагивались; live Vault/LLM/Threadlinqs/QRadar не вызывались.
- Отложено/ограничения: **P3-6** (`hypothesis_bridge` usecase); CSV остаётся best-effort (поддержаны quoted-запятые на строку, встроенные переводы строк в CSV-ячейках не разбираются); глобальный маппинг SQLSTATE `55P03` вне advisory-lock не добавлялся — восстановление прежнего `lock_timeout` снимает основной риск при дефолтном `0`; предсуществующий ненулевой `lock_timeout` сессии восстанавливается как был; живой P-4 не проверялся; CLEAN/Verifier/Reviewer не запускались.
