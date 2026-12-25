# M11 P-3 — независимая VERIFY rework-5 (KV-регрессия после login/for/by/as + P2): READY

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Проверяемая ветка / SHA:** `m11-p3-m10-mediums` @ `6876d6f0b5ba9d267faa1bdddc3fa9a64937500f` (`e26f7b622d3995cb9c3f72643cb9c52e9094365a` — код/тесты; `6876d6f` — evidence `M11-P3-rework5.md`; поверх `f8b718f`; база `main b52a1cc`).
- **Роль:** Verifier (независимо; код и тесты не правились, добавлен только этот docs-файл).
- **ВЕРДИКТ: READY** — полный гейт `scripts/test.ps1 -DbTests -E2E` на изолированной disposable-БД @ `0044` → **exit 0** (SQL-пробы `0027–0044` PASS, `pytest 1167 passed`, `vitest 85 passed`, `Playwright 15 passed`); P1 KV-кейсы — PASS; P2 — PASS; регресс всех прошлых кейсов — 12/12 PASS; P3 — 6/6 PASS; frozen/OpenAPI/UI-src diff 0; ruff/mypy/lint-imports 0; `main` не тронут.

---

## 1. Аудит диффа `f8b718f..6876d6f`

`git diff --name-status f8b718f..6876d6f` — ровно 3 заявленных файла (+165/−9):

```text
M  backend/app/modules/customers/field_onboarding.py   (+61/−9)
M  backend/tests/test_m10_log_onboarding.py            (+53)
A  docs/evidence/M11-P3-rework5.md                     (+51)
```

| Проверка | Exit | Результат |
| --- | --- | --- |
| `git diff --exit-code b52a1cc..6876d6f -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы, OpenAPI и UI-src без diff |
| `git diff --stat b52a1cc..6876d6f -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |
| `git diff --name-only f8b718f..6876d6f -- backend/alembic backend/tests/sql backend/app/modules/hunting docs/evidence/M11-P3-rework4-review.md docs/evidence/M11-P3-verify-rework4.md` | 0 | 0 файлов: миграции/SQL, `hunting/*` и прошлые review/verify receipts не менялись |

Фикс: `_USER_FREE` разделён на `_USER_FREE_NAMED` (явные username-ключи, пары `=`/`/`) и `_USER_FREE_TRIGGER` (`login|for|by|as` без `=`-пары, guard `(?![A-Za-z_][A-Za-z0-9_.-]*[ \t]*=)`); стоп-слова `successful|unsuccessful|completed`; `_FILE_BASENAMES` + `basename[:1].isupper()`; `_EVENT_NAME_KEY` расширен `event:name`/`event.name`; dotted-ключ перед `=` не маскируется как домен.

---

## 2. Полный гейт на изолированной disposable-БД

БД: **`cyberjab_m5b_test`** (владелец `cyberjab_migrator`, head `0044`; не `cyberjab_test`). Гейт пересобрал БД `m3-e2e-prepare.mjs` до `0044` перед pytest и повторно перед Playwright; E2E-порты `8000/5173` не были заняты.

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

| Этап | Exit | Результат |
| --- | --- | --- |
| SQL-пробы `0027…0044` | 0 | все PASS: `0027` (assessment + review policy), `0028`, `0029`, `0030`, `0031`, `0032`, `0033`, `0034`, `0035`, `0036`, `0037`, `0040`, `0041`, `0042`, `0043`, `0044` |
| `uv run pytest` | 0 | **1167 passed, 1 warning** in 540.13s (0:09:00) — +1 к прежним 1166 |
| `pnpm vitest run` | 0 | **Test Files 18 passed (18), Tests 85 passed (85)** |
| `m3-e2e-prepare.mjs` перед E2E | 0 | `0044 (head)` |
| `pnpm playwright test` | **0** | **15 passed (1.9m)** — 0 failed, 0 did not run |
| **Итог `scripts/test.ps1 -DbTests -E2E`** | **0** | `All requested test suites passed.` |

### Playwright: 15/15 passed

| # | Спека : строка | Шаг | Время |
| --- | --- | --- | --- |
| 1 | `m1-runtime.spec.ts:138` | M1-07 runtime release gate | 14.3s |
| 2 | `m10-demo.spec.ts:363` | M10-08: client profile and log onboarding produce approved context and a masked structure | 4.3s |
| 3 | `m10-demo.spec.ts:472` | M10-08: authorized report generates a verified card with AQL; reviewer accepts | 3.7s |
| 4 | `m10-demo.spec.ts:619` | M10-08: next generation reuses accepted few-shot; reviewer rejects with a note | 2.5s |
| 5 | `m10-hunt-ui.spec.ts:220` | M10-07: hunt hypothesis card shows statement, Admiralty, verified quotes, ATT&CK, log source and AQL | 1.7s |
| 6 | `m10-hunt-ui.spec.ts:271` | M10-07: review queue accepts with note and asset linkage and rejects with a note | 3.1s |
| 7 | `m10-hunt-ui.spec.ts:339` | M10-07: hunt log onboarding redacts raw values before the DOM; EVENT NAME, proposal and inventory work | 2.9s |
| 8 | `m10-hunt-ui.spec.ts:429` | M10-07: customer profile edits sector, geo, technologies and website; reviewer approves | 2.5s |
| 9 | `m10-hunt-ui.spec.ts:490` | M10-07: 360px viewport has no horizontal scroll on the M10 sheets | 4.3s |
| 10 | `m2-customer-knowledge.spec.ts:224` | M2-07 customer knowledge runtime release gate | 18.1s |
| 11 | `m6-r4-commit-before-response.spec.ts:90` | profile approval is visible to the next GET under a slow commit | 693ms |
| 12 | `m7-feed-onboarding-agents.spec.ts:113` | M7-D: feed fetch, Admiralty proposal and human decision | 356ms |
| 13 | `m7-feed-onboarding-agents.spec.ts:258` | M7-D: raw log upload, field suggestion and human approval | 505ms |
| 14 | `m7-feed-onboarding-agents.spec.ts:364` | M7-D: agent version, human approval, budgeted mock run | 304ms |
| 15 | `m9-06-ui.spec.ts:55` | M9-06: Agents and Sessions sheets work; the raw key never appears | 3.7s |

---

## 3. P1: KV после `login`/`for`/`by`/`as` — PASS

Независимый пробник Verifier `probe_p3_rework2.py` (вне репозитория) против `cyberjab_m5b_test` @ `0044` после гейта: **exit 0, 12/12 PASS**; группа rework5 — **30/30 PASS**.

| Вход | Фактический выход | Проверка |
| --- | --- | --- |
| `Failed login action=success srcip=10.0.0.1` | `Failed login action=success srcip=***` | `action=success` цел; `parse_pairs` → `{"action": "success", "srcip": "***"}`; ключ `action` не потерян |
| `Failed login action=success srcip=10.0.0.1 dstip=10.0.0.2` | `Failed login action=success srcip=*** dstip=***` | оба IP замаскированы, `action` цел |
| `login action=success` | `login action=success` | без изменений |
| `login status=failed` | `login status=failed` | без изменений |
| `login result=ok` | `login result=ok` | без изменений |
| `login msg=hello` | `login msg=hello` | без изменений |
| `login severity=high` | `login severity=high` | без изменений |
| `login srcip=10.0.0.1 dstip=10.0.0.2` | `login srcip=*** dstip=***` | ключи целы, значения `***` |
| `someeventName=User Login action=success` | `someeventName=User Login action=success` | boundary `someeventName` сохранён; `action=success` не тронут |
| `message=Failed login action=success srcip=10.0.0.1` | `message=Failed login action=success srcip=***` | `action=success` цел |
| `login alice` | `login ***` | username замаскирован |
| `login alice/admin` | `login ***/***` | пара `/` сохранена |
| `user alice=admin` | `user ***=***` | явный username-ключ: пара `=` замаскирована |
| `srcuser=alice action=success` | `srcuser=*** action=success` | KV-ключ `srcuser` цел |
| `for invalid alice` / `user (alice)` | `for invalid ***` / `user (***)` | прежние кейсы целы |

---

## 4. P2 — PASS

| Кейс | Фактический выход |
| --- | --- |
| `login successful action=accept` | `login successful action=accept` — **без изменений** (`successful` в стоп-словах; Reviewer §3.1: «добавить в стоп-слова», over-redaction снят; в brief CoS стрелка `→ login *** action=accept` описывала дефект до фикса) |
| `login unsuccessful action=accept` / `login completed action=accept` | без изменений |
| `user alice=admin=root` | `user ***=***=root` (хвост `=root` сохранён, как зафиксировано в evidence) |
| `see report.md today` / `see Report.md today` | без изменений (lowercase и Capitalized basename) |
| `attached report.md` | без изменений |
| `visited host.md/api.sh/svc.so/host.rs today` | `visited *** today` (ccTLD-домены по-прежнему маскируются) |
| `event:name=User Login action=success` | `event:name=event-1 action=success` |
| `event.name=User Login action=success` | `event.name=event-1 action=success` |
| `event:name=User Login srcuser: alice action: success` | `event:name=event-1 srcuser: *** action: success` |
| JSON duplicate keys `{"eventName":"User Login","eventName":"Password Reset","user":"alice"}` | валидный JSON `{"eventName": "event-1", "user": "***"}`: raw имена отсутствуют, `user` замаскирован; схлопывание дублей/сжатие форматирования — задокументированная граница |
| pretty JSON с `eventName` | валидный JSON после метки, `user="***"` |

---

## 5. Регресс всех прошлых кейсов — 12/12 PASS

Тот же пробник `probe_p3_rework2.py`: **12/12 PASS, exit 0** (rework5 30 + rework4 JSON 10 + rework4 P2 27 + прошлые группы).

| Проба | Итог | Фактические результаты на `6876d6f` |
| --- | --- | --- |
| P1-A: строковый JSON / NDJSON / quoted KV | **PASS** | 6 кейсов: `message` с `eventName=User Login today` дословно цел, `user="***"`; `eventName`+`message` валидны; NDJSON 2 строки валидны; quoted KV `message="saw eventName=User Login today" srcuser=alice action=success` → `srcuser=***`, кавычки/ключ целы; escaped-кавычки сохранены; `someeventName=Foo` не матчится; `eventName=User Login` → `event-1`, `eventName="User Login"` → `"event-1"`. |
| P1-B: free-text домены/файлы | **PASS** | 12 доменов (`web.company.ge`, `api.security`, `host.solutions`, `box.network`, `mail.company`, `x.pro`, `y.cc`, `server.corp.company`, `dc.office`, `z.name`, `host.mobi`, `portal.company.bank`) → `visited *** today`; 9 файлов (`report.pdf`, `README.md`, `notes.txt`, `access.log`, `data.json`, `archive.zip`, `image.png`, `app.py`, `config.yaml`) и `std::vector` не тронуты; email маскируется. |
| P1-C: username перед `:`/`(`/`=`/`invalid` | **PASS** | 11 кейсов: `user alice: logged in` → `user ***: logged in`; `login for alice: ok` → `login for ***: ok`; `Failed password for alice: bad` → `Failed password for ***: bad`; `user (alice)` → `user (***)`; `for invalid alice` → `for invalid ***`; `user alice=admin` → `user ***=***`; `user: alice` → `user: ***`; `login name alice` → `login name ***`; `srcuser=alice` → `srcuser=***`; `eventName=User Login srcuser=alice action=success` → `eventName=event-1 srcuser=*** action=success`; `user=alice srcuser=alice login=alice eventName=User Login` → все ключи сохранены, значения `***`. `alice` — 0; проза `user id 123 by services; login today; for authentication` не изменена. |
| P1-D: IPv4-embedded IPv6 | **PASS** | 19 сжатых/полных форм → ровно `ip=*** x=1` (включая `::1:2:192.0.2.1`, `::1:2:3:192.0.2.1`, `::1:2:3:4:5:192.0.2.1`, `::ffff:0:192.0.2.128`, `::ffff:0:0:192.0.2.128`, `1:2::3:4:192.0.2.1`, `1:2:3:4:5:6:192.0.2.1`, `1:2:3:4:5::192.0.2.1`, `2001:db8:0:0:0:0:192.0.2.33` + прежние 10); 3 обычных IPv6 → `***`; `std::vector C::foo std::map<int>` не тронуты. |
| CSV: quoted-запятая | **PASS** | `"User, Login",success` / `"Password, Reset",failure` → `[["eventName","action"],["event-2","success"],["event-1","failure"]]`; хвостов `Login"`/`Reset"` нет; `"note, ok"` сохранён; простой CSV корректен. |
| P1-1: линейность | **PASS** | dotted 120K с обеих сторон + email (240 030 симв.) — **0.537 c**; dotted 240K (480 030) — **1.079 c**, отношение **2.01**; hyphen 144K — **0.396 c**; dotted 1 MiB + email (1 048 605) — **2.307 c**; длинный домен 120K — **0.195 c**; email-канарейка замаскирован везде. |
| P2-2: `lock_timeout=70s` + restore + 409 | **PASS** | `_GENERATION_LOCK_TIMEOUT == "70s"`; дефолтный `lock_timeout=0` восстановлен в `0`; при предсуществующем `1s` waiter ждал **1.457 c** (действовал 70s), затем `lock_timeout` восстановлен в `1s`; реальный `55P03` → **`ConflictError`, status 409** за **0.138 c**. |
| Старые P1/P2 кейсы | **PASS** | 7 точных кейсов (sshd `alice`/`invalid user admin`/`tom`/`user1`, `eventName=User Login srcuser=alice`, 9 расширенных username-ключей, JSON-форма); `_is_hunt_pii` синхронизирован для `source_user`/`destination_user` и др.; `report.pdf for authentication std::vector` не тронуты. |
| Colon-форма (10 кейсов) | **PASS** | 10/10: `eventName: Brute Force Attempt srcuser: alice action: success` → `eventName: event-1 srcuser: *** action: success`; `eventName: User Login action: success` → `eventName: event-1 action: success`; `action`+`srcuser`; quoted value; `at 10:00:00 eventName: …` сохраняет время; `time: 10:00:00`; `srcip: ::1` → `srcip: ***`; `url: http://…` → `url: http://***/a`; `note: std::vector`; mixed `=`-поля. |
| Rework4 JSON non-string | **PASS** | 10 JSON/NDJSON кейсов: `null`, `4625`, `true`, `12345`, `[]`, `{}`, `["User Login"]` → `["event-1"]`, `{"a": 1}`, вложенный объект (`a="event-2"`, `d=["event-1"]`, `b=null`, `c=7`), NDJSON с `null`+массивом; JSON валиден, `user`/`srcip` замаскированы, сырых имён нет. |
| Rework4 P2 | **PASS** | 27 кейсов: `login alice` → `login ***`; `login alice ok`; `login name alice`; `login=***`; `Failed login srcuser=***`; `login today/yesterday/tomorrow` не изменены; `user alice=admin` → `user ***=***`; `user alice/admin` → `user ***/***`; `login alice/admin` → `login ***/***`; KV `srcuser=***`, `user=***`; `host.md`/`api.sh`/`svc.so`/`host.rs` → `***`; `README.md`, `attached host.md`, `filename=api.sh`, `src=svc.so`, `report.pdf` не тронуты; `srcport:443`, `id:42`, два порта, `10:00:00`, `2001:db8::1`, `http://` корректны. |
| Rework5 KV + P2 | **PASS** | См. §3–§4 (30 кейсов + `parse_pairs` + duplicate/pretty JSON). |

---

## 6. Регресс runtime-проб P3-01…P3-06

Пробник Verifier `probe_p3.py` (с проверкой P3-5) против `cyberjab_m5b_test` @ `0044` после гейта → **exit 0, SUMMARY passed=6 failed=0**.

| Проба | Итог | Ключевые факты на `6876d6f` |
| --- | --- | --- |
| P3-01 | **PASS** | 5 подделок цитаты → `ValidationError`, 0 строк; легальная цитата → 1 гипотеза + 1 `verified=true` + 1 в tenant-проекции. SQL-спека в `M11-P3.md`; definer `0044` без substring-guard — ограничение, DB-часть в H-02/`0045`. |
| P3-02 | **PASS** | `eventNames == ["event-1","event-2"]`, `examples == ["***"]`; 0 canary hits на 11 целях (response DTO upload/confirm/propose/decision/GET, `structure_port_payload`, `uploaded_files.payload`, `audit_events.payload`, `field_suggestions.suggestion`, `chat_messages`, `chat_threads`); M7-B legacy-флаги все `False`, HUNT-флаги все `True`. |
| P3-03 | **PASS** | Sigma/Splunk 500 вложений и 600 OR, AQL 500 NOT/`(`/600 OR → `FAIL` с `LIMIT` (≤0.011 c); валидные depth 12/24 → `PASS`; HTTP глубокие Sigma и Splunk → **422**, `spy.attempts == 0`, 0 карточек. |
| P3-04 | **PASS** | `LLM_MAPPING_ENABLED_IN_HTTP is False`; неоднозначный Sigma → 422, `spy.attempts == 0`, `spy.resolves == 0`, 0 карточек; позитивный HTTP — ровно 4 ключа `CLOUD_REQUEST_KEYS`, `detect_forbidden == {}`; pure-путь в `socket_guard()` — 0 сокетов, 1 облачный вызов, mapping только `DETERMINISTIC`. |
| P3-05 | **PASS** | Живой `uvicorn`, два параллельных HTTP POST (перекрывались в полёте) → **200 + 201**, один `id`, `spy.attempts == 1`, 1 карточка/1 evidence, 4 ключа egress; повтор → 200, attempts=1. **P3-5:** существующий id с `review_store.get → None` → HTTP **409**, `spy.attempts` остался 1, карточек осталось 1. |
| P3-06 | **PASS** | неизвестное/чужое определение → 404; unapproved/wrong-role/disabled → 403; счётчики чтения отчёта/профиля/gate/few-shot/save = 0, `spy.attempts == 0`, 0 карточек; approved-без-toggle: UI `enabled=true`, генерация **201**; toggle off → **403**, `spy.attempts` без изменений, карточка одна. |

---

## 7. Инварианты и статические проверки (на `6876d6f`)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| I1 | `git diff --exit-code b52a1cc..6876d6f -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы, OpenAPI и UI-src без diff |
| I2 | `git diff --stat b52a1cc..6876d6f -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |
| I3 | `git diff --name-only f8b718f..6876d6f -- backend/alembic backend/tests/sql backend/app/modules/hunting docs/evidence/M11-P3-rework4-review.md docs/evidence/M11-P3-verify-rework4.md` | 0 | 0 файлов |
| I4 | `backend\.venv\Scripts\ruff.exe check .` | **0** | `All checks passed!` |
| I5 | `backend\.venv\Scripts\mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| I6 | `backend\.venv\Scripts\lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| I7 | `DENYLIST_TERMS=<3 синтетических placeholder-терма> node scripts/denylist-scan.mjs --require-all contracts backend/app apps/analyst-web/src scripts` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 251 text file(s).` Приватный `.denylist-terms` в worktree отсутствует — проверены 3 синтетических терма. |
| I8 | `rg -n -i 'qradar.*(post|execute|fetch)' backend/app/modules/hunting` | **1** | 0 совпадений |

---

## 8. Границы проверки и advisory-наблюдение

- **Advisory (вне текущих review-кейсов, не блокер):** `_USER_FREE_NAMED` сохраняет пару `sep/pair` для явных username-слов, поэтому одиночное слово `user`/`account`/`owner`/`subject` перед произвольным `key=value` всё ещё может принять ключ за username: `unknown user action=success` → `unknown user ***=***`, `account status=failed` → `account ***=***`. Это не утечка сырых значений; поведение унаследовано от pair-семантики rework4 (`user alice=admin` → `user ***=***`) и соответствует варианту (б) рекомендации Reviewer в `M11-P3-rework4-review.md` (пары оставлены для явных username-ключей). Для решения Reviewer/Engineer: при желании ограничить `=`-пару только случаем, когда слово-ключ стоит в начале пары (`user=...` уже покрыт `_USER_KV`), либо расширить guard на именованные ключи.
- **Живой P-4 не проверялся:** реальные QRadar-логи, Threadlinqs MCP, облачная LLM, Vault и утверждённые PII-правила владельца не использовались; egress проверен in-memory spy-транспортом и `socket_guard` (0 сокетов на pure-пути).
- **SQL-часть P3-01 по плану в H-02/`0045`:** definer `hunting.insert_hunt_hypothesis_evidence` в `0044` всё ещё без substring-guard; активна Python-защита в `SqlHuntCardStore.save`.
- **P3-6 (advisory):** внутренний usecase `agents/hypothesis_bridge.py` по-прежнему вызывает `generate_hunt_card` без `require_passing_aql=True`; HTTP-путь передаёт `True`. Файл не менялся.
- **Осознанные границы P3-02:** raw `eventName=...` внутри quoted `message` не редактируется (компромисс P1-A); пере-сериализация JSON при наличии меток сжимает форматирование и схлопывает дубли ключей (валидность сохраняется); CSV — best-effort (встроенные переводы строк в ячейках не разбираются).
- **Remote CI не запускался** (push/merge не выполнялись); приватный denylist-скан не проверялся (в worktree нет приватного списка термов).

**`main` не тронут:** `main = origin/main = b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; push/merge/deploy не выполнялись; коммит Verifier — только этот docs-файл в `m11-p3-m10-mediums`.
