# M11 P-3 — двухосевое REVIEW (`/code-review` × `/interrogate`)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Роль:** Reviewer (независимо; код не правился, изменён только этот docs-файл).
- **Ветка / SHA:** `m11-p3-m10-mediums` @ `00fb3789e882551f248e3ad9c68b9cc7bed81e70`.
- **База:** `main` @ `b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; дифф к ревью: `git diff b52a1cc..00fb378` (23 файла: 8 prod-файлов, 5 тестовых, 2 e2e, 1 старый docs, 7 новых evidence).
- **ВЕРДИКТ: BLOCK** — P0 = 0, **P1 = 3** (все в P3-02, `field_onboarding.py`); P2 = 6 (advisory).

---

## 1. P0 / P1 — блокеры

### P1-1 — `_EMAIL` даёт квадратичный backtracking → CPU-DoS на hunt-upload (P3-02, Axis 2)

- **Где:** `backend/app/modules/customers/field_onboarding.py:245` (`_EMAIL`), применяется на `field_onboarding.py:666-667`; лимит входа `MAX_UPLOAD_BYTES = MAX_BYTES = 1 MiB` (`field_onboarding.py:94`, `backend/app/core/parsing.py:10`), `store_upload` вызывает `redact_text` до `assert_safe_content` (`field_onboarding.py:1086-1097`).
- **Дефект:** `\b[A-Za-z0-9._%+-]+@...` без левой границы токена: на длинном токене с точками/дефисами без `@` движок перебирает каждую стартовую позицию и откатывает `+` до конца строки. В HUNT-профиле (`mask_usernames=True`) регулярка выполняется на каждом upload.
- **Замер (Python backend/.venv, чистые функции):**
  - `_EMAIL.search` на `("abc.def." * k)`: 15 000 симв. → **0.195 c**, 30 000 → **0.776 c**, 60 000 → **3.125 c**, 120 000 → **12.508 c** (рост ×4 на каждое удвоение).
  - полный `redact_text(..., HUNT)` на 60 000 симв. `("abc.def-ghi_")` → **2.15 c**; на 120 000 симв. `_EMAIL` → **12.5 c**.
  - экстраполяция на допустимый 1 MiB → ~**950 c (~16 мин CPU)** на один запрос; sync-эндпоинт держит поток, повторяемо любым аутентифицированным аналитиком.
- **Сценарий отказа:** POST hunt-лога 1 MiB вида `abc.def.abc.def…` (валидный `text/plain`, `.log`, base64 ≤ 2 МБ) → `upload_hunt_log` → `store_upload` → `decode_upload` → `redact_text` → поток занят минутами, GIL удерживается Python `re`; несколько параллельных загрузок выедают threadpool и CPU.
- **Конкретный фикс:** переписать `_EMAIL` в линейное время: левый lookbehind `(?<![A-Za-z0-9._%+-])` + possessive/atomic квантификатор (`[A-Za-z0-9._%+-]++@[A-Za-z0-9.-]++\.[A-Za-z]{2,24}\b`, Python 3.11) или ручной скан по `@`/токенам; при необходимости ограничить длину токена. Добавить регресс-тест: 120 000+ симв. dotted-токен проходит `redact_text` за ограниченное время (например, `< 1 c`) и не содержит canary.

### P1-2 — `_USER_FREE` не маскирует распространённые username (alice/admin/tom/user1) и портит `key=value` (P3-02, Axis 1/2)

- **Где:** `backend/app/modules/customers/field_onboarding.py:261-272` (`_FREE_STOPWORDS` / `_USER_FREE`), применяется на `field_onboarding.py:676`.
- **Дефект 1 (утечка PII at rest):** lookahead `(?!the|a|an|...|ssh2\b)` не сгруппирован и без `\b` на каждом слове: альтернатива `a` (и `to`, `in`, `is`, `user`, `for`, …) матчится по префиксу. Любой username, начинающийся с такого префикса, не маскируется.
  - Факт (HUNT-профиль):
    - `Dec 23 10:00:00 web01 sshd[1234]: Failed password for alice from 203.0.113.7 port 22 ssh2` → `... for alice from *** ...` (**alice остался**; IP замаскирован).
    - `Dec 23 10:00:00 web01 sshd[1234]: Failed password for invalid user admin from 2001:db8::9 port 22 ssh2` → `... invalid user admin from *** ...` (**admin остался**; IPv6 замаскирован).
    - `message="login for admin from host" action=success` → без изменений (**admin остался**).
    - `login for tom` / `login for user1` → **tom / user1 остались**; проходят только имена вроде `bob`, `carol`, `jdoe`, `svc.backup.hunt`.
  - Нарушен контракт P3-02: в `uploaded_files.payload` остаётся raw username (классическая строка sshd/Free-text лог).
- **Дефект 2 (порча payload/структуры):** группа 3 `[A-Za-z][A-Za-z0-9._\\-]{1,63}` захватывает имя следующего ключа перед `=`.
  - Факт: `'eventName=User Login srcuser=alice action=success'` → `'eventName=event-2 Login ***=*** action=success'` (слово `Login` из event name + `srcuser` превращены в `Login ***=***`); KV-пара `srcuser=***` ломается, парсер теряет поле `srcuser`.
- **Конкретный фикс:** `(?!(?:the|a|an|...|ssh2)\b)`; для группы 3 добавить правую границу `(?![A-Za-z0-9_=.:\\-])` (или явно запретить идентификатор, за которым следует `=`), не считать имена ключей (`srcuser`, `user`, `account`, …) username; применять free-text правило до/отдельно от KV или только к значениям/тексту сообщения. Регресс-тесты: sshd-строки с `alice`/`admin`, `for tom`, `for user1`, `Failed login srcuser=alice` (ключ `srcuser=***` сохраняется, структура содержит поле `srcuser`).

### P1-3 — `_IPV6` маскирует IPv4-embedded IPv6 лишь частично (P3-02, Axis 2)

- **Где:** `backend/app/modules/customers/field_onboarding.py:228-244` (`_IPV6`), применяется на `field_onboarding.py:662` перед `_IPV4` (`:663`).
- **Дефект:** hex-альтернатива `:(?:(?::[0-9A-Fa-f]{1,4}){1,7}|:)` (`:239`) срабатывает раньше альтернативы со встроенным IPv4 (`:240-241`) и съедает только префикс `::ffff:192`; оставшийся хвост `.0.2.128` не матчится `_IPV4` (нужны 4 октета).
- **Факт (HUNT-профиль):**
  - `::ffff:192.0.2.128` → `***.0.2.128`
  - `64:ff9b::192.0.2.33` → `***.0.2.33`
  - `2001:db8::192.0.2.33` → `***.0.2.33`
  - `0:0:0:0:0:ffff:192.0.2.128` → `0:0:0:0:0:ffff:***`
  - в payload сохраняются 3 из 4 октетов IPv4 и/или префикс IPv6 — нарушен контракт «0 raw IP (v4/v6)».
- **Конкретный фикс:** поставить IPv4-embedded альтернативы первыми и покрыть все формы (`(?:hex:){0,6}:(?:ipv4)` для `::a.b.c.d`, `::ffff:a.b.c.d`, `64:ff9b::a.b.c.d`, `2001:db8::a.b.c.d` и полную форму с 6 hex-группами), а hex-only альтернативам запретить матчить префикс перед `.`/цифрами IPv4 (например, `(?![.\d])` после hex-группы или общий хвост `(?![0-9A-Fa-f:.])`). Регресс-тесты на все 4 формы выше.

---

## 2. P2 / P3 — advisory (не блокируют, но рекомендуется закрыть вместе с P3-02)

1. **P2 — варианты username-ключей.** `_USER_NAMES` (`field_onboarding.py:222`) не покрывает `src_user`, `dst_user`, `sourceuser`, `destinationuser`, `userid`, `user_name`, `login`; факт: `src_user=bob srcuser=bob2 sourceuser=bob3 userid=bob4 user_name=bob5` → маскируется только `srcuser`, остальные raw остаются в payload. При этом `log_onboarding._HUNT_PII_NAMES` (`log_onboarding.py:96-120`) уже помечает эти поля PII. Фикс: расширить `_USER_NAMES` (`src[_-]?user|dst[_-]?user|sourceuser|destinationuser|user[_-]?id|user[_-]?name|login(?:[ _-]?name)?`) и добавить canary для `sourceuser`/`src_user`.
2. **P2 — EVENT NAME редактируется не во всех формах.** `field_onboarding.py:273-280,605-637`: `"EVENT NAME"="User Login"` (quoted key KV) и `eventName: User Login` (colon) остаются в payload без изменений; `eventName=User Login` без кавычек → `eventName=event-2 Login` (хвост многословного имени остаётся); `eventName,user\nLogin Success,alice` (CSV) не покрыт. Фикс: поддержать quoted-key/colon-формы либо fail-closed для непарсенных `EVENT NAME`-конструкций; для unquoted KV захватывать значение до следующего `key=`/конца строки.
3. **P2 — over-redaction.** `_DOMAIN_FREE` (`field_onboarding.py:251-255`) маскирует `report.pdf` → `***`; `_USER_FREE` маскирует прозу `for authentication` → `for ***`; `_IPV6` портит `std::vector` → `st***vector`. Утечки нет, но снижается ценность/типизация структуры лога. Фикс: ограничить `_DOMAIN_FREE` известными TLD/форматом или применять только к значениям доменных полей; для `::` требовать hex-группу/валидный IPv6-контекст.
4. **P2 — advisory lock без таймаута.** `generation_service.py:230-239`: `pg_advisory_xact_lock` ждёт бесконечно, транзакция и соединение удерживаются на время вызова облачной модели (бюджет по умолчанию 60 c). При зависшем провайдере второй запрос блокируется до его завершения. Фикс: `SET LOCAL lock_timeout` / `statement_timeout` (например, 65–70 c) и/или явный отказ 503/409 по таймауту; метрика/тест на timeout.
5. **P3 — `existing_id is None` всегда True** на `generation_service.py:412` (ветка `existing_id is not None` с найденной карточкой уже вернулась на `:369-374`); если `review_store.get` вернёт `None` при существующем id, код провалится в генерацию и может получить unique-violation. Вернуть `True` явно или обработать `stored_existing is None` как ConflictError.
6. **P3 — внутренний usecase сохраняет FAIL-драфт.** `hypothesis_bridge.py:1792-1805` вызывает `generate_hunt_card` без `require_passing_aql=True` (комментарий: «no HTTP route»), т.е. при будущем подключении FAIL AQL может попасть в карточку вопреки контракту P3-03. Зафиксировать в тикете/тесте или включить флаг по умолчанию для всех путей сохранения.

---

## 3. Что проверено по тикетам (Axis 1 + Axis 2)

| Тикет | Итог | Доказательства |
| --- | --- | --- |
| **P3-01** | **OK (Python)**; SQL-часть не в этой ветке (по плану H-02/`0045`) | `evidence_verifier.py:67-75`: `verify_quote(object, object)` type-safe, exact substring, пустое/длинное → False. `hypothesis_bridge.py:1578-1596`: `SqlHuntCardStore.save` до вставки читает авторизованную ревизию через tenant-scoped `SqlAuthorizedReportRevisionReader.read_authorized_report` (`:1396-1440`, digest-check → ConflictError), требует совпадение `reportRevisionId`, `reportDigest` и `verify_quote(revision.body, quote.quote)`, иначе `ValidationError` (422) до любых INSERT. `evidence` min_length=1 (`contracts.py:111`). Tenant isolation сохранён. |
| **P3-02** | **BLOCK (P1-1…P1-3)** | Позитивно: `mask_event_names` default False, `HUNT_ONBOARDING_PROFILE` True, legacy-дефолты не изменены (проба: `redact_text("user=alice 2001:db8::1 alice@example.com eventName=Login")` без флагов не меняет строку); `log_onboarding.py:277-296` возвращает только `event-N`, `group_event_names` сортирует метку натурально, cap `MAX_FIELDS`; `HuntFieldOut.examples=["***"]` (`:170-178`), `structure_port_payload` (`:394-411`) без raw, audit payload (`:633-651, 683-697, 777-796`) только labels/fieldNames; JSON и quoted KV `EVENT NAME="Login Success"` → `event-1`. Дефекты — §1 и §2. |
| **P3-03** | **OK** | `sigma_aql.py:49-52,468-476,484-498,536-558,714-722,728-742,791-810,916-919,946-949`: token/depth лимиты 512/32 для Sigma/Splunk, `RecursionError` backstop → `_unsupported_draft` (FAIL, `SELECT * FROM events`, mapping=[], «No query was executed»). `aql_static_check.py:65-66,143-149,158-172,235-253,352-357`: 1024 токена / 32 глубины, `RecursionError` → FAIL. HTTP: `generation_service.py:395` `require_passing_aql=True`; `hunt_card_generator.py:405-413` строит AQL до model call и при FAIL → `CardRefused` (подкласс `ValidationError`, 422) без вызова модели. Pure-тесты: `pytest -q tests/test_m10_sigma_aql.py tests/test_m10_hunt_card.py tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` → **126 passed, 23 skipped** (DB skipped без env). `rg 'qradar.*(post|execute|fetch)'` по `app/modules/hunting, agents` → 0. |
| **P3-04** | **OK (вариант b)** | `hunt_card_generator.py:59-60` `LLM_MAPPING_ENABLED_IN_HTTP: Final[bool] = False`; `:261-262` `allow_llm_mapping=True` → `CardRefused`; `:280-286` транспайлеры вызываются с `model=None, context=None`; `_MappingResolver._ask_model` (`sigma_aql.py:288-290`) при `model is None or context is None` возвращает None → `DETERMINISTIC` fallback + `FAIL` на неоднозначных. `cloud_model_adapter.py` без diff; новых сетевых вызовов/ключей нет. `docs/evidence/M11-P3-mapping.md` фиксирует выбор (b) и RED/GREEN. |
| **P3-05** | **OK (логика lock)** | `generation_service.py:209-213` ключ = signed int64 из sha256(`hunt-generation:{customer}:{report}:{technique}`) → коллизии пренебрежимо; `:216-239` `pg_advisory_xact_lock(CAST(:lock_key AS bigint))` (transaction-scoped). Lock берётся на `:357-362` до `_existing_card_id` (`:363-368`) и до few-shot/model (`:375-401`). Существующая карточка → `:369-374` возврат `(view, False)`; route `hunt_generation_routes.py:67-74` коммитит (в т.ч. при `created=False` → 200) → lock освобождается. `SessionDep` (`deps.py:22-32`) — `with session.begin()` + rollback на исключении → lock освобождается и на ошибках. Проверено чтением; независимый live-прогон Verifier (uvicorn 201+200, `spy.attempts==1`) — в `M11-P3-verify-recheck.md:86`. P2 по таймауту — §2.4. |
| **P3-06** | **OK** | `generation_service.py:102-137`: `definitions.get_definition` (tenant-scoped `agents.authorized_definitions`, `definitions.py:383-395`) → unknown/foreign `NotFoundError` 404; `status != "APPROVED"` → 403; роль `hypothesis_generator`/tool `authorized_latest_report` → 403; `definitions.definition_enabled` (`:441-454`, `_enabled_out` `:428-438`: нет строки toggle = enabled) → disabled 403. Вызов на `:299-304` после статических слоёв и **до** чтения sector/profile/report/log/gate/few-shot/model (`:306-401`). UI-семантика совпадает (absent toggle = on); `agents/*` (кроме `hypothesis_bridge.py` P3-01) и `0043` не изменены. |

### Инварианты (проверено `git diff b52a1cc..00fb378`)

- Замороженные файлы `0043`, `0044`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/{definitions,runs,sessions}.py`, `contracts/`, `apps/analyst-web/src/`, `hunt_generation_routes.py`, `backend/alembic/**` — **diff пуст**.
- `backend/app/modules/agents` — только `hypothesis_bridge.py` **+19 строк** (`SqlHuntCardStore.save` + импорт `verify_quote`).
- Prod-дифф: `field_onboarding.py +120`, `aql_static_check.py +37/-?`, `evidence_verifier.py +6`, `generation_service.py +151/-?`, `hunt_card_generator.py +37/-?`, `log_onboarding.py +17`, `sigma_aql.py +74` — в рамках тикетов P3-01…P3-06.
- `main` = `b52a1cc` (не тронут); исходный HEAD ревью = `00fb378`; push/merge не выполнялись.

## 4. Что не проверено / ограничения

- **Живой P-4** (реальные QRadar-логи, Threadlinqs, облачная LLM, Vault, owner-правила PII) не проверялся — по плану вне блокеров.
- **Мой локальный прогон** pure-тестов: 126 passed, 23 DB-skipped (нет `TEST_DATABASE_URL` в окружении); полный гейт (`pytest 1149`, `vitest 85`, `Playwright 15`, SQL-пробы, 6/6 runtime-проб) принят по независимому receipt Verifier `M11-P3-verify-recheck.md`, а не перезапускался мной.
- **SQL-часть P3-01** (`CREATE OR REPLACE hunting.insert_hunt_hypothesis_evidence` с substring-check) в ветке отсутствует по плану и включается в H-02/`0045`; в этой ветке активна только Python-защита `SqlHuntCardStore.save`.
- **P1-1…P1-3** воспроизведены прямыми вызовами чистых функций `field_onboarding.redact_text` / `_EMAIL` на `00fb378`; фикс требует правок P3-02 и новых регресс-тестов, затем повторного ревью.

## 5. Rollback / следующее действие

- Код не правился; этот файл — единственное изменение Reviewer. Откат: `git revert` docs-коммита.
- **BLOCK снятия:** закрыть P1-1, P1-2, P1-3 в `backend/app/modules/customers/field_onboarding.py` (+ тесты в `backend/tests/test_m10_log_onboarding.py`), прогнать targeted + full gate, затем повторный REVIEW. P2 рекомендуется закрыть тем же коммитом P3-02.
