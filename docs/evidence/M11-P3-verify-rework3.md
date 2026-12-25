# M11 P-3 — независимая VERIFY rework-3 (colon-form EVENT NAME): READY

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Проверяемая ветка / SHA:** `m11-p3-m10-mediums` @ `f190691d5c6a2bc795587165f06772001f6196eb` (`4ae6490012bf56055cf1779b748ee3eacaee6ce8` — код/тест; `f190691` — evidence `M11-P3-rework3.md`; поверх `740c73f`; база `main b52a1cc`).
- **Роль:** Verifier (независимо; код и тесты не правились, добавлен только этот docs-файл).
- **ВЕРДИКТ: READY** — полный гейт `scripts/test.ps1 -DbTests -E2E` на изолированной disposable-БД @ `0044` → **exit 0** (SQL-пробы `0027–0044` PASS, `pytest 1164 passed`, `vitest 85 passed`, `Playwright 15 passed`); colon-кейсы — **10/10 PASS**, регресс всех прошлых проб (P1-A…P1-D, CSV, P1-1, lock_timeout, P1/P2) — **9/9 PASS**, P3 — **6/6 PASS**; frozen/OpenAPI/UI-src diff 0; ruff/mypy/lint-imports 0; `main` не тронут.

---

## 1. Аудит диффа `740c73f..f190691`

`git diff --name-status 740c73f..f190691` — ровно 3 заявленных файла (+77/−1):

```text
M  backend/app/modules/customers/field_onboarding.py   (+7/−1)
M  backend/tests/test_m10_log_onboarding.py            (+24/−0)
A  docs/evidence/M11-P3-rework3.md                     (+46)
```

| Проверка | Exit | Результат |
| --- | --- | --- |
| `git diff --exit-code b52a1cc..f190691 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы, OpenAPI и UI-src без diff |
| `git diff --stat b52a1cc..f190691 -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |
| `git diff --name-only 740c73f..f190691 -- backend/alembic backend/tests/sql backend/app/modules/hunting/generation_service.py docs/evidence/M11-P3-verify-rework2.md` | 0 | 0 файлов: миграции/SQL, `generation_service.py` и прошлый verify-receipt не менялись |

Фикс: `field_onboarding.py:328` — `_ANY_COLON_KEY = (?i)[A-Za-z_][A-Za-z0-9_.-]*[ \t]*:(?![:\d/])`; `_unquoted_event_end` (`:699-706`) останавливает unquoted-значение `eventName:` также перед следующими colon-полями, не принимая за границу `10:00:00`, `2001:db8::…`, `http://`, `std::vector`.

---

## 2. Полный гейт на изолированной disposable-БД

БД: **`cyberjab_m5b_test`** (владелец `cyberjab_migrator`, head `0044`; не `cyberjab_test` — там H-02/H-03). Порты `8000/5173` на старте были свободны; гейт пересобрал БД `m3-e2e-prepare.mjs` до `0044` перед pytest и повторно перед Playwright.

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

| Этап | Exit | Результат |
| --- | --- | --- |
| SQL-пробы `0027…0044` | 0 | все PASS: `0027` (assessment + review policy), `0028`, `0029`, `0030`, `0031`, `0032`, `0033`, `0034`, `0035`, `0036`, `0037`, `0040`, `0041`, `0042`, `0043`, `0044` |
| `uv run pytest` | 0 | **1164 passed, 1 warning** in 537.61s (0:08:57) — +1 к прежним 1163 |
| `pnpm vitest run` | 0 | **Test Files 18 passed (18), Tests 85 passed (85)** |
| `m3-e2e-prepare.mjs` перед E2E | 0 | `0044 (head)` |
| `pnpm playwright test` | **0** | **15 passed (1.9m)** — 0 failed, 0 did not run |
| **Итог `scripts/test.ps1 -DbTests -E2E`** | **0** | `All requested test suites passed.` |

### Playwright: 15/15 passed

| # | Спека : строка | Шаг | Время |
| --- | --- | --- | --- |
| 1 | `m1-runtime.spec.ts:138` | M1-07 runtime release gate | 13.9s |
| 2 | `m10-demo.spec.ts:363` | M10-08: client profile and log onboarding produce approved context and a masked structure | 4.1s |
| 3 | `m10-demo.spec.ts:472` | M10-08: authorized report generates a verified card with AQL; reviewer accepts | 3.9s |
| 4 | `m10-demo.spec.ts:619` | M10-08: next generation reuses accepted few-shot; reviewer rejects with a note | 2.6s |
| 5 | `m10-hunt-ui.spec.ts:220` | M10-07: hunt hypothesis card shows statement, Admiralty, verified quotes, ATT&CK, log source and AQL | 1.5s |
| 6 | `m10-hunt-ui.spec.ts:271` | M10-07: review queue accepts with note and asset linkage and rejects with a note | 3.1s |
| 7 | `m10-hunt-ui.spec.ts:339` | M10-07: hunt log onboarding redacts raw values before the DOM; EVENT NAME, proposal and inventory work | 3.0s |
| 8 | `m10-hunt-ui.spec.ts:429` | M10-07: customer profile edits sector, geo, technologies and website; reviewer approves | 2.5s |
| 9 | `m10-hunt-ui.spec.ts:490` | M10-07: 360px viewport has no horizontal scroll on the M10 sheets | 4.2s |
| 10 | `m2-customer-knowledge.spec.ts:224` | M2-07 customer knowledge runtime release gate | 18.8s |
| 11 | `m6-r4-commit-before-response.spec.ts:90` | profile approval is visible to the next GET under a slow commit | 703ms |
| 12 | `m7-feed-onboarding-agents.spec.ts:113` | M7-D: feed fetch, Admiralty proposal and human decision | 338ms |
| 13 | `m7-feed-onboarding-agents.spec.ts:258` | M7-D: raw log upload, field suggestion and human approval | 407ms |
| 14 | `m7-feed-onboarding-agents.spec.ts:364` | M7-D: agent version, human approval, budgeted mock run | 310ms |
| 15 | `m9-06-ui.spec.ts:55` | M9-06: Agents and Sessions sheets work; the raw key never appears | 3.9s |

---

## 3. Colon-кейсы `EVENT NAME` (ранее заблокировавший регресс) — 10/10 PASS

Независимый пробник Verifier `probe_p3_rework2.py` (вне репозитория) против `cyberjab_m5b_test` @ `0044` после гейта: **exit 0, 9/9 PASS**. Colon-группа:

| Кейс | Вход | Фактический выход |
| --- | --- | --- |
| `colon_fields` | `eventName: Brute Force Attempt srcuser: alice action: success` | `eventName: event-1 srcuser: *** action: success` |
| `colon_action` | `eventName: User Login action: success` | `eventName: event-1 action: success` |
| `colon_action_then_user` | `eventName: User Login action: success srcuser: alice` | `eventName: event-1 action: success srcuser: ***` |
| `colon_quoted_value` | `eventName: "User Login" srcuser: alice` | `eventName: "event-1" srcuser: ***` |
| `time_after_fields` | `at 10:00:00 eventName: User Login srcuser: alice action: success` | `at 10:00:00 eventName: event-1 srcuser: *** action: success` |
| `time_key_after_event` | `eventName: User Login time: 10:00:00` | `eventName: event-1 time: 10:00:00` |
| `ipv6_colon_field` | `eventName: User Login srcip: ::1 srcuser: alice` | `eventName: event-1 srcip: *** srcuser: ***` |
| `url_colon_field` | `eventName: User Login url: http://example.test/a` | `eventName: event-1 url: http://***/a` |
| `cpp_after_event` | `eventName: User Login note: std::vector` | `eventName: event-1 note: std::vector` |
| `mixed_equal_fields` | `eventName: User Login srcuser=alice action=success` | `eventName: event-1 srcuser=*** action=success` |

Отдельные токены: `at 10:00:00 ok` не изменён; `bind :: ok` → `bind *** ok` (IPv6 unspecified `::` полностью замаскирован); `open http://example.test/a` → `open http://***/a` (схема `http://` цела); `std::vector<int> x` не тронут. Ранее падавший кейс `eventName: Brute Force Attempt srcuser: alice action: success` теперь даёт `eventName: event-1 srcuser: *** action: success` — регресс закрыт.

---

## 4. Регресс всех прошлых кейсов (P1-A…P1-D, CSV, P1-1, lock, старые P1/P2) — 8/8 PASS

Тот же пробник `probe_p3_rework2.py`: **9/9 PASS, exit 0**.

| Проба | Итог | Фактические результаты на `f190691` |
| --- | --- | --- |
| P1-A: JSON / NDJSON / quoted KV | **PASS** | 6 кейсов: `{"message": "saw eventName=User Login today", "user": "alice"}` → валидный JSON, `message` дословно цел, `user="***"`, `alice` отсутствует; `{"eventName": "User Login", "message": "eventName=Other"}` → валидный JSON, `eventName="event-1"`, `message` цел; NDJSON 2 строки валидны, события `event-2`/`event-1`, пользователи `***`; `message="saw eventName=User Login today" srcuser=alice action=success` → `srcuser=***`, кавычки/ключ/поле целы; escaped-кавычки в `message` сохранены; `someeventName=Foo` не матчится; `eventName=User Login` → `event-1`, `eventName="User Login"` → `"event-1"`. |
| P1-B: free-text домены | **PASS** | 12 доменов (`web.company.ge`, `api.security`, `host.solutions`, `box.network`, `mail.company`, `x.pro`, `y.cc`, `server.corp.company`, `dc.office`, `z.name`, `host.mobi`, `portal.company.bank`) → `visited *** today`; 9 файлов (`report.pdf`, `README.md`, `notes.txt`, `access.log`, `data.json`, `archive.zip`, `image.png`, `app.py`, `config.yaml`) и `std::vector` не тронуты; email маскируется. |
| P1-C: usernames перед `:`/`(`/`=`/`invalid` | **PASS** | 11 точных кейсов, включая `user alice: logged in` → `user ***: logged in`, `login for alice: ok` → `login for ***: ok`, `Failed password for alice: bad` → `Failed password for ***: bad`, `user (alice)` → `user (***)`, `for invalid alice` → `for invalid ***`, `user alice=admin` → `user ***=admin`, `srcuser=alice`/`user=alice`/`login=alice`/`eventName=User Login` сохраняют ключи; `alice` — 0 вхождений, `***=***` — 0; проза `user id 123 by services; login today; for authentication` не изменена. |
| P1-D: IPv4-embedded IPv6 | **PASS** | 19 сжатых/полных форм → ровно `ip=*** x=1` (включая `::1:2:192.0.2.1`, `::1:2:3:192.0.2.1`, `::1:2:3:4:5:192.0.2.1`, `::ffff:0:192.0.2.128`, `::ffff:0:0:192.0.2.128`, `1:2::3:4:192.0.2.1`, `1:2:3:4:5:6:192.0.2.1`, `1:2:3:4:5::192.0.2.1`, `2001:db8:0:0:0:0:192.0.2.33` + прежние 10); 3 обычных IPv6 → `***`; `std::vector C::foo std::map<int>` не тронуты. |
| CSV: quoted-запятая | **PASS** | `"User, Login",success` / `"Password, Reset",failure` → валидный CSV `[["eventName","action"],["event-2","success"],["event-1","failure"]]`; хвостов `Login"`/`Reset"` нет; соседний quoted-столбец `"note, ok"` сохранён (`["event-2","note, ok","success"]`); простой CSV корректен. |
| P1-1: линейность | **PASS** | dotted 120K с обеих сторон + email (240 030 симв.) — **0.538 c**; dotted 240K (480 030) — **1.050 c**, отношение **1.95**; hyphen 144K (288 030) — **0.393 c**; dotted 1 MiB + email (1 048 605) — **2.289 c**; длинный домен 120K — **0.192 c**; email-канарейка замаскирован везде; квадратичности нет. |
| P2-2: `lock_timeout=70s` advisory-only + восстановление + 409 | **PASS** | `_GENERATION_LOCK_TIMEOUT == "70s"`. Дефолтный `lock_timeout=0` после успешного `_lock_generation` восстановлен в `0`; при предсуществующем `1s` waiter под удерживаемым advisory-lock ждал **1.457 c** без таймаута (действовал 70s), затем `lock_timeout` восстановлен в `1s` (`interval '1 second'` = true); реальный `55P03` при укороченном в процессе таймауте 120ms → **`ConflictError`, status 409** за **0.137 c**. |
| Старые P1/P2 кейсы | **PASS** | 7 точных кейсов (sshd `alice`/`invalid user admin`/`tom`/`user1`, `eventName=User Login srcuser=alice`, 9 расширенных username-ключей, JSON-форма); `_is_hunt_pii` синхронизирован для `source_user`/`destination_user` и др.; `report.pdf for authentication std::vector` не тронуты. |
| Colon-форма | **PASS** | 10/10 — см. §3. |

---

## 5. Регресс runtime-проб P3-01…P3-06

Пробник Verifier `probe_p3.py` (с проверкой P3-5) против `cyberjab_m5b_test` @ `0044` после гейта → **exit 0, SUMMARY passed=6 failed=0**.

| Проба | Итог | Ключевые факты на `f190691` |
| --- | --- | --- |
| P3-01 | **PASS** | 5 подделок цитаты (выдуманная, регистр, паддинг, чужие revisionId/digest) → `ValidationError`, 0 строк; легальная цитата → 1 гипотеза + 1 `verified=true` + 1 в tenant-проекции. SQL-спека в `M11-P3.md`; definer `0044` без substring-guard — ограничение, DB-часть в H-02/`0045`. |
| P3-02 | **PASS** | `eventNames == ["event-1","event-2"]`, `examples == ["***"]`; 0 canary hits на 11 целях (response DTO upload/confirm/propose/decision/GET, `structure_port_payload`, `uploaded_files.payload`, `audit_events.payload`, `field_suggestions.suggestion`, `chat_messages`, `chat_threads`); M7-B legacy-флаги все `False`, HUNT-флаги все `True`. |
| P3-03 | **PASS** | Sigma/Splunk 500 вложений и 600 OR, AQL 500 NOT/`(`/600 OR → `FAIL` с `LIMIT` (≤0.011 c); валидные depth 12/24 → `PASS`; HTTP глубокие Sigma и Splunk → **422**, `spy.attempts == 0`, 0 карточек. |
| P3-04 | **PASS** | `LLM_MAPPING_ENABLED_IN_HTTP is False`; неоднозначный Sigma → 422, `spy.attempts == 0`, `spy.resolves == 0`, 0 карточек; позитивный HTTP — ровно 4 ключа `CLOUD_REQUEST_KEYS`, `detect_forbidden == {}`; pure-путь в `socket_guard()` — 0 сокетов, 1 облачный вызов, mapping только `DETERMINISTIC`. |
| P3-05 | **PASS** | Живой `uvicorn`, два параллельных HTTP POST (перекрывались в полёте) → **201 + 200**, один `id`, `spy.attempts == 1`, 1 карточка/1 evidence, 4 ключа egress; повтор → 200, attempts=1. **P3-5:** существующий id с `review_store.get → None` → HTTP **409**, `spy.attempts` остался 1, карточек осталось 1. |
| P3-06 | **PASS** | неизвестное/чужое определение → 404; unapproved/wrong-role/disabled → 403; счётчики чтения отчёта/профиля/gate/few-shot/save = 0, `spy.attempts == 0`, 0 карточек; approved-без-toggle: UI `enabled=true`, генерация **201**; toggle off → **403**, `spy.attempts` без изменений, карточка одна. |

---

## 6. Инварианты и статические проверки (на `f190691`)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| I1 | `git diff --exit-code b52a1cc..f190691 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы, OpenAPI и UI-src без diff |
| I2 | `git diff --stat b52a1cc..f190691 -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |
| I3 | `git diff --name-only 740c73f..f190691 -- backend/alembic backend/tests/sql backend/app/modules/hunting/generation_service.py docs/evidence/M11-P3-verify-rework2.md` | 0 | 0 файлов |
| I4 | `backend\.venv\Scripts\ruff.exe check .` | **0** | `All checks passed!` |
| I5 | `backend\.venv\Scripts\mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| I6 | `backend\.venv\Scripts\lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| I7 | `DENYLIST_TERMS=<3 синтетических placeholder-терма> node scripts/denylist-scan.mjs --require-all contracts backend/app apps/analyst-web/src scripts` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 251 text file(s).` Приватный `.denylist-terms` в worktree отсутствует — проверены 3 синтетических терма. |
| I8 | `rg -n -i 'qradar.*(post|execute|fetch)' backend/app/modules/hunting` | **1** | 0 совпадений |

---

## 7. Границы проверки

- **Живой P-4 не проверялся:** реальные QRadar-логи, Threadlinqs MCP, облачная LLM, Vault и утверждённые PII-правила владельца не использовались; egress проверен in-memory spy-транспортом и `socket_guard` (0 сокетов на pure-пути).
- **SQL-часть P3-01 по плану в H-02/`0045`:** definer `hunting.insert_hunt_hypothesis_evidence` в `0044` всё ещё без substring-guard; активна Python-защита в `SqlHuntCardStore.save`.
- **P3-6 (advisory, не блокер):** внутренний usecase `agents/hypothesis_bridge.py` по-прежнему вызывает `generate_hunt_card` без `require_passing_aql=True`; HTTP-путь передаёт `True`. Файл не менялся.
- **CSV** остаётся best-effort: quoted-запятые на строку поддержаны и проверены; встроенные переводы строк в CSV-ячейках не разбираются.
- **Remote CI не запускался** (push/merge не выполнялись); приватный denylist-скан не проверялся (в worktree нет приватного списка термов).

**`main` не тронут:** `main = origin/main = b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; push/merge/deploy не выполнялись; коммит Verifier — только этот docs-файл в `m11-p3-m10-mediums`.
