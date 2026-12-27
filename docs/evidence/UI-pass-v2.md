# UI-pass v2 — evidence (Engineer)

**Статус:** rework после независимых QA готов и запушен в `origin/ui-pass-v2`.
**Ветка:** `ui-pass-v2` (от `ui-redesign @ a6a8765`), предыдущий кандидат `4d78d2b`.
**Код-коммиты rework:** `10548a6` → `44a346c` → `c245c35` → `90af0d0` (`90af0d0f1cf80d332a7933a81cdd0a9e68da83ee` — SHA, на котором прогонялись все проверки ниже; evidence-коммит идёт следом и меняет только `docs/`).
**main:** `2c2edf5` не тронут; merge/PR в `main` не выполнялись; `ui-pass`/`ui-redesign` не тронуты.

**Источник истины:** `docs/UI-pass-v2-inventory-plan.md`, `docs/UI-pass-v2-mapping.md`.

## 0. Что исправлено в rework (по вердиктам Reviewer / Verifier)

| Пункт QA | Статус | Что сделано |
| --- | --- | --- |
| **P2-1** H1 CTA ниже сгиба на 1440×900 | **CLOSED** | «Открыть карточку» вынесена из-под очереди в шапку страницы; `ApprovalRequest` уплотнён (`p-5→p-4`, description `mt-2/text-[15px] leading-[22px]`, `gap-y-2.5→gap-y-1.5`, `px-3 py-2.5`, children `mt-3→mt-2`, footer `mt-4→mt-3`); в `HuntReviewDetail` textarea `rows={3}→2`/`min-h-[76px]→[64px]`, `mt-1.5→mt-1`, helper `mt-1.5→mt-1`, disclosure `mt-3→mt-2`, `px-3 py-1.5`; заметка и disclosure сохранены. Замер на 1440×900: CTA `top=743.3 bottom=779.3` (было `884.6–920.6`), `.page scrollHeight=842=clientHeight` (было 929, у Verifier 1001), `scrollY=0`, `.page scrollTop=0`. `m11-demo` ждёт окончания entrance-анимации (`settleApprovalRequest`: opacity=1, identity transform) и до скролла проверяет `hunt-review-accept`/`hunt-review-request-changes`/`hunt-review-reject` → `toBeInViewport({ratio:1})` + `y>=0`, `bottom<=900`; 360-проверка со скроллом сохранена и тоже ждёт settle перед скриншотом. Скриншоты `after/hunt-review-1440.png`, `after/hunt-review-360.png` пересняты после анимации. |
| **P2-2** Разведка `q>200` → 422 | **CLOSED** | `SearchInput` (MIT-копия) получил опциональный `maxLength` (нативный атрибут input); `IntelligencePage` передаёт `maxLength={200}`, режет `value.slice(0,200)` в `onValueChange` и `submitted = query.trim().slice(0,200)` в `onSearch`. Тест `ui-pass-v2`: `fill("z"×201)` → в поле 200 символов и `maxlength=200`; ввод не шлёт запрос (локальная фильтрация); Enter → `GET /intelligence?q=` ровно 200 `z`; `error-banner`=0, `empty-state` «Ничего не найдено», один `searchbox`; `fill("")` (clear) возвращает scope; detail-запросов 0. |
| **P2-3** `tsconfig` ослаблен | **CLOSED** | `apps/analyst-web/tsconfig.json`: `exactOptionalPropertyTypes: true`, `noUncheckedIndexedAccess: true` (как и `strict: true`). Исправлены все **41** ошибки в 9 MIT-копиях `src/components/uistacks/*` (badge 2, button 1, code-block 22, empty-state 2, filter-chips 3, search-input 2, status-icon 4, tabs 3, timeline 2): guards для индексного доступа, условные spread для опциональных motion-пропсов/`highlight`/`count`/`day`, `style: MotionStyle`, `Omit` конфликтующих HTML-пропсов; без `any` и `@ts-ignore`. `tsc --noEmit --exactOptionalPropertyTypes --noUncheckedIndexedAccess` → exit 0; `build`/`lint` → exit 0. |
| **P2-4** Полнотекстовый поиск не смонтирован | **CLOSED** (решение владельца «вернуть») | Возвращён на `/intelligence` за компактный ghost/secondary toggle `intel-fulltext-toggle` («Полнотекстовый поиск · по утверждённым ревизиям», `aria-expanded`, `aria-controls="intel-fulltext-panel"`), по умолчанию **закрыт**: в основном потоке остаётся один UI Stacks `SearchInput`, плотная таблица, локальная фильтрация, Enter → `/intelligence?q=`, clear → scope, FilterChips, lazy why-relevant, drawer — без изменений. По клику монтируется существующий `SearchPanel` (`search-panel`, `search-query` maxLength=200, `search-submit`, `search-total`, `search-hit`) и шлёт существующий `POST /api/analyst/v1/search`; повторный клик скрывает панель. `SearchPanel.tsx` не удалялся и не переписывался. Тест `ui-pass-v2`: по умолчанию `search-panel`=0 и `searchbox`=1; после открытия — `searchbox`=2, вставлена синтетическая разрешённая ревизия в `search.search_documents` (в prepared БД таблица пуста) → POST 200, `search-hit` «Synthetic credential advisory», `search-total` «Показано 1 из 1 … credential»; на 360 toggle высотой ≥44px, горизонтального overflow нет; после закрытия панели — снова 1 `searchbox` и рабочие основной поиск/таблица. Скриншоты `after/intelligence-fulltext-{1440,360}.png`. |
| **P2-5** Run details: обрезанные стадии, 11px | **CLOSED** | `HarnessTimeline`: элемент рейла стадий — две строки: код стадии (`strong`, 12px, mono) + полный label (12px, переносится, без `truncate`); видимый правый статус убран в `sr-only`; `data-testid="harness-stage-item"`, `data-stage`, `data-state` сохранены. `MEMORY_CANDIDATE_DEFERRED` в checks-list `text-[11px]→text-[12px]`. На 1440 читаются все: «S0 Контекст», «S1 IntelBrief», «S2 Гипотезы», «S3 План», «S4 AQL», «H1 Ревью гипотез», «S6 Итоги», «H2 Ревью итогов», «S7 Отчёт», «H3 Ревью отчёта». Скриншот `after/run-details-open-1440.png` переснят. |
| **P1** (Verifier) backend принимает `REQUEST_CHANGES` без `note` (200) | **OPEN — known pre-existing, вне UI-pass** | Backend-дефект: `backend/app/modules/harness/contracts.py:764-772` (`H1DecisionRequest.note` optional) и `backend/app/modules/harness/human_gates.py:485-504` (нет проверки note для `REQUEST_CHANGES`). Backend/gates **не менялись** (0 файлов в diff). UI требует заметку: «На доработку» disabled при пустой заметке, `submit` повторно проверяет и показывает ошибку. Формулировка в `docs/UI-pass-v2-mapping.md:12` исправлена: UI требует note, backend сейчас — нет; решение (кто чинит backend и когда) за владельцем. |
| **P3-2** busy vs disabled | **CLOSED** | `ApprovalRequest` получил локальный проп `disabled` (блокирует кнопки без показа «…»); `HuntReviewDetail` передаёт `busy={busy}` (только in-flight) и `disabled={!canDecide}`; не-REVIEWER видит «Принять», а не «…». Unit-тест в `HuntReviewDetail.test.tsx` (non-reviewer → `>Принять</button>`, не `>…</button>`; busy → `>…</button>`). |
| **P3-3** результат до `onSuccess` | **CLOSED** | `HuntReviewQueuePage.submit`: `setDecisionStatus(...)` перенесён в `onSuccess` (для harness и обычной ветки); до ответа сервера статус остаётся `pending`/кнопки disabled, при ошибке — `pending`. |
| **P3** логи `*.log` в `.gitignore` | **CLOSED** | Все логи rework лежат как `docs/evidence/ui-pass-v2/logs/*.txt` и закоммичены; старые `.log` удалены. |
| **P3** README:38 про `--muted` | **CLOSED** | README исправлен: legacy `--muted` (текст) сохранён; fill-токен UI Stacks `bg-muted` замаплен на `--fill-muted` через `--color-muted: var(--fill-muted)` (`ui.css:35,235,322`; light `#F1F1F4`, dark `#23262D`). Также обновлены README:33/38/39 (список MIT-расширений, strict-флаги). |
| **P3** «order-only» для `m11-08-own-timeline` | **CLOSED** | Компаратор `compare-api-json.mjs`: secondary-нормализация `orderOnly` теперь сортирует и строки внутри многострочных строк (как у Verifier); `different` считает только hard-различия, `orderOnlyFiles` — отдельно. Фактически: 10 артефактов те же, порядок артефактов и 2 строк в теле `HUNT_REPORT_DRAFT` (`ACCEPTED`/`REJECTED`) зависят от random-UUID tie в seed; результат: `identical=4 orderOnly=1 different=0` vs `a6a8765` и vs `72c513f` (в raw-виде файл может совпасть байт-в-байт в зависимости от прогона). Формулировка в этом файле исправлена (см. §5). |
| **P3 advisory** (tap targets всех v2-контролов ≥44px, Badge/Card/Separator в run-card/очереди/rail) | **частично / OPEN advisory** | Для нового toggle проверено ≥44px на 360. Остальные v2-контролы и композиция Badge/Card/Separator в run-card/очереди/rail не переделывались в этом rework (вне обязательного объёма, чтобы не рисковать плотностью/тестами). Официальный UI Stacks checker по-прежнему находит только pre-existing <12px в shell/sidebar и legacy Run-панелях (см. §6). |

## 1. Стек и установленные компоненты (без изменений с исходного UI-pass v2)

- **Skill:** `.claude/skills/uistacks/SKILL.md` + `topics/*`, `scripts/check-page.mjs`, `LICENSE.txt` (MIT, © 2026 UI Stacks (Meya Lab)); lock `skills-lock.json`. MCP `https://uistacks.dev/mcp` не подключался; Pro не покупался, `UISTACKS_LICENSE_KEY` не использовался.
- **Registry:** `apps/analyst-web/components.json` → `"registries": { "@uistacks": "https://uistacks.dev/r/{name}.json" }`.
- **Установлено из registry:** shadcn base (5) `card`, `textarea`, `scroll-area`, `separator`, `table` → `src/components/ui/*`; `@uistacks` free (10) `approval-request`, `button`, `badge`, `status-icon`, `tabs`, `timeline`, `search-input`, `filter-chips`, `empty-state`, `code-block` → `src/components/uistacks/*`.
- **MIT-расширения копий:** `approval-request.tsx` (русские labels, note slot, Rework, result override, test ids, `disabled`), `tabs.tsx` (`testId` вкладки), `empty-state.tsx` (`data-testid="empty-state"`), `search-input.tsx` (`maxLength`), `button.tsx` (`border-0`/ghost transparent).
- **Токены:** `src/ui.css` — Tailwind v4 + legacy CSS в `@layer legacy`, Monocode violet `#6D28D9`, тёмные значения `:root[data-theme="dark"], :root.dark`; legacy `--muted` сохранён, `bg-muted` → `--fill-muted`.
- **tsconfig:** `strict`, `noImplicitOverride`, `noFallthroughCasesInSwitch`, `noUnusedLocals`, `noUnusedParameters`, `exactOptionalPropertyTypes`, `noUncheckedIndexedAccess` — все включены.

## 2. Реализованные экраны v2 (4 экрана, presentation/composition)

- **H1 `/hunt-reviews`:** UI Stacks `Tabs` (H1/H2/H3 + counts); плотная очередь в shadcn `ScrollArea` (`StatusIcon in-review`, 2 строки statement + meta, active accent-soft/полоса); справа `ApprovalRequest` (`allowAlways=false`, `risk=low`, overline «H1 · Гипотеза на ревью», title=statement, 4 details) + видимая shadcn `Textarea` заметки + helper + disclosure «Привязка к клиенту и активу» + футер «Отклонить / На доработку / Принять»; «На доработку» disabled при пустой заметке; русские «Принято/Отклонено/На доработке» только после `onSuccess`. «Открыть карточку» — в шапке. «Источник, автор и digest» — закрытый native `<details>` с `Timeline`, `Separator`, `CodeBlock`. H2/H3 панели сохранены.
- **Copilot `/copilot`:** плотный rail сессий (`ScrollArea`, `Button secondary` «Новый диалог», active accent-soft/полоса, meta); открытый чат без карточек у assistant, user — компактный пузырь; сообщения в `ScrollArea` с pin-to-latest; composer sticky (shadcn `Textarea` + select + `Button`, счётчик/подсказка `sr-only`, `maxlength=4000`); >200 символов или >3 строк — clamp + ghost `Button` «Показать полностью»; tool-calls — `<details>` «Инструменты · N» с `Badge`, `CodeBlock`; suggestion = `ApprovalRequest` («Применить/Отклонить» → Apply/Discard, «Применено/Отклонено» + ссылка в очередь), поля/AQL/таблица/static-check/digest — в закрытом disclosure.
- **Run `/run`:** левая колонка — shadcn `Card` «Запуск» (select + `Button`: primary только если run не выбран) и «Запуски клиента» (`ScrollArea`, `StatusIcon`, active); справа run-card: h2, meta, один `Badge`/`StatusIcon` (+ `sr-only` код), один primary CTA по состоянию, ghost cancel/`CopilotEntryButton`, компактный `checks-list` G0–G4/H1–H3 (`StatusIcon` + gate + `Badge` + reason); стадии/артефакты/события — в закрытом `harness-details` (`Timeline` с двухстрочным рейлом стадий 12px, `CodeBlock`, `StatusIcon`); «Технические детали» и «Термины и правила» — закрытые disclosure.
- **Разведка `/intelligence`:** один UI Stacks `SearchInput` (maxLength=200; ввод фильтрует видимый список локально, Enter/`onSearch` → существующий `/intelligence?q=` ≤200, clear → scope); `FilterChips` Все/Соответствие/Требует контекста с counts; плотная shadcn `Table` (`intel-list`, строки `intel-card`): Отчёт, Статус (`Badge` + `StatusIcon`), Почему релевантно (lazy expand по клику → существующий match-detail endpoint, 1–3 факторов, 0 запросов на загрузке), Действия (ghost «Почему релевантно» + ghost «Разобрать» → существующий drawer); «Требует контекста» — таблица внутри `needs-context`. Плюс **вернувшийся полнотекстовый поиск** за компактным toggle `intel-fulltext-toggle` (по умолчанию закрыт), монтирующим существующий `SearchPanel` (`POST /api/analyst/v1/search`).

Остальные 10 маршрутов и shell/sidebar не переписывались.

## 3. Проверки rework (свежие exit-коды, кандидат `90af0d0`)

Все команды — из worktree `wt-ui-pass-v2`. Перед каждым Playwright spec — свежая disposable БД: `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` → exit 0 (`logs/prepare-*.txt`). Машиночитаемая сводка: `docs/evidence/ui-pass-v2/final-summary.json`.

| Проверка | Результат | Exit | Лог |
| --- | --- | ---: | --- |
| `pnpm --dir apps/analyst-web test` | **31 file / 288 tests passed** | 0 | `logs/vitest.txt` |
| `pnpm --dir apps/analyst-web build` | `tsc --noEmit && vite build`, built in 1.19s (только chunk-size advisory) | 0 | `logs/build.txt` |
| `pnpm --dir apps/analyst-web lint` | eslint clean | 0 | `logs/lint.txt` |
| `pnpm --dir apps/analyst-web exec tsc --noEmit --exactOptionalPropertyTypes --noUncheckedIndexedAccess` | 0 ошибок (флаги также уже в `tsconfig.json`) | 0 | `logs/tsc-strict.txt` (+ `build.txt`) |
| Playwright `ui-pass.spec.ts` | 1 passed (49.8s) | 0 | `logs/playwright-ui-pass.txt` |
| Playwright `ui-pass-v2.spec.ts` (P2-2 граница 200/201, P2-4 toggle/fulltext, + существующие шаги) | 1 passed (26.0s) | 0 | `logs/playwright-ui-pass-v2.txt` |
| Playwright `m11-demo.spec.ts` (P2-1 CTA в 1440×900 без скролла, settle-скриншоты, P2-5) | 2 passed (51.2s) | 0 | `logs/playwright-m11-demo.txt` |
| Playwright `m11-runtime.probe.spec.ts` | 2 passed (32.2s) | 0 | `logs/playwright-m11-runtime.probe.txt` |
| Playwright `m12-copilot.spec.ts` | 1 passed (27.1s) | 0 | `logs/playwright-m12-copilot.txt` |
| Playwright `m1-runtime.spec.ts` | 1 passed (30.3s) | 0 | `logs/playwright-m1-runtime.txt` |
| Playwright `m10-hunt-ui.spec.ts` | 5 passed (34.1s) | 0 | `logs/playwright-m10-hunt-ui.txt` |
| Playwright `m10-demo.spec.ts` | 3 passed (27.8s) | 0 | `logs/playwright-m10-demo.txt` |
| Playwright `m13-cti-loop.spec.ts` | 2 passed (23.2s) | 0 | `logs/playwright-m13-cti-loop.txt` |
| Denylist (`DENYLIST_FILE=<main>/.denylist-terms`, `--require-all`, targets `apps/analyst-web/src apps/analyst-web/e2e`) | 5 terms, 147 files, **0 hits**, missing_targets [] | 0 | `denylist.txt`, `denylist-report.json` |
| Contracts/generated | `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts` байт-идентичны `72c513f`/`a6a8765`/HEAD (blob SHA совпадают) | 0 | `api-json-invariants.txt` |
| API/JSON нормализованное сравнение | см. §5 | 0 | `api-json-compare.txt` / `.json` |
| Network сравнение | см. §5 | 0 | `network-compare.txt` / `.json` |

**Итого Playwright:** 9 spec-файлов, **18 passed, 0 failed**, все exit 0. Backend pytest в этом rework не перезапускался (backend/gates/contracts не менялись; `git diff` vs `4d78d2b` — 0 файлов).

**Новые/изменённые проверки:**
- `m11-demo`: `settleApprovalRequest` (ждёт opacity=1 и identity transform у motion-элементов карточки, затем 2 rAF), `expectHuntReviewCtasInViewport` (3 CTA: `toBeInViewport({ratio:1})`, `y>=0`, `bottom<=900`, `window.scrollY=0`, `.page.scrollTop=0`). Проверка выполняется до любых скроллов на 1440×900; на 360 — прежний `scrollIntoViewIfNeeded` + settle перед скриншотом.
- `ui-pass-v2`: шаг P2-2 (201→200, запрос q=200, нет `error-banner`, clear→scope) и шаг P2-4 (fulltext toggle: default closed/1 searchbox; open→2 searchbox+`POST /search` 200→`search-hit`/`search-total`; 360 no-overflow + toggle ≥44px; close→panel unmount, 1 searchbox, основной поиск/таблица работают; detail-запросов не прибавилось).
- `HuntReviewDetail.test.tsx`: non-reviewer видит «Принять» (не «…»), busy показывает «…», кнопки disabled.

## 4. Доказательства по P2-1 (замер до/после)

Замер через Playwright `evaluate`/`boundingBox` на 1440×900 (Meridian Fintech, reviewer, первая H1-карточка):
- **До (кандидат `4d78d2b`, замер Engineer):** `.page clientHeight=842, scrollHeight=929, scrollTop=0`; `hunt-review-accept/reject/request-changes top=884.6, bottom=920.6` (ниже viewport 900); `hunt-review-detail top=315.3, height=625.3`; `openCard` строка над панелью `top=231.3..263.3`.
- **После (rework):** `.page clientHeight=842, scrollHeight=842` (скролла нет), CTA `top=743.3, bottom=779.3` (запас 120.7px до низа viewport), `hunt-review-detail top=271.3, height=524`, `openCard` в шапке `top=88..120`. `scrollY=0`, `.page.scrollTop=0`.
- Скриншоты: `after/hunt-review-1440.png` (после settle, все 3 CTA в кадре), `after/hunt-review-360.png` (после скролла к CTA и settle); before — `before/hunt-reviews-1440.png`.

## 5. API / JSON / network (rework)

- **Инварианты:** `api-json-invariants.txt` — `git diff --exit-code 72c513f -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` → exit 0; то же vs `a6a8765` → exit 0; blob SHA `openapi=2487b680…`, `generated.ts=2bc9f61d…` совпадают у `72c513f`, `a6a8765`, HEAD. Rework-дельта `4d78d2b..90af0d0`: 0 файлов в `backend contracts scripts fixtures db .github package.json pnpm-lock.yaml apps/analyst-web/package.json apps/analyst-web/src/api`; вне `apps/analyst-web` и `docs` — 0 файлов.
- **API/JSON (`compare-api-json.mjs`, нормализация UUID/hex/ISO/HTTP-date, order-sensitive; `orderOnly` — secondary-канонизация массивов и строк в многострочных строках):**
  - `m1-runtime` 34/34, `m10-hunt-ui` 4/4, `m10-demo` 10/10, `m11-runtime.probe` 4/4, `m12-copilot` 17/17, `m13-cti-loop` 28/28 — идентичны `a6a8765`.
  - `m11-demo`: vs `a6a8765` — `identical=4 orderOnly=1 different=0`; vs `72c513f` — `identical=4 orderOnly=1 different=0`. `m11-08-own-timeline.json`: тот же набор 10 артефактов; порядок артефактов и 2 строк (`ACCEPTED` / `REJECTED`) в теле `HUNT_REPORT_DRAFT` зависят от random-UUID tie в seed (не от UI); `orderOnly` теперь классифицирует это как order-only (`different=0`).
  - `m12-copilot` vs `72c513f`: 11/17 идентичны, 6 отсутствуют на старой базе (`m12-harness-advance-S1..S4`, `m12-hunt-queue`, `m12-reviewer-cannot-read-analyst-session`) — намеренно добавленные в UI-pass v2 шаги; vs `a6a8765` 17/17 идентичны.
  - `ui-pass-v2` — новый spec, базы нет (в `api-json-compare.json` не входит).
- **Network (`compare-network.py`, `network-compare.txt`/`.json`):**
  - `m1-runtime` 49=49 diff 0; `m10-hunt-ui` 81=81 diff 0; `m11-demo` 134=134 diff 0 (vs `a6a8765` run2 и vs `72c513f`); `m11-runtime.probe` 93=93 diff 0; `m13-cti-loop` 67=67 diff 0; `ui-pass-v2` 21 requests (9 unique), external 0 (новый spec, без базы).
  - `m12-copilot` (trace-based) 79 vs 74: `multisetDiff=5` — те же намеренно добавленные 5 запросов, что и в исходном UI-pass v2: +1 `POST …/copilot/suggestions/{id}/discard`, +1 `POST 201 …/copilot/sessions/{id}/messages`, +1 `GET …/copilot/sessions/{id}`, +2 `GET …/copilot/sessions?status=ALL` (вторая suggestion-сессия и Discard-шаг в `m12-copilot.spec.ts`); external 0.
  - `m10-demo` 71 vs 75: `multisetDiff=4`, только **меньше** существующих GET (`/history`, `/inventory`, `/pir`, `/profile` по −1): baseline делал два стартовых раунда этих запросов, кандидат — один (timing initial-load); новых путей/запросов нет, external 0.
  - `ui-pass` 110=110; `multisetDiff=4` только по статусу двух запросов `agents/definitions` и `agents/sessions`: в baseline они оборваны при навигации (`status=-1`) и следом повторены (`200`), в кандидате сразу `200` (итоговые counts совпадают: 4 и 2); external 0. Роста сети нет.
  - Внешних запросов — 0 во всех спеках.

## 6. UI Stacks page checker

Ранее (кандидат `4d78d2b`): `/intelligence` 7 находок, `/hunt-reviews` 7, `/copilot/<id>` 7 — только pre-existing shell/sidebar <12px (`Intelligence Center` 11.5px, заголовки групп 11px, «Синтетические данные» 9.6px, `DEV` 10px); `/run?run=<id>` — те же 7 + 12 legacy-компонентов вне mapping (`HarnessOutcomeResult`/`HarnessReportDraftPanel`/`HarnessOutcomeForm`/`harness.css`). В v2-зоне находок не было; rework-правки (P2-5: 11px→12px в рейле стадий и `MEMORY_CANDIDATE_DEFERRED`; новый toggle) не добавляют находок <12px и overflow. Свежий запуск checker в этом rework не выполнялся (отчёт/скрины `check/` относятся к `4d78d2b`); shell/sidebar и legacy Run-панели не переписывались — эти находки остаются pre-existing advisory вне v2-scope.

## 7. Скриншоты before/after

- `before/` — из `docs/evidence/ui-redesign/after/` (база `a6a8765`): `hunt-reviews-{1440,360}`, `copilot-{1440,360}`, `run-{1440,360}`, `intelligence-{1440,360,1440-dark}`.
- `after/` (переснято на rework `90af0d0`, из финальных Playwright-артефактов):
  - `hunt-review-1440.png`, `hunt-review-360.png` — H1 после settle-анимации (m11-demo);
  - `run-1440.png`, `run-360.png`, `run-details-open-1440.png` — Run + открытые детали с полными label стадий;
  - `intelligence-1440.png`, `intelligence-1440-dark.png`, `intelligence-360.png`, `intelligence-360-dark.png` — Разведка по умолчанию (один SearchInput, toggle закрыт);
  - `intelligence-fulltext-1440.png`, `intelligence-fulltext-360.png` — Разведка с открытым полнотекстовым поиском и результатом (`search-hit`/`search-total`);
  - `copilot-1440.png`, `copilot-360.png`, `copilot-discarded-1440.png` — Copilot suggestion/discarded.
- `check/<screen>/{1440,390}-{light,dark}.png` + `report.txt` — от `4d78d2b` (см. §6).

## 8. Манифест evidence (`docs/evidence/`)

| Путь | Содержимое |
| --- | --- |
| `ui-pass-v2/logs/*.txt` | 4 static-лога (`vitest`, `build`, `lint`, `tsc-strict`), 9 `playwright-*.txt`, 9 `prepare-*.txt` — все закоммичены (не `.log`) |
| `ui-pass-v2/final-summary.json` | команды rework + exit-коды + длительности |
| `ui-pass-v2/api-json-compare.{txt,json}` | нормализованное сравнение API/JSON (обновлено rework-прогоном, новая нормализация `orderOnly`) |
| `ui-pass-v2/api-json-invariants.txt` | контракты/generated byte-identical, blob SHA, rework-дельта forbidden paths=0 |
| `ui-pass-v2/network-compare.{txt,json}` | сетевое сравнение 9 спеков vs `a6a8765`/`72c513f` |
| `ui-pass-v2/compare-api-json.mjs`, `compare-network.py` | скрипты сравнения (воспроизводимые) |
| `ui-pass-v2/denylist.txt`, `denylist-report.json` | denylist 0 hits, 5 terms, 147 files |
| `ui-pass-v2/rework/artifacts/<spec>/` | `api-json/`, `network.txt` (копия `network.log` прогона, где есть), `screenshots/` (m11-demo, m12-copilot), `ui-pass-v2-shots/` (включая `intel-fulltext-*.png`), `m12-ui/network.json`, `m11-runtime-probe.json`, `summary.json`, `psql-env.json` |
| `ui-pass-v2/after/`, `before/`, `check/` | скриншоты (см. §7) |
| этот файл | evidence manifest + закрытые/открытые пункты |

## 9. Что остаётся открытым / не проверено

- **P1 backend (known pre-existing, вне UI-pass):** `REQUEST_CHANGES` без `note` принимается backend'ом (200); UI требует заметку. Backend/gates не менялись; нужно решение владельца (чинить backend отдельным тикетом или принять как есть). Повторный независимый Reviewer/Verifier прогон этого rework ещё не выполнялся.
- **P3 advisory (необязательные к закрытию):** (a) официальный UI Stacks checker по-прежнему показывает pre-existing <12px в shell/sidebar (7) и legacy Run-панелях (12) — вне v2-scope; (b) tap targets остальных (не нового toggle) v2-контролов на 360 <44px по мерке Reviewer (официальный checker с порогом 24px находок не даёт); (c) композиция shadcn `Card`+`Separator` для run-card и `Badge` в очереди H1/счётчике rail по mapping не переделывалась (текущие `section`/`StatusIcon`/счётчик сохранены, чтобы не рисковать плотностью и тестами); (d) `shadcn init`-артефакт `src/components/ui/button.tsx` оставлен.
- **Не проверено в этом rework:** реальный QRadar/Threadlinqs/LLM/Vault, покупка/подключение Pro или MCP UI Stacks, остальные 10 маршрутов сверх прохождения существующих e2e; checker не перезапускался (см. §6).
- **Merge/PR в `main`** не выполнялись — только отдельный письменный GO владельца.
