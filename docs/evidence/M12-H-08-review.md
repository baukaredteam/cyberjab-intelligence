# M12 H-08 — финальное двухосевое ревью и `/interrogate` (Runtime probes, egress/denylist, полный гейт)

- **Вердикт: PASS** — **P0 = 0, P1 = 0; P2 = 0 (advisory), P3 = 7 (advisory)**. Все 9 runtime-проб в `backend/tests/test_m12_runtime_probes.py` проверяют заявленные инварианты H-01 §7.3 / H-08 и проходят независимо; evidence `docs/evidence/M12-gate.md` соответствует логам и exit-кодам; блокеров нет.
- **Проверенный HEAD:** `887325474c571debd48e2777cbc4720d9351455e` (`docs(M12-H-08): add runtime gate evidence (READY; 9 probes, full gate exit 0)`) = `origin/m12-08-gate` до этого review-коммита. Probe-коммит: `3b5c73f342ac55612176ef7d363b3c75500c6e31`.
- **База / границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`, `m12-integration = d2ec6970ef34d28196a9e449f089786902faa519` (`origin` совпадает) — не изменялись; merge/deploy не выполнялись; код и тесты не правились. Этот review-коммит добавляет только `docs/evidence/M12-H-08-review.md`; push — fast-forward в `origin/m12-08-gate`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-08`.
- **Дата:** 2026-12-25.
- **Проверялось против:** бриф Chief of Staff; `docs/evidence/M12-gate.md`; `backend/tests/test_m12_runtime_probes.py`; `M12-H-01` §7.3 (инварианты H-08 в брифе); код `backend/app/modules/copilot/{service,policy,intents,suggestions,adapters}.py`, `backend/app/modules/harness/human_gates.py`, `backend/app/interfaces/analyst_api/{harness_routes,onboarding_routes}.py`, `backend/alembic/versions/0047_copilot_schema.py`, `backend/tests/test_m12_suggestions.py`.

## 1. Двухосевая сводка

| Ось | Проверено | Итог |
|---|---|---|
| **Axis 1 — Correctness & Architecture** | Дифф `d2ec697..8873254` — ровно два новых файла (`A backend/tests/test_m12_runtime_probes.py`, `A docs/evidence/M12-gate.md`); продукт/миграции/контракты/существующие тесты/`scripts/test.ps1` не тронуты; 9 проб проходят независимо на disposable БД head `0047`; все ассерты соответствуют заявленным инвариантам; evidence сверено с логами/exit-кодами/артефактами; OpenAPI additive, `generated.ts` byte-stable | PASS; P3-2, P3-3, P3-4, P3-5, P3-7 |
| **Axis 2 — Security & Performance** | Egress/LLM-spy ловит попытки (проверено живым probe: `socket.create_connection`, `httpx`, оба конструктора); `cyberjab_app` — только USAGE схемы + EXECUTE на 8 definer-функциях, без table/column-привилегий, `purge_expired` и guard-функции запрещены, RLS ENABLE+FORCE на всех 3 таблицах; forbidden classes → DENY + аудит + 403 `COPILOT_POLICY_DENIED`, 0 записей в целевые таблицы; kill-switch → STOP без сети/LLM/записей; изоляция 404 + аудит `CUSTOMER_ACCESS_DENIED` + SQLSTATE 42501; self-review H1/H2/H3 + onboarding → 403 + аудит; purge CLI dry-run/apply/повтор + отсутствие sentinel/пароля в выводе; denylist 0 hits (5 терминов владельца, 8 файлов); секретов/сырых логов в новых файлах нет | PASS; P3-1, P3-6 |

## 2. Фактические прогоны и exit codes (независимо, этот ревьюер)

| # | Команда | Exit | Факт |
|---|---|---:|---|
| R1 | `TEST_DATABASE_URL=postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=...migrator...` → `uv run --directory backend pytest -q tests/test_m12_runtime_probes.py` | **0** | `9 passed, 1 warning in 6.83s` (warning — pre-existing `StarletteDeprecationWarning` для `httpx`); лог: `h08-review-probes.log` |
| R2 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R3 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| R4 | `uv run --directory backend lint-imports` | **0** | `Layered architecture ... KEPT`; `Contracts: 2 kept, 0 broken.` |
| R5 | `pnpm --dir apps/analyst-web lint` | **0** | eslint без ошибок |
| R6 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 22 passed (22)`, `Tests 139 passed (139)` |
| R7 | `pnpm --dir apps/analyst-web generate:api`; `git diff --exit-code -- apps/analyst-web/src/api/generated.ts`; `git status --porcelain` | **0; 0; 0** | `openapi-typescript 7.13.0`; `generated.ts` побайтно совпадает с HEAD; worktree чист |
| R8 | `DENYLIST_FILE=<owner .denylist-terms, 5 терминов> node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist backend/tests/test_m12_runtime_probes.py docs/evidence/M12-gate.md` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 8 text file(s).`; `missing_targets=[]`; термины не выводились |
| R9 | Семантический diff `contracts/analyst/openapi.json`: `f0d87f3` vs HEAD (Python) | **0** | `paths_added=7, paths_removed=0, paths_changed=0`; `schemas_added=16, schemas_removed=0, schemas_changed=0`; `components_other_equal=True`, `non_paths_other_equal=True`; `contracts/operator/openapi.json` vs `f0d87f3` — exit 0 (не изменён) |
| R10 | `git show --stat 3b5c73f` / `8873254`; `git diff --name-status d2ec697..3b5c73f`; `3b5c73f..8873254`; `git diff --check d2ec697..8873254` | **0** | probe-коммит: только `A backend/tests/test_m12_runtime_probes.py` (+1338); evidence-коммит: только `A docs/evidence/M12-gate.md` (+64); whitespace clean |
| R11 | `git diff --exit-code d2ec697..8873254 -- contracts apps/analyst-web/src/api/generated.ts backend/alembic backend/scripts/purge_copilot.py backend/app/modules/{harness,hunting,copilot} backend/app/integrations/model_port backend/app/modules/customers/field_onboarding.py backend/app/interfaces/analyst_api scripts/test.ps1 backend/tests/test_m12_suggestions.py` | **0** | пусто; замороженные/существующие файлы не менялись |
| R12 | Живой probe лайвности spy (`%TEMP%\h08-review-probe\test_spy_live.py`, pytest) | **0** | `1 passed in 4.11s`: `socket.create_connection`, `httpx.Client().get`, `InContourHypothesisModel()`, `CloudModelAdapter(None)` реально перехватываются и дают `AssertionError`; `attempts`/`llm` заполняются. Значит `attempts == []` / `llm_calls == []` в пробе 1 не вакуумны |
| R13 | SQL-проверка состояния БД (migrator) после прогона | **0** | `server_version=18.4`, `alembic_version=0047`; `has_schema_privilege(app, copilot, USAGE/CREATE) = (true, false)`; column-привилегий app на `copilot.*` = 0; RLS `(relrowsecurity, relforcerowsecurity) = (true, true)` для `messages/sessions/suggestions`; EXECUTE у app только на 8 definer-функциях (`create_session/update_session/append_message/create_suggestion/lock_suggestion/apply_suggestion/discard_suggestion/authorized_*`), `purge_expired` и 3 guard-функции — deny. После R1 в `copilot.*` осталась 1 сессия/4 сообщения/1 suggestion — это след Playwright-прогона (`title='Отчёт: M12 H-06 synthetic copilot report ...'`, customer `185fbc6c-…`), не фикстуры проб; данные фикстур CUSTOMER_A/B очищены |

### 2.1. Кросс-проверка заявленного полного гейта (принято по артефактам, не перезапускалось)

Полный `scripts/test.ps1 -DbTests -E2E` (13+ минут) и Playwright в этом ревью не перезапускались — приняты documented evidence и артефакты вне repo (`C:\Users\b.tole\AppData\Local\Temp\2\opencode\h08-*`, метки 2026-12-25 06:02–06:24 PT):

- `h08-full-gate.exit` = `0`; `h08-full-gate.log` заканчивается `All requested test suites passed.`
- В логе: `M3 test database prepared at head 0047.` — **2 раза** (перед SQL/pytest и перед Playwright); 20 строк `ALL 00xx ... PASSED` (0027 дважды, 0027–0037, 0040–0047, включая `ALL 0047 COPILOT CHECKS PASSED`); `1844 passed, 1 warning in 785.38s (0:13:05)`; `Test Files 22 passed (22)` / `Tests 139 passed (139)`; `20 passed (3.1m)` (есть `ok` для `e2e/m12-copilot.spec.ts`), без `flaky`/повторов.
- `h08-probe-final.log`: `9 passed, 1 warning in 6.61s`; `h08-probe-run1..3.log` — ранние падения только из-за ожиданий самого теста (неверная ожидаемая подстрока ответа и `scalar_one()` при нескольких run'ах), исправлены в тесте до коммита; в финальном файле проверки не ослаблены (см. §3).
- `h08-denylist.log`: `0 hits; 5 term(s) across 6 text file(s)`; `h08-denylist-newfiles.log`: `0 hits; 5 term(s) across 8 text file(s)`; `h08-openapi-additive.json`: `paths_added=7, paths_removed=0, paths_changed=0, schemas_added=16, schemas_removed=0, schemas_changed=0`, `components_other_equal=true`, `top_level_keys_equal=true` — совпадает с R8–R10.
- `h08-ruff.log`, `h08-mypy.log`, `h08-lint-imports.log`, `h08-web-lint.log`, `h08-web-test.log`, `h08-web-build.log`, `h08-export-openapi.log`, `h08-generate-api.log` присутствуют; ключевые из них (ruff/mypy/lint-imports/web-lint/web-test/generate) перепроверены независимо в R2–R7.

## 3. Соответствие проб инвариантам H-08

Все 9 проб выполнены в R1 (и в `h08-probe-final.log`), с реальным HTTP через `TestClient`, реальным SQL под `cyberjab_app`/`cyberjab_migrator` и subprocess CLI; skip/xfail в теле тестов отсутствуют (есть только общий `skipif` при незаданных DB-env, см. P3-7).

| Инвариант | Probe (`test_m12_runtime_probes.py`) | Независимая оценка |
|---|---|---|
| 1. Egress/LLM = 0, без новых полей | `:294–380` | Turn'ы REPORT (`explain_relevance`, `recommend_fields`, `draft_note`, `generate_hypothesis`) и HARNESS_RUN (`object_status` + авто-`surface_run_artifact`, `simplify_aql`) + новый run для CUSTOMER_B; 0 сетевых попыток/LLM-вызовов; `trigger_ref` run'ов ровно `{reportId, reportRevisionId, reportDigest}`; ключи `toolCalls` ⊆ 7 разрешённых. Spy лайвно проверен (R12) |
| 2. Привилегии `cyberjab_app` | `:384–430` | 12 table-privilege комбинаций = false; schema USAGE = true; `purge_expired` EXECUTE: app=false, migrator=true; owner `cyberjab_migrator`, `prosecdef=true`, `search_path=pg_catalog`. Дополнительно R13 подтверждает отсутствие column-CREATE/лишних EXECUTE и RLS FORCE |
| 3. Запрещённые классы → DENY + аудит | `:434–504` | Подмена классификатора на 4 запрещённых инструмента (`HUMAN_ONLY`, `EXTERNAL_EXECUTE`, `PUBLISH`, `DELIVER`) через реальный `post_message`: все 4 `DENY/forbidden_class`, 4× `COPILOT_TOOL_DECISION` + 4× `COPILOT_TOOL_DENIED` с ровно 9 ключами payload, `suggestions=[]`, `_table_counts` без дельт; `CopilotPolicyDenied` через `install_error_handlers` → 403 `COPILOT_POLICY_DENIED` с 3 ключами `ErrorEnvelope`. Натуральный `classify` запрещённых инструментов не выдаёт (`intents.py:44–117`, `policy.py:31–78`) |
| 4. Kill-switch → STOP | `:508–549` | Оба env (`COPILOT_KILL_SWITCH`, `MODEL_EGRESS_KILL_SWITCH`): `generate_hypothesis` → `STOP` с `kill_switch`/`egress_kill_switch`, 0 сети/LLM, 0 новых run/artifacts, 1 аудит `COPILOT_TOOL_DECISION` (`STOP`), `COPILOT_TOOL_DENIED` = 0 |
| 5. Изоляция 404 + 42501 | `:553–644` | `ANALYST_A2`/`REVIEWER_A`: сессия не в списке; GET session/messages, POST message, PATCH session → 404 `COPILOT_SESSION_NOT_FOUND`; `ANALYST_B` на своём endpoint → 404, на CUSTOMER_A → 404 + ровно 1 `CUSTOMER_ACCESS_DENIED` (`customer_id=NULL`, actor/customer/endpoint/method); прямой UPDATE/DELETE `copilot.messages` под `cyberjab_app` → SQLSTATE `42501`, content и count не изменились |
| 6. Self-review H1/H2/H3 + onboarding → 403 + аудит | `:723–964` | H1 `RUN_H1SELF` (requester = ANALYST_REVIEWER_A, карта автора ANALYST_A) → 403 + `HARNESS_SELF_REVIEW_DENIED/SELF_REVIEW` (correlation_id=run), 0 gate rows, гипотеза `PROPOSED`; H2 `RUN_H2SELF` (WAITING_HUMAN/H2, валидный `HUNT_OUTCOME` автора ANALYST_A) → 403 + аудит, 0 gate rows, артефакт `PROPOSED`; H3 `RUN_H3SELF` (`HUNT_REPORT_DRAFT` автора ANALYST_A) → 403 + аудит, 0 gate rows; onboarding `FIELD_MAPPING` Apply от `STEWARD_REVIEWER_A` → decide тем же `REVIEWER` → 403 + `FIELD_SUGGESTION_REVIEW_DENIED`, статус `PROPOSED`, inventory revisions без изменений |
| 7. Apply failure остаётся PROPOSED, повтор 409 | `:968–1032` | `HUNT_HYPOTHESIS` на `RUN_QUERY` (RUNNING/S4) → 409 `COPILOT_APPLY_TARGET_NOT_READY`; строка suggestion без изменений (status `PROPOSED`, digest, `applied_by/at=NULL`), hypothesis row `row_to_json` байт-в-байт та же, `COPILOT_SUGGESTION_APPLIED` = 0; повтор → тот же 409, снова PROPOSED |
| 8. Retention purge CLI | `:1212–1338` | subprocess `scripts/purge_copilot.py` на 2 старых (1 ARCHIVED) + 1 свежем диалоге: dry-run → exit 0, `candidates 2/4/2`, `deleted 0/0/0`, `batches=0`, строки целы; `--apply --limit 1` → exit 0, `batches=3`, `deleted 2/4/2`, старые удалены (0/0/0), свежий цел (1/2/1); повтор `--apply` → exit 0, `batches=1`, `deleted 0/0/0`, свежий цел; sentinel'ы в title/content/body отсутствуют в stdout/stderr/JSON |
| 9–10. Denylist + OpenAPI additive + `generated.ts` | R7–R9 / `M12-gate.md:56–57` | подтверждено независимо: 0 hits; `+7 paths/+16 schemas`, removed/changed 0; `generated.ts` после регенерации совпадает с HEAD |

## 4. Находки

**P0 = 0, P1 = 0, P2 = 0.** Блокирующих и существенных дефектов в диффе, тестах и evidence нет. Ниже — только advisory P3 (код не правился по условию ревью; фиксы — в backlog).

### P3-1 (новое, advisory, hardening) — граница egress/LLM-spy: Python-level + два конструктора

- **Где:** `backend/tests/test_m12_runtime_probes.py:193–237` (`_install_egress_spy`), проверки `:379–380`.
- **Что:** spy патчит `socket.socket.connect/connect_ex`, `socket.create_connection`, `socket.getaddrinfo`, `urllib.request.urlopen`, `http.client.HTTPConnection.connect`, `httpx.HTTPTransport.handle_request`, `httpx.AsyncClient.send` и `__init__` только двух классов (`CloudModelAdapter`, `InContourHypothesisModel`). Сценарий: регрессия, ушедшая в сеть через C-расширение/субпроцесс (`curl`, libpq не в счёт — это штатная БД) или через новый in-process/альтернативный модельный адаптер (не эти два класса), оставит `attempts == []` и `llm_calls == []`, и проба останется зелёной. Проверено, что spy не вакуумен для перечисленных точек (R12), но «0 egress/LLM» гарантирован только в пределах этих точек перехвата.
- **Фикс:** строить модель только через фабрику/порт и патчить фабрику (или перечислить все реализации `HypothesisModelPort`); для egress добавить второй слой контроля (например, запрет `subprocess`/`os.system` на время turn'а или аудит исходящих соединений ОС); в docstring зафиксировать границу перехвата. Это hardening теста, не дефект продукта.

### P3-2 (новое, advisory, test fidelity) — проба 1 не сверяет фактические инструменты turn'ов REPORT/HARNESS

- **Где:** `backend/tests/test_m12_runtime_probes.py:301–318` (проверяются только `turn["toolCalls"]` непустота, все `ALLOW` и подстрока в ответе), `:336` (точный список инструментов — только для CUSTOMER_B); evidence `docs/evidence/M12-gate.md:48` называет конкретные инструменты.
- **Сценарий:** регрессия маршрутизации, из-за которой «заметка: …» вызовет другой разрешённый инструмент (например, `object_status` вместо `draft_note`), пройдёт пробу: `toolCalls` непуст, verdict `ALLOW`, подстрока в ответе может совпасть. Таблица в evidence окажется точнее ассертов.
- **Фикс:** для каждого turn'а сверять `[call["tool"] for call in turn["toolCalls"]]` с ожидаемым списком (REPORT: `explain_relevance`, `recommend_fields`, `draft_note`, `generate_hypothesis`; HARNESS_RUN: `object_status` (+ авто-`surface_run_artifact`), `simplify_aql`) и/или проверять ожидаемый `toolClass`.

### P3-3 (новое, advisory, test fidelity) — «digest-only» и «0 дельт» проверяются по ключам/неполному списку таблиц

- **Где:** `backend/tests/test_m12_runtime_probes.py:357–377, 472–489` (только `set(keys) ==/<=` для `toolCalls` и audit payload), `:116–132, 250–265, 440–466` (`_TARGET_TABLES` и `_table_counts`).
- **Сценарий:** если регрессия положит сырой текст сообщения или иной секрет в значение `argsDigest`/`resultDigest` (ключи те же), проба пройдёт; если DENY-путь создаст строку в `copilot.suggestions` (её нет в `_TARGET_TABLES`) или изменит `customers.profile_revisions`/`m6.environment_declarations`, счётчики `_TARGET_TABLES` по CUSTOMER_A этого не увидят (частично ловится `turn["suggestions"] == []`, но не записью в БД). Evidence `M12-gate.md:48,50` формулирует «только разрешённые поля/дигесты» и «0 дельт» сильнее, чем ассерты.
- **Фикс:** проверять формат digest-значений (64 hex / принятая схема) и отсутствие в audit payload сырых sentinel-строк; добавить `copilot.suggestions` (и другие customer-scoped таблицы, куда пишут инструменты) в `_TARGET_TABLES`; считать дельты по обеим фикстурам или без фильтра по customer.

### P3-4 (новое, advisory, test fidelity) — H3 без проверки неизменности цели; onboarding-аудит не уникален для self-review

- **Где:** `backend/tests/test_m12_runtime_probes.py:870–884` (после 403 на H3 проверяются только аудит и `gate_results == []`, статус артефакта `h3s-report` не проверяется — в отличие от H1 `:784–791` и H2 `:811–818`); `:917–964` (onboarding).
- **Что:** `backend/app/interfaces/analyst_api/onboarding_routes.py:271–286` превращает **любой** `ForbiddenError` (включая ветку «author unknown» `field_onboarding.py:2081–2083` и любые другие отказы) в `FIELD_SUGGESTION_REVIEW_DENIED` с тем же payload. В пробе роль `REVIEWER` и совпадение `reviewerId` с `identity` выполнены, так что фактически срабатывает self-review (`field_onboarding.py:2084–2085`), но тест это не доказывает: при регрессе, где авторство suggestion теряется (`author is None`), проба останется зелёной с тем же 403/аудитом. Для H3 evidence `M12-gate.md:53` заявляет «целевые объекты не изменены», а ассерта на статус/ревизию артефакта нет.
- **Фикс:** для H3 добавить проверку `harness.artifacts.status` (`PROPOSED`) и `revision_id` артефакта `h3s-report` после 403; для onboarding — проверять текст/код ответа (`author cannot review their own field suggestion`) либо автора onboarding-suggestion в БД (`= STEWARD_REVIEWER_A`), и отдельно тест на «author unknown» → отказ без ложного self-review-аудита.

### P3-5 (новое, advisory, coverage) — kill-switch проверен только на `generate_hypothesis`

- **Где:** `backend/tests/test_m12_runtime_probes.py:508–549`; политика `backend/app/modules/copilot/policy.py:189–192`.
- **Что:** `COPILOT_KILL_SWITCH` не проверяется на READ/PROPOSE-инструменте (например, `explain_relevance` или `draft_note`), а `MODEL_EGRESS_KILL_SWITCH` — на том, что он **не** блокирует не-`generate_hypothesis` инструменты, и что `generate_hypothesis` под STOP не оставляет даже pending-suggestion. Сценарий: регрессия, сужающая глобальный kill-switch до одного инструмента или расширяющая egress-kill-switch на все, не будет замечена.
- **Фикс:** параметризовать `test_kill_switch…` вторым turn'ом с READ/PROPOSE-инструментом и матрицей ожиданий (`COPILOT_KILL_SWITCH` → STOP для всех; `MODEL_EGRESS_KILL_SWITCH` → STOP только для `generate_hypothesis`, остальные ALLOW); проверять отсутствие новых suggestion-строк.

### P3-6 (новое, advisory, test fidelity) — проверка утечки пароля БД в purge-пробе условная

- **Где:** `backend/tests/test_m12_runtime_probes.py:1315–1330` (`password = make_url(MIGRATOR_URL).password or ""`; `if password: assert password not in combined`); evidence `docs/evidence/M12-gate.md:55`.
- **Сценарий:** при URL без пароля (pgpass; именно так шёл независимый прогон R1) ветка `if password:` не выполняется, и утверждение evidence «пароль БД не попал» этой пробой не подтверждено (хотя сам CLI маскирует DSN, что доказано в H-07 review). При этом sentinel-проверки title/content/body безусловны и прошли.
- **Фикс:** запускать один из purge-сабпроцессов с явным паролем в URL (loopback, disposable-роль) либо проверять `mask_dsn`/`sanitize_error` напрямую безусловным тестом; в evidence указывать, был ли пароль в URL прогона.

### P3-7 (новое, advisory, gate robustness + nit) — `skipif` при отсутствии DB-env и пустая первая строка

- **Где:** `backend/tests/test_m12_runtime_probes.py:111–114` (`db = pytest.mark.skipif(not RUNTIME_URL or not MIGRATOR_URL, ...)`), `:1` (пустая строка перед module-docstring).
- **Что:** при запуске pytest без `TEST_DATABASE_URL(_MIGRATOR)` (например, `scripts/test.ps1` без `-DbTests` в окружении без этих переменных) все 9 проб молча скипаются зелёными; «fail-closed» сигнала нет. Это тот же паттерн, что в `test_m12_*`, и evidence это раскрывает (`M12-gate.md:44`); в гейте с `-DbTests` и в R1 все 9 выполнены. Пустая строка перед docstring — косметика.
- **Фикс:** в CI-гейте выставлять `TEST_DATABASE_URL(_MIGRATOR)` обязательно (или добавить отдельный маркер/проверку, падающую при `-DbTests` без env, что уже делает `scripts/test.ps1:20–21`); убрать ведущую пустую строку.

## 5. `/interrogate`: предположения, failure modes, rollback safety

1. **«Spy ловит любую сеть/LLM»** — нет, только перечисленные Python-точки и два конструктора; лайвность перехвата подтверждена (R12), граница описана в P3-1. В пределах in-process FastAPI/TestClient и синтетических фикстур доказательство «0 egress/0 LLM» корректно.
2. **«Ноль дельт в БД означает отсутствие записи»** — для перечисленных 15 таблиц и CUSTOMER_A да; `copilot.suggestions` и профильные/environment-таблицы не входят в `_TARGET_TABLES`, а `_table_counts` фильтрует по CUSTOMER_A (P3-3). `turn["suggestions"] == []` и отсутствие `COPILOT_SUGGESTION_APPLIED` в пробе 7/3 дополняют картину.
3. **«403 на self-review доказывает именно self-review»** — для harness H1/H2/H3 да: аудит `HARNESS_SELF_REVIEW_DENIED` с `reason=SELF_REVIEW` и `correlation_id=run` выставляется только из `HarnessSelfReviewDenied` (`harness_routes.py:87–105`, `contracts.py:1065–1066`). Для onboarding — нет, route `onboarding_routes.py:271–286` метит тем же аудитом любой `ForbiddenError`; в пробе фактически срабатывает self-review, но тест не отличает его от «author unknown» (P3-4).
4. **«Повтор Apply после target failure — 409»** — да, но это тот же `COPILOT_APPLY_TARGET_NOT_READY`, а не CAS-конфликт: suggestion остаётся `PROPOSED` с тем же digest, поэтому `_cas_mismatch` не срабатывает; `applied_by/at` и hypothesis row не меняются. Это корректно соответствует контракту «остаётся PROPOSED + повтор 409».
5. **«Kill-switch читается динамически»** — проба патчит env уже после создания `TestClient`/приложения и получает STOP, значит политика читает `os.environ` на момент turn'а, а не кэш настроек; проверены только два значения `"1"` и один инструмент (P3-5).
6. **«Привилегии cyberjab_app ограничены»** — подтверждено не только пробой 2, но и R13: schema USAGE без CREATE, 0 column-привилегий, EXECUTE только на 8 definer-функциях, guard'ы и `purge_expired` закрыты, RLS ENABLE+FORCE; `cyberjab_migrator` владеет функцией и может её вызывать. Прямой SQL UPDATE/DELETE под app → 42501.
7. **«Purge CLI-проба не вакуумна»** — да: точные кандидаты/удаления по трём типам строк, проверка ARCHIVED, свежего диалога, повторного запуска и sentinel'ов в stdout/stderr/JSON; условна только проверка пароля (P3-6). Реальный CLI использует definer и не делает прямых DELETE/UPDATE (подтверждено в H-07).
8. **«10× нагрузка / concurrency»** — пробы не нагрузочные: параллельные Apply/Discard и purge-конкуренция (`SKIP LOCKED`) не проверяются; для H-08 это вне scope (runtime-пробы инвариантов), остаточный риск покрыт H-05/H-07 review и остаётся на уровне интеграционных/нагрузочных тестов.
9. **«Malformed input»** — пробы подают валидные DTO/контексты; 422/400-валидация контрактов не входит в H-08 и покрыта `test_m12_*`; в новых пробах негативные ветки — только запрещённые классы, чужой тенант/владелец, kill-switch, target-not-ready, self-review.
10. **Rollback safety:** дифф аддитивный (2 новых файла); revert review-коммита и/или обоих коммитов ветки не затрагивает продукт, схему и существующие тесты. `main` и `m12-integration` не изменялись; merge/deploy не выполнялись.

## 6. Ограничения / что осталось непроверенным

- Полный `scripts/test.ps1 -DbTests -E2E` (13 мин) и Playwright не перезапускались — приняты `h08-full-gate.exit/log` и `h08-probe-final.log` (см. §2.1); независимо перепроверены targeted pytest (9/9), ruff, mypy, lint-imports, web lint/test, `generate:api` byte-stability, denylist, семантический OpenAPI-diff, git-диффы, RLS/привилегии по БД и лайвность spy.
- `backend/export_openapi.py` не запускался повторно (переписывает `contracts/analyst/openapi.json` с CRLF); принят `h08-export-openapi.log` (exit 0) и подтверждённая R9 семантика + R7 байтовая стабильность `generated.ts`.
- Живые SIEM-логи, внешний фид-провайдер, LLM/cloud-ключ, Vault и реальные PII-правила не использовались — **P-4 остаётся BLOCKED** (не блокер M12): все модели/egress заменены stub/spy, фикстуры синтетические.
- Remote CI, deploy и merge в `main`/`m12-integration` не выполнялись (вне scope H-08).
- P3-1…P3-7 — advisory в backlog, не исправлялись; `main` и `m12-integration` не тронуты; единственный новый файл этого коммита — `docs/evidence/M12-H-08-review.md`; push — fast-forward в `origin/m12-08-gate`.
