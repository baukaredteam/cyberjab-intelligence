# M11 P-3 — REWORK после BLOCK Reviewer (P1-1…P1-3, P2/P3)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Ветка:** `m11-p3-m10-mediums`; база `0a859c6` (REVIEW BLOCK поверх VERIFY-READY `00fb378`); дерево = `main b52a1cc` + P-3.
- **Коммит с кодом и тестами:** `6e7c3e847b74ee42fb7a451f5563f697183b0d7f` (`fix(M11-P3): harden P3-02 redaction and address review P1/P2`). Evidence-коммит — HEAD ветки.
- **Роль:** Engineer (rework по `docs/evidence/M11-P3-review.md` §1–2); CLEAN/Verifier/Reviewer не запускались; push/merge не выполнялись.

## 1. Что исправлено

### P1-1 — CPU-DoS `_EMAIL` (линейное время)

- `backend/app/modules/customers/field_onboarding.py:259` — `_EMAIL` переписана: левый lookbehind `(?<![A-Za-z0-9._%+-])` + атомарные группы `(?>...)`; moving start positions блокируются lookbehind, длинный dotted/hyphen токен сканируется один раз.
- `_DOMAIN_FREE` (`:276`) также переведена на lookbehind + atomic labeling + allowlist TLD, чтобы не давать backtracking на тех же токенах (и не маскировать `report.pdf`).
- Замер (`backend/.venv`, `redact_text(..., HUNT)`):
  - `dotted-120K` (2×120K + email, len 240 029) — **0.301 c**;
  - `hyphen-120K` (2×144K + email, len 288 029) — **0.289 c**;
  - `dotted-1MiB` (2×1 MiB + email, len 2 097 181) — **2.488 c**;
  - canary-email во всех случаях замаскирован (`email_masked=True`).

### P1-2 — `_USER_FREE`: sshd-имена и KV-структура

- `field_onboarding.py:288-300`: `_FREE_STOPWORDS` сгруппированы в `(?!(?:...)\b)`; правая граница группы 3 `(?![A-Za-z0-9_=.:\\-])`; `_USER_FREE` использует расширенный `_USER_NAMES`; group2 поддерживает `invalid user `.
- Результат (HUNT-профиль):
  - `Failed password for alice from <ip> port 22 ssh2` → `for *** from *** port 22 ssh2`;
  - `Failed password for invalid user admin from <ip>` → `for invalid user *** from ***`;
  - `login for admin` / `login for tom` / `login for user1` → `for ***`;
  - `eventName=User Login srcuser=alice action=success` → `eventName=event-1 srcuser=*** action=success` (ключ `srcuser` цел, `Login` не остаётся, `***=***` нет);
  - `Failed login srcuser=alice action=success` → `Failed login srcuser=*** action=success`.
- Слова `for authentication`, `report.pdf`, `std::vector` не редактируются (P2-3).

### P1-3 — IPv4-embedded IPv6

- `field_onboarding.py:241-257`: IPv4-embedded альтернативы идут первыми (`6 hex:IPv4`, `hex-prefix::IPv4`, `::[hex:]IPv4`); hex-only альтернативы больше не матчат префикс перед `.`/словом — общая правая граница `(?![0-9A-Fa-f:.\w])`, левая `(?<![0-9A-Fa-f:\w])`.
- Все формы (`::ffff:192.0.2.128`, `64:ff9b::192.0.2.33`, `2001:db8::192.0.2.33`, `0:0:0:0:0:ffff:192.0.2.128`, `::192.0.2.33`) → ровно `***`; обычный `2001:db8::42` → `***`; `std::vector` не тронут.

### P2/P3

- **P2-1:** `_USER_NAMES` (`field_onboarding.py:228`) расширен `userid`, `user_name`, `src_user`, `dst_user`, `sourceuser`/`source_user`, `destinationuser`/`destination_user`, `login`; `_PII_FIELDS` и `log_onboarding._HUNT_PII_NAMES` (`log_onboarding.py:96`) синхронизированы. Значения `src_user`, `dst_user`, `sourceuser`, `destinationuser`, `userid`, `user_name`, `login` маскируются, ключи сохраняются.
- **P2-2:** `_EVENT_NAME_ASSIGN` (`field_onboarding.py:305`) покрывает JSON, quoted-key KV `"EVENT NAME"="User Login"`, colon-форму `eventName: User Login`, unquoted multi-word `eventName=User Login srcuser=...` (значение до следующего `key=`/разделителя/конца строки), одинарные/двойные кавычки; CSV-блоки с заголовком `eventName`/`qidname` (`_csv_event_cells`, `_redact_csv_event_names`) — best-effort по столбцу. Уже нормализованные `event-N` повторно не перенумеровываются.
- **P2-3:** `_DOMAIN_FREE` — allowlist TLD + atomic; `_USER_FREE` stopwords дополнены `authentication/authorization/...`; `_IPV6` не матчит `std::vector` из-за `\w`-границ.
- **P2-4:** `generation_service.py:66,218-252` — `SET LOCAL`-эквивалент `set_config('lock_timeout', '65s', true)` перед `pg_advisory_xact_lock`; SQLSTATE `55P03` → `ConflictError` (409, detail `Hunt card generation is already in progress`). Тест `test_generation_lock_times_out_with_conflict` (`tests/test_m10_demo.py:1768`) с `100ms`-таймаутом.
- **P3-5:** `generation_service.py:387` — `stored_existing is None` при существующем id → `ConflictError` (409), а не проваливание в генерацию; финальный `return` явно `True`.
- **P3-6 (не блокер, оставлено):** внутренний usecase `agents/hypothesis_bridge.py` по-прежнему вызывает `generate_hunt_card` без `require_passing_aql=True`; HTTP-путь (`generation_service.py:395`) передаёт `True`. Файл в этом rework не изменялся; при подключении usecase к сохранению карточек нужно передать `require_passing_aql=True` или включить флаг по умолчанию.

## 2. TDD RED → GREEN

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| RED-1 | `pytest -q tests/test_m10_log_onboarding.py -k "long_dotted or sshd or ipv4_embedded or extended_username or normalizes_event_name or over_redact"` (до правок) | **1** | `7 failed, 19 deselected, 1 warning in 50.63s`: dotted-токен **25.358 c**, hyphen **24.287 c**, `alice`/`admin` не маскируются, `***.0.2.128`, `src_user=bob0` raw, quoted `EVENT NAME` raw, `***`/`st***vector` over-redaction |
| GREEN-1 | та же команда (после правок) | **0** | `7 passed, 19 deselected, 1 warning in 0.64s` |
| PURE | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` (без DB env) | **0** | `52 passed, 18 skipped, 1 warning in 2.38s` |
| RED-2 | `pytest -q tests/test_m10_demo.py -k "generation_lock_times_out"` на `cyberjab_m5b_test` (до правки lock) | **1** | `1 failed, 14 deselected`: `'acquired'` вместо `ConflictError` (ожидание без таймаута) |
| GREEN-2 | та же команда (после правки lock) | **0** | `1 passed, 14 deselected, 1 warning in 1.34s` |

Новые регресс-тесты: `test_m10_log_onboarding.py:404` (P1-1, param 2 токена), `:414` (P1-2 sshd/KV), `:455` (P1-3), `:470` (P2-1 + `_is_hunt_pii`), `:503` (P2-2), `:535` (P2-3), `test_m10_demo.py:1768` (P2-4).

## 3. Итоговые проверки

Изоляция: отдельная disposable-БД **`cyberjab_m5b_test`** (владелец `cyberjab_migrator`, не `cyberjab_test`; H-02 не затронут).

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
$env:EXPECTED_HEAD              = "0044"
```

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| T1 | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_demo.py tests/test_m10_sigma_aql.py` (m5b, `0044`) | **0** | `139 passed, 1 warning in 13.36s` |
| T2 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` (m5b, `EXPECTED_HEAD=0044`) | **0** | SQL-пробы `0027…0044` все PASS; pytest **1157 passed, 1 warning in 532.71s**; vitest **18 files / 85 passed**; Playwright **15 passed (1.9m)**; итог `All requested test suites passed.` |
| S1 | `backend/.venv/Scripts/ruff.exe check .` | **0** | `All checks passed!` |
| S2 | `backend/.venv/Scripts/mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| S3 | `backend/.venv/Scripts/lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| S4 | `git diff --exit-code b52a1cc -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py contracts apps/analyst-web/src` | **0** | замороженные файлы, OpenAPI и UI `src` без diff; `hypothesis_bridge.py` — только прежние +19 строк P3-01 |
| S5 | `git diff --exit-code 0a859c6..6e7c3e8 -- docs/evidence/M11-P3-review.md docs/evidence/M11-P3-verify.md` | **0** | review/verify receipts не изменялись (проверено до evidence-коммита) |

## 4. Diffstat, rollback, ограничения

- Код/тесты (`6e7c3e8`): 5 files, **+372/−58** — `field_onboarding.py` (+144/−45), `generation_service.py` (+27/−12), `log_onboarding.py` (+6/−0), `test_m10_log_onboarding.py` (+144/−0), `test_m10_demo.py` (+51/−1). Этот evidence-файл — отдельный docs-коммит.
- Rollback: revert `6e7c3e8` (и docs-коммита); миграции/контракты/UI не затрагивались.
- `main` = `b52a1cc` не тронут; push/merge/deploy не выполнялись; live Vault/LLM/Threadlinqs/QRadar не вызывались.
- CSV-редакция EVENT NAME — best-effort по CSV-заголовку; CSV-столбцы username/IP в этом rework не добавлялись (парсер логов CSV не заявляет как отдельный формат; контракт P3-02 его не требовал).
- P3-6 остаётся открытым как advisory (см. §1); P2/P3 закрыты, кроме него.
