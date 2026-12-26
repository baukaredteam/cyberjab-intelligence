# UI-pass v2 — evidence (Engineer)

**Статус:** реализация 4 экранов, skill/registry, тесты и evidence готовы; ветка `ui-pass-v2` (от `ui-redesign @ a6a8765`), `main @ 2c2edf5` и `ui-pass`/`ui-redesign` не тронуты. Merge/PR в `main` не выполнялись. Независимые Reviewer/Verifier прогоны — следующий шаг.

**Источник истины:** `docs/UI-pass-v2-inventory-plan.md`, `docs/UI-pass-v2-mapping.md`.

## 1. Skill / registry / установленные компоненты

- **Официальный skill:** `.claude/skills/uistacks/SKILL.md` + `topics/*`, `scripts/check-page.mjs`, `LICENSE.txt` (MIT, © 2026 UI Stacks (Meya Lab)); lock `skills-lock.json`.
  - Команда: `npx --yes skills add https://uistacks.dev -p -a claude-code --copy` (неинтерактивно, проект).
- **MCP `https://uistacks.dev/mcp`:** не подключался в harness; использован официальный fallback skill + shadcn CLI с registry `@uistacks`. Pro не подключался, `UISTACKS_LICENSE_KEY` не запрашивался и не использовался.
- **Registry:** `apps/analyst-web/components.json` → `"registries": { "@uistacks": "https://uistacks.dev/r/{name}.json" }`.
- **Tailwind/shadcn init:** Tailwind v4 + `@tailwindcss/vite`, alias `@/*` в `tsconfig.json` и `vite.config.ts`; `pnpm dlx shadcn@latest init -t vite -b radix -p nova -y -f` (style `radix-nova`, baseColor neutral, CSS variables, `src/ui.css`).

**Установлено из registry (не вручную):**

| Registry | Компоненты | Путь |
| --- | --- | --- |
| shadcn base (5) | `card`, `textarea`, `scroll-area`, `separator`, `table` | `apps/analyst-web/src/components/ui/*` |
| `@uistacks` free (10) | `approval-request`, `button`, `badge`, `status-icon`, `tabs`, `timeline`, `search-input`, `filter-chips`, `empty-state`, `code-block` | `apps/analyst-web/src/components/uistacks/*` |

Команды:
```bash
pnpm --dir apps/analyst-web add -D tailwindcss @tailwindcss/vite
pnpm dlx shadcn@latest add card textarea scroll-area separator table -y
pnpm dlx shadcn@latest add @uistacks/approval-request @uistacks/button @uistacks/badge @uistacks/status-icon @uistacks/tabs @uistacks/timeline @uistacks/search-input @uistacks/filter-chips @uistacks/empty-state @uistacks/code-block --path src/components/uistacks -y
```

- `src/components/ui/button.tsx` создан `shadcn init`, в коде используется `uistacks/button.tsx`; файл оставлен.
- Новые зависимости только для UI-стека (см. `api-json-invariants.txt`): `tailwindcss`, `@tailwindcss/vite`, `shadcn`, `radix-ui`, `lucide-react`, `motion`, `class-variance-authority`, `cn`, `tw-animate-css`, `@fontsource-variable/geist`.
- **MIT-расширения установленных копий:** `approval-request.tsx` (русские labels, слот заметки, `onRework/reworkDisabled`, `resultOverride`, `testIds`, `showApprove/showDeny`), `tabs.tsx` (`testId` вкладки), `empty-state.tsx` (`data-testid="empty-state"`), `button.tsx` (`border-0`/ghost `bg-transparent`, чтобы legacy generic `button` не рисовал рамку).
- `src/ui.css`: Tailwind + legacy CSS в `@layer legacy`, токены Monocode violet (`#6D28D9`) для UI Stacks/shadcn, тёмные значения для `:root[data-theme="dark"], :root.dark`. Legacy `--muted` (текст) сохранён; fill-токен UI Stacks (`bg-muted`) маппится на `--fill-muted`.
- `tsconfig.json`: `exactOptionalPropertyTypes` и `noUncheckedIndexedAccess` выключены — неизменённые registry-компоненты на `motion/react` с ними не компилируются; `strict: true` сохранён.
- README: `apps/analyst-web/README.md` (список компонентов, команды, registry, путь skill).

## 2. Что реализовано (4 экрана, только presentation/composition)

| Экран | Реализация |
| --- | --- |
| **H1 `/hunt-reviews`** | UI Stacks `Tabs` (H1/H2/H3 + counts) вместо кнопок; слева плотная очередь в shadcn `ScrollArea` (`StatusIcon in-review`, 2 строки statement + meta, active `select-soft` + полоса); справа `ApprovalRequest` (`allowAlways=false`, risk low, overline «H1 · Гипотеза на ревью», title=statement, 4 details) + видимая shadcn `Textarea` заметки; «На доработку» → `REQUEST_CHANGES`, disabled при пустой заметке; русские «Принято/Отклонено/На доработке». «Источник, автор и digest» — закрытый native `<details>` с UI Stacks `Timeline`, `Separator`, `CodeBlock`. H2/H3 панели сохранены. |
| **Copilot `/copilot`** | Плотный rail сессий (`ScrollArea`, `Button secondary` «Новый диалог», active accent-soft/полоса, meta `Отчёт · дата · N сообщений`); открытый чат без карточек у assistant, user — компактный пузырь; сообщения в `ScrollArea` с pin-to-latest; composer sticky (shadcn `Textarea` + native select `copilot-agent-select` + `Button` send, счётчик/подсказка `sr-only`, `maxlength=4000`); >200 символов или >3 строк — clamp + ghost `Button` «Показать полностью», полный текст сервера без изменений; tool-calls — одна `<details>` «Инструменты · N», внутри `Badge`, `CodeBlock` для args/result; suggestion = `ApprovalRequest` (Применить/Отклонить → существующие Apply/Discard, результат «Применено/Отклонено» + ссылка в очередь), поля/AQL/таблица/static-check/digest — в закрытом disclosure с `CodeBlock`/shadcn `Table`. |
| **Run `/run`** | Левая колонка — shadcn `Card` «Запуск» (native select + `Button`: primary только если run не выбран) и «Запуски клиента» (`ScrollArea`, `StatusIcon`, active accent-soft/полоса); справа run-card на shadcn `Card`: h2 отчёт, одна meta-строка, один `Badge`/`StatusIcon` (+ скрытый код), один primary CTA по состоянию (review/advance; S6 — существующая форма), ghost cancel/`CopilotEntryButton`, компактный `checks-list` G0–G4/H1–H3 (`StatusIcon` + gate + outcome `Badge` + reason). Стадии/артефакты/события — в закрытом `harness-details` (`Timeline`, `CodeBlock`, `StatusIcon`); технические детали и термины — закрытые disclosure. |
| **Разведка `/intelligence`** | Один UI Stacks `SearchInput` вместо двух полей; ввод фильтрует видимый список локально по title/summary, Enter/`onSearch` запускает существующий `/intelligence?q=`, clear возвращает scope; `FilterChips` Все/Соответствие/Требует контекста с counts; плотная shadcn `Table` (`intel-list`, строки `intel-card`): Отчёт (title + 1-line summary), Статус (`Badge` + `StatusIcon`), Почему релевантно (lazy expand по клику — существующий match-detail endpoint, до 3 факторов; на загрузке страницы 0 запросов), Действия (ghost «Почему релевантно» toggle + ghost «Разобрать» → существующий drawer); «Требует контекста» — таблица внутри `needs-context` ниже. Все прежние `data-testid` сохранены. |

Остальные 10 маршрутов и shell/sidebar не переписывались; legacy CSS подключён слоем `legacy`, чтобы новые utility-классы имели приоритет только там, где применяются.

## 3. Результаты проверок (свежие exit-коды)

Все команды — из worktree `wt-ui-pass-v2`, свежая disposable БД (`EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` → exit 0) **перед каждым** Playwright spec.

| Проверка | Результат | Exit |
| --- | --- | --- |
| `pnpm --dir apps/analyst-web test` | 31 file, **287 passed** | 0 |
| `pnpm --dir apps/analyst-web build` | `tsc --noEmit && vite build` OK | 0 |
| `pnpm --dir apps/analyst-web lint` | eslint OK (0 errors/warnings) | 0 |
| Playwright `ui-pass.spec.ts` | 1 passed | 0 |
| Playwright `ui-pass-v2.spec.ts` (новый: Разведка search/filter/lazy-why + скриншоты) | 1 passed | 0 |
| Playwright `m11-demo.spec.ts` | 2 passed | 0 |
| Playwright `m11-runtime.probe.spec.ts` | 2 passed | 0 |
| Playwright `m12-copilot.spec.ts` | 1 passed | 0 |
| Playwright `m1-runtime.spec.ts` | 1 passed | 0 |
| Playwright `m10-hunt-ui.spec.ts` | 5 passed | 0 |
| Playwright `m10-demo.spec.ts` | 3 passed | 0 |
| Playwright `m13-cti-loop.spec.ts` | 2 passed | 0 |
| Backend pytest `test_db_h1_request_changes_two_rounds_keep_proposed_and_parent_chain` | 1 passed | 0 |

Логи: `docs/evidence/ui-pass-v2/logs/`.

**Новые/адаптированные проверки:**
- H1: Accept и Reject с заметкой (m11-demo/m10); Rework disabled при пустой заметке → enabled после ввода текста → снова disabled после очистки (m11-demo + unit `HuntReviewDetail.test.tsx`); backend-путь `REQUEST_CHANGES` — pytest выше. Заметка теперь видима без раскрытия disclosure; `hunt-review-note-details` остался native `<details>` для привязки клиента/актива (старые helper'ы открывают его и видят заметку).
- Copilot: clamp `200/201` и `3/4 строки` (unit), «Показать полностью»/сворачивание, tool-calls, Apply → APPLIED + ссылка очереди, **Discard → DISCARDED «Отклонено»** (новый шаг в m12-copilot, вторая сессия-предложение в том же диалоге; счётчик сообщений 4→6).
- Run: `harness-checks-list` виден в карточке при закрытом `harness-details`; один `.primary:visible` в каждом состоянии (m11-demo/runtime); на 360 карточка отчёта идёт первой, сайдбар ниже без наложения (`shrink-0` против legacy flex-сжатия).
- Разведка: один `searchbox`, таблица, 0 detail-запросов и 0 `?q=` при загрузке/локальном вводе; Enter → `/intelligence?q=macOS`; clear → scope; FilterChips переключают одни и те же таблицы; lazy «Почему релевантно» → ровно 1 запрос к существующему `/intelligence/{id}/matches/{customerId}`, 1–3 factor rows, повторный клик закрывает без нового запроса; «Разобрать» открывает drawer с 4 вкладками.
- Адаптации старых тестов только под новую разметку: `ui-pass` (`.pill` → UI Stacks Badge/StatusIcon), `m11-demo` (scroll к Accept на 360 перед `toBeInViewport`, проверка `data-variant`/Rework), `m12-copilot` (`toHaveClass(/primary/)` → `data-variant`, счётчик сообщений из-за нового Discard-шага), `runControls.test.tsx` (Badge вместо legacy status-badge, gates в checks-list), `CopilotViews.test.tsx` (полный текст после expand, data-variant, «2 сообщений»).

## 4. Denylist

`DENYLIST_FILE` из main repo (`…/cyberjab-intelligence/.denylist-terms`, 5 терминов):
```
node scripts/denylist-scan.mjs --require-all --out docs/evidence/ui-pass-v2/denylist-report.json apps/analyst-web/src apps/analyst-web/e2e
```
**exit 0 — 5 terms, 147 files, 0 hits, missing_targets []** (`denylist.txt`, `denylist-report.json`).

## 5. API / JSON / контракты

- `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts` **байт-идентичны** `72c513f` и `a6a8765` (`git diff --exit-code` = 0; blob SHA совпадают) — `api-json-invariants.txt`.
- Запретные пути (`backend`, `contracts`, `scripts`, `fixtures`, `db`, `.github`, root package files, `apps/analyst-web/src/api/{hooks,client,analysis,review,deliverables}.ts`) vs `72c513f`: **0 files**. Изменён только `apps/analyst-web/package.json` (разрешённые UI-зависимости) и UI-файлы.
- Нормализованное сравнение `api-json` пойманных ответов (`compare-api-json.mjs`, UUID/hex/ISO/HTTP-date + случайные run-tag'и): `api-json-compare.txt`.
  - `m1-runtime` 34/34, `m10-hunt-ui` 4/4, `m10-demo` 10/10, `m11-runtime.probe` 4/4, `m12-copilot` 17/17, `m13-cti-loop` 28/28 — идентичны `a6a8765`.
  - `m11-demo`: 4/5 идентичны; `m11-08-own-timeline.json` — тот же набор 10 артефактов в другом порядке (order-only; vs `72c513f` помечен `orderOnly=1`).
  - `m12-copilot` vs `72c513f`: в старой базе 11 файлов (не было harness-шагов), в кандидате 17 — только добавленные файлы, общие 11 идентичны.
- Сеть (`network-compare.txt`): `m11-demo` vs `72c513f` — мультимножество запросов совпадает (134/134, 0 diff); vs `a6a8765` +2 `GET …/harness/runs/{id}/timeline` (доп. проверки). `m12-copilot`: +5 API-запросов и один новый путь `…/copilot/suggestions/{id}/discard` из намеренно добавленного Discard-шага; внешних запросов 0 в обеих версиях.

## 6. UI Stacks page checker (`check-page.mjs`)

Запуск на живом приложении (1440/390, light/dark) для 4 экранов; скрины и `report.txt`: `docs/evidence/ui-pass-v2/check/<screen>/`.

- `/intelligence` — единственные находки: **7** элементов shell/sidebar <12px (`Intelligence Center` 11.5px, заголовки групп 11px, `Синтетические данные` 9.6px, `DEV` 10px). Новые зоны v2 — 0 находок.
- `/hunt-reviews` — те же **7** shell/sidebar.
- `/copilot/<session>` — те же **7** shell/sidebar (исправлены найденные в v2: контраст времени в user-message (opacity legacy) и tap-target ссылки результата <24px).
- `/run?run=<id>` — **7** shell/sidebar + **12** унаследованных компонентов вне mapping (`harness-meta-label` 10px и др. в `HarnessOutcomeResult`/`HarnessReportDraftPanel`/`HarnessOutcomeForm`, которые не входили в v2 и не переписывались).
- Sidebar/shell не переписывались по условию; эти находки не относятся к новым компонентам 4 экранов.

## 7. Скриншоты before/after

`docs/evidence/ui-pass-v2/before/` — из `docs/evidence/ui-redesign/after/` (base `a6a8765`): `hunt-reviews-{1440,360}`, `copilot-{1440,360}`, `run-{1440,360}`, `intelligence-{1440,360,1440-dark}`.
`docs/evidence/ui-pass-v2/after/`: `hunt-review-{1440,360}`, `run-{1440,360}`, `run-details-open-1440`, `copilot-{1440,360}`, `copilot-discarded-1440` (из m11/m12 Playwright artifacts), `intelligence-{1440,360}-{light,dark}` (из ui-pass-v2 spec).
Дополнительно `check/<screen>/{1440,390}-{light,dark}.png` — page checker.

## 8. P2 / P3 / что остаётся

- **P0/P1/P2 дефектов не известно.**
- **P3 (verification gap):** Rework (`REQUEST_CHANGES`) в браузере проверен до состояния enabled/disabled по заметке и unit-тестом; сам клик «На доработку» в E2E не выполнялся (сценарий m11-demo расходует обе H1-карточки на Accept/Reject). Backend-переход `REQUEST_CHANGES` покрыт pytest (exit 0).
- **P3:** `check-page` находит пре-существующие <12px подписи в shell/sidebar (7) и legacy outcome/report-панелях Run (12) — не входят в v2 scope, не исправлялись, чтобы не трогать shell/остальные компоненты.
- **P3:** `tsconfig` ослаблен по двум флагам (`exactOptionalPropertyTypes`, `noUncheckedIndexedAccess`) ради неизменённых registry-компонентов; `strict` включён.
- **P3:** `shadcn init` создал неиспользуемый `src/components/ui/button.tsx`; оставлен как артефакт init.
- **P3:** сравнение vs `72c513f` по артефактам доступно только для m11/m12 (старые base-artifacts); остальные спеки сравнены с `a6a8765` (дельта UI-редизайна не меняла API).
- **Не проверено:** независимые Reviewer/Verifier прогоны, реальный QRadar/LLM/Vault, покупка/подключение Pro, MCP-подключение UI Stacks, остальные 10 маршрутов сверх прохождения существующих e2e.
