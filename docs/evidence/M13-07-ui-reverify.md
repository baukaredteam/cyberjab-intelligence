# M13 H-07 — независимая ре-верификация round 2 (Verifier)

- **Вердикт: READY** — P0 = 0, P1 = 0, **P2 = 0**, P3 = 0. P2-1 (русские подписи вердикта в `triage-status`), P3-1 (заголовок пустого состояния) и P3-2 (строки ошибок экспорта по H-01 §3.4) подтверждены исправленными и в unit-тестах, и в реальном runtime; регрессий нет.
- **Проверенный HEAD:** `3076049765f972cd20507b535f896fc6ff9579f6` (`origin/m13-07-ui` = HEAD до моего docs-коммита), ветка `m13-07-ui`, worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-07`; worktree был чист. Мой коммит поверх `3076049` добавляет только этот файл; product-код, тесты, контракты, миграции, e2e-спеки и CSS не изменялись; push только в `origin/m13-07-ui`; merge в `m13-integration`/`main` не выполнялся.
- **База:** `59aac73cfacc23902fcaae71706883b2bab67f2a` (`m13-integration`, merge H-05 + H-06, head миграции `0048`).
- **Предыдущий раунд:** `ac5d645` → BLOCKED (P2 = 1 `triage-status`, P3 = 2 advisory), evidence `docs/evidence/M13-07-ui-verify.md`; rework-коммит кандидата `3076049` (P2-1 + P3-1 + P3-2, `docs/evidence/M13-H-07-ui-rework.md`).
- **Окружение:** Windows, PostgreSQL 18, disposable `cyberjab_test` (head `0048`); HTTP/UI — `cyberjab_app` (RLS активна), seed/cleanup/аудит — `cyberjab_migrator`. Браузер: Chromium (Playwright 1.57.0) headless, реальные backend (`uvicorn app.main:create_app --factory`, `APP_ENV=development`, `AUTH_MODE=mock`, `ENABLE_DEV_IDENTITY=1`, `127.0.0.1:8000`) и Vite dev (`127.0.0.1:5173`, proxy `/api`).
- **Артефакты вне репозитория:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\verify-m13-07-r2\` — `h07_reverify_probe.mjs`, `seed.sql`, `probe.log`, `probe-summary.txt`, `prepare.log`, `gate.log`, `gate-exit.txt`, `denylist-manual.log`, `denylist-official.log`, `denylist_manual_r2.mjs`, `evidence\probe-report.json`, `evidence\backend.out.log`, `evidence\backend.err.log`, `evidence\frontend.out.log`, `evidence\frontend.err.log`, `evidence\downloads\*`, скриншоты `evidence\360-reports.png`, `evidence\360-reports-triaged.png`, `evidence\360-intelligence-notification-top.png`, `evidence\360-intelligence-notification.png`.

## 1. Дифф rework, CLEAN и замороженные файлы

| # | Команда | Exit | Факт |
| --- | --- | --- | --- |
| D1 | `git fetch origin; git rev-parse HEAD origin/m13-07-ui 59aac73; git status --porcelain=v1 -b` | **0** | `HEAD = origin/m13-07-ui = 3076049765f972cd20507b535f896fc6ff9579f6`; база `59aac73…`; worktree чист (`## m13-07-ui...origin/m13-07-ui`) |
| D2 | `git diff --stat 5186e45..3076049`; `git diff --numstat 5186e45..3076049` | **0** | ровно 7 файлов, `+208/−11`: `DeliveryHistory.tsx` +11/−4, `DeliveryHistory.test.tsx` +32/−1, `ExportPanel.tsx` +20/−1, `ExportPanel.test.tsx` +27/−3, `ReportsPage.tsx` +1/−1, `ReportsPage.test.tsx` +5/−1, `docs/evidence/M13-H-07-ui-rework.md` +112/−0. Других файлов в rework-диффе нет |
| D3 | `git diff --exit-code 5186e45 -- apps/analyst-web/src/styles.css` | **0** | CSS rework'ом не тронут (стили H-07 из `f488c36` остались как были) |
| D4 | `git diff --exit-code 59aac73 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend apps/analyst-web/e2e` | **0** | 0 изменений: OpenAPI, `generated.ts`, backend/миграции, существующие e2e-спеки не тронуты |
| D5 | `git diff --check 5186e45..3076049`; `git diff --check` | **0** | whitespace-ошибок нет |
| D6 | `rg -n "dangerouslySetInnerHTML\|innerHTML" apps/analyst-web/src/pages/ReportsPage.tsx apps/analyst-web/src/features/products apps/analyst-web/src/api/deliverables.ts apps/analyst-web/src/pages/IntelligencePage.tsx` | **1 (rg: совпадений нет)** | вывод пуст, 0 совпадений |
| D7 | `git diff --name-status 59aac73..3076049` | **0** | полный дифф H-07: 17 файлов, `+2576/−129` (feat `f488c36` 11 файлов `+2107/−129`, docs `5f685b8`/`ac5d645`/`5186e45`/`3076049` — только `docs/evidence/*`); новых файлов вне ожидаемых нет |

## 2. Обязательные статические гейты

| # | Команда | Exit | Фактические счётчики |
| --- | --- | --- | --- |
| G1 | `pnpm --dir apps/analyst-web lint` | **0** | `$ eslint .`, без замечаний |
| G2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 25 passed (25)`, `Tests 201 passed (201)`, `Duration 1.62s` (+1 тест-файл/5 тестов к прошлому раунду: 25/201) |
| G3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`: `✓ 207 modules transformed`, `dist/index.html 0.47 kB`, `dist/assets/index-CNxRgUHf.css 43.72 kB`, `dist/assets/index-DTbiCfqN.js 554.53 kB`, `✓ built in 390ms` (прежний warning о chunk >500 kB) |
| G4 | `rg -n "dangerouslySetInnerHTML\|innerHTML" …` | **1** | 0 совпадений (см. D6) |
| G5 | `git diff --exit-code 59aac73 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend apps/analyst-web/e2e` | **0** | см. D4/D5 |
| G6 | `git diff --check` | **0** | см. D5 |
| G7 | Unit-покрытие целевых строк (`DeliveryHistory.test.tsx`, `ExportPanel.test.tsx`, `ReportsPage.test.tsx`) | **0** (в составе G2) | `triage-status`: ожидания `TRIAGED · Полезно/Бесполезно/Нужно уточнить\/продолжить · … · actor` для всех трёх кодов, запрет `· USEFUL ·`/`· <код> ·`, кейс `verdict=null → TRIAGED · — · — · —`; `exportErrorMessage`: точные строки 403/404/PROVENANCE_MISMATCH/NOT_APPROVED/STALE_REVISION + 403/404 без тела + `correlation_id` для 403 + неизменный fallback 500; `ReportsView`: «Пока нет отчётов и уведомлений», запрет старой фразы, подсказка «Утверди гипотезу…уведомление из разведданных…хант с H3 ACCEPT», `empty-state` есть, карточек 0 |

## 3. Denylist

- Официальный `node scripts\denylist-scan.mjs --require-all <7 изменённых файлов>` → **exit 2**: denylist не настроен (`usage…`, `.denylist-terms` отсутствует) — как и в прошлом раунде.
- Ручной скан добавленных строк (`verify-m13-07-r2/denylist_manual_r2.mjs`, 12 паттернов: private key, AWS/GitHub/Slack/Google keys, JWT, `sk-`-литерал ≥16 симв., vault-схема, URL с паролем, literal `password/secret/api_key/token=`, `Bearer`-литерал, сертификат):
  - rework `5186e45..3076049`: `ADDED_LINES 208`, `HITS 0`, подозрительных имён файлов нет;
  - полный `59aac73..3076049`: `ADDED_LINES 2576`, `HITS 1` — единственное совпадение: vault-схема (литерал схемы) в пояснительной фразе «секреты/… не р…» файла `docs/evidence/M13-07-ui.md` (не секрет и не ссылка); реальных секретов/сырых логов — **0**, `.log`/`.env`/ключей среди изменённых файлов нет;
  - этот файл проверен тем же набором паттернов: `HITS 0`.

## 4. Независимая браузерная/runtime-проба

**Способ.** Собственный harness `verify-m13-07-r2/h07_reverify_probe.mjs` (обновлённые ожидания round-2 + расширенные проверки: все три подписи вердикта в runtime, точные строки экспорта, 404 экспорта). Свежая disposable-БД: `EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs` → **exit 0** (`new match revisions: 12`, `alembic current → 0048 (head)`, `M3 test database prepared at head 0048.`). Своя синтетическая организация `M13H07 Verify Org` (`…07c000`) с доступом только для `analyst@cyberjab.local` и `reviewer@cyberjab.local`; собственные synthetic report/revision/profile/match/матч-ревизии, `ANALYSIS_BRIEF` (APPROVED-гипотеза, 4 source-refs), `HUNT_REPORT` с H3 ACCEPT (2 артефакта) и «битый» `HUNT_REPORT` без H3 gate; `INTEL_NOTIFICATION` создаётся через UI. Seed — только `cyberjab_migrator`; HTTP — `cyberjab_app` (RLS).

**Результат:** `PROBE_OK checks=113 failed=0`, **exit 0** (`probe.log`, `evidence\probe-report.json`, сводка `probe-summary.txt`). Все 113 проверок PASS.

**Реальные ответы backend vs точечные intercept'ы (оговорка честности).** Все успешные и основные негативные ветки получены от **реального backend** на реальной БД: создание/идемпотентность уведомления и 409 `INVALID_PROVENANCE`, 403 автора на всех трёх типах, 409 `PROVENANCE_MISMATCH` битого HUNT (автор и reviewer), 200 экспорта и скачивания (md/json), 201 доставок, 200 триажа всех трёх вердиктов, 409 `FEEDBACK_ALREADY_TRIAGED` из второй вкладки. Через `page.route` подменялись только недостижимые без гонки/удаления UI-ошибки: 404 на POST уведомления (1 запрос), 404 и 422 на POST триажа (по 1), 500 на GET `/deliverables` (на время проверки баннера), **404 на POST экспорта** (1 запрос, новый в этом раунде — для точной строки `NOT_FOUND`; для этого потребовалось бы удалить продукт в полёте).

### 4.1 P2-1 — `triage-status`: русские подписи в реальном DOM

| Проверка | Факт (реальный backend + Chromium) |
| --- | --- |
| Доставка INTEL (`delivery-record`) | POST `/products/{intelPid}/deliveries` → 201, `feedback.status="DRAFT"`, `verdict=null`; `delivery-row` 1, `triage-form` 1, `triage-status` 0; `feedback_tasks.status='DRAFT'`, `feedback_triage` 0 строк |
| Форма триажа | `triage-verdict`: `USEFUL` «Полезно», `NOT_USEFUL` «Бесполезно», `NEEDS_FOLLOWUP` «Нужно уточнить/продолжить» (тот же `VERDICT_LABELS`), по умолчанию `USEFUL`; note `maxlength=2000` |
| 404/422 (intercept) | `triage-error` «Ошибка: Не найдено (NOT_FOUND)…» / «Ошибка: Некорректные данные запроса (VALIDATION)…» + correlation; форма, note и verdict сохранены; `delivery-error` отсутствует |
| Успех `USEFUL` | POST `{verdict:"USEFUL", note:<сырой текст>}` → 200 `TRIAGED`, `verdict=USEFUL`, `triaged_by=reviewer`, `triaged_at` заполнен; форма исчезла, `triage-error` нет; **`triage-status` = `TRIAGED · Полезно · 25.12.2026, 17:56 · e2560c7f-0a04-5155-9862-c4594ae2b1b7`**; сырого `USEFUL` в статусе нет; в БД 1 строка `feedback_triage` (`USEFUL`, actor=reviewer, note очищен `[redacted]`×5 + canary-маркер без URL/email/токена), `feedback_tasks.status` по-прежнему `DRAFT`, аудит `product.feedback.triaged` 1 строка `{feedback_id, delivery_id, verdict}` (3 ключа, без note) |
| `NEEDS_FOLLOWUP` (вторая доставка INTEL по второму артефакту экспорта) | POST `/deliveries` по другому `export_id` (идемпотентность по `export_id`: тот же артефакт → существующая доставка, не новый DRAFT — ожидаемое поведение backend) → 201 DRAFT; POST `{verdict:"NEEDS_FOLLOWUP", note:null}` → 200; на карточке 2 статуса: **`TRIAGED · Нужно уточнить/продолжить · 25.12.2026, 17:56 · e2560c7f-…`** и `TRIAGED · Полезно · 25.12.2026, 17:56 · e2560c7f-…`; сырого `NEEDS_FOLLOWUP` в DOM нет; в БД 1 строка `feedback_triage` (`NEEDS_FOLLOWUP`, reviewer), задача `DRAFT` |
| `NOT_USEFUL` (HUNT, пустая заметка) | POST `{verdict:"NOT_USEFUL", note:null}` → 200, в БД `note IS NULL`; **`triage-status` = `TRIAGED · Бесполезно · 25.12.2026, 17:56 · e2560c7f-0a04-5155-9862-c4594ae2b1b7`**; сырого `NOT_USEFUL` нет |
| Повтор 409 (вторая вкладка со «старым» DRAFT) | POST → 409 `CONFLICT` / `FEEDBACK_ALREADY_TRIAGED` + `correlation_id`; `triage-error` = «Ошибка: Обратная связь уже обработана (FEEDBACK_ALREADY_TRIAGED) · Код обращения: …»; после `load()` форма исчезла, **`triage-status` = `TRIAGED · Полезно · 25.12.2026, 17:56 · e2560c7f-…`**, баннер остался, в БД по-прежнему 1 строка триажа, задача `DRAFT` |
| Формат | Соответствует H-01 §3.5: `TRIAGED · {русская подпись} · {дд.мм.гггг, чч:мм} · {actor}`; actor — полный `triaged_by` UUID (H-01 допускает) |
| `verdict=null` | В реальном backend `TRIAGED` без вердикта не возникает; подтверждено unit-тестом: `TRIAGED · — · — · —` |

### 4.2 P3-1 — пустое состояние `ReportsPage`

- Под `limited@cyberjab.local` (нет продуктов): `empty-state` отрисован; текст = **«Пока нет отчётов и уведомлений»** + подсказка **«Утверди гипотезу, создай уведомление из разведданных или заверши хант с H3 ACCEPT — результаты появятся здесь.»**; старой фразы «Отчётов и уведомлений пока нет» и устаревшей копии («из утверждённых гипотез», «Отправка и доставка в M1 отсутствуют») в DOM нет; `product-list` на месте, `product-card` 0.
- Unit-тест `ReportsPage.test.tsx` проверяет те же строки и отсутствие старой (в составе G2).

### 4.3 P3-2 — строки ошибок `ExportPanel` (H-01 §3.4)

| Действие | Факт |
| --- | --- |
| Автор (analyst) `export-create` на `INTEL_NOTIFICATION` (реальный 403) | `export-status` нет, кнопка снова активна; **`export-error` === «Экспорт доступен только второму человеку (FORBIDDEN) · 42bba2f7-98fa-45b7-92aa-c4884a08109c»** (точное сравнение с `message (CODE) · correlation_id`) |
| Автор на `HUNT_REPORT` (валидный) | **«Экспорт доступен только второму человеку (FORBIDDEN) · ec2e31aa-426b-4089-998e-abe042f98186»** |
| Автор на `ANALYSIS_BRIEF` | **«Экспорт доступен только второму человеку (FORBIDDEN) · 1b234d9b-9db7-424a-91fb-816dedb1b7ea»** |
| Автор на битом `HUNT_REPORT` (без H3 ACCEPT) — реальный 409 | **«Провенанс не подтверждён (PROVENANCE_MISMATCH) · 3237e510-1ecd-4fd3-afb2-659b156a4a20»** |
| Reviewer на битом `HUNT_REPORT` — реальный 409 | **«Провенанс не подтверждён (PROVENANCE_MISMATCH) · ac9ca338-e68f-4692-b0fd-ef631b76e461»**; 0 артефактов экспорта у битого продукта |
| Reviewer: 404 на POST экспорта (intercept 1 запроса) | **«Продукт, ревизия или экспорт не найдены (NOT_FOUND) · verify-h07-404-export»**; 0 артефактов |
| БД после 403/409/404 автора и reviewer | 0 строк `products.export_artifacts` по всем 4 продуктам до легитимных экспортов reviewer |
| Reviewer: легитимные экспорты (регрессия) | `ANALYSIS_BRIEF` md: 200 + download, 4 source-refs (`report/profile/match/hypothesis`); `INTEL_NOTIFICATION` md/json: 200 + download, md содержит `# {title}`, body, `- report/… - match/…`, JSON `schema=product-export/v1`, `source_refs=[report,match]` (файл и API), в БД 2 артефакта (json, md) от reviewer; `HUNT_REPORT` md/json: 200 + download, 2 artifact-refs в сохранённом порядке `[ART2, ART1]` (файл, JSON и API); `export-status` = «Экспорт {id}: {digest12}…» |
| `NOT_APPROVED` и `STALE_REVISION` | Подтверждены unit-тестом (`exportErrorMessage`: «Экспорт не одобрен (NOT_APPROVED)», «Ревизия устарела (STALE_REVISION)») и одним и тем же маппингом `EXPORT_ERROR_LABELS`; живой runtime-сценарий для этих двух состояний в пробе не поднимался (нет продукта в таком состоянии), fallback 500 → «Ошибка экспорта»/`formatApiFailure` не изменён |

### 4.4 Регрессионный свип остальных пунктов H-07 (все PASS)

| Область | Факт |
| --- | --- |
| (a) `IntelligencePage` | лента: «M13H07 LONG …» (300 симв.), «M13H07 second match report», «M13H07 invalid provenance report», «M13H07 effective revision report»; `NO_MATCH` не в основном списке, `UNKNOWN` в `needs-context`; у отчёта с длинным заголовком нет анализа/гипотезы; drawer → «Обзор» → `intel-notification-open` видна без анализа; форма: outcome `Итог матча: MATCH`, title prefill ровно 300 (`maxlength=300`), body пуст (`maxlength=20000`), create disabled; POST `{match_revision_id: MR_LONG, title, body}` → 200, ревизия 1, `intel-notification-result` «…ревизия 1», ссылка «Открыть в Отчётах» `href="/reports"`; в БД `INTEL_NOTIFICATION`, `hypothesis_id IS NULL`, `harness_run_id IS NULL`, `source_refs=[report,match]`, аудит `product.intel_notification.draft_created`; повтор идемпотентен; 409 `INVALID_PROVENANCE` на битом отчёте — `intel-notification-error` «Провенанс не подтверждён (INVALID_PROVENANCE)» + код обращения, форма активна; 404 (intercept 1 POST) — «Не найдено (NOT_FOUND)» + `verify-h07-404-intel`; эффективная ревизия: у матча E `current` rev2 (`NO_MATCH`), `effective` rev1 (`MATCH`) — drawer показывает `MATCH`, POST получает `MR_EFF1`, продукт привязан к `MR_EFF1`; сброс формы при смене матча/повторном открытии |
| (b) `ReportsPage` | 1 `product-list`, 5 `product-card`: `ANALYSIS_BRIEF` 1, `INTEL_NOTIFICATION` 2, `HUNT_REPORT` 2; `data-product-type` совпадает; бейджи «По гипотезе» / «Из разведданных» / «Отчёт ханта»; refs: ANALYSIS — 4 строки «Отчёт/Профиль/Матч/Гипотеза {rev8}… · {digest12}…» (без «Артефакт»), INTEL — только report+match, HUNT — только 2 строки «Артефакт: {id} ({digest12}…)» в порядке ART2, ART1; в каждой карточке ровно `export-panel` и `delivery-history`; XSS-payload в теле INTEL отрисован буквально в `<p>`, в `article` 0 `img/script`, `window.__h07xss === undefined`; при intercept 500 на GET `/deliverables` — `error-banner` (`role=alert`) «Internal server error» + `verify-h07-load-error`, карточек 0, после снятия и reload карточки восстанавливаются |
| (d) `DeliveryHistory` (кроме 4.1) | `delivery-load` → `delivery-export` (2 опции у INTEL), `delivery-note` (`maxlength=2000`), `delivery-empty` «Доставок пока нет» у ANALYSIS; заметка доставки с URL/email/синтетическим `sk-`-токеном очищена сервером (`[redacted]`×3, без URL/email/токена) и так отрисована; HUNT-доставка с пустой заметкой → 201, `note=null` |
| (e) DOM hygiene / консоль | после триажа: в DOM (текст + значения `input/textarea`) нет canary, vault-ссылок, `sk-`-литералов, URL/email/токенов, `api_key=`/`Bearer`-литералов, стек-трейсов (`leaked: []`), `window.__h07xss === undefined`, инъектированных `article img/script` — 0. `pageA`: `pageerror` 0, `requestfailed` 0, `console.error` — только ожидаемые статусы намеренных негативов: `intel-notifications:409 ×1`, `:404 ×1`, `exports:403 ×3`, `exports:409 ×2`, `exports:404 ×1` (intercept), `deliverables:500 ×2` (StrictMode), `triage:404 ×1`, `triage:422 ×1`; до первого негатива консоль чиста. `pageB`: до stale-submit чисто, после — только `triage:409 ×1`; `pageerror`/`requestfailed` 0 |
| (f) 360×800 | `/reports` (5 карточек, 2 открытые DRAFT-формы): `innerWidth=360`, `documentElement.scrollWidth=360`, `body.scrollWidth=360`, `clientWidth=360`, видимых контролов 59, обрезанных 0; `/reports` после триажа: **3 строки `triage-status`** (Полезно / Нужно уточнить/продолжить / Бесполезно), каждая `left=42 right=318 width=276`, `scrollWidth=360 <= innerWidth+1`, `clipped=[]`; `/intelligence/{report}` с открытой формой: `doc/body scrollWidth=360`, контролы формы видимы и не обрезаны, `clippedButtons=[]` |
| Итог БД пробы в своём namespace | `intelProducts=2`, `huntProducts=2`, `analysisProducts=1`, `triageRows=3`, `outbox=0`, `head=0048`; очистка namespace выполнена prepare'ом полного гейта (см. §5) |

Скриншоты 360×800: `verify-m13-07-r2/evidence/360-reports.png`, `360-reports-triaged.png`, `360-intelligence-notification-top.png`, `360-intelligence-notification.png`.

## 5. Полный гейт `scripts\test.ps1 -DbTests -E2E`

Один прогон: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` (env `TEST_DATABASE_URL` / `TEST_DATABASE_URL_MIGRATOR` задан; лог `verify-m13-07-r2/gate.log`, код — `gate-exit.txt`).

| # | Этап | Exit | Фактические счётчики |
| --- | --- | --- | --- |
| G1 | Полный гейт (один прогон; elapsed **1073.9s**) | **0** | `All requested test suites passed.` |
| G1.1 | Prepare ×2 (перед pytest и перед Playwright) | **0** | каждый: `new match revisions: 12`, `alembic current → 0048 (head)`, `M3 test database prepared at head 0048.` |
| G1.2 | SQL probes `0027–0048` | **0** | **21/21** `ALL … CHECKS PASSED`: 0027 assessment, 0027 review policy, 0028 hypothesis validation, 0029 provider budget, 0030 approved export, 0031 delivery/feedback, 0032 scoped FTS, 0033 relational memory, 0034 environment, 0035 feed, 0036 onboarding, 0037 agent, 0040 egress, 0041 link, 0042 tenant report, 0043 agent control, 0044 hunt hypothesis, 0045 harness, 0046 HUNT_REPORT, 0047 copilot, 0048 intel notification (`psql:… ERROR`-строки в логе — ожидаемые негативные кейсы самих probe'ов) |
| G1.3 | Backend pytest | **0** | `1911 passed, 3 warnings in 823.54s (0:13:43)` |
| G1.4 | Vitest | **0** | `Test Files 25 passed (25)`, `Tests 201 passed (201)`, `Duration 1.77s` |
| G1.5 | Playwright (все существующие спеки, 20 тестов) | **0** | `20 passed (3.1m)`; включая `m1-runtime.spec.ts`, `m10-demo.spec.ts` ×3, `m10-hunt-ui.spec.ts` ×5, `m11-demo.spec.ts` ×2, `m11-runtime.probe.spec.ts` ×2, `m12-copilot.spec.ts`, `m2-customer-knowledge.spec.ts`, `m6-r4-commit-before-response.spec.ts`, `m7-feed-onboarding-agents.spec.ts` ×3, `m9-06-ui.spec.ts` — UI-регрессий нет |
| G2 | Пост-гейт проверка | **0** | `alembic_version=0048`; в моём namespace `org_rows=0`, `org_products=0`, `org_feedback=0` (seed/cleanup выполнен); `disabled_triggers=0`; `git status --porcelain=v1 -b` → чисто, `HEAD = origin/m13-07-ui = 3076049…`; `git diff --exit-code 59aac73 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend apps/analyst-web/e2e` → 0 |

## 6. Находки

**P0 = 0, P1 = 0, P2 = 0, P3 = 0.** P2-1, P3-1 и P3-2 закрыты.

- **P2-1 (был BLOCKER) — закрыт.** `DeliveryHistory.tsx` (`VERDICT_LABELS` + `triageStatusText`) отдаёт «Полезно» / «Бесполезно» / «Нужно уточнить/продолжить» / «—»; подтверждено unit (`201 passed`) и реальным DOM на реальном backend для всех трёх вердиктов (`TRIAGED · Полезно · …`, `TRIAGED · Бесполезно · …`, `TRIAGED · Нужно уточнить/продолжить · …`), без сырых кодов; формат и 409-повтор сохранены; 360px не сломан.
- **P3-1 (был advisory) — закрыт.** Заголовок пустого состояния дословно «Пока нет отчётов и уведомлений» + подсказка про три типа; unit и реальный DOM `limited@cyberjab.local`.
- **P3-2 (был advisory) — закрыт.** Строки 403/404/PROVENANCE_MISMATCH/NOT_APPROVED/STALE_REVISION точно по H-01 §3.4 (с кодом в скобках и ` · correlation_id`, где сервер его вернул); 403 автора на всех трёх типах, 409 `PROVENANCE_MISMATCH` (автор и reviewer) и 404 `NOT_FOUND` (intercept) подтверждены в реальном UI; `NOT_APPROVED`/`STALE_REVISION` — unit + общий маппинг; fallback 500 не изменён.

**Наблюдения (не findings, действий не требуют):**
- В `pytest` теперь 3 warning'а вместо 2 (в т.ч. `StarletteDeprecationWarning` про `httpx`/`starlette.testclient`); на результат не влияют.
- `POST /products/{id}/deliveries` идемпотентен по `export_id`: повторная запись с тем же артефактом возвращает существующую доставку (и уже триаженный фидбэк), новая DRAFT-задача появляется только при выборе другого артефакта экспорта — это ожидаемое поведение backend (проверено при расширении пробы).
- `triageStatusText` типизирован `TriageVerdict` (3 кода) + `null`; иных значений backend не возвращает.

## 7. Итог

- **READY.** Все acceptance H-07 и явные UI-контракты H-01 §3.3–§3.5/§4.3 подтверждены независимой браузерной пробой на реальном backend+Vite (`PROBE_OK checks=113 failed=0`, exit 0) и полным гейтом `scripts\test.ps1 -DbTests -E2E` (exit 0, 21 SQL probe, pytest 1911, vitest 25/201, Playwright 20) без регрессий.
- Product-код, тесты, OpenAPI/`generated.ts`, миграции, e2e-спеки и CSS не изменялись; в ветку `m13-07-ui` добавлен только этот evidence-файл; `origin/m13-07-ui == HEAD` после push; merge в `m13-integration`/`main` не выполнялся (следующий шаг — за Chief: merge в `m13-integration`, затем H-08).
- **Не проверялось / вне scope:** живые QRadar/Threadlinqs/LLM/Vault/PII; e2e `m13-cti-loop.spec.ts` (H-08, ещё не написан — может рассчитывать на `triage-status` с «TRIAGED» и «Полезно»); 404/422/500/404-export — точечные intercept'ы (реальный backend этих состояний не вызывал); живой UI для `NOT_APPROVED`/`STALE_REVISION` (только unit + общий маппинг).
