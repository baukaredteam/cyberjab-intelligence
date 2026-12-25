# M11 P-3 — REWORK2 re-review (`/code-review` × `/interrogate`)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Роль:** Reviewer (независимо; код не правился, изменён только этот docs-файл).
- **Ветка / SHA:** `m11-p3-m10-mediums` @ `83c57d77bf40257681a8f4f4a5503c66c807dded` (код `f190691` поверх `4ae6490`/`6ec3f51`/`6e77dd3`, docs verify `83c57d7`); предыдущий review `317c6b0`.
- **База:** `main` @ `b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; дельта: `git diff 317c6b0..83c57d7` (8 файлов: `field_onboarding.py` +253/−? , `generation_service.py` +/-9, 2 теста, 4 docs evidence; кода в других модулях нет).
- **ВЕРДИКТ: BLOCK** — P0 = 0, **P1 = 1** (JSON с нестроковым `eventName`/`qidname` снова ломается; частично не закрыт P1-A), P2 = 4 (advisory).

---

## 1. Статус прошлых P1 / фиксов

- **P1-1 линейность — ЗАКРЫТ.** Замер HUNT `redact_text`: dotted 120K → **0.184 c**, 240K → **0.353 c** (ratio 1.92), dotted 1 MiB → **1.494 c**, hyphen 1 MiB → **1.120 c**, `eventName=` + 300K слов → **0.164 c**, `message="` + 300K → **0.321 c**, CSV 95K → **0.144 c**. Квадратичности нет; JSON остаётся валидным.
- **P1-A (JSON/quoted KV corruption) — ЗАКРЫТ ДЛЯ СТРОК, ОСТАЁТСЯ P1 для нестроковых JSON-значений.** Строковые кейсы исправлены: `{"message": "saw eventName=User Login today", "user": "alice"}` → **тот же JSON, `user="***"`, `json.loads` OK**; `message="saw eventName=User Login today" srcuser=alice` сохраняет кавычки KV; `someeventName=`/`"someeventName"=` не матчатся. Но `"eventName": null/12345/true/[...]/{...}` ломают JSON — см. **P1-1**.
- **P1-B (домены) — ЗАКРЫТ.** `web.company.ge`, `api.security`, `host.solutions`, `box.network`, `mail.company`, `dc.office`, `x.pro`, `y.cc`, `z.name`, `host.mobi`, `server.corp.company` → `***`; `report.pdf`, `README.md`, `notes.txt`, `file.json`, `archive.zip`, `app.log`, `script.py`, `version 1.2.3` не тронуты. Остаточная коллизия ccTLD/расширений — P2-1.
- **P1-C (username-границы) — ЗАКРЫТ для заявленных кейсов.** `user alice: logged in` → `user ***: logged in`; `login for alice: ok` → `login for ***: ok`; `user (alice)` → `user (***)`; `for invalid alice` → `for invalid ***`; `user alice=admin` → `user ***=admin` (alice скрыт); KV-ключи `srcuser=`, `login=` и 10 вариантов ключей целы и замаскированы; `by services`, `user id 123` не тронуты. Остатки — P2-2/P2-3.
- **P1-D (IPv4-embedded IPv6) — ЗАКРЫТ.** Все 19 проверенных форм (включая `::1:2:192.0.2.1`, `::1:2:3:4:5:192.0.2.1`, `::ffff:0:192.0.2.128`, `::ffff:0:0:192.0.2.128`, `1:2:3:4:5:6:192.0.2.1`, `2001:db8:1:2:3:4:192.0.2.1`) → ровно `***`; `std::vector`, `C::foo`, MAC, время не тронуты; `fe80::1%eth0` → `***%eth0` (zone id не IP), `[2001:db8::abcd]:443` → `[***]:443`.
- **Colon-фикс (rework3) — РАБОТАЕТ для буквенных ключей, но есть P2.** `eventName: Brute Force Attempt srcuser: alice action: success` → `eventName: event-1 srcuser: *** action: success`; `eventName: User Login at 10:00:00 srcuser: alice`, `::1`, `http://example.com/x` корректны; `eventName=...` и quoted-KV, single-quote, CSV с запятой в кавычках (`"User, Login"` → `event-2`) исправлены. Числовые colon-поля без пробела теряются — см. **P2-4**.
- **CSV** через `csv.reader`/`csv.writer` (`field_onboarding.py:772-835`) корректен на quoted-запятой и обычных ячейках; multiline CSV не поддерживается (best-effort).
- **P2 lock_timeout — ЗАКРЫТ.** `generation_service.py:66` `_GENERATION_LOCK_TIMEOUT = "70s"`; `:233-259` читает `current_setting('lock_timeout')`, ставит 70s transaction-local, после успешного `pg_advisory_xact_lock` восстанавливает прежнее значение (`set_config(..., previous_timeout, true)`), `55P03 → ConflictError(409)`; тест `test_generation_lock_restores_previous_lock_timeout` (`test_m10_demo.py:1768`) и прежний timeout-тест. Таймаут больше 60s бюджета модели; вне advisory-lock не действует. Остаточных замечаний нет.

---

## 2. P0 / P1 — блокер

### P1-1 (P1-A не закрыт для нестроковых JSON-значений) — `eventName`/`qidname` со значением `null`/число/`true`/массив/объект → невалидный JSON и утечка raw в массиве

- **Где:** `backend/app/modules/customers/field_onboarding.py:716-767` (`_event_name_spans`: для любого значения, не начинающегося с кавычки, вызывается `_unquoted_event_end` `:691-713`), `:858-867` (`_redact_event_names`: `quote = token[0] if token[0] in "\"'" else ""` → для нестрокового токена метка вставляется **без кавычек**), `:864-866`.
- **Дефект:** для JSON-ключа в кавычках (`"eventName":`/`"qidname":`) сканер не отличает JSON-строку от `null`/числа/массива/объекта: нестроковый скаляр получает unquoted-токен и заменяется на bare `event-1`; массив/объект — на bare `event-1` с сохранением внутреннего raw-текста (для массива — сырое имя события).
- **Факт (HUNT-профиль, независимая проба на `83c57d7`):**
  - `{"eventName": null, "user": "alice"}` → `{"eventName": event-1, "user": "***"}` → `json.loads` **invalid** (`Expecting value: line 1 column 15`)
  - `{"eventName": 12345, "user": "alice"}` → `{"eventName": event-1, "user": "***"}` → **invalid JSON**
  - `{"qidname": 4625, "srcip": "10.0.0.1"}` → `{"qidname": event-1, "srcip": "***"}` → **invalid JSON**
  - `{"eventName": true}` → `{"eventName": event-1}` → **invalid JSON**
  - `{"eventName": ["User Login"], "user": "alice"}` → `{"eventName": event-1"User Login"], "user": "***"}` → **invalid JSON + raw `"User Login"` остаётся в payload**
  - `{"eventName": {"a": 1}}` → `{"eventName": event-1"a": 1}}` → **invalid JSON**
  - (строковые `{"eventName": "User Login"}`, экранированные `\"`/`\u004c`, вложенные объекты и NDJSON-строки — OK)
- **Сценарий отказа:** валидный JSON/NDJSON лог с `"eventName": null` или числовым `qidname` (SIEM-экспорт с nullable-полем) → после редакции `parse_log` падает `document is not valid JSON` → `build_hunt_structure` `OnboardingParseError PARSE_FAILED` → загрузка hunt-лога отклоняется (422), для массива — raw имя события сохраняется в payload. Это регрессия относительно `00fb378` (там нестроковые значения не трогались и JSON оставался валидным).
- **Конкретный фикс:** различать JSON-контекст (ключ в кавычках + `:`): строковые значения обрабатывать как сейчас; нестроковые JSON-литералы либо не трогать (`null`/число/`bool` не содержат PII), либо для массивов/объектов рекурсивно обходить строковые элементы и заменять их на `"event-N"` (всегда в кавычках, сохраняя JSON-синтаксис). В `_redact_event_names` для `quoted_key` всегда вставлять `"label"` (в кавычках), а `_unquoted_event_end` не должен останавливаться на `"`/`}` внутри JSON-массива/объекта без разбора. Обязательные регресс-тесты: `null`, число, `true`, `[]`, `{}`, `["User Login"]`, вложенный объект — `json.loads(out)` OK и 0 raw canary.

---

## 3. P2 / P3 — advisory

1. **P2 — ccTLD/расширения-коллизии в `_FILE_EXTENSIONS`.** `field_onboarding.py:280-298` содержит `md`, `sh`, `so`, `rs`, которые одновременно являются ccTLD (Молдова, Остров Святой Елены, Сомали, Сербия): `host.md`, `api.sh`, `svc.so`, `host.rs` в свободном тексте остаются raw (`_redact_free_domain` `:873-877`). Это узкий остаток P1-B; фикс: не исключать файловые расширения, совпадающие с ccTLD, или исключать только при контексте имени файла/известном белом списке (`README.md`/`report.pdf` — по имени/окружению), либо маскировать домены по ключевым полям + контексту `visit/from/to`.
2. **P2 — `login <username>` без `for` больше не маскируется.** `_FREE_USER_NAMES` (`:298-308`) убрал bare `login`; `login alice` / `login alice ok` → без изменений (**alice raw**), хотя `login for alice` и `login: alice` работают. Фикс: вернуть `login(?:[ _-]?name)?` в `_FREE_USER_NAMES` (защита KV-ключей уже есть: `(?!(?:_USER_NAMES|_EVENT_NAME_KEY)[ \t]*=)` на `:310-320`), стоп-слова `failed/success` уже отсекают прозу.
3. **P2 — `user alice=admin` / `user alice/admin`.** Маскируется только первая часть (`user ***=admin`, `user ***/admin`), `admin` остаётся raw. Если это форма перечисления/пары `user alice=admin`, добавить `=`/`/` в обработку или считать вторую часть username; как минимум зафиксировать в тесте.
4. **P2 — числовые colon-поля без пробела проглатываются.** `_ANY_COLON_KEY` (`:328-331`) содержит `(?![:\d/])`, поэтому `eventName: User Login srcport:443 action: success` → `eventName: event-1 action: success` (**`srcport:443` исчез**), `eventName: User Login id:42 action: success` → теряет `id:42`. Причина: `\d` в lookahead (при этом `10:00:00` и так не матчится, т.к. ключ обязан начинаться с буквы). Фикс: убрать `\d` из lookahead (`(?![:\/])`), оставить `(?!:)` для `::`.
5. **P3 — raw `eventName=User Login` внутри quoted-строки не редактируется** (`_event_name_spans` `:722-735` пропускает quoted-строки, чтобы не рвать JSON/KV): `{"message": "saw eventName=User Login today"}` сохраняет `User Login` в тексте сообщения. Это осознанный компромисс P1-A; если канарейка EVENT NAME может встречаться в `message`, задокументировать или добавить строковый проход только по значению `message` без ломки JSON (через JSON-парсер для JSON/NDJSON).
6. **P3 — `event:name=...` / `event.name=...`** не покрыты `_EVENT_NAME_KEY` (`event[ _-]?name`), raw `User Login` остаётся в payload; расширить разделители при необходимости. **P3-6** (внутренний usecase `generate_hunt_card_for_report` сохраняет FAIL-драфт) — без изменений, advisory.

---

## 4. Проверки и инварианты

- **Pure pytest (мой прогон на `83c57d7`):** `tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_sigma_aql.py tests/test_m10_hunt_card.py tests/test_m10_demo.py` → **146 passed, 32 skipped** (DB skipped без `TEST_DATABASE_URL`).
- **Полный гейт/пробы:** приняты по независимому receipt Verifier (`M11-P3-verify-rework3.md`: pytest 1164, vitest 85, Playwright 15, colon 10/10, регресс P3 6/6); локально не перезапускались.
- **Инварианты:** `git diff b52a1cc..83c57d7` — `0043/0044`, `cloud_model_adapter.py`, `vault_writer.py`, `contracts/`, `apps/analyst-web/src/`, `agents/{definitions,runs,sessions}.py`, `alembic/**` пусто; `agents/` — только `hypothesis_bridge.py` (+19, P3-01); `hunt_generation_routes.py`, `sigma_aql.py`, `aql_static_check.py`, `hunt_card_generator.py`, `evidence_verifier.py`, `log_onboarding.py` в дельте не менялись; `main` = `b52a1cc` (не тронут); `HEAD` = `83c57d7`; рабочее дерево чистое (до этого docs-коммита).
- **Не проверено:** живой P-4 (QRadar/Threadlinqs/LLM/Vault); локальный DB-прогон lock_timeout/HTTP (нет env; код + receipt Verifier); remote CI/denylist.

## 5. Следующее действие

- Код не правился; этот файл — единственное изменение Reviewer. Откат: `git revert` docs-коммита.
- **Для снятия BLOCK:** закрыть P1-1 (JSON `null`/число/`true`/массив/объект для `eventName`/`qidname`: не ломать JSON, не оставлять raw в массиве) + регресс-тесты в `test_m10_log_onboarding.py`; желательно закрыть P2-2/P2-3/P2-4. Затем Verifier + повторный REVIEW.
