# M11 P-3 — независимая VERIFY rework (после BLOCK Reviewer): READY

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Проверяемая ветка / SHA:** `m11-p3-m10-mediums` @ `995112fdf9bfcc7e22cf598e603ea6f83a147642` (`6e7c3e847b74ee42fb7a451f5563f697183b0d7f` — код/тесты rework; `995112f` — evidence `M11-P3-rework.md`; поверх `0a859c6` → `00fb378`; база `main b52a1cc`).
- **Роль:** Verifier (независимо; код и тесты не правились, добавлен только этот docs-файл).
- **ВЕРДИКТ: READY** — полный гейт `scripts/test.ps1 -DbTests -E2E` на изолированной disposable-БД @ `0044` → **exit 0**: SQL-пробы `0027–0044` PASS, `pytest 1157 passed`, `vitest 85 passed`, `Playwright 15 passed`; независимые пробы P1/P2 — **7/7 PASS**, регресс P3 — **6/6 PASS** (включая P3-5 → 409); frozen/OpenAPI/UI-src diff 0; ruff/mypy/lint-imports 0; `main` не тронут.

---

## 1. Аудит диффа `0a859c6..995112f`

`git diff --name-status 0a859c6..995112f` — ровно 6 заявленных файлов (+455/−58):

```text
M  backend/app/modules/customers/field_onboarding.py   (+144/−45)
M  backend/app/modules/hunting/generation_service.py   (+27/−12)
M  backend/app/modules/hunting/log_onboarding.py       (+6/−0)
M  backend/tests/test_m10_log_onboarding.py            (+144/−0)
M  backend/tests/test_m10_demo.py                      (+51/−1)
A  docs/evidence/M11-P3-rework.md                      (+83)
```

| Проверка | Exit | Результат |
| --- | --- | --- |
| `git diff --exit-code 0a859c6..995112f -- backend/alembic backend/app/modules/agents backend/app/integrations contracts apps/analyst-web/src apps/analyst-web/e2e backend/tests/sql` | **0** | миграции, `agents/*`, `integrations/*`, контракты, UI-src и E2E-спеки не менялись |
| `git diff --name-only 0a859c6..995112f -- backend/alembic backend/tests/sql docs/evidence/M11-P3-review.md docs/evidence/M11-P3-verify.md docs/evidence/M11-P3-verify-recheck.md` | 0 | 0 файлов: прошлые review/verify receipts и SQL/миграции не изменены |
| `git diff --stat b52a1cc..995112f -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |

Изменения соответствуют заявленным P1-1…P1-3, P2-1…P2-4, P3-5 (см. `M11-P3-rework.md`).

---

## 2. Полный гейт на изолированной disposable-БД

БД: **`cyberjab_m5b_test`** (владелец `cyberjab_migrator`, head `0044`; не `cyberjab_test`, который занят H-02). Гейт пересобрал БД `m3-e2e-prepare.mjs` до `0044` перед pytest и повторно перед Playwright.

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

| Этап | Exit | Результат |
| --- | --- | --- |
| SQL-пробы `0027…0044` | 0 | все PASS: `0027` (assessment + review policy), `0028`, `0029`, `0030`, `0031`, `0032`, `0033`, `0034`, `0035`, `0036`, `0037`, `0040`, `0041`, `0042`, `0043`, `0044` |
| `uv run pytest` | 0 | **1157 passed, 1 warning** in 528.65s (0:08:48) — +8 к прежним 1149 |
| `pnpm vitest run` | 0 | **Test Files 18 passed (18), Tests 85 passed (85)** |
| `m3-e2e-prepare.mjs` перед E2E | 0 | `0044 (head)` |
| `pnpm playwright test` | **0** | **15 passed (1.9m)** — 0 failed, 0 did not run |
| **Итог `scripts/test.ps1 -DbTests -E2E`** | **0** | `All requested test suites passed.` |

### Playwright: 15/15 passed

| # | Спека : строка | Шаг | Время |
| --- | --- | --- | --- |
| 1 | `m1-runtime.spec.ts:138` | M1-07 runtime release gate | 14.0s |
| 2 | `m10-demo.spec.ts:363` | M10-08: client profile and log onboarding produce approved context and a masked structure | 4.6s |
| 3 | `m10-demo.spec.ts:472` | M10-08: authorized report generates a verified card with AQL; reviewer accepts | 3.7s |
| 4 | `m10-demo.spec.ts:619` | M10-08: next generation reuses accepted few-shot; reviewer rejects with a note | 2.5s |
| 5 | `m10-hunt-ui.spec.ts:220` | M10-07: hunt hypothesis card shows statement, Admiralty, verified quotes, ATT&CK, log source and AQL | 1.5s |
| 6 | `m10-hunt-ui.spec.ts:271` | M10-07: review queue accepts with note and asset linkage and rejects with a note | 3.0s |
| 7 | `m10-hunt-ui.spec.ts:339` | M10-07: hunt log onboarding redacts raw values before the DOM; EVENT NAME, proposal and inventory work | 3.0s |
| 8 | `m10-hunt-ui.spec.ts:429` | M10-07: customer profile edits sector, geo, technologies and website; reviewer approves | 2.7s |
| 9 | `m10-hunt-ui.spec.ts:490` | M10-07: 360px viewport has no horizontal scroll on the M10 sheets | 4.3s |
| 10 | `m2-customer-knowledge.spec.ts:224` | M2-07 customer knowledge runtime release gate | 18.6s |
| 11 | `m6-r4-commit-before-response.spec.ts:90` | profile approval is visible to the next GET under a slow commit | 745ms |
| 12 | `m7-feed-onboarding-agents.spec.ts:113` | M7-D: feed fetch, Admiralty proposal and human decision | 346ms |
| 13 | `m7-feed-onboarding-agents.spec.ts:258` | M7-D: raw log upload, field suggestion and human approval | 397ms |
| 14 | `m7-feed-onboarding-agents.spec.ts:364` | M7-D: agent version, human approval, budgeted mock run | 302ms |
| 15 | `m9-06-ui.spec.ts:55` | M9-06: Agents and Sessions sheets work; the raw key never appears | 3.7s |

**Примечание о первом запуске (внешняя коллизия, не дефект):** первый прогон гейта на `995112f` дал exit 1 только на Playwright (`2 failed, 11 passed, 2 did not run`): одновременно в worktree H-02 (`cf5768c2-…/cyberjab-m11-02`) шёл свой E2E (`test-results/2026-12-23T18-03-07-684Z`, 18:03:07–18:04:59Z), и оба запуска используют `127.0.0.1:8000` / `5173`. Ошибки первого запуска (`m1-runtime`: пустой seeded scope `[]`; `m10-demo`: диалог сохранения профиля не закрылся + 2 console/network message) вызваны подменой/остановкой серверов соседним прогоном. Чистый повторный прогон после освобождения портов — **exit 0, 15/15 passed** (таблица выше).

---

## 3. Независимые пробы rework (P1-1…P1-3, P2-1…P2-4)

Пробник Verifier `probe_p3_rework.py` (вне репозитория, собственные векторы): запуск против `cyberjab_m5b_test` @ `0044` после гейта → **exit 0, SUMMARY passed=7 failed=0**.

| Проба | Итог | Фактические результаты |
| --- | --- | --- |
| P1-1 линейность `_EMAIL`/`_DOMAIN_FREE` | **PASS** | HUNT-профиль: dotted 120K с обеих сторон + email (240 030 симв.) — **0.433 c**; dotted 240K (480 030) — **0.855 c**, отношение 240K/120K = **1.97** (<8); hyphen 144K с обеих сторон (288 030) — **0.316 c**; dotted 1 MiB + email (1 048 605) — **1.894 c**; длинный домен 120K — **0.146 c**. Email-канарейка замаскирован во всех случаях; квадратичного/катастрофического backtracking нет. |
| P1-2 sshd-имена и KV-структура | **PASS** | Точные совпадения: `Failed password for alice from <ip> port 2222 ssh2` → `for *** from *** port 2222 ssh2`; `for invalid user admin from <ip> port 22 ssh2` → `for invalid user *** from *** port 22 ssh2`; `login for admin/tom/user1` → `login for ***`; `eventName=User Login srcuser=alice action=success` → `eventName=event-1 srcuser=*** action=success`; `Failed login srcuser=alice action=success` → `Failed login srcuser=*** action=success`. Утечек `alice/admin/tom/user1` — 0; маркеров `***=***` — 0; `port ... ssh2` сохранён. |
| P1-3 IPv4-embedded IPv6 | **PASS** | 10 форм дали ровно `ip=*** port=22` (полная замена, без остатков октетов): `::ffff:192.0.2.128`, `64:ff9b::192.0.2.33`, `2001:db8::192.0.2.33`, `0:0:0:0:0:ffff:192.0.2.128`, `::192.0.2.33` + 5 независимых вариантов. 3 обычных IPv6 также `***`; `std::vector std::map<int> std::regex` не тронуты. |
| P2-1 расширенные username-ключи | **PASS** | 10 ключей (`src_user`, `dst_user`, `sourceuser`, `destinationuser`, `userid`, `user_name`, `login`, `source_user`, `destination_user`, `username`): значения замаскированы, ключи и `=***` сохранены, `action=success` не тронут; `log_onboarding._is_hunt_pii` = `True` для всех 10, для `action` = `False`. |
| P2-2 формы `EVENT NAME` | **PASS** | 8 форм: quoted-key KV (`"EVENT NAME"="event-1" srcuser=***`), colon (`eventName: event-1 srcuser: *** action: success`), unquoted multi-word (`eventName=event-1 srcuser=*** action=success`), single-quoted (`eventName='event-1' user=***`), одно значение в двух формах → один `event-1`, уже нормализованный `event-1` не перенумерован, JSON (`"eventName": "event-1"`, `"srcuser": "***"`), CSV (столбец `eventName`: `Account Lockout`→`event-1`, `Brute Force Attempt`→`event-2`; сырых имён нет). CSV-столбцы username не маскируются — заявлено как best-effort ограничение в `M11-P3-rework.md`. |
| P2-3 anti-over-redaction | **PASS** | `report.pdf for authentication std::vector std::map<int> README.md notes.txt` — без изменений; также по отдельности `for authorization`, `README.md`, `notes.txt` не тронуты; при этом `user=alice` → `user=***`, `srcip=203.0.113.10` → `srcip=***`. |
| P2-4 `lock_timeout` + 409 на 55P03 | **PASS** | `_GENERATION_LOCK_TIMEOUT == "65s"`; после `_lock_generation` в транзакции `current_setting('lock_timeout')::interval = interval '65 seconds'` → `True`. Реальная блокировка advisory-lock: waiter с укороченным в процессе таймаутом 120ms получил SQLSTATE `55P03` → **`ConflictError`, status 409** за **0.275 c** (таймаут сработал, вечного ожидания нет). |

---

## 4. Регресс прошлых runtime-проб P3-01…P3-06 (включая P3-5)

Пробник Verifier `probe_p3.py` (обновлён проверкой P3-5) против `cyberjab_m5b_test` @ `0044` после гейта → **exit 0, SUMMARY passed=6 failed=0** (собственный synthetic tenant, реальный FastAPI + PostgreSQL + spy-транспорт; для P3-05 живой `uvicorn` + `httpx`).

| Проба | Итог | Ключевые факты на `995112f` |
| --- | --- | --- |
| P3-01 | **PASS** | 5 подделок цитаты (выдуманная, регистр, паддинг, чужие revisionId/digest) → `ValidationError`, 0 строк; легальная цитата → 1 гипотеза + 1 `verified=true` + 1 в tenant-проекции. SQL-спека в `M11-P3.md`; definer `0044` без substring-guard — ограничение, DB-часть в H-02/`0045`. |
| P3-02 | **PASS** | `eventNames == ["event-1","event-2"]`, `examples == ["***"]`; 0 canary hits на 11 целях (response DTO upload/confirm/propose/decision/GET, `structure_port_payload`, `uploaded_files.payload`, `audit_events.payload`, `field_suggestions.suggestion`, `chat_messages`, `chat_threads`); M7-B legacy-флаги все `False` (дефолтная редакция оставляет все канарейки), HUNT-флаги все `True`. |
| P3-03 | **PASS** | Sigma/Splunk 500 вложений и 600 OR, AQL 500 NOT/`(`/600 OR → `FAIL` с `LIMIT` (≤0.011 c); валидные depth 12/24 → `PASS`; HTTP глубокие Sigma и Splunk → **422**, `spy.attempts == 0`, 0 карточек. |
| P3-04 | **PASS** | `LLM_MAPPING_ENABLED_IN_HTTP is False`; неоднозначный Sigma → 422, `spy.attempts == 0`, `spy.resolves == 0`, 0 карточек; позитивный HTTP — ровно 4 ключа `CLOUD_REQUEST_KEYS`, `detect_forbidden == {}`; pure-путь в `socket_guard()` — 0 сокетов, 1 облачный вызов, mapping только `DETERMINISTIC`. |
| P3-05 | **PASS** | Живой `uvicorn`, два параллельных HTTP POST (перекрывались) → **201 + 200**, один `id`, `spy.attempts == 1`, 1 карточка/1 evidence, 4 ключа egress; повтор → 200, attempts=1. **P3-5:** при существующем id, но `review_store.get → None` (monkeypatch) → HTTP **409**, `spy.attempts` остался **1**, число карточек осталось **1** (регенерации нет). |
| P3-06 | **PASS** | неизвестное/чужое определение → 404; unapproved/wrong-role/disabled → 403; счётчики чтения отчёта/профиля/gate/few-shot/save = 0, `spy.attempts == 0`, 0 карточек; approved-без-toggle: UI `enabled=true`, генерация **201**; toggle off → **403**, `spy.attempts` без изменений, карточка одна. |

---

## 5. Инварианты и статические проверки (на `995112f`)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| I1 | `git diff --exit-code b52a1cc..995112f -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы, OpenAPI и UI-src без diff |
| I2 | `git diff --stat b52a1cc..995112f -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |
| I3 | `git diff --name-only 0a859c6..995112f -- backend/alembic backend/tests/sql` | 0 | пусто: миграции и SQL-пробы не менялись, `0045` в ветке отсутствует |
| I4 | `backend\.venv\Scripts\ruff.exe check .` | **0** | `All checks passed!` |
| I5 | `backend\.venv\Scripts\mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| I6 | `backend\.venv\Scripts\lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| I7 | `DENYLIST_TERMS=<3 синтетических placeholder-терма> node scripts/denylist-scan.mjs --require-all contracts backend/app apps/analyst-web/src scripts` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 251 text file(s).` Приватный `.denylist-terms` в worktree отсутствует — проверены 3 синтетических терма. |
| I8 | `rg -n -i 'qradar.*(post|execute|fetch)' backend/app/modules/hunting` | **1** | 0 совпадений |

---

## 6. Границы проверки и открытые пункты

- **Живой P-4 не проверялся:** реальные QRadar-логи, Threadlinqs MCP, облачная LLM, Vault и утверждённые PII-правила владельца не использовались; egress проверен in-memory spy-транспортом и `socket_guard` (0 сокетов на pure-пути).
- **SQL-часть P3-01 по плану в H-02/`0045`:** definer `hunting.insert_hunt_hypothesis_evidence` в `0044` всё ещё без substring-guard; активна Python-защита в `SqlHuntCardStore.save`. Не дефект P-3; закрывается H-02.
- **P3-6 (advisory, не блокер):** внутренний usecase `agents/hypothesis_bridge.py` по-прежнему вызывает `generate_hunt_card` без `require_passing_aql=True`; HTTP-путь передаёт `True`. Зафиксировано в `M11-P3-rework.md §1`; в этом rework файл не менялся.
- **CSV-редакция `EVENT NAME`** — best-effort по заголовку; CSV-столбцы username/IP не маскируются (не заявлялось как исправление).
- **Remote CI не запускался** (push/merge не выполнялись); приватный denylist-скан не проверялся.
- **Первый прогон гейта** был искажён внешней коллизией портов с E2E H-02 (см. §2); чистый повторный прогон — exit 0.

**`main` не тронут:** `main = origin/main = b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; push/merge/deploy не выполнялись; коммит Verifier — только этот docs-файл в `m11-p3-m10-mediums`.
