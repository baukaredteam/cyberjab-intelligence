# M11 P-3 — REWORK4 re-review (`/code-review` × `/interrogate`)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Роль:** Reviewer (независимо; код не правился, изменён только этот docs-файл).
- **Ветка / SHA:** `m11-p3-m10-mediums` @ `3744e8e50ad7ea2dab8263e6a0f227ccf7d0a94c` (код `cfc8119`, evidence `5407cb3`, docs verify `3744e8e`); предыдущий review `56b8816`.
- **База:** `main` @ `b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; дельта: `git diff 56b8816..3744e8e` (4 файла: `field_onboarding.py`, `test_m10_log_onboarding.py`, 2 docs evidence).
- **ВЕРДИКТ: BLOCK** — P0 = 0, **P1 = 1** (новая KV-регрессия от P2-фикса `sep/pair` в `_USER_FREE`), P2 = 4 (advisory).

---

## 1. Статус прошлых P1 / P2

- **P1 JSON non-string (`null`/число/`true`/массив/объект) — ЗАКРЫТ.** Новый структурный путь `_redact_json_event_names` (`field_onboarding.py:795-878`), `_json_event_values`/`_json_apply_event_labels` (`:741-792`), вызов в `_redact_event_names` (`:976-978`). Проверено на `3744e8e`:
  - `{"eventName": null, "user": "alice"}` → `{"eventName": null, "user": "***"}` — JSON OK;
  - `{"eventName": 12345, ...}` / `{"qidname": 4625, ...}` / `{"eventName": true}` / `{"eventName": {"a": 1}}` — JSON OK, значения сохранены;
  - `{"eventName": ["User Login"], "user": "alice"}` → `{"eventName": ["event-1"], "user": "***"}` — JSON OK, raw нет;
  - `{"eventName": {"name": "User Login", "id": 7}}` → `{"eventName": {"name": "event-1", "id": 7}}` — JSON OK;
  - экранированные строки (`\"`, `\u004c`), вложенные объекты/массивы, NDJSON, pretty-JSON — JSON OK; `message` с текстом `eventName=User Login` не тронут; `someeventName=`/`myqidname=` не матчатся.
- **P2-2 `login alice` — исправлен, но см. P1-1.** `login alice` → `login ***`; `login alice ok` → `login *** ok`; `login: alice`/`login for alice` работают.
- **P2-3 пары `alice=admin`/`alice/admin` — реализованы, но см. P1-1.** `user alice=admin` → `user ***=***`, `user alice/admin` → `user ***/***`, `user alice/24` → `user ***/24`.
- **P2-1 ccTLD/файлы — ЗАКРЫТ.** `host.md`, `api.sh`, `svc.so`, `host.rs` в свободном тексте → `***`; `README.md`/`README.MD` (uppercase) и `attached host.md`/`filename=api.sh`/`src=svc.so`/`report.pdf` не тронуты (`_AMBIGUOUS_FILE_EXTENSIONS`/`_FILE_CONTEXT`, `:333-337,1004-1015`). Остаточное over-redaction lowercase `report.md` — P3.
- **P2-4 numeric colon — ЗАКРЫТ.** `_ANY_COLON_KEY` (`:330-332`) `(?![:\/])`: `eventName: User Login srcport:443 action: success` → `eventName: event-1 srcport:443 action: success`; `id:42`, `10:00:00`, `::1`, `2001:db8::1`, `http://` корректны.
- **P1-1 линейность — без регрессий:** dotted 120K 0.181 c → 240K 0.359 c (ratio 1.98), dotted 1 MiB 1.503 c, hyphen 1 MiB 1.116 c, JSON 929K 1.183 c; `lock_timeout` в этой дельте не менялся (70s + restore из `83c57d7`).

---

## 2. P0 / P1 — блокер

### P1-1 (новая регрессия) — `_USER_FREE` с `sep/pair` съедает произвольные `key=value` после `login`/`for`/`by`/`as`: ключ превращается в `***`

- **Где:** `backend/app/modules/customers/field_onboarding.py:311-319` (`_USER_FREE`: `(?P<sep>[=/])(?P<pair>...)` на `:318`, правая граница без `=` на `:317`), `_redact_user_free_match` (`:1018-1024`), применяется на `:1062`.
- **Дефект:** после слова-триггера (`login`, `for`, `by`, `as`) группа 3 захватывает **имя следующего ключа** (`action`, `status`, `srcip`, …), а необязательная пара `sep/pair` поглощает его значение; `_redact_user_free_match` заменяет и группу 3, и пару на `***` → KV-пара `action=success` превращается в `***=***`, ключ `action` исчезает из payload и из `parse_log`/структуры. Негативный lookahead `(?!(?:_USER_NAMES|_EVENT_NAME_KEY)[ \t]*=)` (`:315`) защищает только username/event-ключи, но не остальные ключи.
- **Факт (HUNT-профиль, `3744e8e`):**
  - `Failed login action=success srcip=10.0.0.1` → `Failed login ***=*** srcip=***` (ключ `action` и его значение `success` потеряны; при `parse_log` поле `action` отсутствует);
  - `login action=success` → `login ***=***`; `login status=failed`, `login result=ok`, `login msg=hello`, `login severity=high`, `login srcip=10.0.0.1 dstip=10.0.0.2` → `login ***=*** …`;
  - `someeventName=User Login action=success` → `someeventName=User Login ***=***` (ключ `action` уничтожен);
  - `message=Failed login action=success srcip=10.0.0.1` → `message=Failed login ***=*** srcip=***`.
  - На `83c57d7` эти строки оставались без изменений (`action=` не трогался), т.е. регрессия внесена именно `sep/pair`-фиксом P2-3.
- **Сценарий отказа:** KV/CEF/syslog-лог с текстом сообщения, оканчивающимся на `login` (или `for`/`by`/`as`), перед полем `action=...`/`status=...`/`srcip=...` → редакция удаляет ключ и подменяет значение: поле пропадает из `HuntLogStructureOut`/инвентаря, ломается структура лога (аналогично ранее заблокированному `***=***` для `srcuser=`).
- **Конкретный фикс:** не позволять `_USER_FREE` трактовать произвольный `identifier=` как username после `login|for|by|as`: (а) вынести `login|for|by|as` в отдельную регулярку без `sep/pair` и с `(?![A-Za-z_][A-Za-z0-9_.-]*[ \t]*=)` на группе 3, либо (б) оставить `sep/pair` только для явных username-ключей (`_USER_NAMES`-подобных `user/account/srcuser/...`), а для предлогов/глагола — только одиночное имя. Обязательные регресс-тесты: `Failed login action=success srcip=10.0.0.1` → `Failed login action=success srcip=***`; `login status=failed` без изменений; `someeventName=User Login action=success` → `someeventName=User Login action=success`; при этом `user alice=admin` → `user ***=***` сохраняется.

---

## 3. P2 / P3 — advisory

1. **P2 — `login successful action=accept` → `login *** action=accept`.** `successful` отсутствует в `_FREE_STOPWORDS` (`:303-310`), поэтому прилагательное маскируется как username (не утечка, over-redaction). Добавить `successful|unsuccessful|completed` в стоп-слова.
2. **P2 — `user alice=admin=root` → `user ***=***=root`.** Пара обрабатывает только второй сегмент; хвост `=root` остаётся raw. При необходимости — повторять пару/маскировать остаток цепочки.
3. **P2 — JSON пере-сериализуется при наличии меток** (`_redact_json_event_names` `:795-878`): pretty-JSON/отступы сжимаются, дубли ключей схлопываются (`{"eventName":"User Login","eventName":"Password Reset"}` → `{"eventName":"event-1"}`, первое значение исчезает), порядок ключей сохраняется; для NDJSON валидность сохраняется. Не блокер (семантика полей не теряется, кроме дублей), но зафиксировать в evidence/тесте.
4. **P3 — over-redaction доменов/файлов:** `see report.md` → `see ***` (lowercase `report.md` без файлового контекста), `Report.md` → `***`; `README.md`/uppercase/`attached …`/`filename=…`/`src=…` сохранены (`_FILE_CONTEXT` `:334-337`). Приемлемый компромисс, но `src=host.rs` и `file host.rs` сохраняются как файл, а не домен — отметить.
5. **P3 — `_USER_FREE`/`eventName` краевые формы:** `event:name=User Login` не распознаётся как ключ события (raw `User Login` остаётся); `{"message":"eventName=User Login"}` сохраняет текст внутри message (осознанный компромисс P1-A); `eventName` уже `event-1` + новое сырое имя может получить ту же метку (коллизия при смешанных данных). **P3-6** (внутренний `generate_hunt_card_for_report` сохраняет FAIL-драфт) — без изменений, advisory.

---

## 4. Проверки и инварианты

- **Pure pytest (мой прогон на `3744e8e`):** `tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_sigma_aql.py tests/test_m10_hunt_card.py tests/test_m10_demo.py` → **148 passed, 32 skipped** (DB skipped без `TEST_DATABASE_URL`).
- **Полный гейт/пробы:** приняты по независимому receipt Verifier (`M11-P3-verify-rework4.md`: pytest 1166, vitest 85, Playwright 15, JSON non-string + P2 27/27 PASS, регресс P3 6/6, frozen/OpenAPI/UI-src diff 0, ruff/mypy/lint-imports 0); локально не перезапускались.
- **Инварианты:** дельта `56b8816..3744e8e` меняет только `field_onboarding.py`, `test_m10_log_onboarding.py` и 2 docs; `git diff b52a1cc..3744e8e` — `0043/0044`, `cloud_model_adapter.py`, `vault_writer.py`, `contracts/`, `apps/analyst-web/src/`, `agents/{definitions,runs,sessions}.py`, `alembic/**`, `hunt_generation_routes.py` пусто; `agents/` — только `hypothesis_bridge.py` (+19, P3-01); `main` = `b52a1cc` (не тронут); `HEAD` = `3744e8e`; рабочее дерево чистое (до этого docs-коммита).
- **Не проверено:** живой P-4 (QRadar/Threadlinqs/LLM/Vault); локальный DB-прогон (нет env; опираюсь на receipt Verifier); remote CI/denylist.

## 5. Следующее действие

- Код не правился; этот файл — единственное изменение Reviewer. Откат: `git revert` docs-коммита.
- **Для снятия BLOCK:** исправить P1-1 (`_USER_FREE` не должен превращать произвольные `key=value` в `***=***` после `login/for/by/as`; `user alice=admin` сохранить) + регресс-тесты в `test_m10_log_onboarding.py`; желательно P2-1/P2-2. Затем Verifier + повторный REVIEW.
