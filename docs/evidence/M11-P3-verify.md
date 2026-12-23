# M11 P-3 — независимая VERIFY (наследуемые Medium M10, P3-01…P3-06)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Проверяемая ветка / SHA:** `m11-p3-m10-mediums` @ `f44e22139f1da122dc597edc097dc64586d697e3` (CLEAN поверх `27b0f96`; база `m11-base-prep @ 0c60003`, head миграций `0044`).
- **Роль:** Verifier (независимо от Engineer; код не правился, изменён только этот evidence-документ).
- **ВЕРДИКТ: BLOCKED** — полный гейт `scripts/test.ps1 -DbTests -E2E` завершился **exit 1** на Playwright: 2 failed, 9 passed, 4 did not run. Backend/unit-гейты и все 6 runtime-проб P3-01…P3-06 — PASS; причина блокировки — устаревшие DOM-ожидания сырых `EVENT NAME` в двух E2E-спеках после P3-02 (детали и точные строки ниже).

---

## 1. Полный гейт (`scripts/test.ps1 -DbTests -E2E`)

### 1.1. Изоляция disposable-БД (важно)

Первый запуск гейта на общей `cyberjab_test` дал **exit 1**: `6 failed, 1138 passed, 7 errors` (`DeadlockDetected`, `UndefinedTable: relation "hunting.hunt_hypotheses" does not exist` в downgrade-гардах). Причина внешняя: в момент прогона в общей `cyberjab_test` уже стоял `alembic_version = 0045`, хотя в этой ветке миграции `0045` нет; в соседнем worktree (`cf5768c2-…/cyberjab-m11-02`, ветка `m11-02-0045`) параллельно шла работа H-02 и DDL менял ту же БД. Эти падения к P-3 не относятся.

Для чистого прогона поднята отдельная disposable-БД: leftover `cyberjab_m5b_test` (владелец `cyberjab_migrator`, 0 соединений) очищена от схем/`alembic_version`, заново применён baseline-грант сценарий `db/roles-and-databases.sql` (9 схем, default privileges, grants), затем гейт пересобрал её с нуля до `0044`.

### 1.2. Команда и результат (чистый прогон)

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

| Этап | Exit | Результат |
| --- | --- | --- |
| `m3-e2e-prepare.mjs` (EXPECTED_HEAD=0044) | 0 | `alembic current` → `0044 (head)` |
| SQL-пробы `0027…0044` | 0 | все PASS: `0027` (assessment + review policy), `0028`, `0029`, `0030`, `0031`, `0032`, `0033`, `0034`, `0035`, `0036`, `0037`, `0040`, `0041`, `0042`, `0043`, `0044` |
| `uv run pytest` | 0 | **1149 passed, 1 warning** in 581.17s (было 1136; +13 новых тестов P-3; DB-тесты выполнялись, не skipped) |
| `pnpm vitest run` | 0 | **Test Files 18 passed (18), Tests 85 passed (85)** |
| `m3-e2e-prepare.mjs` перед E2E | 0 | `0044 (head)` |
| `pnpm playwright test` | **1** | **2 failed, 9 passed, 4 did not run** (2.3m) |
| **Итог `scripts/test.ps1 -DbTests -E2E`** | **1** | `Playwright failed with exit code 1` |

---

## 2. Причина BLOCKED: устаревшие E2E-ожидания сырых `EVENT NAME` (P3-02)

P3-02 по контракту заменил сырые `EVENT NAME` в структуре на непрозрачные метки `event-1…N` (это подтверждено runtime-пробой P3-02 ниже: API/DTO возвращают `["event-1","event-2"]`, сырых значений нет ни в DTO, ни в payload, ни в порту, ни в аудите). Два Playwright-спека всё ещё ждут в DOM **сырые** имена:

| Спека : строка | Ожидание в тесте | Фактически в DOM | Комментарий |
| --- | --- | --- | --- |
| `apps/analyst-web/e2e/m10-demo.spec.ts:429` | `hunt-log-event-names` содержит `"Process Creation"` | `"event-1"` | В этом же спеке API-ожидание `uploadJson.eventNames == ["event-1"]` уже обновлено (коммит P3-02), а DOM-ассерт на строке 429 остался старым |
| `apps/analyst-web/e2e/m10-hunt-ui.spec.ts:356` | `hunt-log-event-names` содержит `"User Login"` | `"event-1event-2"` | Спек не менялся в ветке (`git diff 0c60003..f44e221 -- apps/analyst-web/e2e` затрагивает только `m10-demo.spec.ts`) |
| `apps/analyst-web/e2e/m10-hunt-ui.spec.ts:357` | `hunt-log-event-names` содержит `"Password Reset"` | `"event-1event-2"` | То же |

- В обоих файлах включён `test.describe.configure({ mode: "serial" })`, поэтому после первого падения в каждом файле 4 последующих теста не выполнялись: `m10-demo.spec.ts:471`, `m10-demo.spec.ts:618`, `m10-hunt-ui.spec.ts:426`, `m10-hunt-ui.spec.ts:487`. Итог: **2 failed, 9 passed, 4 did not run**.
- Это дефект **тестовых ожиданий**, не runtime-кода: 9 остальных Playwright-тестов прошли; `pytest` (1149) и `vitest` (85) зелёные; runtime-проба P3-02 подтверждает, что backend ведёт себя по контракту.
- **Что должен сделать Engineer (код Verifier не правил):** обновить DOM-ожидания в `m10-demo.spec.ts:429` (`event-1`, при необходимости убедиться в отсутствии сырого имени) и в `m10-hunt-ui.spec.ts:356-357` (`event-1` и `event-2`); проверить, что в этих спеках больше нет ассертов на сырые имена, и прогнать полный гейт заново на изолированной disposable-БД до `exit 0` (включая 4 ранее не выполненных теста).

---

## 3. Runtime/HTTP-пробы по P3-01…P3-06 (независимый пробник Verifier)

Пробник вне репозитория: `probe_p3.py` (в рабочей папке Verifier), запуск против `cyberjab_m5b_test` @ `0044` после гейта: `backend\.venv\Scripts\python.exe probe_p3.py probe_p3_results.json` → **exit 0, SUMMARY passed=6 failed=0**. Использованы собственные synthetic IDs/логи/отчёты (не данные тестов Engineer), реальное FastAPI-приложение (TestClient; для P3-05 — живой `uvicorn` + `httpx`), in-memory spy транспорта LLM, реальный PostgreSQL.

| # | Проба | Итог | Фактические результаты |
| --- | --- | --- | --- |
| P3-01 | M-1: проверка цитат (Python guard + SQL-спека) | **PASS** (с ограничением) | `verify_quote`: легальная цитата → `True`; изменённый регистр, хвостовой пробел, двойной ведущий пробел, `None`→`False`. `SqlHuntCardStore.save` с подделками: выдуманная цитата, изменённый регистр, паддинг, чужая `reportRevisionId`, чужой `reportDigest` → `ValidationError`, **0 строк** в `hunting.hunt_hypotheses` и `hunting.hunt_hypothesis_evidence` по каждому варианту. Легальная цитата: 1 гипотеза, 1 evidence `verified=true` с точной подстрокой, tenant-проекция `authorized_hunt_hypothesis_evidence` видит 1 строку. SQL-спека (`CREATE OR REPLACE FUNCTION hunting.insert_hunt_hypothesis_evidence` + `position(p_quote IN rr.summary) > 0`) присутствует в `docs/evidence/M11-P3.md`. **Ограничение:** `pg_get_functiondef` для definer в `0044` не содержит substring-guard; файлов `0045*` нет, `alembic_version=0044` — DB-часть по плану в H-02/0045. |
| P3-02 | M-3: редакция IPv6/free-text PII и сырых `EVENT NAME` | **PASS** | Загрузка синтетического лога с canary-маркерами (полный и сжатый IPv6, IPv4, free-text username, email, домен, два сырых `EVENT NAME`) через `POST …/hunting/log-onboarding/uploads` → 201; DTO `eventNames == ["event-1","event-2"]`, все `examples == ["***"]`, поля `CommandLine`/`Image` на месте. Сканирование **11 целей** — upload/confirm/propose/decision/GET responses, `structure_port_payload`, `onboarding.uploaded_files.payload`, `governance.audit_events.payload`, `onboarding.field_suggestions.suggestion`, `onboarding.chat_messages`, `onboarding.chat_threads` → **0 совпадений canary**. M7-B дефолты не изменились: `LEGACY_ONBOARDING_PROFILE` все флаги `False`, дефолтный `redact_text` оставляет все canary; `HUNT_ONBOARDING_PROFILE` все 5 флагов `True` (вкл. `mask_event_names`). |
| P3-03 | M-4: глубина Sigma/Splunk/AQL → FAIL/422, не 500/`RecursionError` | **PASS** | Pure: Sigma 500 `(`, 500 `not`, 600 `or` → `staticCheck=FAIL`, `query="SELECT * FROM events"`, `mapping=[]`, reason с `LIMIT`, `No query was executed`; ≤0.011 c. Splunk 500 `(`, 500 `NOT`, 600 `OR` → FAIL с `LIMIT`; ≤0.003 c. AQL static-check 500 `NOT`, 500 `(`, 600 `OR` → FAIL с `LIMIT`; ≤0.004 c. Валидные: Sigma/Splunk depth 12 → `PASS`; AQL depth 1/12/24 → `PASS`. HTTP `POST …/hunting/hypotheses/generate` для отчёта с глубоким Sigma и отдельно с глубоким Splunk → **422** (0.047 c / 0.040 c), не 500; `spy.attempts == 0`; 0 карточек в БД. |
| P3-04 | M-5: LLM-маппинг в HTTP явно отключён (вариант b) | **PASS** | `LLM_MAPPING_ENABLED_IN_HTTP is False`. Неоднозначное поле (`NewProcessName`) в pure-маппинге → `staticCheck=FAIL`, все записи `mapping` имеют `source="DETERMINISTIC"`, note содержит `deterministic fallback` и `No query was executed`; `allow_llm_mapping=True` → `CardRefused`. HTTP неоднозначный Sigma → **422**, `spy.attempts == 0`, `spy.resolves == 0`, 0 карточек. Позитивный HTTP-вызов: ровно **4 ключа** тела (`fieldNames`, `logSourceTypes`, `organizationName`, `techniqueId` == `CLOUD_REQUEST_KEYS`), `detect_forbidden == {}`, цитата отчёта в outbound не попадает. Pure-путь `generate_hunt_card(require_passing_aql=True)` внутри `socket_guard()` → **0 сокетов**, 1 облачный вызов, mapping только `DETERMINISTIC`. |
| P3-05 | M-7: гонка генерации карточки | **PASS** | Два параллельных реальных HTTP POST через живой `uvicorn` + `httpx` (отдельные клиенты, `Barrier(2)`, запросы перекрывались по времени в полёте) для одного `(customer, report, T1059.001)` с slow-spy (задержка 0.5 c) → статусы **201 + 200**, **один и тот же `id`**; `spy.attempts == 1`; тело вызова ровно `CLOUD_REQUEST_KEYS`; `detect_forbidden == {}`; в БД 1 карточка и 1 evidence; повторный последовательный POST → **200** тот же `id`, `spy.attempts` остался **1**. |
| P3-06 | P2: fail-closed гейт `enabled`/`APPROVED`/роль | **PASS** | Отказы до чтения отчёта/профиля и вызова модели (счётчики monkeypatch-обёрток на `read_authorized_report`, `profile_state`, `gate_report`, few-shot, `save` — **все 0**; запросы шли с несуществующими `reportId`/`uploadId`): неизвестное определение → **404**, чужое определение → **404**, не APPROVED → **403**, не та роль (`log_parser`/`read_raw_log`) → **403**, `enabled=false` → **403**; `spy.attempts == 0`, `spy.resolves == 0`, 0 карточек. UI-паритет: `GET …/agents/definitions/{id}/enabled` для approved-без-toggle → 200 `enabled=true`; POST генерации с этим определением → **201**, `spy.attempts == 1`; REVIEWER переключил `enabled=false` (200) → тот же запрос → **403**, `spy.attempts` остался **1**, в БД 1 карточка. |

---

## 4. Инварианты и статические проверки

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| I1 | `git diff --exit-code 0c60003..f44e221 -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py` | **0** | замороженные файлы без diff |
| I2 | `git diff --stat 0c60003..f44e221 -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01 — допустимо) |
| I3 | `git diff --exit-code 0c60003..f44e221 -- contracts apps/analyst-web/src` | **0** | OpenAPI и `generated.ts` без изменений |
| I4 | `git diff --name-only 0c60003..f44e221 -- backend/alembic backend/tests/sql` | 0 | пусто: миграции и SQL-пробы не менялись, `0045` отсутствует |
| I5 | `backend\.venv\Scripts\ruff.exe check .` | **0** | `All checks passed!` |
| I6 | `backend\.venv\Scripts\mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| I7 | `backend\.venv\Scripts\lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| I8 | `DENYLIST_TERMS=<3 синтетических placeholder-терма> node scripts/denylist-scan.mjs --require-all contracts backend/app apps/analyst-web/src scripts` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 251 text file(s).` Примечание: приватный `.denylist-terms` в worktree отсутствует, поэтому использованы 3 синтетических терма (как в M10); приватный denylist не проверялся. |
| I9 | `rg -n -i 'qradar.*(post|execute|fetch)' backend/app/modules/hunting` | **1** | 0 совпадений (нет SIEM-execute путей) |
| I10 | `rg -n 'SYNTHETIC_RAW_LOG_|IPv6_CANARY|EVENT_NAME_CANARY' docs/evidence/M10-log-redaction.md` | **1** | 0 совпадений canary-литералов в evidence |
| I11 | `git status --short` после проб | 0 | рабочее дерево чистое до добавления этого документа; `main` не тронут, push/merge/deploy не выполнялись |

---

## 5. Ограничения и что не проверялось

- **Живой P-4 не проверялся:** реальные QRadar-логи, Threadlinqs MCP, облачная LLM, Vault и утверждённые PII-правила владельца не использовались; egress проверен in-memory spy-транспортом и `socket_guard` (0 сокетов на pure-пути).
- **SQL-часть P3-01 в этой ветке отсутствует по плану:** definer `hunting.insert_hunt_hypothesis_evidence` в `0044` всё ещё не проверяет подстроку (`pg_get_functiondef` подтверждает отсутствие `position(`/`rr.summary`); защита сейчас — только Python-guard в `SqlHuntCardStore.save`. SQL-спека и набор проб переданы в H-02/`0045`; до включения `0045` DB-триггер не активен. Это известное ограничение, не дефект P-3.
- **Полный E2E-гейт не зелёный:** 2 failed + 4 did not run из-за устаревших DOM-ожиданий (см. §2); после их исправления требуется повторный полный прогон, включая 4 ранее не выполненных Playwright-теста.
- **Remote CI не запускался** (push не выполнялся); приватный denylist-скан не проверялся (в worktree нет приватного списка термов).
- **Первый прогон на общей `cyberjab_test`** был искажён параллельной работой H-02 (`alembic_version=0045` в той же БД); результаты того прогона (6 failed / 7 errors) не являются дефектами P-3 и в вердикте не учитываются. Чистый прогон выполнен на изолированной disposable-БД `cyberjab_m5b_test` (сброшена и пересобрана до `0044`).

---

## 6. Что вернуть Engineer и условие READY

1. Исправить DOM-ожидания в `apps/analyst-web/e2e/m10-demo.spec.ts:429` и `apps/analyst-web/e2e/m10-hunt-ui.spec.ts:356-357` на метки `event-1` / `event-2` (и проверить отсутствие других ожиданий сырых `EVENT NAME` в E2E-спеках).
2. Перезапустить `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` на изолированной disposable-БД (не на общей `cyberjab_test`, пока H-02 работает с `0045`) и получить **exit 0**: SQL 0027–0044 PASS, pytest ≥1149 passed, vitest 85, Playwright **15 passed**.
3. После этого Verifier повторяет гейт и выдаёт READY. До этого вердикт: **BLOCKED**.
