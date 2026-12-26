# M13 H-08 — независимое ревью (Reviewer, two-axis `/code-review` + `/interrogate`)

- **Вердикт: PASS** — P0 = 0, P1 = 0, **P2 = 0**, **P3 = 5** (advisory, merge не блокируют).
- **Проверенный кандидат:** `origin/m13-08-gate @ 65659a1e5ca2a389f95c1f70e731b901baa193b0` (`HEAD = origin/m13-08-gate` на момент ревью; worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-08` был чист).
- **База:** `6c02f84c51e0f48d61ab065de34a8e077a6beb4b` (`m13-integration`, merge H-07); `main = 1d10236b5d6b87bd3ee9b335e8733c4ed48c8a46` не тронут.
- **Дифф H-08 (`6c02f84..65659a1`):** ровно 6 новых файлов, `+2939/−0`: 3 функциональных (`m13-cti-loop.spec.ts` +1339, `fixtures/m13-hunt-report.sql` +302, `test_m13_contracts.py` +802; коммит `1169c0d`, дальше не менялись) и 3 docs-only (`M13-gate.md` +268, `M13-gate-clean.md` +59, `M13-gate-verify.md` +169; `d37d886`, `0cd70ac`, `65659a1`). Product-код, контракты, `generated.ts`, миграции, `scripts`, `ci`, чужие тесты и `e2e/support` не менялись.
- **Мой коммит поверх `65659a1`:** только этот файл. Push — только в `origin m13-08-gate`; merge в `m13-integration`/`main` не выполнялся.
- **Мои артефакты (вне репозитория):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\review-m13-08\` — `contract_delta_probe.py`, `contract-delta-probe.log`, `manual_scan.py`, `manual-scan.log`, `prepare-standalone.log`, `standalone.log`, `standalone-artifacts\`, `mutation.log`, `mutation-artifacts\`, `contracts-pytest.log`, `generate-api-probe.log`, `generated-regenerated.ts`, `web-*.log`, `ruff.log`, `mypy.log`, `lint-imports.log`, `sql-0048-{seed,probe,cleanup}.log`, `denylist-official.log`.
- **Окружение:** Windows, PowerShell, PostgreSQL 18 (`cyberjab_test`), `cyberjab_migrator`/`cyberjab_app`, `uv`, `pnpm`, Node v22.23.1, Playwright Chromium; disposable БД, после моих проб — чистый baseline `0048`.

---

## 1. Дифф и границы

| # | Команда | Exit | Факт |
| --- | --- | --- | --- |
| D1 | `git fetch origin; git reset --hard origin/m13-08-gate; git status --porcelain=v1; git rev-parse HEAD origin/m13-08-gate` | 0 | Worktree чист; `HEAD = origin/m13-08-gate = 65659a1e5ca2a389f95c1f70e731b901baa193b0` |
| D2 | `git diff --name-status 6c02f84..65659a1` | 0 | Ровно 6 файлов: 3 новых теста/fixture (`A`) + 3 `docs/evidence/M13-gate*.md` (`A`); других изменений нет |
| D3 | `git diff --stat 1169c0d..65659a1` | 0 | Только `docs/evidence/M13-gate{,-clean,-verify}.md`; функциональные файлы H-08 после `1169c0d` не менялись |
| D4 | `git diff --exit-code 1d10236 -- contracts/operator/openapi.json` | 0 | Пусто; operator snapshot не тронут |
| D5 | `git diff --exit-code 1d10236 -- backend/alembic/versions/0043_agent_control.py 0044_m10_hunt_hypotheses.py 0045_harness_schema.py 0046_hunt_report_product.py 0047_copilot_schema.py backend/app/modules/{harness,hunting,copilot,memory,relevance} backend/app/modules/customers/field_onboarding.py` | 0 | Пусто; замороженные зоны не тронуты |
| D6 | `git diff --check` | 0 | Whitespace-ошибок нет |

В `6c02f84..65659a1` нет изменений `contracts/**`, `apps/analyst-web/src/**`, `apps/analyst-web/e2e/support/**`, `backend/app/**`, `backend/alembic/**`, `scripts/**`, `.github/**`, существующих `backend/tests/**` (единственный новый backend-тест — `backend/tests/test_m13_contracts.py`) и существующих e2e-спек.

---

## 2. Свои независимые пробы

### 2.1 E2E standalone на свежей БД + cleanup + мутационная проба

| # | Шаг | Exit | Результат |
| --- | --- | --- | --- |
| E1 | `EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs` (env `TEST_DATABASE_URL*` и `DATABASE_URL*`) | **0** | `alembic current` → `0048 (head)`; `M3 test database prepared at head 0048.` |
| E2 | `pnpm --dir apps/analyst-web exec playwright test e2e/m13-cti-loop.spec.ts` (`M1_ARTIFACTS_DIR=review-m13-08\standalone-artifacts`) | **0** | `ok 1 … D-02 intel notification, two-person export, human delivery and feedback triage (5.6s)`; `ok 2 … HUNT_REPORT H3 ACCEPT export, refusals and 360px/DOM hygiene (4.6s)`; **`2 passed (19.2s)`** |
| E3 | Пост-состояние БД после `afterAll` (psql, migrator) | 0 | `version=0048`, `products=0`, `runs=0`, `audit=6`, `fixture_products=0`, `fixture_runs=0`, `outsider_users=0`, `outsider_orgs=0`, `triage_rows=0`, `disabled_triggers=0`, `intel=0` |
| E4 | Артефакты standalone | — | `m13-h08/summary.json`: **11/11** шагов `passed`, `cleanup = {fixture_products:0, fixture_runs:0, outsider_users:0, total_products:0, total_runs:0}`; `m13-h08/hygiene.json`: `reports.metrics 360/360/360`, `card_count=3`, `product_types=[INTEL_NOTIFICATION, HUNT_REPORT, HUNT_REPORT]`, `three_types_visible=false`; `intelligence.metrics 360/360/360`, `outcome=MATCH`, `title_prefill="Endpoint hardening policy review"`; 6 PNG-скриншотов записаны (`m13-h08-{intel-notification-form,intel-notification-created,reports-author-forbidden,reports-triaged,reports-360,intelligence-form-360}.png`) |
| E5 | Сверка реальных ответов из `api-json/` (не только ассерты) | — | битый HUNT → `409 {code:CONFLICT, message:PROVENANCE_MISMATCH, correlation_id}`; повторный триаж → `409 {CONFLICT, FEEDBACK_ALREADY_TRIAGED, correlation_id}`; есть `200` на md/json экспорт, скачивания и создание уведомления |
| M1 | Мутационная проба «зубов»: временная копия `e2e/_review-mutation.spec.ts` со строкой `:1096` `expect(payload.source_refs).toEqual(HUNT_STORED_REFS)` → `[...HUNT_STORED_REFS].reverse()`; запуск только этой копии; файл удалён | **1** (ожидаемо) | `1 failed`, `1 passed (17.0s)`; падение ровно на `:1096`: `Expected - 4 / Received + 4` (перевёрнутый порядок refs); копия удалена, `git status --porcelain` пуст |
| M2 | Пост-состояние БД после упавшей мутации | 0 | `products=0`, `runs=0`, `audit=6`, `fixture_products=0`, `outsider_users=0`, `disabled_triggers=0`, `triage=0`, `intel=0` — `afterAll`-teardown отработал и при падении |

### 2.2 Контрактный тест и независимый OpenAPI-delta probe

| # | Шаг | Exit | Результат |
| --- | --- | --- | --- |
| C1 | `uv run --directory backend pytest -q tests/test_m13_contracts.py` | **0** | `8 passed, 1 warning in 4.21s` (warning — `StarletteDeprecationWarning`) |
| C2 | Свой `review-m13-08\contract_delta_probe.py` (читает базу через `git show 1d10236:contracts/...`, не использует хэши/код теста) | **0** | `PROBE_OK`, `problems=[]`: пути **121 → 125**, удалено **0**, добавлено ровно **4** (`…/intel-notifications` get+post, `…/intel-notifications/{notification_id}` get, `/deliverables` get, `/feedback/{feedback_id}/triage` post) = **5 операций**; изменённых существующих path item **0**; схемы **207 → 213**, удалено **0**, добавлено ровно **6** (`DeliverableOut`, `DeliverableRevisionOut`, `FeedbackTriageRequest`, `HarnessArtifactRefOut`, `IntelNotificationOut`, `IntelNotificationRequest`), все `additionalProperties=false`; **205** базовых схем канонически идентичны; изменены ровно `ExportOut` и `FeedbackOut` |
| C3 | Детали двух расширений (из того же probe) | 0 | `ExportOut`: единственное отличие — `source_refs.items = anyOf[$ref SourceRefOut, $ref HarnessArtifactRefOut]`; `FeedbackOut`: только `status.enum=["DRAFT","TRIAGED"]` + nullable `verdict/triaged_at/triaged_by`, `required` не изменён; замороженные DTO (`ProductOut`, `ProductRevisionOut`, `SourceRefOut`, `ProductDraftRequest`, `DeliveryOut`, `ExportRequest`, `DeliveryRequest`, `ErrorEnvelope`) deep-equal базе |
| C4 | `ProductDraftForm` и operator | 0 | `ProductDraftForm` отсутствует и в базе 1d10236, и сейчас; ни одной `*Form`-схемы в analyst/operator нет; `contracts/operator/openapi.json` deep-equal базе (7 путей / 6 схем); `/api/operator` в analyst и `/api/analyst` в operator — 0; operator-only свойства (`dedupe_key`, `adapter_key`, `invoke_count`, `budget`, `usage`, `spend`, `raw_error`) в analyst — 0 |
| C5 | Сверка с pinned-константами теста | 0 | `base_paths_sha=f35eb95f…20b8b`, `base_unchanged_schemas_sha=e481fd4c…fd625`, `operator_sha=2ecf56e8…7c9d` — совпали с `test_m13_contracts.py:74-75,91` |
| C6 | `node apps\analyst-web\node_modules\openapi-typescript\bin\cli.js contracts\analyst\openapi.json -o review-m13-08\generated-regenerated.ts` | **0** | SHA-256 регенерированного и закоммиченного `generated.ts` совпал: `81d44ac5057e3efae741c7e976729566ec7ce2302e23e8f8b4446ac153362419`, размер `610331` байт у обоих, `raw_byte_equal=True`, `fc /b` — «no differences encountered»; 6 новых типов и `status: "DRAFT" | "TRIAGED"` в файле присутствуют |

### 2.3 SQL 0048 и waiver/guard

| # | Шаг | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `psql` migrator → `backend/tests/sql/0048_intel_notification_seed.sql` | **0** | `0048 seed: rows and head are in place` |
| S2 | `psql` app (RLS) → `0048_intel_notification_probe.sql` | **0** | `ALL 0048 INTEL NOTIFICATION CHECKS PASSED` (`… chain, shape, uniqueness and RLS`) |
| S3 | `psql` migrator → `0048_intel_notification_cleanup.sql` | **0** | `0048 cleanup: synthetic fixtures removed`; baseline не задет |
| S4 | SQL probes 0018–0026 (принято из evidence Verifier, лог проверен) | 0 | `verify-m13-08\sql-0018-0026.log`: `TOTAL_CALLS=41 FAILED=0`, `ALL 0018-0026 SQL STEPS PASSED`; 9 сценариев |
| S5 | Guard/waiver (принято из evidence Verifier, лог проверен; сам destructive downgrade на БД не запускал) | — | `verify-m13-08\waiver.log`: до `version=0048, intel_products=1, products=1, triage_rows=1`; downgrade без waiver → **exit 1** с текстом про `app.allow_m13_notification_drop=true`; `fingerprint unchanged after refusal: True`; с waiver → downgrade **exit 0** (`0047`, `triage_table=t` уже нет, `products=0`, `intel_products=0`), upgrade **exit 0** (`0048 (head)`), `WAIVER_PROBE_OK=True` |

### 2.4 Статика, denylist и ручной скан

| # | Команда | Exit | Факт |
| --- | --- | --- | --- |
| W1 | `pnpm --dir apps/analyst-web lint` | **0** | `$ eslint .`, замечаний нет |
| W2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 25 passed (25)`, `Tests 201 passed (201)` |
| W3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; `207 modules transformed`, `built in 406ms`, `dist/index.html 0.47 kB`, `index-CNxRgUHf.css 43.72 kB`, `index-DTbiCfqN.js 554.53 kB` (прежний warning chunk >500 kB) |
| B1 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| B2 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| B3 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| N1 | `node scripts\denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **2** | `No denylist configured. Set DENYLIST_TERMS, DENYLIST_FILE or create a gitignored .denylist-terms file.`; `.denylist-terms` отсутствует. Официальный «0 hits» не заявляется — статус честный; скан с приватными терминами остаётся CI |
| N2 | Свой `review-m13-08\manual_scan.py` по 2939 добавленным строкам `6c02f84..65659a1` (15 паттернов: private key, AWS/GitHub/Slack/Google keys, JWT, `sk-`-литерал, `Bearer`-литерал, secret/password/api_key assignment, `console.log(`, `debugger`, `print(`, `vault://`, URL с паролем) | 0 (скрипт) | `HITS=15`, **все ложные**: 2 в `m13-cti-loop.spec.ts` — литерал схемы `vault://` в негативной DOM-проверке (`:374`, `:934`); 13 в docs — перечисления паттернов/`vault://` в пояснительном тексте (`M13-gate*.md`); в 3 функциональных файлах (`2443` строки) — только эти 2 негативных `vault://`; реальных секретов/ключей/токенов/URL с паролем/логов кода — **0**; `sk-canary-…`-литерала нет (`SK_PREFIX_TEXT = "sk" + "-"` на `:65`, токен из `randomBytes(16)` на `:66`) |

### 2.5 Полный гейт (принят из evidence Verifier, лог и артефакты проверены)

| # | Источник | Факт |
| --- | --- | --- |
| G1 | `verify-m13-08\gate.log`, `gate.exit` | `gate.exit = 0`; `All requested test suites passed.`; `1919 passed, 3 warnings in 854.55s`; vitest `25 passed (201)`; Playwright `22 passed (3.4m)`; **21** строка `ALL 00… CHECKS PASSED` (0027 ASSESSMENT … 0048 INTEL NOTIFICATION); `0048 seed` / `0048 cleanup` в логе |
| G2 | `verify-m13-08\gate-artifacts\m13-h08\{summary,hygiene}.json`, `screenshots\m13-h08-*.png` | `steps` 72/72 passed (worker накопил шаги соседних спек); `hygiene.json`: `card_count=7`, `product_types=[INTEL_NOTIFICATION, HUNT_REPORT×4, ANALYSIS_BRIEF×2]`, **`three_types_visible=true`**, `reports 360/360`, `intelligence 360/360`; все 6 H-08 скриншотов на месте |
| G3 | `h08-gate\full-gate.log` (прогон Engineer) | `1919 passed, 1 warning in 860.44s`; 22 passed; `All requested test suites passed.` — **эта цифра и попала в `M13-gate.md` §1 G1/§7** |

**Разрешение P3-2 Verifier (warning count).** `M13-gate.md` не содержит ложного факта: в собственном полном прогоне Engineer (`h08-gate\full-gate.log`) действительно `1919 passed, 1 warning` (только `StarletteDeprecationWarning`). Независимый прогон Verifier (`verify-m13-08\gate.log`) дал `3 warnings`: к Starlette добавились два `UnsupportedFieldAttributeWarning` Pydantic (`alias 'limit'` / `alias 'customer_id'`) — они зависят от порядка импорта/сборки моделей и не воспроизвелись в прогоне Engineer. Числа passed совпадают; на код/гейт не влияет. Рекомендация: в evidence писать «1–3 warning в зависимости от прогона», это не дефект H-08 и не блокер.

---

## 3. Соответствие acceptance H-08 §2 (1–6) и H-01 §4/§5

| Пункт | Где доказано | Итог |
| --- | --- | --- |
| 1. E2E проходит в полном Playwright-прогоне, сценарии D-02/2-й человек/HUNT/триаж/360px/DOM; скриншоты и JSON-evidence | `M13-gate-verify.md` §5.2, §6; `gate.log` (`22 passed`, ok 15/16); `gate-artifacts\m13-h08\*`; мой standalone E1–E4, M1–M2 | **Да** |
| 2. `test_m13_contracts.py` зелёный; delta: `REMOVED_PATHS=0`, 4 пути, только 2 расширения, неизменные DTO; `generated.ts` byte-stable | C1–C6 (мой независимый probe против `git show 1d10236` + регенерация) | **Да** |
| 3. SQL-probes 0048 PASS (seed/cleanup migrator, probe app), head `0048`; waived downgrade/upgrade обратим; guard без waiver отказывает | S1–S5 (0048 — мной; 0018–0026 и waiver — лог Verifier проверен) | **Да** |
| 4. Denylist 0 hits; operator snapshot без diff; ruff/mypy/lint-imports/pnpm lint/test/build — 0 | N1 (exit 2, приватные термины не настроены — честно, не 0 hits); N2 (ручной скан — реальных секретов/логов 0); D4; W1–W3, B1–B3 | **Да, с оговоркой по denylist** (локально exit 2; CI-скан с `DENYLIST_TERMS` остаётся внешним) |
| 5. `pwsh ./scripts/test.ps1 -DbTests -E2E` → exit 0 в одном прогоне; фактические счётчики/расширения/waived-факт в `M13-gate.md` | G1–G3; `M13-gate.md` §1/§3/§4/§7 (сверены с логами); расхождение только в warning count (не факт-ошибка, см. §2.5) | **Да** |
| 6. Замороженные зоны не изменены; `git status` чист | D5; `git status --porcelain` на ветке (до моего docs-коммита — пусто) | **Да** |
| H-01 §4.3 сценарий 1 (D-02) | `m13-cti-loop.spec.ts:523-662`, `:664-758`, `:760-804`, `:806-935`, `:937-991` | Покрыт |
| H-01 §4.3 сценарий 2 (второй человек/доставка/триаж) | `:664-935` (md/json, downloads, repeat id, delivery 201 DRAFT, UI triage 200 TRIAGED/Полезно, repeat 409, SQL note/audit/keys/canary/counters) | Покрыт |
| H-01 §4.3 сценарий 3 (G-2 HUNT_REPORT) | `:1005-1235` + fixture SQL (H3 ACCEPT, 2 ACCEPTED artifacts, details pinning, reverse-order refs, broken 409, author 403, outsider 404, `/products` excludes HUNT, `/deliverables` shape) | Покрыт |
| H-01 §4.3 сценарий 4 (360px/hygiene/console) | `:1237-1335`; guard `:277-358`; `assertDomHygiene` `:371-387`; `assertNoHorizontalOverflow` `:401-407`; `assertBoxInsideViewport` `:409-418`; 360px на `/reports` и `/intelligence` | Покрыт (см. P3-3, P3-4) |
| H-01 §5.1 матрица H-08 | см. §2 | Подтверждено |

**Проверка «зубов» и отсутствие ослаблений:** в 3 файлах H-08 нет `skip/only/fixme/xfail/expect.soft/pytest.mark.skip|skipif|xfail|only/allow_m13_notification_drop` (rg — 0 совпадений); негативы проверяются и по HTTP-статусу, и по `code`/`message` (`FORBIDDEN`, `CONFLICT`+`PROVENANCE_MISMATCH`, `CONFLICT`+`FEEDBACK_ALREADY_TRIAGED`, `NOT_FOUND`), а не только `not ok`; SQL-ассерты сверяют точные payload/keys/note/actor/object_id/revision_id и нули артефактов/аудита; мутационная проба M1 показала, что даже перестановка порядка refs в JSON ловится. Тесты не тавтологичны: fixture создаёт независимые от продукта строки, а приложение читает их через реальный backend + БД.

**Self-contained / brittle контрактного теста:** эталон `1d10236` вшит списками имён и SHA-256; `git` не вызывается. Удаление/подмена схемы не проходит: удаление базовой схемы ловится `removed == []`, добавление лишней — `added == sorted(ADDED_SCHEMAS)`, изменение любой из 205 — общим хешем, изменение `ExportOut`/`FeedbackOut` — нормализацией до базового хеша и точными проверками полей; `test_openapi_snapshots_match_their_models` (`:487-491`) связывает снимок с живым `create_app()/create_operator_app()`. Это ожидаемо «жёсткий» one-time delta-пин к базе `1d10236` — при будущих изменениях контракта его придётся осознанно обновлять; для H-08 это корректно. В backend CI без `node_modules` тест проверяет pinned SHA (`:794-802`); в frontend job независимо выполняется `pnpm generate:api` + `git diff --exit-code` (`ci.yml:322-323`) — ограничение честно задокументировано и не является дырой (см. §5).

**Fixture SQL изоляция:** свои фиксированные UUID (`00000000-0000-4000-8000-000000130*`), отдельная synthetic-организация outsider и отдельный пользователь `m13-h08-outsider@example.test`; перед вставкой удаляет только свои строки, триггеры отключает/включает в одной транзакции, `SET CONSTRAINTS ALL IMMEDIATE` перед re-enable (`m13-hunt-report.sql:21-123, 286`). Cleanup в `afterAll` удаляет и fixture, и рантайм-продукт с ревизиями/артефактами/доставкой/фидбэком/триажем/аудитом (`m13-cti-loop.spec.ts:214-275, 484-514`). Повторный запуск после успеха и после падения подтверждён E1–E4, M1–M2.

---

## 4. Ось 1 — корректность и архитектура: находки

**P0/P1/P2 — нет.** Найдены только advisory P3 (не блокируют merge):

1. **P3-1 — условный пропуск 6 проверок INTEL в `/deliverables` при изолированном запуске теста 2.** `apps/analyst-web/e2e/m13-cti-loop.spec.ts:1224-1234` (`if (notification) { … }`): `notification` заполняется только тестом 1 (`:561`), поэтому при запуске только теста 2 (`--grep`/одного теста) блок из 6 ассертов молча пропускается. На свежей БД отсутствие INTEL при этом всё равно ловится `expect(intelCard(page)).toBeVisible()` (`:1252`) и `triage-status` (`:1272`), так что ложного PASS на чистой БД нет; в полном прогоне `mode: "serial"` (`:441`) гарантирует порядок. Это совпадает с P3-1 Verifier. Фикс: убрать `if` и проверять `notification` как non-null (тогда изолированный запуск теста 2 будет падать явно, а не молча), либо создавать/фетчить INTEL в самом тесте 2.
2. **P3-2 — `content_digest` в HUNT-фикстуре не равен каноническому digest ревизии.** `apps/analyst-web/e2e/fixtures/m13-hunt-report.sql:263` (`9af23cb1…35a6e`) и `:274` (`54c55fd9…5ed4`) не совпадают с `sha256(canonical_digest({"title","body","source_refs"}))`, который считает реальный `publish_hunt_report` (`backend/app/modules/harness/stages/report.py:585`): для фикстуры получается `26d430d87f1faac0df43abf5bf68cbf7a85b07f6d885c2d4a18ed32bf5dceca2` и `267a95c2ecbcd8b4d22adb81fc5c60af60172ea856f6a205bc61790517cf7fcf`. На текущие проверки не влияет: `release.py:311` считает digest экспорта заново из payload и не сверяет `revision.content_digest` (H-05), а acceptance H-08 проверяет `source_refs`/рендер/409/403. Но состояние ревизии недостижимо через реальный publish-путь. Фикс: заменить константы на канонические значения или явно задокументировать синтетичность.
3. **P3-3 — 360px-проверка «трёх типов» не self-contained в standalone.** `m13-cti-loop.spec.ts:1265-1266` требует в `types` только `INTEL_NOTIFICATION` и `HUNT_REPORT`; `hygiene.json` в моём fresh-standalone — `card_count=3`, `three_types_visible=false` (ANALYSIS_BRIEF в baseline нет). Все три типа на 360px реально проверяются только в полном гейте, где ANALYSIS_BRIEF-карточки остаются от предыдущих спеков (`M13-gate-verify.md` §6: 7 карточек, `three_types_visible=true`; `M13-gate.md` §8.3 это честно фиксирует). Фикс: добавить в фикстуру/спек минимальный ANALYSIS_BRIEF-продукт или отдельный тест, не зависящий от чужих спеков.
4. **P3-4 — глобальные допущения о baseline в общем DB.** `m13-cti-loop.spec.ts:803` `expect(countersBefore.triage_events).toBe(0)` считает **все** `product.feedback.triaged` в БД, а `:525`/`:1284` требуют ровно 2 option в `org-selector`; сейчас полный гейт зелёный (22 passed), но любой будущий спек, запущенный раньше и создавший триаж или организацию аналитика, сломает H-08 не по его вине. Фикс: сравнивать `triage_events` строго по `feedback_id` (или дельту до/после) и проверять наличие `ORG_NAME` в options вместо точного `toHaveCount(2)`.
5. **P3-5 — узкое окно утечки рантайм-INTEL при аварийном завершении.** `notification = created` присваивается только после `await createdResponse.json()` (`m13-cti-loop.spec.ts:560-561`), а cleanup удаляет рантайм-продукт только по `notification?.id` (`:486`, `:216-218`). Если процесс убит/упал между серверным коммитом POST и этим присваиванием, продукт с `match_revision_id` остаётся; следующий запуск сгенерирует новый `runTag` → новый `body` → ревизию 2 на старом продукте, и ассерт `revision_no === 1` (`:564`) упадёт (после чего cleanup со следующим `notification.id` уже подчистит). Обычные падения (включая M1) cleanup отрабатывает — проверено. Фикс: в `beforeAll` предварительно удалять/находить e2e-INTEL этого `match_revision_id` (или в cleanup искать продукт по `match_revision_id`/префиксу body, а не только по `notification?.id`).

**Наблюдение (не finding):** fixture отключает `DISABLE TRIGGER USER` на 9 таблицах, включая `harness.*`/`audit_events`, только внутри одной транзакции и возвращает обратно; после моих прогонов `pg_trigger.tgenabled='D'` = 0. RLS-проверки в spec идут от `cyberjab_app` (apiCall) и от migrator только для fixture/cleanup/SQL-верификации. Race-условий в самих тестах нет: `workers: 1`, `serial`, каждый негатив — отдельный последовательный `apiCall`.

---

## 5. Ось 2 — безопасность, производительность, риски

- **Секреты/canary:** canary-токен/URL/email генерируются в рантайме (`m13-cti-loop.spec.ts:61-71`: `runTag`, `randomBytes(16)`, `SK_PREFIX_TEXT = "sk" + "-"`); литерала `sk-canary-…` в диффе нет; N2 — реальных секретов/ключей/URL с паролем/логов кода в 2939 добавленных строках 0. `TRIAGE_NOTE` содержит canary, но на сервер уходит только через POST триажа, а в БД/аудите/ответе ожидается `[redacted]`.
- **Утечки/редакция:** SQL-ассерты `:896-925` доказывают точное состояние: `feedback_triage` 1 строка, `verdict=USEFUL`, `actor_id=analyst`, `note = "Клиент подтвердил полезность уведомления. [redacted] [redacted] [redacted]"`, `feedback_tasks.status='DRAFT'`, аудит 1 строка, payload **ровно** `{feedback_id, delivery_id, verdict}` (3 ключа), без canary/SK-префикса/URL; DOM после триажа (`assertDomHygiene`, `:927-934`) без canary/URL/`sk-`/`vault://`/Traceback. `counterSnapshot` (`:197-205,874-878`) подтверждает неизменность `relevance.matches`, `relevance.match_revisions`, `operations.outbox_events` и `triage_events` 0→1 — авто-переоценки/outbox нет.
- **Trust boundaries/authz:** spec использует реальные backend-роли (`analyst@`, `reviewer@`, synthetic `m13-h08-outsider@example.test`); автор ревизии получает 403 и в UI (`export-error` + API), битый HUNT — 409 `PROVENANCE_MISMATCH`, чужой tenant — 404 на POST/GET exports и `[]` на `/deliverables`; HUNT-продукт и outsider созданы fixture от migrator, но проверяются через RLS-роль app. SQL в spec/fixture параметризован/экранирован `sqlText` (`:181-183`), фиксированные UUID; инъекции нет.
- **Данные/PII:** fixture создаёт только синтетические строки (`Northwind Aviation` baseline + `M13 H08 Foreign Tenant`, `m13-h08-outsider@example.test`, `is_synthetic=true`), без реальных email/URL/секретов; cleanup удаляет все созданные строки и возвращает `audit=6`, `disabled_triggers=0`. Cross-tenant утечек не создаёт: outsider-организация изолирована и удаляется.
- **Egress/производительность:** новые тесты не делают сетевых вызовов, кроме локального backend `127.0.0.1:8000` и Vite `5173`; guard (`:303-314`) пишет любые запросы с чужим origin в `externalRequests`, `expectGuardClean` требует пустой список в обоих тестах; `consoleErrors/pageErrors/requestFailures/apiErrors` пусты, единственное исключение — ожидаемый author-403, которое требует `response:`-запись и проверяется отдельно (`:350-357`). Время: standalone 19.2s (5.6s + 4.6s), в полном гейте 10.0s на 2 теста; SQL-запросы точечные по фиксированным id/`product_id`, без полного сканирования больших таблиц (кроме `count(*)` по `relevance.matches`/`match_revisions`/`outbox_events` — как в acceptance); утечек соединений/процессов нет (`stopAll` в `finally`, `ctx.dispose()`), после прогонов нет висящих disabled-триггеров/строк.
- **Риск флейка/порядка:** `workers: 1`, `serial`; единственная зависимость от чужих спеков — наличие/сохранность ANALYSIS_BRIEF-карточек и общие счётчики (P3-3/P3-4); `expect.poll` на `huntCards.count()` только ждёт рендер своих двух карточек; `toHaveCount(2)` в beforeAll/hygiene — см. P3-4. В полном гейте и standalone флейков не наблюдалось.

---

## 6. `/interrogate` — оспоренные допущения

| Вопрос | Ответ с доказательством |
| --- | --- |
| Что если тест 2 запустить в изоляции (`--grep`)? | 6 INTEL `/deliverables`-ассертов условно пропускаются (`:1224-1234`, P3-1), но на свежей БД тест 2 падает на `intelCard(page)` (`:1252`) — ложного зелёного на чистой БД нет; в полном файле serial гарантирует порядок. Advisory. |
| Что если удалить/подменить схему в контракте? | Удаление базовой схемы → `removed != []`; добавление лишней → `added != ADDED_SCHEMAS`; изменение любой из 205 → хеш `e481fd4c…` не сойдётся; `ExportOut`/`FeedbackOut` нормализуются до базового хеша и проверяются по полям; снимок дополнительно равен `create_app().openapi()`. Удаление/подмена не проходят (C1–C5). |
| Что если в backend CI нет `node_modules`? | Тест берёт ветку pinned SHA (`:798-802`), а не регенерацию; это осознанно описано в docstring и подкреплено независимым `pnpm generate:api` + `git diff --exit-code` в frontend job (`ci.yml:322-323`). Риск: backend-job сам по себе не ловит рассинхрон snapshot↔generated.ts, только дрейф файла; кросс-проверка — в frontend job. Не блокер. |
| Что если `openapi-typescript` отсутствует/упадёт? | При наличии CLI регенерация идёт в `tempfile.TemporaryDirectory()`, `returncode != 0` → assert; в моём прогоне CLI найден, `generated.ts` байт-в-байт совпал (C6). |
| Что если денилист не настроен? | Официальный скан → exit 2, это не маскируется под 0; ручной скан N2 даёт 0 реальных секретов/логов, все 15 совпадений объяснены (негативные `vault://` и текст docs). CI-job требует `DENYLIST_TERMS` (`ci.yml:355,379-382`), так что прод-скан не пропадает. |
| Что если заметка триажа содержит URL/email/токен? | Сервер редактирует (`STORED_TRIAGE_NOTE` точно проверен `:915`), в DOM/аудите/ответе — без canary (`:850-852`, `:924-934`); `note_has_canary=false`. |
| Что если в заметке только `sk-` короткий/без ключевого слова? | В тесте токен ≥40 символов (`sk-canary-` + 32 hex = 43) и канонический regex `[A-Za-z0-9_-]{40,}`; это соответствует H-06 и P3-наблюдению H-07. Для H-08 проверяется реальный кейс, а не ослабленный. |
| Что если упасть/убить прогон и запустить снова? | Обычное падение (M1) — `afterAll` чистит: `products=0, runs=0, audit=6, disabled_triggers=0`; повторный запуск после свежего prepare — 2 passed. Узкое окно «убит между серверным коммитом и `notification = …`» — P3-5. |
| Что если `ALTER TABLE … DISABLE TRIGGER` упадёт на середине? | Всё в `BEGIN…COMMIT` (`m13-hunt-report.sql:21,286`; `cleanupSql` `:222,273`), при ошибке транзакция/соединение откатывает и триггеры, и строки; проверено, что после успешных и упавшего прогона `disabled_triggers=0`. |
| Что если fixture запустить дважды подряд без cleanup? | Начало fixture удаляет свою семью `130*`, потом вставляет заново; idempotent by construction; в `afterAll` cleanup удаляет fixture+рантайм, следующий `beforeAll` снова вставляет — подтверждено повторным prepare/запуском. |
| Что если `handle` ревизии не совпадает с реальным `publish_hunt_report`? | P3-2: `content_digest` в fixture синтетический и не равен каноническому; реальный H3 ACCEPT-путь его пересчитывает (`report.py:585`), экспорт HUNT_REPORT не сверяет сохранённый `revision.content_digest` (`release.py:311`). На доказательство acceptance не влияет, но fixture стоит привести к канону. |
| Что если в общем гейте накопились чужие продукты? | `huntCards.count() ≥ 2` и поиск своих карточек по `HAS_TEXT` (`:1008-1015`); в полном гейте 7 карточек/3 типа, оба HUNT и INTEL находятся и проверяются; cleanup не трогает чужие (`total_products=4, total_runs=4` остаются M11 — зафиксировано). |

---

## 7. Что не проверялось мной / вне scope

- Полный `scripts\test.ps1 -DbTests -E2E` не перезапускал (по брифу — зона Verifier): принят `verify-m13-08\gate.log`/`gate.exit=0` после сверки ключевых строк/счётчиков и артефактов. Мои собственные: свежий prepare, standalone Playwright (2 passed), мутационная проба, contract pytest + независимый OpenAPI-delta, регенерация `generated.ts`, 0048 seed/probe/cleanup, lint/test/build, ruff/mypy/lint-imports, denylist exit 2 и ручной скан.
- Waiver-downgrade/upgrade и SQL 0018–0026 не перезапускал сам (destructive/длительно): проверен лог Verifier (`waiver.log`: exit 1 без waiver, fingerprint unchanged, exit 0 с waiver, `WAIVER_PROBE_OK=True`; `sql-0018-0026.log`: 41/41).
- Живой CI GitHub Actions, deploy/staging, живые QRadar/Threadlinqs/LLM/Vault/PII — вне H-08; официальный denylist с приватными терминами локально недоступен (exit 2), его запуск остаётся CI.
- P3-1…P3-5 — advisory; ни один не является P0/P1/P2 и не блокирует merge.

---

## 8. Итог

- **PASS:** P0 = 0, P1 = 0, P2 = 0, P3 = 5 (advisory).
- H-08 подтверждён: собственный standalone E2E на свежей БД (2 passed, 11/11 шагов, чистая БД после teardown), мутационная проба ловит подмену (exit 1), независимый OpenAPI-probe против `git show 1d10236` даёт `PROBLEMS: []`, `test_m13_contracts.py` — 8 passed, `generated.ts` регенерируется байт-в-байт, 0048 probes PASS, статика и диффы чистые, реальных секретов/логов нет, полный гейт Verifier — exit 0 (1919 pytest / 25–201 vitest / 22 Playwright / 21 SQL PASS).
- Product-код, контракты, `generated.ts`, тесты, fixture, миграции, `scripts`, `ci`, чужие e2e не изменялись; в `m13-08-gate` добавлен только `docs/evidence/M13-H-08-review.md`; push только в `origin/m13-08-gate`; merge в `m13-integration`/`main` не выполнялся.
- Следующий шаг за Chief: merge H-08 в `m13-integration`; merge M13 в `main` — только после отдельного письменного GO владельца.
