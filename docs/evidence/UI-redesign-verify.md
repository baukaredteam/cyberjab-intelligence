# UI-redesign — независимая runtime/API/denylist-верификация (Verifier)

- **Вердикт: READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 5 advisory (не блокируют).
- **Кандидат:** `origin/ui-redesign @ b15199e1c5e82524bd32faf206179ffe317078ff` (свежий `git fetch origin`, сверено `origin/ui-redesign = b15199e…`); база — `72c513f12421b1b8f4923a829ffe9cf9a2f91dae` (`ui-pass`), `main` остаётся `2c2edf5`.
- **Мой worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-redesign-verify`, ветка `ui-redesign-verify` (создана от `origin/ui-redesign @ b15199e`). Production-код, тесты, спеки, контракты и чужие evidence не редактировались. Evidence-коммит — только `docs/evidence/UI-redesign-verify.md` + `docs/evidence/ui-redesign-verify/**`; push только в `origin/ui-redesign-verify`, в `ui-redesign`/`main` — нет.
- **Окружение:** Windows, Node v22.23.1, pnpm 12.26.0, uv 0.11.26, PostgreSQL 18 (disposable `cyberjab_test`), Playwright 1.57.0 Chromium, `uvicorn` :8000 + Vite :5173 (тесты поднимают/останавливают сами), зависимости из lockfile: `pnpm install --frozen-lockfile --offline` exit 0, `uv sync --frozen --offline` exit 0.
- **Логи/артефакты:** `docs/evidence/ui-redesign-verify/` (`verify-summary.json`, `playwright-summary.json`, `pw-*.log`, `prepare-*.log`, `playwright-report-*.json`, `m11-demo-summary.json`, `m11-demo-sql/`, `m11-runtime-probe.json`, `compare-result.json`, `compare-artifacts.mjs`, `denylist-report.json`, `screenshot-dimensions.json`, `screenshots/verify-*.png`).

---

## 1. Команды, exit-коды, результаты

Перед **каждой** спекой заново пересоздавалась disposable-БД: `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` → каждый раз exit 0, `0048 (head)`, `M3 test database prepared at head 0048.` Перед/после каждого прогона порты 8000/5173 свободны; `frontend.err.log`/`backend.err.log` каждого официального прогона — без ошибок старта.

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| S1 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 30 passed (30)`, `Tests 279 passed (279)` (`web-test.log`) |
| S2 | `pnpm --dir apps/analyst-web lint` | **0** | eslint без замечаний (`web-lint.log`) |
| S3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`, `✓ built in 1.26s`; только pre-existing chunk-size advisory (`web-build.log`) |
| P1 | prepare → `pnpm --dir apps/analyst-web exec playwright test e2e/ui-pass.spec.ts` | **0 / 0** | `1 passed (24.8s)`; `git status --short` после — **пусто** |
| P2 | prepare → `... e2e/m11-demo.spec.ts` | **0 / 0** | `2 passed (38.7s)`: M11-08 E2E + `OpenAPI is additive and generated.ts is byte-stable` |
| P3 | prepare → `... e2e/m11-runtime.probe.spec.ts` | **0 / 0** | `2 passed (25.0s)` |
| P4 | prepare → `... e2e/m12-copilot.spec.ts` | **0 / 0** | `1 passed (19.9s)` |
| P5 | prepare → `... e2e/m1-runtime.spec.ts` | **0 / 0** | `1 passed (27.9s)` |
| P6 | prepare → `... e2e/m10-hunt-ui.spec.ts` | **0 / 0** | `5 passed (27.5s)` |
| P7 | prepare → `... e2e/m10-demo.spec.ts` | **0 / 0** | `3 passed (23.3s)` |
| P8 | prepare → `... e2e/m13-cti-loop.spec.ts` | **0 / 0** | `2 passed (21.7s)` |
| V1 | prepare → **собственный независимый smoke** (временный `e2e/zz-verify-redesign.spec.ts`, не в коммите, удалён после прогона) | **0 / 0** | `2 passed (28.3s)` — light/dark, home, Copilot, точный текст/порог 200, Run H1, review/SQL |
| B1 | база `72c513f` (отдельный worktree `wt-ui-redesign-verify-base`): prepare → `e2e/m12-copilot.spec.ts` | **0 / 0** | 1-я попытка: `ECONNRESET` при API-seeding (транзиентный сетевой сбой на базе, артефакты отброшены); повтор после нового prepare → `1 passed (18.9s)` |
| B2 | база `72c513f`: prepare → `e2e/m11-demo.spec.ts` | **0 / 0** | `2 passed (40.4s)` |

Итого на кандидате: **8/8 спеков, 17/17 тестов passed, 0 failed/flaky/skipped**, плюс независимый smoke 2/2 passed. Prepare exit 0 на каждом прогоне. После **каждого** прогона `git status --short` пуст (`git-status-after-runs.txt`).

### Ключевые артефакты прогонов

- **m11-demo**: `verdict: PASS`, **14/14 steps passed**; `network {total:134, failed:0, http_4xx:0, http_5xx:0}`; `console {total:33, errors:0}`; `sql.ok: true`, `unexpected_errors: []`, `gate_failures: []`. SQL: `products=1, deliveries=0, exports=0, memory_records=2, h1_accepts=1, h1_rejects=1, invalid_gates=0`; gates `G5 ESCALATE=1`, `H3 ACCEPT HUNT_PUBLISHED=1`, `HUNT_REPORT_DRAFT=1`, `MEMORY_CANDIDATE=1`; в audit — `H3 ACCEPT`, `product.hunt_report.draft_created`, `HUNT_HYPOTHESIS_ACCEPTED` и `REJECTED` с заметками ревьюера.
- **m11-runtime.probe**: `verdict: PASS`, **11/11 steps passed**, `issues: []` (H3 deferred: `DRAFT`, 0 deliveries, MEMORY_CANDIDATE_DEFERRED).
- **m12-copilot**: `m12-ui/network.json`: 5 copilot-путей, `externalRequests: []`, `apiRequestCount: 31`.
- **ui-pass**: light default/dark toggle/persist, 4 группы/14 ссылок, empty-state чипы, скрытые UUID/digest, copy-on-click, 0 ошибок — passed.

---

## 2. S-сценарии после редизайна (независимый smoke + свежие спеки)

### 2.1 Copilot (`m12-copilot` passed; независимый smoke V1 passed)

| Требование | Факт (runtime) |
| --- | --- |
| Вход из отчёта → pinned-сессия | `/intelligence/<report>` → `copilot-ask-report` (`data-context=REPORT`) → URL `/copilot/<uuid>`; `copilot-context-chip` = «Отчёт · rev…»; после вопроса — 2 сообщения (user, assistant) |
| relevance + tool-calls details | ответ содержит `relevance`; `copilot-tool-calls` — `<details>` **закрыт** по умолчанию, summary «Инструменты · 1», содержимое (`explain_relevance`, `ALLOW`) появляется только после раскрытия |
| «Показать полностью»: полный текст без искажений, порог 200 | серверный `content` каждого сообщения сверен с DOM: в свёрнутом виде полный текст лежит в скрытом узле и `textContent === content` побайтно; хвост текста в `innerText` свёрнутого ответа отсутствует; после клика видимый узел `textContent === content` и `innerText` содержит `Источник:`; user-сообщение не сворачивается. Граница порога проверена через реальный рендер с подменённым ответом GET messages: **200 символов — без toggle, текст точный; 201 символ — toggle «Показать полностью», после раскрытия текст точный** (код: `CopilotThread.tsx` `COMPACT_CHAR_THRESHOLD = 200`, `content.length > 200 \|\| lines > 3`) |
| HUNT_HYPOTHESIS PROPOSED → APPLY | агент `M12 Generator` → `сгенерируй гипотезу по отчёту` → карточка `data-target-kind=HUNT_HYPOTHESIS`, `data-status=PROPOSED`; `copilot-suggestion-details` закрыт (внутри нет AQL/staticCheck); `Применить` primary, `Отправить` не primary, видимый primary на странице ровно один; клик → `data-status=APPLIED`, `copilot-suggestion-result` «Применено», ссылка `href=/hunt-reviews`, кнопка Apply исчезла, notice «применено» |
| Архив / изоляция | фильтр «Архив» скрывает сессию, «Все» возвращает; reviewer API GET чужой сессии → `404`; переключение на reviewer в UI → 0 сессий/0 сообщений, `body` без title; обратно analyst → 4 сообщения |
| 422-секрет | canary `sk-canary-…` + `vault://…` → `error-banner` `/secret/i`, число сообщений не изменилось, в DOM (включая значения textarea/input) и storage нет canary/vault |
| same-origin / hygiene | `externalRequests=[]`; все copilot-вызовы под `/api/analyst/v1/customers/{id}/copilot/`; 0 pageerror/console error (кроме ожидаемого 422); storage без текста запроса/секрета |
| 360px | `/copilot/<id>` и карточка suggestion: `scrollWidth <= innerWidth`, `Применить`/`Отклонить` в пределах 360×800, без overflow; theme-toggle виден |
| light default + dark toggle/persist | `data-theme` отсутствует, `body` bg `rgb(247, 247, 248)`, toggle `aria-pressed=false`, `aria-label="Тёмная тема"`; клик → `data-theme=dark`, bg `rgb(16, 17, 20)`, `localStorage["cyberjab.theme"]="dark"`, reload сохраняет dark; обратно → light, bg светлый, storage `light` |

### 2.2 Run / H1 review (`m11-demo` 14/14 + `m11-runtime.probe` 11/11 + V1)

| Требование | Факт |
| --- | --- |
| Cancel | m11-demo step 2 passed: второй run отменён из Run sheet → `CANCELLED`; SQL `cancelled_runs=1`; audit `HARNESS_RUN_CANCELLED` |
| S0→S4→H1 `WAITING_HUMAN` | m11-demo steps 3–5 passed; runtime: `harness-run-status.innerText` содержит «Ждёт ревью», `textContent` содержит код `WAITING_HUMAN`; `harness-run-stage` = «H1 · Ревью гипотез»; `harness-open-review` — единственный видимый `.primary` на `hunt-run-page` («Перейти к ревью»); «Отменить run» — прозрачный ghost (bg `rgba(0,0,0,0)`); `harness-details` без `open`, `harness-timeline` не видим; `harness-terminology` без `open`, «Термины и правила»; `harness-run-summary.innerText` без run id, UUID, 32+ hex, `idempotency` |
| H1 review accept/reject, заметка через открытый disclosure | `hunt-review-note-details` по умолчанию закрыт, `hunt-review-note` скрыт; после открытия disclosure note виден и принимается; accept → notice «принят…», очередь пуста, «Очередь пуста»; m11-demo step 6 passed: accept одной карточки и reject второй с заметкой через открытый disclosure → notice «отклон…», обе карточки ушли из очереди |
| Origin скрыт по умолчанию | `harness-origin-note` видим, но его `<details>` закрыт: `innerText` не содержит analystId/reviewerId и 32+ hex; после открытия — `harness-origin-author`/`harness-origin-reviewer` видимы, текст содержит analystId, reviewerId и `self-review\|403` |
| SQL/audit после независимого accept | `verify-independent-run-sql.txt`: `h1_accept=1`, `audit_accept=1` (событие `HUNT_HYPOTHESIS_ACCEPTED` с note «VERIFY independent: accepted at H1.» и actor `reviewer@cyberjab.local`), `status_accepted=1` (`hunting.hunt_hypotheses.status=ACCEPTED`) |
| Outcome→H2→S7→H3 ACCEPT→COMPLETED | m11-demo steps 8–11 passed: outcome `SUPPORTED`/escalation, H2 ACCEPT, S7 `DRAFT · 0 доставок`, H3 ACCEPT с manual memory revision → `harness-run-status` `COMPLETED`, stage `DONE`, `H3 ACCEPT HUNT_PUBLISHED`; SQL `products=1 (HUNT_REPORT), deliveries=0, exports=0, memory_records=2` |
| 360px | Run H1 (V1 и m11-demo step 12) и review queue/sheet: без горизонтального overflow, один primary, дефолтные disclosure закрыты |

**Наблюдение по theme-toggle (P3):** `aria-label` всегда «Тёмная тема» (в light и dark), состояние передаётся через `aria-pressed` (false/true), а действие — через `title` («Переключить на светлую тему» / «Переключить на тёмную тему»). Это валидный toggle-паттерн, но spec §2 допускает чтение «`aria-label` = Тёмная тема/Светлая тема» как меняющейся подписи; не блокирует.

---

## 3. API/JSON-инвариант относительно `72c513f` — **ДА**

| Доказательство | Команда/артефакт | Факт |
| --- | --- | --- |
| Код API/контрактов не тронут | `git diff 72c513f..b15199e -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/hooks.ts apps/analyst-web/src/api/client.ts` | **0 байт** (пусто) |
| Backend/contracts/scripts/fixtures/db/пакеты не тронуты | `git diff --name-only 72c513f..HEAD -- backend contracts scripts fixtures db .github package.json pnpm-lock.yaml pnpm-workspace.yaml apps/analyst-web/package.json` | **0 файлов** |
| Новых сетевых вызовов в `src` нет | `git diff 72c513f..HEAD -- apps/analyst-web/src` по `+`-строкам: `fetch(\|axios\|XMLHttpRequest\|sendBeacon\|/api/\|useQuery\|useMutation\|request(` | **0 совпадений** |
| OpenAPI-тест | `e2e/m11-demo.spec.ts` test 2 | passed: `M11-08: OpenAPI is additive and generated.ts is byte-stable` (2.5s) |
| Наблюдаемая сеть Copilot | свежие base/candidate артефакты `m12-ui/network.json` (база снята в этот раз в отдельном worktree `72c513f`, не переиспользована) | after нормализации UUID: **идентично**; `apiRequestCount 31/31`, `copilotPaths 5/5`, `externalRequests []/[]` |
| Тела/статусы Copilot | `api-json/*` base vs candidate, `compare-artifacts.mjs` | **17/17 идентичны** после нормализации UUID, ISO-дат, HTTP-date, 32+ hex и volatile-заголовков (`date`, `x-request-id`, `content-length`) |
| Наблюдаемая сеть Run (`m11-demo`) | `network.log` base vs candidate, мультимножество `METHOD STATUS URL` после нормализации UUID | **134 = 134 вызова**, нормализованное мультимножество **идентично** (15/15 паттернов), non-`/api` запросы идентичны, external/vs failed/4xx/5xx = 0 |
| Тела/статусы Run | `api-json/*` (5 файлов base/candidate) | **4/5 идентичны**; `m11-08-own-timeline.json` отличается **только порядком** трёх artifacts верхнего уровня: `S4 QUERY_DRAFT` vs два `S4_VIEW HUNT_HYPOTHESIS_CARD_VIEW` (у всех троих одинаковый `createdAt` — tie-break порядка). После сортировки нормализованные `artifacts` идентичны; `events`, `gateResults`, `run` — идентичны (с точностью до случайных UUID/времени); счётчики событий/гейтов совпадают (`RUN_CREATED 1, ARTIFACT_APPENDED 10, GATE_RESULT 10, HUMAN_DECISION 4, TOOL_DECISION 20, RUN_FINISHED 1`; `G0 PASS, G1 PASS, G2 PASS, G3 GO, G4 PASS, H1 ACCEPT, H1 REJECT, G5 ESCALATE, H2 ACCEPT, H3 ACCEPT`), `run.status=COMPLETED`, `currentStage=DONE`, `budgetSpent {maxToolCalls:18,maxStages:10}` — одинаковы. Backend не менялся, это не-детерминизм порядка выдачи при равном timestamp, не изменение поведения |

Лог сравнения — `ui-redesign-verify/compare-result.log` (+ `compare-result.json`, скрипт `compare-artifacts.mjs`). Сырые base/candidate `m11-08-own-timeline*.json` и `m12-ui-network*.json` — в той же папке.

---

## 4. Denylist — **PASS**

- Команда: `DENYLIST_FILE=<main repo>\.denylist-terms node scripts/denylist-scan.mjs --require-all --out denylist-report.json apps/analyst-web/src apps/analyst-web/e2e`
- **Exit 0**, `terms_loaded: 5`, `files_scanned: 127`, `total_hits: 0`, `missing_targets: []`, `hits: []`; термины не печатались (`denylist.log`, `denylist-report.json`).
- **Проверки не ослаблены:** в `e2e/m10-demo.spec.ts` относительно `72c513f` изменены только (1) комментарий — название внешнего MCP-токена заменено нейтральным «external MCP token», (2) синтетический URL `https://intel.<old>.example/...` → `https://intel.synthetic.example/...`; ни одно утверждение/SQL/audit не удалено (`e2e-full.patch`). В `ui-pass.spec.ts` из ожидаемых видимых чипов empty-state убран 4-й чип «гипотеза» (стало 3 — соответствует spec §5.2 «2–3 чипа»); sr-only `copilot-composer-hint` по-прежнему проверяет все 5 пунктов, включая «гипотеза». Остальные e2e-изменения — только добавления (`openReviewNoteDetails`, раскрытие disclosure, проверки light/dark).

---

## 5. Скриншоты и evidence

- **Размеры:** проверены PNG IHDR всех 52 изображений (before 4, after 12, обновлённые `ui-pass/after-*` 21, мои verify-кадры 15) — **0 несоответствий**: все `*-1440` = 1440×900, все `*-360` = 360×800, `before/*` = 1440×900 (`screenshot-dimensions.json`).
- **before/after для home/copilot/review:** `before/before-{home,copilot,review}.png` (тёмный `72c513f`) и `after/{home,copilot,review}-{1440,360}.png` присутствуют; `after/home-dark-1440.png` — dark после toggle; дополнительно `run`, `copilot-answer-expanded`, `copilot-empty`, `review-origin-open`.
- **21 `docs/evidence/ui-pass/after-*.png`:** все 21 изменены относительно `72c513f` (light-тема), размеры соответствуют суффиксам; `before-*.png` не тронуты; в `UI-pass-implement.md` добавлена пометка о refresh.
- **Мои verify-кадры (light, полный шелл по умолчанию):** `screenshots/verify-home-light-1440.png`, `verify-home-light-360.png`, `verify-home-dark-1440.png`, `verify-copilot-answer-collapsed-1440.png` (дефолтное состояние, шапка видна), `verify-copilot-answer-expanded-1440.png`, `verify-copilot-suggestion-1440.png` / `-360.png`, `verify-copilot-light-360.png`, `verify-review-h1-light-1440.png` / `-360.png`, `verify-review-origin-open-light-1440.png`, `verify-run-h1-light-1440.png` / `-360.png`.

**Замечания к кадрам Engineer (P3, не блокируют):**
1. `after/copilot-1440.png` (и дубль `ui-pass/after-copilot-suggestion-1440.png`) и `after/copilot-360.png` — прокрученные кадры области suggestion: topbar, brand и h1 «Copilot» в кадр не попадают. Дефолтное состояние Copilot 1440 подтверждено моим `verify-copilot-answer-collapsed-1440.png`; 360-кадр с suggestion по природе прокручен (карточка + composer в кадре, overflow нет).
2. `after/review-360.png` и `after/run-360.png` начинаются ниже topbar (верх оболочки обрезан прокруткой); содержимое и один primary в кадре, overflow нет.
3. `after/home-360.png` (и 360-кадры пустых состояний в `ui-pass/after-*`) сняты после `hideSidebarForMobileFold` — это staged evidence-кадр; истинный дефолтный 360-вид (sidebar развёрнут в горизонтальные группы) — в `verify-home-light-360.png` / `verify-run-h1-light-360.png`. Функциональные проверки overflow/навигации в тестах идут до скрытия sidebar и проходят.
4. Визуально light-тема спокойная, один accent, статусы точкой+текстом, без «badge soup»; dark-тема включается и сохраняется, выглядит согласованно.

---

## 6. Чистота worktree и P3

- После всех прогонов и до добавления evidence: `git status --short` — пусто; `zz-verify-redesign.spec.ts` удалён. Evidence-коммит содержит только `docs/evidence/UI-redesign-verify.md` и `docs/evidence/ui-redesign-verify/**`.
- **P3-1:** `ThemeToggle aria-label` статичен «Тёмная тема» в обоих состояниях (`aria-pressed` и `title` меняются) — см. §2.2.
- **P3-2:** прокрученные/обрезающие оболочку кадры `after/copilot-1440`, `after/copilot-360`, `after/review-360`, `after/run-360` (и дубли в `ui-pass/after-*`); дефолтные кадры добавлены в `screenshots/verify-*`.
- **P3-3:** `after/home-360.png` и 360-кадры пустых состояний используют staged скрытие sidebar; истинный default 360 — в моих verify-кадрах.
- **P3-4:** `m11-08-own-timeline.json` — порядок artifacts при одинаковом `createdAt` (order-only, см. §3).
- **P3-5:** ожидание чипов Copilot empty-state в `ui-pass.spec.ts` сокращено с 4 до 3 (spec §5.2), composer sr-only hint по-прежнему 5; функциональные/SQL/audit-проверки не тронуты.

**Harness-заметки (не дефекты кандидата):** независимый smoke в промежуточных попытках падал из-за (a) отсутствующих в моём seed двух rating-записей (404 на `report-run-context`), (b) коллизии порта 5173 с посторонним процессом на общем хосте (`frontend.err.log`: «Port 5173 is already in use», `Failed to fetch` на accept, при этом в backend-логе не было POST), (c) неверной таблицы в моём SQL-ассерте (`review.review_decisions` vs `hunting.hunt_hypotheses`). После исправлений финальный чистый прогон: prepare exit 0, Playwright exit 0, `frontend.err.log` пуст, 2 passed. Первая попытка базового `m12-copilot` дала транзиентный `ECONNRESET` на seeding; повтор на свежей БД — passed.

**Не проверено:** полный all-spec прогон одним процессом; авто-аудит контраста WCAG в dark (только визуальный/токенный); живые QRadar/внешние MCP/LLM/Vault/PII; merge в `main`, push в `ui-redesign`, deploy/release — не выполнялись (нужен отдельный GO владельца).
