# M11 P-3 — независимая VERIFY rework-4 (JSON non-string eventName/qidname + P2): READY

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Проверяемая ветка / SHA:** `m11-p3-m10-mediums` @ `5407cb36587b6b85092f95bc903bb7c08584e1a0` (`cfc811961dce7a8e714aed707e0e6d308e11071f` — код/тесты; `5407cb3` — evidence `M11-P3-rework4.md`; поверх `56b8816`; база `main b52a1cc`).
- **Роль:** Verifier (независимо; код и тесты не правились, добавлен только этот docs-файл).
- **ВЕРДИКТ: READY** — полный гейт `scripts/test.ps1 -DbTests -E2E` на изолированной disposable-БД @ `0044` → **exit 0** (SQL-пробы `0027–0044` PASS, `pytest 1166 passed`, `vitest 85 passed`, `Playwright 15 passed`); JSON non-string кейсы — PASS; P2 — 27/27 PASS; регресс всех прошлых кейсов — 11/11 PASS; P3 — 6/6 PASS; frozen/OpenAPI/UI-src diff 0; ruff/mypy/lint-imports 0; `main` не тронут.

---

## 1. Аудит диффа `56b8816..5407cb3`

`git diff --name-status 56b8816..5407cb3` — ровно 3 заявленных файла (+296/−19):

```text
M  backend/app/modules/customers/field_onboarding.py   (+164/−18)
M  backend/tests/test_m10_log_onboarding.py            (+79/−1)
A  docs/evidence/M11-P3-rework4.md                     (+53)
```

| Проверка | Exit | Результат |
| --- | --- | --- |
| `git diff --exit-code b52a1cc..5407cb3 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы, OpenAPI и UI-src без diff |
| `git diff --stat b52a1cc..5407cb3 -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |
| `git diff --name-only 56b8816..5407cb3 -- backend/alembic backend/tests/sql backend/app/modules/hunting docs/evidence/M11-P3-rework2-review.md docs/evidence/M11-P3-verify-rework3.md` | 0 | 0 файлов: миграции/SQL, `hunting/*` и прошлые review/verify receipts не менялись |

---

## 2. Полный гейт на изолированной disposable-БД

БД: **`cyberjab_m5b_test`** (владелец `cyberjab_migrator`, head `0044`; не `cyberjab_test`). Порты `8000/5173` на старте были свободны; гейт пересобрал БД `m3-e2e-prepare.mjs` до `0044` перед pytest и повторно перед Playwright.

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

| Этап | Exit | Результат |
| --- | --- | --- |
| SQL-пробы `0027…0044` | 0 | все PASS: `0027` (assessment + review policy), `0028`, `0029`, `0030`, `0031`, `0032`, `0033`, `0034`, `0035`, `0036`, `0037`, `0040`, `0041`, `0042`, `0043`, `0044` |
| `uv run pytest` | 0 | **1166 passed, 1 warning** in 529.72s (0:08:49) — +2 к прежним 1164 |
| `pnpm vitest run` | 0 | **Test Files 18 passed (18), Tests 85 passed (85)** |
| `m3-e2e-prepare.mjs` перед E2E | 0 | `0044 (head)` |
| `pnpm playwright test` | **0** | **15 passed (1.9m)** — 0 failed, 0 did not run |
| **Итог `scripts/test.ps1 -DbTests -E2E`** | **0** | `All requested test suites passed.` |

### Playwright: 15/15 passed

| # | Спека : строка | Шаг | Время |
| --- | --- | --- | --- |
| 1 | `m1-runtime.spec.ts:138` | M1-07 runtime release gate | 14.4s |
| 2 | `m10-demo.spec.ts:363` | M10-08: client profile and log onboarding produce approved context and a masked structure | 4.1s |
| 3 | `m10-demo.spec.ts:472` | M10-08: authorized report generates a verified card with AQL; reviewer accepts | 3.7s |
| 4 | `m10-demo.spec.ts:619` | M10-08: next generation reuses accepted few-shot; reviewer rejects with a note | 2.6s |
| 5 | `m10-hunt-ui.spec.ts:220` | M10-07: hunt hypothesis card shows statement, Admiralty, verified quotes, ATT&CK, log source and AQL | 1.5s |
| 6 | `m10-hunt-ui.spec.ts:271` | M10-07: review queue accepts with note and asset linkage and rejects with a note | 3.2s |
| 7 | `m10-hunt-ui.spec.ts:339` | M10-07: hunt log onboarding redacts raw values before the DOM; EVENT NAME, proposal and inventory work | 2.9s |
| 8 | `m10-hunt-ui.spec.ts:429` | M10-07: customer profile edits sector, geo, technologies and website; reviewer approves | 2.7s |
| 9 | `m10-hunt-ui.spec.ts:490` | M10-07: 360px viewport has no horizontal scroll on the M10 sheets | 4.2s |
| 10 | `m2-customer-knowledge.spec.ts:224` | M2-07 customer knowledge runtime release gate | 18.4s |
| 11 | `m6-r4-commit-before-response.spec.ts:90` | profile approval is visible to the next GET under a slow commit | 646ms |
| 12 | `m7-feed-onboarding-agents.spec.ts:113` | M7-D: feed fetch, Admiralty proposal and human decision | 345ms |
| 13 | `m7-feed-onboarding-agents.spec.ts:258` | M7-D: raw log upload, field suggestion and human approval | 401ms |
| 14 | `m7-feed-onboarding-agents.spec.ts:364` | M7-D: agent version, human approval, budgeted mock run | 315ms |
| 15 | `m9-06-ui.spec.ts:55` | M9-06: Agents and Sessions sheets work; the raw key never appears | 3.6s |

---

## 3. JSON non-string `eventName` / `qidname` — PASS

Независимый пробник Verifier `probe_p3_rework2.py` (вне репозитория) против `cyberjab_m5b_test` @ `0044` после гейта: **exit 0, 11/11 PASS**.

| Вход | Результат после HUNT-редакции | Проверка |
| --- | --- | --- |
| `{"eventName": null, "user": "alice"}` | `{"eventName": null, "user": "***"}` | `json.loads` OK; `eventName is None`; `user == "***"`; `alice` отсутствует |
| `{"qidname": 4625, "srcip": "10.0.0.1"}` | `{"qidname": 4625, "srcip": "***"}` | `json.loads` OK; `qidname == 4625` (int); `srcip == "***"`; `10.0.0.1` отсутствует |
| `{"eventName": true}` | `{"eventName": true}` | `json.loads` OK; `eventName is True` |
| `{"eventName": ["User Login"], "user": "alice"}` | `{"eventName": ["event-1"], "user": "***"}` | валидный JSON; массив → строковые метки; `User Login` отсутствует; `alice` отсутствует |
| `{"eventName": {"a": 1}}` | `{"eventName": {"a": 1}}` | валидный JSON; объект не изменён |
| `{"eventName": 12345, "user": "alice"}` | `eventName == 12345`, `user == "***"` | валидный JSON; число сохранено |
| `{"eventName": [], "user": "alice"}` / `{"eventName": {}, "user": "alice"}` | `[]` / `{}`, `user == "***"` | валидный JSON; пустые контейнеры сохранены |
| `{"eventName": {"a": "User Login", "b": null, "c": 7, "d": ["Password Reset"]}, "user": "alice"}` | `{"eventName": {"a": "event-2", "b": null, "c": 7, "d": ["event-1"]}, "user": "***"}` | валидный JSON; вложенные строки → метки; `null`/число сохранены; сырых имён нет |
| NDJSON `{"eventName": null, "user": "alice"}\n{"eventName": ["User Login"], "user": "bob"}\n` | обе строки валидны: `{"eventName": null, "user": "***"}` и `{"eventName": ["event-1"], "user": "***"}` | построчный `json.loads` OK; сырых `User Login`/`alice`/`bob` нет |
| Строковые регрессии | `{"message": "saw eventName=User Login today", "user": "alice"}` → `message` дословно цел, `user="***"`; `{"eventName": "User Login", "message": "eventName=Other"}` → `eventName="event-1"`, `message` цел | валидный JSON, сырой `User Login` в поле события отсутствует |

---

## 4. P2-фиксы — 27/27 PASS

| Группа | Проверенные кейсы (фактические выходы) |
| --- | --- |
| P2-1 bare `login` | `login alice` → `login ***`; `login alice ok` → `login *** ok`; `login name alice` → `login name ***`; `login=alice action=success` → `login=*** action=success`; `Failed login srcuser=alice action=success` → `Failed login srcuser=*** action=success`; проза `login today`/`login yesterday`/`login tomorrow` не изменена. |
| P2-2 пары username | `user alice=admin` → `user ***=***`; `user alice/admin` → `user ***/***`; `login alice/admin` → `login ***/***`; KV-ключи целы: `srcuser=alice` → `srcuser=***`, `user=alice` → `user=***` (без `***=***`). |
| P2-3 ccTLD-коллизии | без файлового контекста `host.md`, `api.sh`, `svc.so`, `host.rs` → `visited *** today`; `README.md`, `attached host.md`, `filename=api.sh`, `src=svc.so`, `report.pdf`, `notes.txt`, `access.log`, `data.json`, `archive.zip`, `image.png`, `app.py`, `config.yaml` не тронуты. |
| P2-4 numeric colon-поля | `eventName: User Login srcport:443 action: success` → `eventName: event-1 srcport:443 action: success`; `id:42` → `eventName: event-1 id:42 action: success`; два порта `srcport:443 dstport:8443` оба сохранены. Внутри значения `10:00:00`, `2001:db8::1`, `http://example.test/x` не считаются границей: `eventName: Login <токен> action: success` → `eventName: event-1 action: success`. |

---

## 5. Регресс всех прошлых кейсов — 11/11 PASS

Тот же пробник `probe_p3_rework2.py`: **11/11 PASS, exit 0**.

| Проба | Итог | Фактические результаты на `5407cb3` |
| --- | --- | --- |
| P1-A: строковый JSON / NDJSON / quoted KV | **PASS** | 6 кейсов: `message` с `eventName=User Login today` дословно цел, `user="***"`; `eventName` + `message` валидны; NDJSON 2 строки валидны; quoted KV `message="saw eventName=User Login today" srcuser=alice action=success` → `srcuser=***`, кавычки/ключ целы; escaped-кавычки сохранены; `someeventName=Foo` не матчится; `eventName=User Login` → `event-1`, `eventName="User Login"` → `"event-1"`. |
| P1-B: free-text домены/файлы | **PASS** | 12 доменов (`web.company.ge`, `api.security`, `host.solutions`, `box.network`, `mail.company`, `x.pro`, `y.cc`, `server.corp.company`, `dc.office`, `z.name`, `host.mobi`, `portal.company.bank`) → `visited *** today`; 9 файлов (`report.pdf`, `README.md`, `notes.txt`, `access.log`, `data.json`, `archive.zip`, `image.png`, `app.py`, `config.yaml`) и `std::vector` не тронуты; email маскируется. |
| P1-C: username перед `:`/`(`/`=`/`invalid` | **PASS** | 11 кейсов: `user alice: logged in` → `user ***: logged in`; `login for alice: ok` → `login for ***: ok`; `Failed password for alice: bad` → `Failed password for ***: bad`; `user (alice)` → `user (***)`; `for invalid alice` → `for invalid ***`; `user alice=admin` → `user ***=***` (обновлённое P2-2 ожидание); `user: alice` → `user: ***`; `login name alice` → `login name ***`; `srcuser=alice` → `srcuser=***`; `eventName=User Login srcuser=alice action=success` → `eventName=event-1 srcuser=*** action=success`; `user=alice srcuser=alice login=alice eventName=User Login` → все ключи сохранены, значения `***`. `alice` — 0; проза `user id 123 by services; login today; for authentication` не изменена. |
| P1-D: IPv4-embedded IPv6 | **PASS** | 19 сжатых/полных форм → ровно `ip=*** x=1` (включая `::1:2:192.0.2.1`, `::1:2:3:192.0.2.1`, `::1:2:3:4:5:192.0.2.1`, `::ffff:0:192.0.2.128`, `::ffff:0:0:192.0.2.128`, `1:2::3:4:192.0.2.1`, `1:2:3:4:5:6:192.0.2.1`, `1:2:3:4:5::192.0.2.1`, `2001:db8:0:0:0:0:192.0.2.33` + прежние 10); 3 обычных IPv6 → `***`; `std::vector C::foo std::map<int>` не тронуты. |
| CSV: quoted-запятая | **PASS** | `"User, Login",success` / `"Password, Reset",failure` → `[["eventName","action"],["event-2","success"],["event-1","failure"]]`; хвостов `Login"`/`Reset"` нет; `"note, ok"` сохранён; простой CSV корректен. |
| P1-1: линейность | **PASS** | dotted 120K с обеих сторон + email (240 030 симв.) — **0.524 c**; dotted 240K (480 030) — **1.028 c**, отношение **1.96**; hyphen 144K — **0.391 c**; dotted 1 MiB + email (1 048 605) — **2.261 c**; длинный домен 120K — **0.188 c**; email-канарейка замаскирован везде. |
| P2-2: `lock_timeout=70s` + restore + 409 | **PASS** | `_GENERATION_LOCK_TIMEOUT == "70s"`; дефолтный `lock_timeout=0` восстановлен в `0`; при предсуществующем `1s` waiter ждал **1.460 c** (действовал 70s), затем `lock_timeout` восстановлен в `1s`; реальный `55P03` → **`ConflictError`, status 409** за **0.136 c**. |
| Старые P1/P2 кейсы | **PASS** | 7 точных кейсов (sshd `alice`/`invalid user admin`/`tom`/`user1`, `eventName=User Login srcuser=alice`, 9 расширенных username-ключей, JSON-форма); `_is_hunt_pii` синхронизирован для `source_user`/`destination_user` и др.; `report.pdf for authentication std::vector` не тронуты. |
| Colon-форма (10 кейсов) | **PASS** | 10/10: `eventName: Brute Force Attempt srcuser: alice action: success` → `eventName: event-1 srcuser: *** action: success`; `eventName: User Login action: success` → `eventName: event-1 action: success`; `action`+`srcuser`; quoted value; `at 10:00:00 eventName: …` сохраняет время; `time: 10:00:00`; `srcip: ::1` → `srcip: ***`; `url: http://…` → `url: http://***/a`; `note: std::vector`; mixed `=`-поля. |
| Rework4 JSON non-string | **PASS** | См. §3 (10 JSON/NDJSON кейсов + строковые регрессии). |
| Rework4 P2 | **PASS** | См. §4 (27 кейсов). |

---

## 6. Регресс runtime-проб P3-01…P3-06

Пробник Verifier `probe_p3.py` (с проверкой P3-5) против `cyberjab_m5b_test` @ `0044` после гейта → **exit 0, SUMMARY passed=6 failed=0**.

| Проба | Итог | Ключевые факты на `5407cb3` |
| --- | --- | --- |
| P3-01 | **PASS** | 5 подделок цитаты (выдуманная, регистр, паддинг, чужие revisionId/digest) → `ValidationError`, 0 строк; легальная цитата → 1 гипотеза + 1 `verified=true` + 1 в tenant-проекции. SQL-спека в `M11-P3.md`; definer `0044` без substring-guard — ограничение, DB-часть в H-02/`0045`. |
| P3-02 | **PASS** | `eventNames == ["event-1","event-2"]`, `examples == ["***"]`; 0 canary hits на 11 целях (response DTO upload/confirm/propose/decision/GET, `structure_port_payload`, `uploaded_files.payload`, `audit_events.payload`, `field_suggestions.suggestion`, `chat_messages`, `chat_threads`); M7-B legacy-флаги все `False`, HUNT-флаги все `True`. |
| P3-03 | **PASS** | Sigma/Splunk 500 вложений и 600 OR, AQL 500 NOT/`(`/600 OR → `FAIL` с `LIMIT` (≤0.011 c); валидные depth 12/24 → `PASS`; HTTP глубокие Sigma и Splunk → **422**, `spy.attempts == 0`, 0 карточек. |
| P3-04 | **PASS** | `LLM_MAPPING_ENABLED_IN_HTTP is False`; неоднозначный Sigma → 422, `spy.attempts == 0`, `spy.resolves == 0`, 0 карточек; позитивный HTTP — ровно 4 ключа `CLOUD_REQUEST_KEYS`, `detect_forbidden == {}`; pure-путь в `socket_guard()` — 0 сокетов, 1 облачный вызов, mapping только `DETERMINISTIC`. |
| P3-05 | **PASS** | Живой `uvicorn`, два параллельных HTTP POST (перекрывались в полёте) → **201 + 200**, один `id`, `spy.attempts == 1`, 1 карточка/1 evidence, 4 ключа egress; повтор → 200, attempts=1. **P3-5:** существующий id с `review_store.get → None` → HTTP **409**, `spy.attempts` остался 1, карточек осталось 1. |
| P3-06 | **PASS** | неизвестное/чужое определение → 404; unapproved/wrong-role/disabled → 403; счётчики чтения отчёта/профиля/gate/few-shot/save = 0, `spy.attempts == 0`, 0 карточек; approved-без-toggle: UI `enabled=true`, генерация **201**; toggle off → **403**, `spy.attempts` без изменений, карточка одна. |

---

## 7. Инварианты и статические проверки (на `5407cb3`)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| I1 | `git diff --exit-code b52a1cc..5407cb3 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы, OpenAPI и UI-src без diff |
| I2 | `git diff --stat b52a1cc..5407cb3 -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |
| I3 | `git diff --name-only 56b8816..5407cb3 -- backend/alembic backend/tests/sql backend/app/modules/hunting docs/evidence/M11-P3-rework2-review.md docs/evidence/M11-P3-verify-rework3.md` | 0 | 0 файлов |
| I4 | `backend\.venv\Scripts\ruff.exe check .` | **0** | `All checks passed!` |
| I5 | `backend\.venv\Scripts\mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| I6 | `backend\.venv\Scripts\lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| I7 | `DENYLIST_TERMS=<3 синтетических placeholder-терма> node scripts/denylist-scan.mjs --require-all contracts backend/app apps/analyst-web/src scripts` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 251 text file(s).` Приватный `.denylist-terms` в worktree отсутствует — проверены 3 синтетических терма. |
| I8 | `rg -n -i 'qradar.*(post|execute|fetch)' backend/app/modules/hunting` | **1** | 0 совпадений |

---

## 8. Границы проверки

- **Живой P-4 не проверялся:** реальные QRadar-логи, Threadlinqs MCP, облачная LLM, Vault и утверждённые PII-правила владельца не использовались; egress проверен in-memory spy-транспортом и `socket_guard` (0 сокетов на pure-пути).
- **SQL-часть P3-01 по плану в H-02/`0045`:** definer `hunting.insert_hunt_hypothesis_evidence` в `0044` всё ещё без substring-guard; активна Python-защита в `SqlHuntCardStore.save`.
- **P3-6 (advisory, не блокер):** внутренний usecase `agents/hypothesis_bridge.py` по-прежнему вызывает `generate_hunt_card` без `require_passing_aql=True`; HTTP-путь передаёт `True`. Файл не менялся.
- **Осознанные границы P3-02:** raw `eventName=...` внутри quoted `message` в JSON/строке не редактируется (компромисс P1-A — значения других ключей не трогаются); формы `event:name`/`event.name` не покрыты; CSV — best-effort (quoted-запятые на строку поддержаны, встроенные переводы строк в ячейках не разбираются).
- **Remote CI не запускался** (push/merge не выполнялись); приватный denylist-скан не проверялся (в worktree нет приватного списка термов).

**`main` не тронут:** `main = origin/main = b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; push/merge/deploy не выполнялись; коммит Verifier — только этот docs-файл в `m11-p3-m10-mediums`.
