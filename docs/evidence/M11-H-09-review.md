# M11 H-09 — финальный проход Reviewer (двухосевой + `/interrogate`)

- **ВЕРДИКТ: PASS** — **P0 = 0, P1 = 0, P2 = 0, P3 = 4 advisory** (все новые, только по H-09 probes/evidence; перенесённые P2/P3 из H-01…H-08 остаются advisory, см. §5).
- **Финальный вердикт по M11:** `m11-integration` @ `64e52f6` (с H-09 сверху: `8786e8f`, дельта — только 2 probe-файла и этот evidence) **готов к merge в `main` по письменному GO владельца**. `main = b52a1cc`, `m11-integration = 64e52f6` не тронуты; push/merge/deploy не выполнялись.
- **Ветка / tip:** `m11-09-verify` @ `8786e8f9e9facefa3edab3e39554c681ea78ba71` (`docs(M11-H-09): add final runtime evidence`); после этого коммита — только docs-коммит с этим файлом.
- **База:** `m11-integration @ 64e52f6fb36945dd8db68634f4cc38ab0b7ba8d8` (H-08); `main @ b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-09`.
- **Дата:** 2026-12-24.
- **Собственные артефакты Reviewer:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\h09-review-pytest.log`, `h09-review-pw.log`, `h09-review-pw-artifacts\m11-runtime-probe.json`.
- **Код не правился.** В ветку добавлен только этот evidence-файл docs-коммитом поверх `8786e8f`; дерево чистое.

---

## 1. Дельта и заморозка

| Проверка | Результат |
| --- | --- |
| `git diff --stat 64e52f6..8786e8f` | ровно 3 файла, +2418: `backend/tests/test_m11_runtime_probes.py` (+1645), `apps/analyst-web/e2e/m11-runtime.probe.spec.ts` (+603), `docs/evidence/M11-runtime.md` (+170) |
| Коммиты | `ada141c` — только 2 probe-файла (2248 insertions); `8786e8f` — только `docs/evidence/M11-runtime.md` (170 insertions) |
| `git diff --exit-code 64e52f6..8786e8f -- backend/app backend/alembic backend/tests/sql contracts apps/analyst-web/src` | **exit 0** (продуктовый код, миграции, SQL-сиды, контракты, UI-исходники не менялись) |
| `git diff --check 64e52f6..8786e8f` | **exit 0** (пусто) |
| Head-pin guard-тесты `test_0043/0044/0045/0046 -k head_pin` | **7 passed, 35 deselected** (литералы версий в probe вынесены в `REV_0043/0044/0045`; активный `0045`-пин не появился) |
| Артефакты Verifier (`…\opencode\h09-evidence\`) | Сверены: `gate.exit=0`; `gate.log` — `1332 passed, 1 warning in 648.36s`, SQL `0027–0046` 19/19 PASS, vitest 20/97, Playwright `19 passed (2.9m)`, `[GATE] EXIT=0 ELAPSED_SEC=877.2`; `summary.json` — `commit_sha=ada141c…`, `branch=m11-09-verify`, `working_tree_dirty=false`, `verdict=PASS`, `steps=86`, `gate_failures=[]`, `unexpected_errors=[]`, console errors 0, network `428/2 failed(ожидаемые abort restart)/0 4xx/0 5xx`; `m11-runtime-probe.json` — `verdict=PASS`, 11 шагов, `issues=[]`, SQL `[1,0,0,0,1]`, 360/360/360 |
| SHA-256 контрактов | `generated.ts = 6591E0CB…72ED310A` (совпал); `openapi.json`: рабочий LF `93D4E0F7…` / post-export CRLF `2D360B0D…085BC12` — совпал с заявленным в H-08/H-09 (git нормализует в LF), `git diff` контрактов пуст |
| RED-логи (`…\opencode\h09-red-0-base.log`, `h09-red-1..6-*.log`) и GREEN-логи (`h09-probes-green5.log`, `h09-pw-probe2.log`, `h09-artifacts\probe2\m11-runtime-probe.json`) | Существуют; симптомы совпадают с таблицей §3 `M11-runtime.md`: RED-0 `ModuleNotFoundError: No module named 'app.modules.harness'` (collection error); RED-1 `assert 200 == 404` (tenant guard снят); RED-2 нет `HARNESS_SELF_REVIEW_DENIED`; RED-3 `Extra items in the left set` (`notes`); RED-4 `'BENIGN' == 'UNDETERMINED'`; RED-5 `assert False is True` (`memoryDeferred`); RED-6 `returncode=0` у downgrade без waiver |

---

## 2. Двухосевая проверка (независимые прогоны Reviewer)

| Ось | Проверено | Итог |
| --- | --- | --- |
| Axis 1 — Correctness & Architecture | Probes реалистичны, не тавтологии: реальный FastAPI `TestClient` (dev identity `X-Dev-User`) + реальный PostgreSQL `cyberjab_test @ 0046` (`seeded`: `_cleanup_roleless` → `_cleanup_extras` → `_reset` → `_seed` → `_seed_roleless`, teardown зеркальный + dispose engine); проверяют инварианты, а не пересказ кода (см. §3). Прогон Reviewer: `pytest -q tests/test_m11_runtime_probes.py` → **23 passed, 1 warning in 46.05s, exit 0**. Playwright Reviewer: `playwright test e2e/m11-runtime.probe.spec.ts` → **2 passed (25.5s), exit 0**, артефакт: `verdict=PASS`, 11 шагов, `issues=[]`, `h3_deferred=[1,0,0,0,1]`, `mobile_360=360/360/360`, `legacy_products_status=200`. Статика: `ruff check .` → `All checks passed!`; `mypy app` → `Success: no issues found in 193 source files`; `lint-imports` → `Contracts: 2 kept, 0 broken.` | **PASS** |
| Axis 2 — Security & Failure Modes | Tenant guard: 11 запросов ANALYST_B → 404 `NOT_FOUND`, 0 доменных записей, 11 denial-строк `HARNESS_ACCESS_DENIED/TENANT_SCOPE` (endpoint/method/correlation, `customer_id=NULL`, `attempted_customer_id=A`), roleless → 403 `ROLE_DENIED` (1 строка); RLS через `harness.authorized_*` A/A→1/N/M/K, B/B, B/A, A/B→0; аудит-зеркало RLS: role-denial виден только A, tenant-denial runtime не виден. Self-review H1/H2/H3 author и requester → 403 `FORBIDDEN` + `HARNESS_SELF_REVIEW_DENIED`, счётчики до=после, гипотезы `PROPOSED`, разрешённый REVIEWER_A → 200. Gate-skip 409 (`STAGE_ARTIFACT_MISSING`, `RUN_NOT_AT_H1/H2/H3`), replay create/advance без дублей и без роста счётчиков, тот же key с другим телом → 409 без записей. Egress: ровно 4 ключа (`organizationName, logSourceTypes, fieldNames, techniqueId`) в `CLOUD_REQUEST_KEYS` и каждом реально отправленном теле; 2 вызова = 2 `vault://` resolve (per-call), `Authorization=<MASKED>`, `detect_forbidden=={}`, нет `SYNTHETIC_REPORT_BODY_`; `socket_guard()` — 0 сокетов. Static-check pinned v1: PASS/PASS; после появления v2 — G4 FAIL `UNKNOWN_FIELD`/`STATIC_CHECK_FAILED`, `repairRound=1`, затем NO_GO/DONE, `[FAIL,FAIL]`, карточек/гипотез 0. Outcome: untriaged → `UNDETERMINED`/`INCONCLUSIVE`/escalate + `SUSPICIOUS_SECURITY_EVENT` первым; TP → `SUPPORTED`/escalate, S7 `sections[0].heading=ESCALATION`, G5 ESCALATE; explicit UNDETERMINED → escalate; safe cell → `REFUTED`/`COVERAGE_CONFIRMED`/G5 PASS; no coverage → `COVERAGE_UNCONFIRMED`/INCONCLUSIVE; incomplete stories → `INCOMPLETE_STORIES`; shortened window → `WINDOW_SHORTENED`. Memory/HUNT_REPORT: до H3 0/0/0/0; H3 ACCEPT без ревизии → `MEMORY_CANDIDATE_DEFERRED`, `memoryDeferred=true`, 0 memory, 1 DRAFT `HUNT_REPORT` (`hypothesis_id=NULL`, rev 1, `source_refs`), legacy `/products` 200/404/200/409/404; с promoted-ревизией → 2 записи `memory.records` (`OBSERVATION`+`DECISION`, `HYPOTHESIS`, `ACCEPTED`, retained 1826 дней, `scope_key=harness:<run>`); H3 REJECT → 0 записей, артефакт `REJECTED`. Downgrade guards: 0046→0045→0044→0043 без waiver отказ с текстом и сохранением версии; с `app.allow_*` → 0, колонки/схемы удалены, `upgrade head` → 0, 0046 | **PASS** |

---

## 3. Проверка достоверности probes (не тавтологии, нет ослабленных ассертов)

- **Tenant/RLS** (`test_m11_runtime_probes.py:368-525`): 11 разных HTTP-маршрутов + 11 denial-строк; проверяется и отсутствие записей (`_domain_counts` по 11 таблицам до/после), и payload аудита, и RLS четырёх definer-функций в 4 комбинациях, и видимость аудита через `apply_identity_scope`. Негативы не замоканы: реальный HTTP 404/403 и реальный SQL.
- **Self-review** (`:548-780`): 6 отдельных тестов (H1/H2/H3 × author/requester) с разными комбинациями создателя/запросившего/актора; каждый проверяет 403 `FORBIDDEN`, неизменность доменных счётчиков, отсутствие gate-строк, наличие аудита и успех для другого REVIEWER. H1 author дополнительно проверяет gate-skip 409.
- **Gate-skip/replay** (`:782-898`): create дважды → 201/200 один run и 1 строка; 409 на S0 без артефакта и на H1/H2/H3 не на своей стадии с разными reason; replay S0/S1 → те же artifact/gate/revision id, счётчики не растут; чужое тело под тем же ключом → 409 без записей; seq `run_events` строго уникальны.
- **Egress/socket** (`:929-1035`): `LLMSpy.post_json` (`tests/m8_llm_spy.py:121-140`) парсит и сохраняет **фактические** `body_bytes`, маскируя секретные заголовки; probe проверяет и `call.body` и `body_bytes`; `detect_forbidden` — 13 regex-детекторов (ipv4/6, email, domain, url, private_key, openai/github token, jwt, raw/report/generic canary). `socket_guard()` патчит `socket.socket.connect`, `socket.create_connection`, `socket.getaddrinfo` на `AssertionError`, т.е. любой реальный сокет уронил бы тест.
- **Static-check** (`:1038-1125`): PASS-путь и FAIL-путь с реальной мутацией инвентаря v2 между S2 и S3; проверяется, что sealed-драфт содержит `NewField`, но G4 судит по пиненной v1, и после второго FAIL run уходит в `NO_GO/DONE`.
- **Outcome/escalation** (`:1128-1335`): 7 сценариев (untriaged, TP, explicit UNDETERMINED, safe cell, no coverage, incomplete stories, shortened window); проверяются verdict, `escalate`, `typedOutcomes[0]`, `reasonCodes`, `gateResult.outcome`, а в TP-сценарии — реальный S7-артефакт с `ESCALATION` первой секцией.
- **Memory/HUNT_REPORT** (`:1337-1536`): до H3 — нули по products/memory/deliveries/exports; deferred-путь, promoted-путь (2 записи, retention 1826, scope_key, reviewer feedback) и REJECT-путь; legacy-маршруты проверяются реальными HTTP-кодами и телами; H3 REJECT дополнительно проверяет статус артефакта `REJECTED`.
- **Downgrade guards** (`:1539-1645`, helper `_alembic` `:333-347`): реальные `uv run alembic downgrade/upgrade` под `DATABASE_URL_MIGRATOR`; проверяются returncode, текст guard-сообщения, сохранение версии при отказе, удаление колонки/схемы после waiver и восстановление на `0046` в `finally`.
- **Playwright probe** (`m11-runtime.probe.spec.ts:351-603`): живой backend+vite через `startAll()`, синтетические canary PII/секрет в теле отчёта; `watchPage` ловит console.error/pageerror/requestfailed по `/api/` и любой `/api/`-ответ ≥400; проверяются термины, отсутствие `Run in QRadar`/canary/`vault://`/`SYNTHETIC_RAW_LOG_` в `innerHTML` и значениях `input/textarea`, 360px (`scrollWidth ≤ clientWidth+1`), путь G0–G4→H1, H1/H2/H3, S7 DRAFT/disclaimer/artifactRefs/2 кандидата, deferred H3 и SQL `[1,0,0,0,1]`, legacy `/products` 200.
- **Fault-injection RED**: 6 мутаций (`h09-red-1..6`) каждая роняет целевой probe (exit 1), RED-0 на `main` — ошибка collection; это доказывает, что ассерты не пустые и ловят регресс инвариантов.

---

## 4. Новые advisory P3 (не блокируют)

- **P3-1 (test robustness / isolation):** `test_probe_downgrade_guards_0046_0045_0044` (`backend/tests/test_m11_runtime_probes.py:1539-1645`, `_alembic` `:333-347`) выполняет реальные schema-downgrade/upgrade на общей `cyberjab_test` через 7 подпроцессов `uv run alembic` (нужен `uv` в PATH, ~20 с). При жёстком kill/таймауте или параллельном запуске (xdist) БД может остаться ниже `0046`. Сейчас безопасно: `finally` восстанавливает `head`, гейт пересобирает БД перед pytest и перед Playwright. Фикс: маркер/skip по env или отдельная БД/схема для downgrade-теста.
- **P3-2 (точность evidence):** `docs/evidence/M11-runtime.md:78-79` (матрица §0 п.8–9) приписывает probes проверку «`analysis.*` не создаётся» и «`hunt_hypotheses` статус не мутируется при outcome/H3». Новые probes это напрямую не ассертят (статус гипотез проверяется в self-review и static-check NoGO); по существу инварианты покрыты прежними гейт-тестами (`backend/tests/test_m11_outcome.py:820-873` — `before_hypotheses`/`after_outcome`). Фикс: в матрице сослаться на конкретные гейт-тесты, а не на probes. Advisory по документации.
- **P3-3 (test data hygiene):** Playwright probe (`apps/analyst-web/e2e/m11-runtime.probe.spec.ts:142-307`, `:311-331`) сидит синтетические строки (profile/inventory/report/feed/match) и run без teardown; чистота держится на пересборке disposable-БД (`scripts/m3-e2e-prepare.mjs`). Повторные standalone-прогоны накапливают строки (без коллизий — случайный `runTag`). Advisory.
- **P3-4 (traceability):** в `docs/evidence/M11-runtime.md:11` RED/GREEN-логи перечислены без префикса и лежат в `…\opencode\` (рядом с `h09-artifacts\`), а не внутри `…\h09-evidence\`; у первого запуска гейта (exit 1 из-за литералов версий, §1 «Итерация гейта») лог не сохранён — `gate.log` перезаписан финальным зелёным прогоном. Фикс: указать полные пути и сохранять лог неудачного прогона. Advisory.

---

## 5. Отложенные P2/P3 из H-01…H-08 и P-4 (`M11-runtime.md` §6–7)

- **Не блокируют PASS.** Это производительность/латентность (H-04 P2-1 N+1-скан S2, P2-3 report-lock на S2; H-02 P3-3/P3-4/P3-5), защита-в-глубину на уровне БД при живом app-слое и definer-гвардах (H-02 P3-1/P3-2), UX-тексты/полнота OpenAPI/тестовая гигиена (H-05 P3-1…P3-4, H-06 P2-1/P2-2/P3-1…P3-5, H-08 P3-2…P3-10). Ни один не нарушает инварианты Rules §0 п.1–14; H-09 probes подтверждают инварианты на runtime; ранее закрытые P2 (H-03 → H-04, H-04 P2-2 → H-05, H-07 P3-5/P3-6 → H-08, H-08 P2-1…P2-4 → rework2) не воспроизведены (frozen diff 0).
- **P-4 BLOCKED — честно и не блокер:** живые QRadar-лог/Threadlinqs/LLM-ключ/Vault/PII-правила, remote CI и боевой `DENYLIST_TERMS` не использовались; все canary/фикстуры/модель синтетические (stub/spy/`socket_guard`), локальный denylist проверен 5 синтетическими терминами (0 hits на 456 файлах). Это ограничение среды, а не дефект кода; M9/M10 принимались с той же оговоркой.

---

## 6. `/interrogate` — предположения и отказы

1. **Что если снять ключевой guard?** Все 6 мутаций (tenant, self-review audit, egress allowlist, untriaged outcome, deferred memory, downgrade waiver) дали exit 1 на целевом probe; RED-0 на `main` падает уже на collection из-за отсутствующего `app.modules.harness`. Ложно-зелёных мест не найдено.
2. **Что если replay с другим телом/повтор после отказа?** Тот же `idempotencyKey` с изменённым scope → 409, счётчики не растут; повтор create → 200 тот же run; seq `run_events` без дублей.
3. **Видит ли egress-spy настоящие байты, а не константу?** Да: `LLMSpy.post_json` сохраняет реальные `body`/`body_bytes`, заголовки маскируются до записи; проверяются 4 ключа и `canonical_body`, `detect_forbidden` по 13 паттернам, отсутствие `SYNTHETIC_REPORT_BODY_`, per-call `vault://` resolve (2/2), `budgetSpent.maxTokens=70`.
4. **Может ли downgrade-probe испортить БД?** Штатно нет: `finally` возвращает `upgrade head` → `0046`; после моих прогонов `EXPECTED_HEAD=0046 node scripts/m3-e2e-prepare.mjs` → exit 0 (`M3 test database prepared at head 0046`). Остаточный риск только при жёстком kill/параллели — P3-1.
5. **Что при 10x нагрузке или malformed input?** Валидация/лимиты/идемпотентность payload покрыты прежними H-02…H-06 гейт-тестами (1332 passed суммарно); H-09 — runtime-пробы инвариантов, не нагрузочный тест. Дельта H-09 не меняет продуктовый код (frozen diff 0), так что новых перф- или валидационных рисков не вносит; открытые перф-advisory H-04/H-02 остаются таковыми.
6. **Обратная совместимость?** Миграции/контракты/схема не менялись; OpenAPI diff `64e52f6 → 8786e8f` пуст (`added/removed/changed=[]`, `other_changed=[]`), `generated.ts` byte-stable; head-pin `0045` active=0; добавлены только тесты и evidence.
7. **Где наиболее вероятный false-green?** В UI-пробе canary-проверка ограничена DOM (`innerHTML` + значения полей), а не телами API-ответов; но egress-проба отдельно проверяет исходящие данные модели, а Playwright ловит только `≥400` и сетевые сбои. Для runtime-инвариантов покрытие достаточное; это отмечено как ограничение области, не дефект.

---

## 7. Итог

- **Вердикт H-09: PASS** — P0 = 0, P1 = 0, P2 = 0, P3 = 4 advisory (§4). Отложенные P2/P3 (§5) и P-4 (BLOCKED) не блокируют.
- **Финальный вердикт M11:** ветка `m11-09-verify` @ `8786e8f` (плюс этот docs-коммит) готова к merge в `main` после письменного GO владельца; `m11-integration` @ `64e52f6` не тронут, `main` @ `b52a1cc` не тронут; push/merge/deploy Reviewer не выполнял.
- **Не перезапускалось Reviewer'ом:** полный гейт `scripts/test.ps1 -DbTests -E2E` (проверены артефакты и логи Verifier: exit 0, 877.2 s), полный pytest 1332, remote CI, боевой denylist, живые SIEM/LLM/Vault/реальные данные.
- **Проверено Reviewer'ом независимо:** новые pytest-probes (23 passed), Playwright probe (2 passed), ruff, mypy (193 файла), lint-imports, 7 head-pin guard-тестов, frozen diff, `git diff --check`, SHA-256 контрактов, RED/GREEN-логи и `gate.log`/`summary.json`/`m11-runtime-probe.json`, пересборка чистой БД на `0046`.
