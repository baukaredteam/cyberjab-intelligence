# M11 H-02 — двухосевое ревью (Axis 1: Correctness & Architecture + Axis 2: Security & Performance) и /interrogate

- **Вердикт: PASS** — **P0 = 0, P1 = 0**; P2 = 3 (advisory, не блокируют), P3 = 4.
- **Ветка / HEAD:** `m11-02-0045` @ `04e193264b97b7a55b39abd1c0eb723adc72f28e` (`7167334` feat → `549a5c3` evidence → `a314632` CLEAN → `04e1932` verify).
- **База:** `main` @ `b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронут; push/merge/deploy не выполнялись.
- **Дифф к ревью:** `git diff b52a1cc..04e1932` — 47 файлов, +4230/−109 (8 новых: `0045_harness_schema.py`, `test_0045_harness_schema.py`, 3 SQL-пробы, 3 evidence-дока; 39 изменённых).
- **БД:** disposable `cyberjab_test` @ `0045 (head)`, локальный PostgreSQL; после всех проб — 0 строк в `harness.*`, 0 синтетических фикстур, все пользовательские триггеры `tgenabled='O'`.
- **Дата:** 2026-12-23. Код H-02 не правился; создан только этот файл.

## 1. Итог по осям

| Ось | Область | Итог |
| --- | --- | --- |
| Axis 1 — Correctness & Architecture | 4 таблицы `harness` (без `execution_approvals`), PK/UNIQUE/композитные FK, CHECK-и, индексы, 6 проекций, 8 записей/CAS, 2 guard-функции, 4 триггера, downgrade guard + восстановление 0044, P3-01 substring-check, 2 UNIQUE на `customers.*_revisions`, `APPLICATION_SCHEMAS` (19), head-pins 0044→0045 | Соответствует H-01 §2–§8 и тикету H-02. Блокеров нет |
| Axis 2 — Security & Performance | RLS ENABLE+FORCE, 0 прямых грантов `cyberjab_app`, пересечение `p_customer_ids` ∩ `app.current_customer_ids()`, `search_path=pg_catalog` у всех definer/guard, tenant guard NULL/пустой массив/чужой тенант, self-review 42501 (вкл. `created_by NULL`), CAS-флаги не обходимы клиентом, инъекций нет, блокировки/дедлоки, индексы | Обходов не найдено. 3 P2 и 4 P3 — ниже |

## 2. Findings

Формат: `file:line` — сценарий — конкретный фикс. Все найденные пункты P2/P3 — **не блокеры** по контракту (блокируют только P0/P1); P2 закрывают в H-03/H-04 (app-layer) или отдельным микро-фиксом 0045 до старта H-03 — на усмотрение CoS.

### P2-1. `harness.append_artifact` принимает `report_revision_id` чужого отчёта с тем же `content_digest`
- **Где:** `backend/alembic/versions/0045_harness_schema.py:695-704` (проверка `authorized_latest_report`), FK `:1425-1432`.
- **Сценарий (воспроизведён):** тенант A привязал артефакт к `(report_id=A, report_revision_id=REV_B2, report_digest='a'*64)`, где `REV_B2` — ревизия отчёта B (другой тенант/отчёт) с тем же digest. Композитный FK `(report_revision_id, report_digest) → (id, content_digest)` проходит; проверка смотрит только `r.report_id = p_report_id AND r.content_digest = p_report_digest` и игнорирует возвращаемый `r.report_revision_id`. Утечки контента нет (одинаковый digest ⇒ одинаковое содержимое, чтение ревизий и так за `authorized_latest_report`), но pin может указывать на строку чужого отчёта — это ломает инвариант «ссылки на ревизии одного тенанта/отчёта» (тикет §0 п.5, H-01 §6).
- **Фикс:** в `append_artifact` добавить `AND r.report_revision_id = p_report_revision_id` в `WHERE` (`authorized_latest_report` возвращает колонку `report_revision_id`, 0042 `RETURNS`). Опционально — композитный FK `(report_id, report_revision_id, report_digest)` при добавлении UNIQUE на `report_revisions`.

### P2-2. `harness.append_gate_result`: `REQUEST_CHANGES` принимается после финального `ACCEPT`/`REJECT` (и повторяется)
- **Где:** `backend/alembic/versions/0045_harness_schema.py:835-844`.
- **Сценарий (воспроизведён):** после `H1 ACCEPT` по `(artifact, H1)` второй вызов с `H1 REQUEST_CHANGES` принимается; ещё один `REQUEST_CHANGES` тоже. Проверка «a final human decision already exists» выполняется только внутри `IF p_outcome IN ('ACCEPT','REJECT')`, а partial unique `uq_harness_human_final_decision` покрывает только `ACCEPT/REJECT`. В `gate_results`/аудите появляется противоречивая пара ACCEPT + REQUEST_CHANGES на один `(artifact.id, digest)` — против тикета §0 п.4 «одно решение на (artifact.id, digest)».
- **Фикс:** если для `(customer_id, artifact_id, gate)` уже есть `ACCEPT`/`REJECT`, отклонять любую новую H-строку (`serialization_failure`), т.е. вынести `EXISTS`-проверку из условия `p_outcome IN (...)`. (H-03 дополнительно обязан проверять это до вызова.)

### P2-3. Терминальный run принимает новые `run_events` и `gate_results`
- **Где:** `append_run_event` `:593-597` (только `next_run_event_seq`, без чтения статуса); `append_gate_result` `:772-780` (блокировка run без проверки статуса).
- **Сценарий (воспроизведён):** после `cancel_run` (`CANCELLED/DONE`) `append_run_event(... 'KILLED')` и `append_gate_result(G5 PASS)` выполняются успешно; `append_artifact` при этом корректно отказывает (`:672-675`). Терминальный run может обрасти новыми «решениями» гейтов и событиями после отмены/`COMPLETED`/`NO_GO`; инвариант §5.1 «терминальные, переходов нет» держится только на app-layer.
- **Фикс:** в `append_gate_result` и `append_run_event` читать `r.status` под `FOR UPDATE` и отклонять `COMPLETED/CANCELLED/FAILED/NO_GO` (`check_violation`); для аварийного `KILLED`/`RUN_FINISHED` ввести явный белый список, если он нужен после отмены.

### P3-1. DB не проверяет роль `REVIEWER` и соответствие `gate ↔ artifact_type/stage`
- **Где:** `:799-831` — для H1/H2/H3 проверяются `decided_by = current_user_id()`, `decided_by <> created_by`, digest/revision; роль пользователя и тип артефакта не проверяются (H1 можно поставить на `RUN_CONTEXT` и т.п.).
- **Фикс/решение:** H-03 обязателен к проверке RBAC `REVIEWER` в `policy_gate`/сервисе до вызова; при желании — CHECK/таблица соответствия `gate → artifact_type` в 0046. Зафиксировать, что DB-гард — tenant/self-review/CAS, не RBAC.

### P3-2. `append_artifact` не проверяет `FORBIDDEN_KEYS` в `body`; `runs.trigger_ref` не проверяет значения разрешённых ключей
- **Где:** `:162-174`, `:629-737`.
- **Сценарий:** в `body` артефакта можно передать ключ `token`/`secret` (CHECK только тип/размер); в `trigger_ref` разрешённые ключи могут содержать произвольный текст до 4096 байт. Контракты Pydantic (`extra="forbid"`, frozen) — в H-03; DB-гард на `payload`/`details` при этом работает (проверено).
- **Фикс:** H-03 `canonical_body`/валидаторы до `append_artifact`; при желании — повторное использование `_forbidden_keys_sql` для `trigger_ref` в `create_run`.

### P3-3. `create_run` при конфликте idempotency под не-READ COMMITTED возвращает `NULL run_id`
- **Где:** `:501-508`.
- **Сценарий:** в `REPEATABLE READ` после `ON CONFLICT DO NOTHING` последующий `SELECT` не видит строку конкурента и возвращает `(NULL, false)`. При дефолтном `READ COMMITTED` (проверено конкурентной пробой) возвращает существующий id и `created=false`.
- **Фикс:** зафиксировать в H-03 использование `READ COMMITTED`, либо при `v_id IS NULL` поднимать `serialization_failure` (retry-safe) вместо возврата `NULL`.

### P3-4. Производительность: порядок выдачи проекций и лишний уникальный индекс
- **Где:** `authorized_runs` `:241-254` (`ORDER BY created_at DESC, id`) против `ix_harness_runs_queue (customer_id, status, created_at DESC, id)` `:1592-1595` — при нескольких статусах/нескольких `customer_id` планировщик может сортировать; `authorized_gate_results` `:362-380` (`ORDER BY decided_at, id`) против `ix_harness_gates_run (..., gate, decided_at DESC)` `:1609-1612` — сортировка в пределах run. `authorized_run_events` использует `uq_harness_run_events_seq`/`ix_harness_run_events_timeline` — seq scan не нужен. `intelligence.uq_report_revisions_id_digest` `:1237-1243` — уникальность `id` уже покрыта PK, индекс нужен только как цель композитного FK `:1425-1432`; на append-only `report_revisions` это приемлемо (короткая блокировка при создании, один индекс на запись), downgrade снимает `:1668-1670`.
- **Оценка:** объёмы на run/тенант малы; P3. При росте — частичный индекс по активным статусам/`(customer_id, created_at DESC)` и `ORDER BY decided_at` без `gate` в индексе.

## 3. Что проверено (собственные прогоны Reviewer)

### 3.1. Статические инварианты
| Проверка | Результат |
| --- | --- |
| `git diff --exit-code b52a1cc..04e1932 -- 0043 0044 cloud_model_adapter.py vault_writer.py` | exit **0** (пусто) |
| `git diff --exit-code b52a1cc..04e1932 -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` | exit **0** (пусто) |
| Stale-pin скан (`HEAD_REVISION="0044"`, `EXPECTED_HEAD 0044`, `?? "0044"`, `_version(...)=="0044"`) по `backend/tests`, `scripts`, `.github/workflows` | exit **1**, 0 совпадений (остались только имена SQL-проб `0044_*`, комментарии и `down_revision == "0044"` в тесте 0045) |
| `git rev-parse HEAD` / `main` | `04e1932…` / `b52a1cc…` (main не тронут) |
| `uv run --directory backend ruff check .` | exit **0**, `All checks passed!` |

### 3.2. Независимый SQL-аудит метаданных (`cyberjab_migrator`, `cyberjab_test` @ 0045)
- 4 таблицы `harness.{runs,run_events,artifacts,gate_results}`: `relrowsecurity=t`, `relforcerowsecurity=t`, owner `cyberjab_migrator`; политики — ровно 4 (`*_migrator`, `FOR ALL TO cyberjab_migrator USING(true) WITH CHECK(true)`); `harness.execution_approvals` отсутствует (`to_regclass IS NULL`).
- ACL таблиц: `aclexplode(relacl)` — только `cyberjab_migrator`; `information_schema.column_privileges` для `cyberjab_app`/`PUBLIC` в схеме `harness` — **0 строк**. Важно: `pg_default_acl` для `cyberjab_migrator` по умолчанию даёт `cyberjab_app` `SELECT` на новые таблицы — `REVOKE ALL ... FROM cyberjab_app` в 0045 (`:1626-1627`) это перекрывает; подтверждено `has_table_privilege` = false по SELECT/INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER.
- Схема `harness`: `USAGE` у `cyberjab_app` = true, `CREATE` = false.
- 16 функций в `harness`: 14 — `prosecdef=t`, `proconfig={search_path=pg_catalog}`, owner `cyberjab_migrator`, `app_exec=t`, `public_exec=f`; 2 guard (`guard_run_mutation`, `guard_artifact_mutation`) — `prosecdef=f`, `search_path=pg_catalog`, `app_exec=f`, `public_exec=f`.
- Триггеры: 4, `tgenabled='O'`, `BEFORE UPDATE OR DELETE`, `app.forbid_mutation()` на `run_events`/`gate_results`.
- Ограничения: все 4 PK, `uq_harness_runs_idempotency (customer_id, idempotency_key)`, `uq_harness_runs_customer_id (customer_id, id)`, `uq_harness_run_events_seq (run_id, seq)`, `uq_harness_artifacts_idempotency (run_id, artifact_type, digest)`, `uq_harness_artifacts_customer_id`, `uq_harness_artifacts_run_id_id`, композитные FK с `customer_id` (run/parent/match/profile/inventory/artifact), `fk_harness_artifacts_revision (report_revision_id, report_digest)`; CHECK-и `budget`, `budget_spent`, `trigger_ref`, `payload`, `details`, `gate→outcome`, `human_decider`, `reason_code`, digest-форматы — на месте.
- Индексы: `ix_harness_runs_queue`, `ix_harness_artifacts_run`, `uq_harness_artifact_active_per_stage` (partial), `ix_harness_run_events_timeline`, `ix_harness_gates_run`, `uq_harness_human_final_decision` (partial); `uq_profile_revisions_customer_id`, `uq_inventory_revisions_customer_id`, `intelligence.uq_report_revisions_id_digest (id, content_digest)`.
- Ownership-аудит `cyberjab_app` по 19 схемам (relations + functions + schemas): **0 строк**.
- `pg_get_functiondef(hunting.insert_hunt_hypothesis_evidence)` содержит `btrim(p_quote)` + `position(p_quote IN rr.summary) > 0` при `verified=true`, тело 0044-части идентично.

### 3.3. Независимые функциональные пробы `cyberjab_app` (одна транзакция с `ROLLBACK`, своя UUID-семья `…1e0*`)
Скрипты Reviewer: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m11-h02-review\` (`seed_review.sql`, `probe_review.sql`, `concurrency_review.py`, `cleanup_*`). Итог: `ALL REVIEWER H-02 APP PROBES PASSED (rolled back)`, exit **0**.
- **Привилегии:** прямой `SELECT`/`INSERT`/`UPDATE`/`DELETE`/`TRUNCATE` по всем 4 таблицам, в т.ч. с выставленными `SET LOCAL app.harness_run_cas='true'` / `app.harness_artifact_cas='true'` → `42501`; `SET LOCAL ROLE cyberjab_migrator` → `42501`; guard-функции недоступны.
- **Tenant isolation:** все 6 проекций при `p_customer_ids` = `NULL`, `{}`, `[B]`, `[A,B]` и пустой/чужой `app.customer_ids` возвращают только строки пересечения (0 чужих); `authorized_run_events` упорядочены по `seq`. Все 8 писателей/CAS от tenant B на tenant A (с `p_customer_id=A` и `p_customer_id=B`) → `42501`; `NULL` customer → `42501`.
- **create_run/events:** идемпотентность по `(customer_id, idempotency_key)`; чужой `requested_by` → `42501`; пустой scope → `42501`; лишний/отрицательный/дробный budget, чужой `trigger_kind`, не-hex ключ, лишний ключ `trigger_ref` → `23514`; gap/не-USER актор → `23514`/`42501`; вложенный `Password` (case-insensitive) в массиве, не-объект, >8192 байт → `23514`; артефакт чужого run → `42501`; `next_run_event_seq(NULL/NULL customer)` → `42501`.
- **append_artifact:** идемпотентность по `(run_id, artifact_type, digest)`; второй активный PROPOSED того же типа → `23505`; child с `parent_artifact_id` принят; чужой `created_by` → `42501`; `created_by NULL` принят; частичные пины → `23514`; чужая ревизия/чужой report_id → `42501`; битый digest, body >262144, `schema_version=0`, плохой stage, отсутствующий/чужой parent → `23514`/`42501`.
- **append_gate_result:** G0 PASS + зеркало в `governance.audit_events`; чужой `decided_by` → `42501`; несовместимый outcome/плохой reason_code/запрещённый вложенный ключ/не-объект details → `23514`; self-review (автор = решающий) → `42501`; артефакт с `created_by NULL` → `42501` (fail-closed по H-01 §2.3); не-вызывающий decider → `42501`; отсутствует digest → `23514`; неверные digest/`expectedArtifactId`/`expectedRevisionId` → `40001`; повтор финального `REJECT` после `ACCEPT` → `40001`; H1 ACCEPT зеркалирован в аудит.
- **CAS/cancel:** stale/NULL revision → `40001`; `ACCEPTED→SUPERSEDED` без child → `23514`, с child → ok; `SUPERSEDED→ACCEPTED`, `REJECTED→ACCEPTED` → `23514`; backward stage, `WAITING_HUMAN→NO_GO`, `BOGUS` status, `NULL` stage → `23514` (или check); равная стадия и ветки `H1→S2…S4`, forward-jump допустимы; `cancel_run`: чужой/NULL canceller → `42501`, плохой reason → `23514`, повторный cancel → `23514`, `CANCELLED/DONE` + gapless `CANCELLED` event + аудит; `append_artifact` в отменённый run → `23514`.
- **P3-01 (as app):** поддельная, case-changed, с ведущим/хвостовым пробелом, пустая, пробельная, `NULL`, длиннее источника цитаты при `verified=true` → `23514`; `NULL`/чужая ревизия/чужая ревизия того же digest другого отчёта/чужой тенант → `42501`; `verified=false`/`NULL` с поддельной цитатой сохраняются, но в verified-проекцию не попадают; точная подстрока и фрагмент принимаются; tenant B видит 0 строк.

### 3.4. Конкурентные пробы (два соединения `cyberjab_app`, свои фикстуры, затем полная уборка)
- **Gapless seq:** пока tx1 держит незакоммиченный `append_run_event(seq=2)`, tx2 блокируется на `FOR UPDATE`; после `ROLLBACK` tx1 tx2 получает `seq=2`; события `[1,2]` без дыры, событие tx1 отсутствует.
- **Два финальных human-решения:** пока tx1 держит `H1 ACCEPT`, tx2 блокируется; после `COMMIT` tx1 tx2 получает `40001` «a final human decision already exists»; в `gate_results` ровно 1 финальное решение.
- **Дубль `create_run`:** tx2 блокируется на уникальном индексе; после `COMMIT` возвращает существующий `run_id`, `created=false`; в `runs` одна строка.
- **Уборка:** 0 строк в `harness.*`, 0 audit-строк/фикстур семьи `…1e0*`, все триггеры `O`, head `0045`, substring-check на месте, `assert_unprivileged_runtime_role` проходит.

### 3.5. Тесты/гейт
- `TEST_DATABASE_URL=…cyberjab_app@localhost/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=…cyberjab_migrator@…`; `uv run --directory backend pytest -q tests/test_0045_harness_schema.py` → **13 passed, 1 warning in 7.04s**, exit **0** (включая downgrade-guard: отказ без waiver → exit 1, `alembic_version` остаётся 0045, таблица жива; с `app.allow_m11_drop=true` → 0044, функции/таблицы/UNIQUE сняты, тело 0044 восстановлено; `upgrade head` → 0045).
- **Evidence Verifier** (`docs/evidence/M11-H-02-verify.md`): полный `scripts/test.ps1 -DbTests -E2E` на `cyberjab_test` @ 0045 → exit **0**, SQL-пробы 0027–0045 18/18 PASS, pytest `1149 passed`, vitest `85 passed`, Playwright `15 passed`, полный лог `…\Temp\2\opencode\m11-h02-gate.log`. Reviewer этот полный гейт **не перезапускал** (доверяет зафиксированному выводу Verifier и независимо подтвердил ключевую часть — 13/13 тестов 0045, SQL-пробы и статические инварианты).

## 4. /interrogate — что спрашивали и что сломается при 10x/мусоре
- **Пустой/NULL `p_customer_ids` или пустой `app.customer_ids`** → 0 строк (проверено), не «все строки».
- **Флаги `app.harness_run_cas`/`app.harness_artifact_cas` из клиентской сессии** → бесполезны: у `cyberjab_app` нет DML-привилегий на таблицы, `SET ROLE migrator` запрещён (проверено).
- **Гонка двух финальных решений / дубль create_run / seq** → сериализуются блокировкой строки run/уникальными индексами; дедлоков нет (все писатели берут run → artifact → advisory, `cas_artifact_status` — только artifact и не берёт run).
- **Мусорные значения** (`NULL`, `{}`, `[]`, >размера, вложенные секреты, не-hex digest, плохие enum) → отвергаются CHECK/`42501`/`23514`; функция `_forbidden_keys_sql` рекурсивна по конечному JSON, без динамического SQL.
- **10x нагрузка:** события одного run сериализуются на строке run (необходимое условие gapless `seq`); между run'ами конкуренции нет. Проекции читают по индексам; возможная сортировка малых выборок — P3-4.
- **Откат:** downgrade guard — первый statement; без waiver при непустых `harness.*` падает до любого DDL; с waiver снимает только объекты 0045 и восстанавливает 0044; схема/функции/индексы пересоздаются повторным `upgrade head` (проверено pytest).
- **Остаточные допущения (не дефекты 0045):** RBAC `REVIEWER`, stage/type-привязка гейтов, `digest == sha256(canonical body)`, терминальность run и запрет секретов в `body` — на H-03/H-04 (см. P2-2, P2-3, P3-1, P3-2).

## 5. Что не проверялось
- Повторный полный `scripts/test.ps1 -DbTests -E2E` самим Reviewer (см. §3.5); remote CI, push, merge, deploy.
- Живые QRadar/Threadlinqs/LLM/Vault (P-4, вне scope H-02); стадии S0–S7 и app-layer H-03…H-09 ещё не существуют.
- Downgrade прогонялся только через `test_0045_harness_schema.py` и evidence Verifier; отдельный ручной `alembic downgrade 0044` Reviewer не запускал (не требуется: тот же код-путь и guard покрыт тестом).
