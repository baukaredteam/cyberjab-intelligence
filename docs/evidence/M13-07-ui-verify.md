# M13 H-07 — независимая верификация (Verifier)

- **Вердикт: BLOCKED** — P0 = 0, P1 = 0, **P2 = 1** (UI-контракт `triage-status`: сырой код вердикта вместо русской подписи; ломает план H-08 E2E), P3 = 2 advisory.
- **Проверенный HEAD:** `ac5d645637bfb71b023253d82c6c135ca6484e25` (`origin/m13-07-ui` = HEAD до моего docs-коммита), ветка `m13-07-ui`, worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-07`; worktree чист. Мой коммит поверх `ac5d645` добавляет только этот файл; product-код, тесты, контракты, миграции, e2e-спеки не изменялись; push только в `origin/m13-07-ui`.
- **База:** `59aac73cfacc23902fcaae71706883b2bab67f2a` (`m13-integration`, merge H-05 + H-06, head миграции `0048`).
- **Коммиты кандидата:** `f488c36` (feat: 11 файлов, `+2107/−129`), `5f685b8` (docs evidence: `M13-07-ui.md` + 2 PNG), `ac5d645` (docs CLEAN: только `M13-07-ui-clean.md`, `+37`). `git diff --shortstat 59aac73..ac5d645` → 15 files, `+2212/−129`.
- **Окружение:** Windows, PostgreSQL 18, disposable `cyberjab_test` (head `0048`); HTTP/UI — `cyberjab_app` (RLS активна), seed/cleanup/аудит — `cyberjab_migrator`. Браузер: Chromium (Playwright 1.57.0) headless, реальные backend (`uvicorn app.main:create_app --factory`, `APP_ENV=development`, `AUTH_MODE=mock`, `ENABLE_DEV_IDENTITY=1`) и Vite dev (`127.0.0.1:5173`, proxy `/api` → `127.0.0.1:8000`).
- **Артефакты вне репозитория:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\verify-m13-07\` — `h07_ui_probe.mjs`, `seed.sql`, `probe.log`, `evidence\probe-report.json`, `evidence\downloads\*`, скриншоты `evidence\360-reports.png`, `evidence\360-reports-triaged.png`, `evidence\360-intelligence-notification.png`, `evidence\360-intelligence-notification-top.png`, `gate.log`, `gate-exit.txt`, `prepare-final.log`.

## 1. Дифф, CLEAN и замороженные файлы

| # | Команда | Exit | Факт |
| --- | --- | --- | --- |
| D1 | `git fetch origin; git rev-parse HEAD origin/m13-07-ui 59aac73; git status --porcelain=v1 -b` | **0** | `HEAD = origin/m13-07-ui = ac5d645637bfb71b023253d82c6c135ca6484e25`; база `59aac73…`; worktree чист |
| D2 | `git show --numstat --format='' f488c36 / 5f685b8 / ac5d645` | **0** | feat: 11 TS/TSX/CSS-файлов `+2107/−129` (`deliverables.ts` new +141, `deliverables.test.ts` new +193, `IntelligencePage.tsx` +261/−3, `IntelligencePage.test.tsx` new +366, `ReportsPage.tsx` +114/−43, `ReportsPage.test.tsx` new +168, `DeliveryHistory.tsx` +275/−37, `DeliveryHistory.test.tsx` +266/−5, `ExportPanel.tsx` +75/−39, `ExportPanel.test.tsx` +60/−2, `styles.css` +188); `5f685b8`: только `docs/evidence/M13-07-ui.md` + 2 PNG; `ac5d645`: только `docs/evidence/M13-07-ui-clean.md` |
| D3 | `git diff --name-only f488c36..HEAD`; `git diff --exit-code 5f685b8..ac5d645 -- apps backend contracts scripts` | **0** | после feat-коммита код не менялся; CLEAN `ac5d645` — docs-only (только `M13-07-ui-clean.md`) |
| D4 | `git diff --exit-code 59aac73 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend` | **0** | 0 изменений: OpenAPI, `generated.ts`, backend/миграции не тронуты |
| D5 | `git diff --exit-code 59aac73 -- contracts/operator apps/analyst-web/e2e backend/alembic scripts .github/workflows/ci.yml apps/analyst-web/package.json pnpm-lock.yaml` | **0** | 0 изменений: operator-контракт, чужие e2e-спеки, миграции, скрипты, CI, зависимости/lockfile не тронуты |
| D6 | `git diff --check 59aac73..HEAD` | **0** | whitespace-ошибок нет |

## 2. Обязательные статические гейты

| # | Команда | Exit | Фактические счётчики |
| --- | --- | --- | --- |
| G1 | `pnpm --dir apps/analyst-web lint` | **0** | `$ eslint .`, без замечаний |
| G2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 25 passed (25)`, `Tests 196 passed (196)`, `Duration 1.68s` |
| G3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`: `✓ 207 modules transformed`, `dist/index.html 0.47 kB`, `dist/assets/index-CNxRgUHf.css 43.72 kB`, `dist/assets/index-C_HWzwdd.js 553.85 kB`, `✓ built in 398ms` (только warning о размере чанка >500 kB) |
| G4 | `rg -n "dangerouslySetInnerHTML\|innerHTML" apps/analyst-web/src/pages/ReportsPage.tsx apps/analyst-web/src/features/products apps/analyst-web/src/api/deliverables.ts apps/analyst-web/src/pages/IntelligencePage.tsx` | **1 (rg: совпадений нет)** | вывод пуст, 0 совпадений |
| G5 | `git diff --exit-code 59aac73 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend` | **0** | см. D4 |
| G6 | `git diff --check` | **0** | см. D6 |
| G7 | статический реестр `data-testid` (`verify-m13-07/static_checks.mjs`, 4 исходника H-07) | **0** | `TESTIDS total=34 present=34 missing=[]`; сетевых вызовов сверх 3 разрешённых endpoint'ов в `deliverables.ts` нет (GET `/deliverables`, POST `/customers/{id}/intel-notifications`, POST `/feedback/{id}/triage`; подтверждено также runtime-запросами пробы) |

## 3. Denylist

- `node scripts\denylist-scan.mjs --require-all …` (изменённые исходники) → **exit 2**: `No denylist configured. Set DENYLIST_TERMS, DENYLIST_FILE or create a gitignored .denylist-terms file.` (официальный denylist не настроен, `.denylist-terms` отсутствует).
- Ручной скан добавленных строк `59aac73..HEAD` (`verify-m13-07/static_checks.mjs`, 12 паттернов: private key, AWS/GitHub/Slack/Google keys, JWT, `sk-` литерал, vault-схема, `.log`, `password=`/`secret=`/`api_key=`/`token=` литералы, `Bearer …`): `ADDED_LINES 2212`, `DENYLIST_PATTERN_HITS 1` — единственное совпадение: слово `vault-схема` в пояснительном тексте `docs/evidence/M13-07-ui.md` («в DOM нет секретов/vault-схема/сырых логов»), не секрет и не ссылка. Реальных секретов/сырых логов — **0**; `.log`-файлов среди изменённых нет. Строки этого verify-файла проверены тем же набором паттернов (`scan_file.mjs`): 1 совпадение — имена артефактов `probe.log`/`gate.log` в списке путей, секретов нет.

## 4. Независимая браузерная/runtime-проба

**Способ.** Собственный harness `verify-m13-07/h07_ui_probe.mjs` (вне репозитория) на свежеподготовленной disposable-БД (`EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs` → exit 0, `new match revisions: 12`, `alembic current → 0048 (head)`). Своя синтетическая организация `M13H07 Verify Org` (`…07c000`) с доступом только для `analyst@cyberjab.local` и `reviewer@cyberjab.local`; собственные report/report_revision/profile_revision/match/match_revision, `ANALYSIS_BRIEF` (APPROVED-гипотеза, 4 source-refs), `HUNT_REPORT` с H3 ACCEPT (2 артефакта, gate `details` указывает на product/revision/digest) и «битый» `HUNT_REPORT` без H3 gate; `INTEL_NOTIFICATION` создаётся через UI. Seed — только `cyberjab_migrator` (`seed.sql`), HTTP — `cyberjab_app` (RLS). После прогона: `intelProducts=2, huntProducts=2, analysisProducts=1, triageRows=2, outbox=0, head=0048` (остатки в моём namespace удаляются prepare'ом полного гейта; после гейта namespace = 0).

**Результат:** `PROBE_OK checks=109 failed=0`, **exit 0** (`probe.log`, `evidence\probe-report.json`). Скриншоты 360×800 — `evidence\360-reports.png`, `evidence\360-reports-triaged.png`, `evidence\360-intelligence-notification-top.png`, `evidence\360-intelligence-notification.png`.

**Реальные ответы backend vs точечные intercept'ы (оговорка честности).** Все успешные и основные негативные ветки (создание/идемпотентность уведомления, 409 `INVALID_PROVENANCE`, 403 автора, 200 экспорта/скачивания, 409 `PROVENANCE_MISMATCH` битого HUNT, 201 доставки, 200 триажа, 409 `FEEDBACK_ALREADY_TRIAGED` из второй вкладки) получены от **реального backend** на реальной БД. Через `page.route` подменялись только недостижимые без гонки/удаления UI-ошибки: 404 на POST уведомления (1 запрос), 404 и 422 на POST триажа (по 1 запросу), 500 на GET `/deliverables` на время проверки баннера загрузки. Всё остальное время запросы шли в backend.

### 4.1 (a) `IntelligencePage` — черновик уведомления из разведданных

| Проверка | Факт |
| --- | --- |
| Лента `GET /intelligence` для своей организации | В основном списке `intel-card`: «M13H07 LONG …» (300 символов), «M13H07 second match report», «M13H07 invalid provenance report», «M13H07 effective revision report»; `NO_MATCH`-отчёт не показан; `UNKNOWN`-отчёт — в очереди «Требует контекста» (`needs-context`). У отчёта с длинным заголовком нет `analysis`/гипотезы (SQL count = 0) |
| Drawer → «Обзор» → `intel-notification-open` | кнопка «Черновик уведомления» видна без анализа/гипотезы; открывается `intel-notification-form` |
| Outcome / prefill | `intel-notification-outcome` = `Итог матча: MATCH`; title = `item.title` (ровно 300 символов, `maxlength=300`); body пуст (`maxlength=20000`); `intel-notification-create` disabled при пустом body |
| POST | путь `/api/analyst/v1/customers/…07c000/intel-notifications`; тело `{match_revision_id: …07c401, title: <300>, body: <300>}`; `match_revision_id` совпадает с `revision_id` из `GET /intelligence/{report}/matches/{customer}` (эффективная ревизия) |
| Успех | 200, `current_revision.revision_no = 1`; `intel-notification-result` = «Черновик уведомления создан/обновлён, ревизия 1»; `intel-notification-open-reports` = «Открыть в Отчётах» с `href="/reports"` |
| БД после успеха | `products.products`: `INTEL_NOTIFICATION`, `created_by = analyst`, `match_revision_id = MR_LONG`, `hypothesis_id IS NULL`, `harness_run_id IS NULL`; ревизия 1: title/body совпадают, `source_refs = [report(REV_LONG, digest), match(MR_LONG, digest)]`; аудит `product.intel_notification.draft_created` 1 строка, payload ровно 3 ключа `{match_revision_id, revision_no:1, product_type}` |
| Идемпотентный повтор | тот же `revision.id`/`revision_no=1`, в БД по-прежнему 1 ревизия и 1 аудит |
| 409 `INVALID_PROVENANCE` (реальный backend) | на отчёте с битым digest ревизии: 409 `CONFLICT` / `message=INVALID_PROVENANCE`; `intel-notification-error` = «Ошибка: Провенанс не подтверждён (INVALID_PROVENANCE) · Код обращения: <uuid>»; форма остаётся заполненной и активной, `intel-notification-result` отсутствует, продукт не создан |
| 404 (intercept 1 POST) | `intel-notification-error` = «Ошибка: Не найдено (NOT_FOUND) · Код обращения: verify-h07-404-intel»; форма заполнена, кнопка активна |
| Сброс при смене матча/повторном открытии | после перехода на другой элемент формы нет (`intel-notification-open` видна, `intel-notification-form`/result/error — 0); повторное открытие: title снова 300-символьный prefill, body пуст, старых result/error нет; «грязный» body матча A не переносится на матч F: outcome `MATCH`, title «M13H07 second match report», body пуст |
| Любой outcome | `NO_MATCH`: форма открыта, `Итог матча: NO_MATCH`, title prefill, body пуст; `UNKNOWN`: `Итог матча: UNKNOWN`, title prefill, body пуст |
| Эффективная ревизия ≠ текущая | у матча E `current` = rev2 (`NO_MATCH`), `effective` = rev1 (`MATCH`): drawer показывает `Итог матча: MATCH`; POST получает `match_revision_id = MR_EFF1` (не `MR_EFF2`), продукт привязан к `MR_EFF1` |

### 4.2 (b) `ReportsPage` на `/deliverables`

| Проверка | Факт |
| --- | --- |
| Загрузка | `GET /api/analyst/v1/deliverables`; 1 контейнер `product-list`, 5 карточек `product-card`: `ANALYSIS_BRIEF` 1, `INTEL_NOTIFICATION` 2 (созданный из UI + эффективная ревизия), `HUNT_REPORT` 2 (валидный + битый) |
| Копия | h1 «Отчёты и уведомления»; пояснение «Утверждённые отчёты по гипотезам, уведомления из разведданных и отчёты ханта: экспорт, запись доставки человеком и триаж фидбэка»; фраз «из утверждённых гипотез», «Отправка и доставка в M1 отсутствуют» и слова «Отправить» в DOM нет |
| Бейджи | «По гипотезе» (`ANALYSIS_BRIEF`), «Из разведданных» (`INTEL_NOTIFICATION`), «Отчёт ханта» (`HUNT_REPORT`); `data-product-type` соответствует |
| Refs | `ANALYSIS_BRIEF`: 4 строки «Отчёт/Профиль/Матч/Гипотеза {rev8}… · {digest12}…», без «Артефакт»; `INTEL_NOTIFICATION`: только 2 строки report+match с короткими digest; `HUNT_REPORT`: только 2 строки «Артефакт: {artifactId} ({digest12}…)» в сохранённом порядке (a2, a1) |
| ExportPanel/DeliveryHistory | в каждой из 5 карточек ровно по одному `export-panel` и `delivery-history`; DeliveryHistory ANALYSIS загружается: `delivery-no-export` + `delivery-empty`; INTEL/HUNT — загрузка, запись доставки, форма триажа (см. 4.4) |
| XSS/DOM | body уведомления с `<b>`, `<img src=x onerror=…>`, `<script>…` отрисовано буквальным текстом в `<p>`; в `article` нет `img`/`script`, `window.__h07xss === undefined`; body/заголовок/«ревизия 1» отображаются |
| Пустое состояние | под `limited@cyberjab.local` (только Northwind, без продуктов): `empty-state` «Отчётов и уведомлений пока нет» + подсказка «Утверди гипотезу, создай уведомление из разведданных или заверши хант с H3 ACCEPT — результаты появятся здесь.»; `product-list` на месте, карточек 0; устаревших фраз нет |
| Ошибка загрузки | при 500 на GET `/deliverables` (intercept): `error-banner` (`role=alert`) «Ошибка: Internal server error · Код обращения: verify-h07-load-error», карточек 0; после снятия intercept и reload карточки восстанавливаются |

### 4.3 (c) `ExportPanel` — автор vs второй человек

| Действие (реальный backend) | Факт |
| --- | --- |
| Автор (analyst) `export-create` на `INTEL_NOTIFICATION` | 403; `export-error` = «Недостаточно прав (FORBIDDEN) · <correlation_id>»; `export-status` нет; кнопка снова активна |
| Автор на валидном `HUNT_REPORT` | 403 / «Недостаточно прав (FORBIDDEN) · …» |
| Автор на `ANALYSIS_BRIEF` | 403 / «Недостаточно прав (FORBIDDEN) · …» |
| Автор на битом `HUNT_REPORT` (без H3 ACCEPT) | 409 / «Провенанс не подтверждён (PROVENANCE_MISMATCH) · …» |
| БД после отказов | 0 строк `products.export_artifacts` по всем 4 продуктам |
| Reviewer (не автор) `ANALYSIS_BRIEF` md | 200; download + `export-status` «Экспорт {id}: {digest12}…»; md содержит `- report:`, `- profile:`, `- match:`, `- hypothesis:` с полными id/digest |
| Reviewer `INTEL_NOTIFICATION` md | 200; download `*.md`; md: `# {title}`, body, `- report: {REV_LONG} ({digest})`, `- match: {MR_LONG} ({digest})`; `export-status` = «Экспорт {id}: {digest12}…» |
| Reviewer `INTEL_NOTIFICATION` json | 200; download `*.json`; JSON `schema=product-export/v1`, `product_id`, `revision_id`, `format=json`, `source_refs` = `[report(REV_LONG, RD_LONG), match(MR_LONG, MD_LONG)]` (файл и ответ API); в БД 2 артефакта (json, md), `actor_id = reviewer` |
| Reviewer `HUNT_REPORT` (H3 ACCEPT) md | 200; download; md содержит `- artifact: {ART2} ({AD2})` и `- artifact: {ART1} ({AD1})` в сохранённом порядке |
| Reviewer `HUNT_REPORT` json | 200; download; JSON `source_refs` = `[{artifactId: ART2, digest: AD2}, {artifactId: ART1, digest: AD1}]` (значения и порядок совпадают с stored и ответом API) |
| Reviewer на битом `HUNT_REPORT` | 409 / «Провенанс не подтверждён (PROVENANCE_MISMATCH) · …»; в БД 0 артефактов экспорта у битого продукта |

### 4.4 (d) `DeliveryHistory` — запись доставки человеком и триаж

| Проверка | Факт |
| --- | --- |
| Загрузка истории (reviewer) | `delivery-load` → `delivery-export` (для INTEL 2 опции `json · …`, `md · …`), `delivery-note` (`maxlength=2000`), `delivery-empty` «Доставок пока нет» |
| Запись доставки INTEL | `delivery-record` → POST `/products/{intelPid}/deliveries` → 201; в ответе `feedback.status="DRAFT"`, `feedback.verdict=null`; `delivery-row` (1) + `triage-form` (1), `triage-status` отсутствует; заметка доставки с URL/email/синтетическим sk-токеном очищена сервером (`[redacted]`, без URL/email/токена) и так же отрисована в строке |
| Форма триажа | `triage-verdict`: `USEFUL` «Полезно», `NOT_USEFUL` «Бесполезно», `NEEDS_FOLLOWUP` «Нужно уточнить/продолжить»; по умолчанию `USEFUL`; `triage-note` `maxlength=2000`; `triage-submit` |
| БД до триажа | `feedback_tasks.status='DRAFT'`, `products.feedback_triage` 0 строк |
| 404 на POST триажа (intercept 1 запрос) | `triage-error` = «Ошибка: Не найдено (NOT_FOUND) · Код обращения: verify-h07-404-triage»; форма остаётся, note и verdict сохранены; `delivery-error` не появляется |
| 422 на POST триажа (intercept 1 запрос) | `triage-error` = «Ошибка: Некорректные данные запроса (VALIDATION) · Код обращения: verify-h07-422-triage»; форма, note и verdict сохранены |
| Реальный успех (USEFUL + note с URL/email/токенами/canary) | POST `/feedback/{fid}/triage` с `{verdict:"USEFUL", note:"…"}` → 200 `TRIAGED`, `verdict=USEFUL`, `triaged_by=reviewer`, `triaged_at` заполнен, `note` в ответе отсутствует; `triage-form` исчезла, `triage-error` исчез, `triage-status` = `TRIAGED · USEFUL · 25.12.2026, 17:22 · e2560c7f-0a04-5155-9862-c4594ae2b1b7`; в БД 1 строка `feedback_triage` (`verdict=USEFUL`, `actor_id=reviewer`, `note` очищен: `[redacted]` ×5 + canary-маркер, без URL/email/токенов), `feedback_tasks.status` по-прежнему `DRAFT`; аудит `product.feedback.triaged` 1 строка, payload ровно 3 ключа `{feedback_id, delivery_id, verdict}`, без note/canary |
| Пустой note / другой вердикт | HUNT-доставка с пустой заметкой → 201, `note=null`; триаж `NOT_USEFUL` с пустой note → POST тело `{verdict:"NOT_USEFUL", note:null}`, 200, в БД `feedback_triage.note IS NULL`, `triage-status` = `TRIAGED · NOT_USEFUL · 25.12.2026, 17:22 · e2560c7f-…` |
| Повторный 409 (реальная вторая вкладка со «старым» DRAFT) | POST → 409 `CONFLICT` / `FEEDBACK_ALREADY_TRIAGED`; `triage-error` = «Ошибка: Обратная связь уже обработана (FEEDBACK_ALREADY_TRIAGED) · Код обращения: <uuid>»; после `load()` форма исчезла, строка стала `TRIAGED · USEFUL · …`, `triage-status` показан, баннер остался; в БД по-прежнему 1 строка триажа |
| Существующая запись доставки | `delivery-record` для INTEL и HUNT работает (201, строка в `delivery-list`, DRAFT-форма); `delivery-note`/`delivery-export`/`delivery-record`/`delivery-row`/`delivery-empty`/`delivery-no-export`/`delivery-error`/`delivery-load`/`delivery-list`/`delivery-history` — все прежние testid на месте |

### 4.5 (e) DOM hygiene, console/pageerror/requestfailed

- В DOM после триажа (текст + значения `input`/`textarea`): нет vault-ссылок, `sk-`-литералов, синтетических canary-маркеров, URL/email/токенов из triage-заметки и заметки доставки, `api_key=`/`Bearer`-литералов, стек-трейсов; `window.__h07xss === undefined`, инъектированных `article img/script` — 0 (`leaked: []`).
- `pageA`: `pageerror` = 0, `requestfailed` = 0; `console.error` — только ожидаемые сетевые статусы намеренных негативных UI-проверок: `intel-notifications:409 ×1`, `intel-notifications:404 ×1`, `exports:403 ×3`, `exports:409 ×2`, `deliverables:500 ×2` (StrictMode double-effect на reload), `triage:404 ×1`, `triage:422 ×1`.
- `pageB` (вторая вкладка): до stale-submit console чист; после — только `triage:409 ×1`; `pageerror`/`requestfailed` = 0.
- До первого намеренного негатива (`/intelligence` + создание уведомления) console чист.

### 4.6 (f) 360×800

| Экран | Метрики | Факт |
| --- | --- | --- |
| `/reports` (5 карточек трёх типов, DRAFT-формы триажа открыты) | `document.documentElement.scrollWidth = 360`, `body.scrollWidth = 360`, `innerWidth = 360`, `clientWidth = 360`, `cards = 5`, видимых контролов 59, обрезанных 0 | PASS; скриншот `evidence\360-reports.png` |
| `/reports` после триажа (2 строки `triage-status` с полным UUID) | `scrollWidth = 360`, `innerWidth = 360`, обе строки `left=42..right=318`, обрезанных 0 | PASS; скриншот `evidence\360-reports-triaged.png` |
| `/intelligence/{report}` с открытой формой уведомления | `scrollWidth = 360`, `body.scrollWidth = 360`, `innerWidth = 360`; `intel-notification-outcome/title/body/create` видимы, `left >= 0`, `right <= 360`; кнопки drawer не обрезаны (`clippedButtons=[]`) | PASS; скриншоты `evidence\360-intelligence-notification-top.png`, `evidence\360-intelligence-notification.png` |

Визуально: на 360px заголовок-карточка переносится, поля/селекты/кнопки целиком в пределах viewport, горизонтального скролла нет; длинный `triage-status` переносится.

## 5. Полный гейт `scripts\test.ps1 -DbTests -E2E`

Один прогон: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` (env `TEST_DATABASE_URL(_MIGRATOR)` задан; лог `verify-m13-07/gate.log`).

| # | Этап | Exit | Фактические счётчики |
| --- | --- | --- | --- |
| G1 | Полный гейт (один прогон; elapsed **1095.4s**) | **0** | `All requested test suites passed.` |
| G1.1 | Prepare ×2 (перед pytest и перед Playwright) | **0** | каждый: `new match revisions: 12`, `alembic current → 0048 (head)`, `M3 test database prepared at head 0048.` |
| G1.2 | SQL probes `0027–0048` | **0** | 21/21 `ALL … CHECKS PASSED`: 0027 assessment, 0027 review policy, 0028 hypothesis validation, 0029 provider budget, 0030 approved export, 0031 delivery/feedback, 0032 scoped FTS, 0033 relational memory, 0034 environment, 0035 feed, 0036 onboarding, 0037 agent, 0040 egress, 0041 link, 0042 tenant report, 0043 agent control, 0044 hunt hypothesis, 0045 harness, 0046 HUNT_REPORT, 0047 copilot, 0048 intel notification (psql `ERROR`-строки в логе — ожидаемые негативы самих probe'ов) |
| G1.3 | Backend pytest | **0** | `1911 passed, 2 warnings in 845.36s (0:14:05)` |
| G1.4 | Vitest | **0** | `Test Files 25 passed (25)`, `Tests 196 passed (196)` |
| G1.5 | Playwright (все существующие спеки, 20 тестов) | **0** | `20 passed (3.1m)`; включая `m1-runtime.spec.ts` (product-list/product-card/«Отправить»), `m11-demo.spec.ts` (оба теста), `m11-runtime.probe.spec.ts`, `m12-copilot.spec.ts`, m10/m9/m7/m6/m2 — UI-регрессий нет |
| G2 | Пост-гейт проверка | **0** | `alembic_version=0048`; продуктов моего namespace 0; выключенных пользовательских триггеров 0; `git status --porcelain=v1 -b` → чисто, `HEAD = origin/m13-07-ui`; `git diff --exit-code -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` → 0 |

## 6. Находки

### P2-1 (BLOCKER) — `triage-status` показывает сырой код вердикта вместо русской подписи (нарушение H-01 §3.5/§4.3; ломает запланированный H-08 E2E)

- **Где:** `apps/analyst-web/src/features/products/DeliveryHistory.tsx:108-112` — `triageStatusText` подставляет `${feedback.verdict ?? "—"}`, т.е. `USEFUL`/`NOT_USEFUL`/`NEEDS_FOLLOWUP`; закреплено unit-тестом `apps/analyst-web/src/features/products/DeliveryHistory.test.tsx:135` (`/TRIAGED · USEFUL · .+ · 0000…0008/`).
- **Ожидание (база верификации):** H-01 §3.5: «строка вида `TRIAGED · {русская подпись вердикта} · {дата/время triaged_at} · {короткий actor id или triaged_by}`»; H-01 §4.3 (сценарий H-08): «`triage-status` содержит «TRIAGED» и «Полезно»»; M13-tickets §H-08 п.2: «`triage-status` содержит „TRIAGED“/„Полезно“».
- **Факт (реальный runtime, Chromium):** после `USEFUL` — `TRIAGED · USEFUL · 25.12.2026, 17:22 · e2560c7f-0a04-5155-9862-c4594ae2b1b7`; после `NOT_USEFUL` — `TRIAGED · NOT_USEFUL · 25.12.2026, 17:22 · e2560c7f-…`. Подписи «Полезно»/«Бесполезно»/«Нужно уточнить/продолжить» есть только в `<option>` селекта, но не в статусе.
- **Почему P2:** H-07 acceptance 4 в M13-tickets («показывает вердикт/дату/актора») формально выполняется, но явный UI-контракт H-01 §3.5 и план H-08 §4.3 нарушены: E2E `m13-cti-loop.spec.ts`, написанный по H-01/тикету H-08 с проверкой «Полезно», упадёт; пользователь видит в русском интерфейсе сырой код. Функциональная часть (POST, переход DRAFT→TRIAGED, reload, 409/404/422) работает.
- **Репро:** disposable БД head `0048`, `/reports` под `reviewer@cyberjab.local`, карточка `INTEL_NOTIFICATION` → `delivery-load` → `delivery-record` → `triage-verdict=USEFUL` → `triage-submit` (реальный POST 200) → прочитать `[data-testid="triage-status"]`: `TRIAGED · USEFUL · …`, слова «Полезно» нет.
- **Rework (точечно, только `apps/analyst-web`):**
  1. `DeliveryHistory.tsx:108-112`: смапить код в русскую подпись теми же строками, что в `<option>`: `USEFUL → «Полезно»`, `NOT_USEFUL → «Бесполезно»`, `NEEDS_FOLLOWUP → «Нужно уточнить/продолжить»`, `null → «—»`; формат `TRIAGED · {подпись} · {дата/время} · {actor}`. Для actor H-01 допускает `triaged_by` целиком; сокращение до короткого id (`slice(0, 8) + "…"`) — опционально.
  2. `DeliveryHistory.test.tsx:135` (и любые другие ассерты на `TRIAGED · USEFUL`): ожидать «Полезно» / «Бесполезно»; при сокращении actor — обновить ожидание.
  3. Прогнать `pnpm --dir apps/analyst-web lint && test && build`; проверить в браузере (или повторной пробой), что `triage-status` для `USEFUL` содержит «TRIAGED» и «Полезно», для `NOT_USEFUL` — «Бесполезно», и что 360px (`scrollWidth <= innerWidth + 1`) не сломан.
  4. Закоммитить фикс + обновить `docs/evidence/M13-07-ui*.md`, push `m13-07-ui`; Verifier — повторная целевая верификация P2-1 и (при желании) повторный полный гейт.

### P3-1 (advisory) — заголовок пустого состояния не дословно совпадает с H-01 §3.3

- **Где:** `apps/analyst-web/src/pages/ReportsPage.tsx:69` — «Отчётов и уведомлений пока нет»; H-01 §3.3 цитирует «Пока нет отчётов и уведомлений».
- **Факт:** смысл и подсказка про три типа сохранены, устаревшей копии нет; H-07 acceptance 2 выполнено. Advisory: выровнять формулировку по H-01 или в H-08 проверять `empty-state`/семантику, а не дословную фразу.

### P3-2 (advisory) — текст 403 отличается от примера H-01 §3.4 (код сохранён)

- **Где:** `apps/analyst-web/src/api/deliverables.ts:30` — «Недостаточно прав (FORBIDDEN)»; H-01 §3.4 приводит пример «Экспорт доступен только второму человеку (FORBIDDEN)».
- **Факт:** §3.4 помечает формулировку как пример и требует код в строке; H-07 acceptance 3 (403-текст с кодом) выполнено, runtime показывает `FORBIDDEN` + correlation. Advisory для H-08: ассертить код `FORBIDDEN`/«Недостаточно прав», а не пример из H-01.

## 7. Итог

- **P0 = 0, P1 = 0, P2 = 1 (P2-1), P3 = 2 advisory.** Все acceptance 1–6 H-07 и §3/§4 H-01 подтверждены независимой браузерной пробой на реальном backend+Vite (109 проверок, 0 падений) и полным гейтом `scripts\test.ps1 -DbTests -E2E` (exit 0, 1911 pytest / 196 vitest / 20 Playwright / SQL probes 0027–0048), **кроме** явного пункта H-01 §3.5/§4.3 по `triage-status` (P2-1) — до его устранения вердикт **BLOCKED**, H-08 E2E в текущем виде получит расхождение «USEFUL» vs «Полезно».
- Product-код, тесты, OpenAPI/`generated.ts`, миграции, e2e-спеки не изменялись; в ветку `m13-07-ui` добавлен только этот evidence-файл; `origin/m13-07-ui == HEAD`; merge в `m13-integration`/`main` не выполнялся.
- **Не проверялось / вне scope:** живые QRadar/Threadlinqs/LLM/Vault/PII; новый `e2e/m13-cti-loop.spec.ts` (H-08, ещё не создан); 404/422/500-ветки UI проверены точечным intercept'ом (реальный backend для них не вызывался — см. §4).
