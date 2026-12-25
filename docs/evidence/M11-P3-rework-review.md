# M11 P-3 — REWORK re-review (`/code-review` × `/interrogate`)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Роль:** Reviewer (независимо; код не правился, изменён только этот docs-файл).
- **Ветка / SHA:** `m11-p3-m10-mediums` @ `646e3e0ed455cf91c158f5389ce65f9275a20868`; код/тесты rework `6e7c3e8`, evidence `995112f`, verify `646e3e0`; предыдущий review `0a859c6`.
- **База:** `main` @ `b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; дельта к ревью: `git diff 0a859c6..646e3e0` (7 файлов: 3 prod, 2 теста, 2 docs evidence).
- **ВЕРДИКТ: BLOCK** — P0 = 0, **P1 = 4** (2 новых регрессии + 2 недозакрытых P1 в `field_onboarding.py`), P2 = 4 (advisory).

---

## 1. Статус прошлых P1 (что реально закрыто)

- **P1-1 (`_EMAIL` CPU-DoS) — ЗАКРЫТ.** `field_onboarding.py:259-264` (lookbehind + atomic), `:276-281` (`_DOMAIN_FREE` atomic + allowlist). Независимый замер HUNT `redact_text`: dotted 120K → **0.162 c**, 240K → **0.304 c**, 1 MiB → **1.280 c**; hyphen 1 MiB → **0.874 c**; `eventName=` + 300K слов → **0.141 c**; `user`-проза 270K → **0.333 c**. Квадратичности/катастрофического backtracking не видно; email-канарейка маскируется.
- **P1-2 (sshd/KV username) — ЧАСТИЧНО.** Заявленные случаи исправлены: `Failed password for alice` → `for ***`, `for invalid user admin` → `for invalid user ***`, `login for tom/user1/root` → `***`, `eventName=User Login srcuser=alice action=success` → `eventName=event-1 srcuser=*** action=success`, `Failed login srcuser=alice` → `Failed login srcuser=***` (KV-ключ цел, `***=***` нет). Но см. **P1-C** — правая граница `_USER_FREE` оставляет утечки в обычном тексте с `:`, `(`, `=`.
- **P1-3 (IPv4-embedded IPv6) — ЧАСТИЧНО.** Пять заявленных форм (`::ffff:192.0.2.128`, `64:ff9b::192.0.2.33`, `2001:db8::192.0.2.33`, `0:0:0:0:0:ffff:192.0.2.128`, `::192.0.2.33`) → ровно `***`; `std::vector`/`C::foo`/MAC/время не тронуты. Но см. **P1-D** — сжатые формы `::` + ≥2 hex-групп + IPv4 маскируются частично.

---

## 2. P0 / P1 — блокеры

### P1-A (новая регрессия) — `_EVENT_NAME_ASSIGN` рвёт JSON и quoted KV, если `eventName=`/`:` встречается внутри строкового значения сообщения

- **Где:** `backend/app/modules/customers/field_onboarding.py:302-312` (`_EVENT_NAME_NEXT_KEY` / `_EVENT_NAME_ASSIGN`), `:698-736` (`_redact_event_names`), применяется на `:758-759`.
- **Дефект:** unquoted-альтернатива значения `[^\r\n,;&}]+?` (`:311`) не исключает кавычки `"`/`'`, поэтому внутри JSON-строки или quoted KV-значения она захватывает закрывающую кавычку (и текст до следующего разделителя) и заменяет её меткой `event-N`; `_assign_replace` (`:724-733`) ставит quote только если токен начинается с кавычки, и закрывающая кавычка исчезает.
- **Факт (HUNT-профиль, независимая проба):**
  - `{"message": "saw eventName=User Login today", "user": "alice"}` → `{"message": "saw eventName=event-1, "user": "***"}` → `json.loads` → **JSON invalid** (`Expecting ',' delimiter`); `build_hunt_structure` → `OnboardingParseError PARSE_FAILED document is not valid JSON` → валидная загрузка JSON-лога падает (422), ранее JSON оставался синтаксически валидным.
  - `{"eventName": "User Login", "message": "eventName=Other"}` → `{"eventName": "event-2", "message": "eventName=event-1}` → **Unterminated string**.
  - `message="saw eventName=User Login today" srcuser=alice action=success` → `message="saw eventName=event-1 srcuser=*** action=success` (потеряна закрывающая кавычка `message`); парсер KV даёт `message='"saw'`, `eventName='event-1'`, структура полей ломается.
- **Сценарий отказа:** легитимный JSON/NDJSON или FortiGate KV-лог, где в `message`/`msg` встречается текст `eventName=...` или `eventName: ...` (частый случай для логов приложений/SIEM), → порча payload до парсинга, отказ загрузки или искажённая структура полей. Контракт P3-02 «редакция до хранения без поломки структуры» нарушен.
- **Конкретный фикс:** unquoted-значение не должно переходить через кавычки: исключить `"`/`'` из `[^\r\n,;&}]+?` (или требовать, чтобы `=`/`:`-форма не находилась внутри строкового литерала); для JSON/NDJSON обрабатывать `eventName` только как JSON-ключ (парсер-осведомлённый проход или отдельная regex-ветка только для `"key": "value"`); для KV — значение до следующего ` key=`/разделителя, но не дальше закрывающей кавычки внешнего значения. Обязательные регресс-тесты: JSON и KV с `eventName=`/`:` внутри `message` (JSON остаётся валидным, структура и ключи целы).

### P1-B (новая регрессия, ослабление редакции) — allowlist TLD в `_DOMAIN_FREE` пропускает free-text домены с реальными TLD вне списка

- **Где:** `field_onboarding.py:270-281` (`_DOMAIN_TLDS` / `_DOMAIN_FREE`), применяется на `:770`.
- **Дефект:** после P2-3 введён фиксированный список из ~50 TLD. Любой free-text домен с валидным TLD вне списка больше не маскируется (до rework `00fb378` маскировался любой dotted-token с буквенным последним label).
- **Факт (HUNT-профиль):** `visited web.company.ge today` → без изменений; также **raw** остаются `api.security`, `host.solutions`, `box.network`, `mail.company`, `dc.office`, `x.pro`, `y.cc`, `z.name`, `host.mobi`, `server.corp.company`. Keyed-формы (`domain=`, `hostname=`, `"hostname":"..."`, `url=`) по-прежнему маскируются (`domain=***`), но free-text — нет.
- **Сценарий отказа:** лог сообщения/URL-текст содержит домен клиента в зоне `.company`, `.security`, `.solutions`, `.bank`, `.network`, `.ge`/`.am`/`.az`/`.cz` и т.п. → raw домен сохраняется в `uploaded_files.payload`, нарушен контракт P3-02 «0 raw domain». P2-3 фикс over-redaction создал новую дыру.
- **Конкретный фикс:** не ограничивать TLD allowlist; вместо этого исключать известные расширения файлов (pdf, md, txt, log, json, ndjson, jsonl, cef, leef, kv, py, exe, dll, yml, yaml, xml, html, css, js, ts, csv, zip, tar, gz, png, jpg, …) и/или требовать контекст hostname/URL; либо использовать полный список публичных суффиксов. Тесты: `report.pdf`/`README.md`/`notes.txt` не тронуты, а `.company`, `.ge`, `.security`, `.solutions`, `.bank`, `.network`, `.pro`, `.cc`, `.name` маскируются.

### P1-C (недозакрытый P1-2) — `_USER_FREE` не маскирует username перед `:`, `(`, `=` и в части конструкций

- **Где:** `field_onboarding.py:293-299` (`_USER_FREE`, правая граница `(?![A-Za-z0-9_=.:\\-])` на `:298`), применяется на `:775`.
- **Дефект:** правая граница запрещает совпадение, если сразу после username стоит `:`/`(`/`=`; regex не пытается укоротить группу 3 и не находит альтернативу → username остаётся raw.
- **Факт (HUNT-профиль):**
  - `user alice: logged in` → без изменений (**alice raw**)
  - `login for alice: ok` → без изменений (**alice raw**)
  - `Failed password for alice: bad` → без изменений (**alice raw**)
  - `user (alice)` → без изменений (**alice raw**)
  - `user alice=admin` → без изменений (**alice raw**; `=admin` тоже)
  - `for invalid alice` → без изменений (**alice raw**)
- **Сценарий отказа:** сообщения приложений вида `user alice: logged in` или `for alice:` попадают в `uploaded_files.payload` с raw username → нарушен контракт «0 raw username».
- **Конкретный фикс:** убрать `:` и `(` из запрещающего класса (оставить запрет только для идентификатора-продолжения: `[A-Za-z0-9_.\\-]` и, при необходимости, `=` только когда токен похож на ключ `^[A-Za-z_][A-Za-z0-9_.-]*$`), либо проверять `=` отдельно после матча; для `invalid <name>` без слова `user` добавить обработку. Регресс-тесты на `user alice:`, `for alice:`, `user (alice)`, `for invalid alice`.

### P1-D (недозакрытый P1-3) — сжатые IPv4-embedded IPv6 с ≥2 hex-группами после `::` маскируются частично

- **Где:** `field_onboarding.py:241-258` (`_IPV6`: `:244-246` покрывают только `6 hex + IPv4`, `1..5 hex :: IPv4`, `::[1 hex:]IPv4`), применяется на `:761`.
- **Дефект:** валидные IPv6-литералы с `::` и двумя и более hex-группами перед встроенным IPv4 не матчатся целиком; hex-only альтернативы отсекаются правой границей `(?![0-9A-Fa-f:.\w])`, после чего `_IPV4` маскирует только IPv4-часть.
- **Факт (HUNT-профиль, `ip=<addr> x=1`):**
  - `::1:2:192.0.2.1` → `::1:2:***`
  - `::1:2:3:192.0.2.1` → `::1:2:3:***`
  - `::1:2:3:4:5:192.0.2.1` → `::1:2:3:4:5:***`
  - `::ffff:0:192.0.2.128` → `::ffff:0:***`
  - `::ffff:0:0:192.0.2.128` → `::ffff:0:0:***`
  - (полные формы `1:2:3:4:5:6:192.0.2.1`, `1:2:3:4:5::192.0.2.1`, `2001:db8:0:0:0:0:192.0.2.33` → `***` — OK)
- **Сценарий отказа:** в логе встречается IPv4-embedded IPv6 сжатой формы (IPv4-translated `::ffff:0:a.b.c.d`, `::a:b:a.b.c.d`) → в payload остаётся сырой префикс IPv6-адреса; маскировка IPv6 не полная.
- **Конкретный фикс:** добавить общую альтернативу для `::`-форм: `::(?:(?:{hex}:){1,5})?{ipv4}` (0..5 hex-групп после `::`) и/или общий разбор IPv6-литерала с IPv4-хвостом до `(?![0-9A-Fa-f:.\w])`. Регресс-тесты на все 5 форм выше.

---

## 3. P2 / P3 — advisory

1. **P2 — CSV с запятой в кавычках.** `_csv_event_cells`/`_redact_csv_event_names` (`field_onboarding.py:642-695`) режут строку по `,` без учёта кавычек: `"User, Login",success` → `event-2, Login",success` (хвост `Login"` остаётся, CSV ломается). CSV заявлен best-effort и парсером не поддерживается, но если редакция его трогает — использовать `csv`-модуль или не трогать quoted-ячейки с запятыми.
2. **P2 — `lock_timeout` остаётся на всю транзакцию.** `generation_service.py:233-235` ставит `set_config('lock_timeout','65s',true)` transaction-local; после захвата advisory-lock таймаут продолжает действовать на последующие блокировки (INSERT/row-locks до commit). `except DBAPIError` с `55P03 → ConflictError` обёрнут только вокруг advisory-lock (`:238-253`); 55P03 на более позднем запросе уйдёт как необработанный DBAPIError (500). Плюс 65 c близко к бюджету модели 60 c: под нагрузкой второй запрос может получить 409 за секунды до коммита первого. Фикс: после успешного `pg_advisory_xact_lock` вернуть `lock_timeout` к прежнему значению (или `0`) либо маппить 55P03 в 409 глобальным обработчиком; таймаут согласовать с `DEFAULT_BUDGET.maxDurationSeconds`. Логика 55P03→ConflictError и тест с `100ms` — корректны (подтверждено чтением и Verifier-пробой).
3. **P2 — `user id 123` / `by services`.** `_USER_FREE` маскирует `id` в `user id 123` (`user *** 123`) и `services` в `by services` (`by ***`); over-redaction не ломает безопасность, но снижает ценность лога. Расширить стоп-слова (`id`, `services`, `service`, `account` уже есть) или не считать `user id` именем.
4. **P3 — `_PII_FIELDS` влияет на legacy M7-B.** Добавление `login/userid/user_name/...` в `_PII_FIELDS` (`field_onboarding.py:167-180`) меняет `pii`-флаг в legacy `build_suggestion` (`:874`) для этих имён; выглядит намеренным (синхронизация с `log_onboarding._HUNT_PII_NAMES`), но это изменение поведения M7-B DTO для старых логов — зафиксировать в evidence/тесте. `source_user`/`destination_user` нормализуются `_is_hunt_pii` в True, но в `_PII_FIELDS` их нет (только `sourceuser`); при желании синхронизировать множество.
5. **P3 — нет `\b` перед ключом в `_EVENT_NAME_ASSIGN`** (`field_onboarding.py:306-308`): `someeventName=Foo` матчится как `eventName=Foo` (редактируется хвост слова). Добавить `(?<![A-Za-z0-9_])` перед key.
6. **P3-6 (из прошлого review, не блокер)** — внутренний `generate_hunt_card_for_report` (`agents/hypothesis_bridge.py:1792-1805`) по-прежнему сохраняет FAIL AQL-драфт; файл в rework не менялся.

---

## 4. Проверки и инварианты

- **Pure-тесты (мой прогон):** `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_sigma_aql.py tests/test_m10_hunt_card.py tests/test_m10_demo.py` → **140 passed, 31 skipped** (DB-тесты skipped: `TEST_DATABASE_URL` не задан).
- **Полный гейт** (`pytest 1157`, `vitest 85`, `Playwright 15`, SQL-пробы `0027–0044`) и 7/7 rework-проб + 6/6 регресс-проб P3 — приняты по независимому receipt Verifier (`docs/evidence/M11-P3-verify-rework.md`), повторно не запускались.
- **P2-1/P2-2/P2-3 (позитив):** 10 username-ключей и JSON/KV-формы маскируются с сохранением ключей; `eventName` формы (quoted-key KV, colon, JSON, unquoted multi-word, single quotes, CSV простой) нормализуются; `report.pdf`, `README.md`, `notes.txt`, `for authentication`, `std::vector`, `C::foo` не тронуты; legacy-дефолты без флагов не меняют вход.
- **P2-4:** `_GENERATION_LOCK_TIMEOUT == "65s"` (`generation_service.py:66`), `set_config(...,true)` + `pg_advisory_xact_lock` + `55P03→ConflictError` (`:218-253`), `stored_existing is None → ConflictError` (`:387`), финальный `return ..., True` (`:427`); `generation_service.py` не затрагивает маршруты/контракты.
- **Инварианты:** `git diff b52a1cc..646e3e0` — `0043/0044`, `cloud_model_adapter.py`, `vault_writer.py`, `contracts/`, `apps/analyst-web/src/`, `agents/{definitions,runs,sessions}.py`, `alembic/**` — пусто; `agents/` — только `hypothesis_bridge.py` (+19 строк P3-01); `main` = `b52a1cc` (не тронут); `HEAD` = `646e3e0`; delta не меняла `M11-P3-review.md`/прежние verify-receipts.
- **Не проверено:** живой P-4 (QRadar/Threadlinqs/LLM/Vault); мой DB-прогон lock_timeout (нет env; опираюсь на код и receipt Verifier); remote CI/denylist.

## 5. Следующее действие

- Код не правился; этот файл — единственное изменение Reviewer. Откат: `git revert` docs-коммита.
- **Для снятия BLOCK:** исправить P1-A (JSON/KV corruption), P1-B (domain TLD), P1-C (username colon/paren), P1-D (compressed IPv4-embedded IPv6) в `field_onboarding.py` + регресс-тесты в `test_m10_log_onboarding.py`; желательно закрыть P2-1/P2-2; затем повторный Verifier + REVIEW.
