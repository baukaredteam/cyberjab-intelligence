# M12 H-06 (UI Copilot) — CLEAN round 2 (`/unslop`)

- **Ветка:** `m12-06-ui`; HEAD до CLEAN — `107eb905851e1477c33df7587f4eb165be01cdb7` (`b6fb16a` fix+tests, `107eb90` evidence `M12-UI-rework.md`).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-06`.
- **Дельта:** `46aaaf1..107eb90` — `apps/analyst-web/src/pages/IntelligencePage.tsx` (+23/−11), `HuntHypothesisPage.tsx` (+11/−11), `features/copilot/CopilotEntryButton.tsx` (+23/−9), `features/copilot/CopilotViews.test.tsx` (+71), `e2e/m12-copilot.spec.ts` (+16/−3), `docs/evidence/M12-UI-rework.md` (+64, evidence Engineer'а — не трогался).
- `main` (`f0d87f3`) и `m12-integration` (`b9bdc58`) не тронуты; merge и переписывание истории не выполнялись. `apps/analyst-web/src/api/generated.ts`, `client.ts`, `contracts/analyst/openapi.json`, backend, `0043–0047` и прежние evidence не изменялись.

## Результат: чистить нечего (код не менялся)

- **Добавленных комментариев в дельте — 2 строки, обе — why-комментарий, сохранён:**
  - `e2e/m12-copilot.spec.ts`: `// Deliberate 422 responses must stay local to this spec: do not use the shared watchPage() unexpected buffer that the next spec drains.` — объясняет, почему этот спек не использует общий `watchPage()`-буфер (иначе следующие спеки унаследуют ожидаемые 422); высокосигнальный инвариант изоляции e2e.
- В `CopilotEntryButton.tsx`, `CopilotViews.test.tsx`, `HuntHypothesisPage.tsx`, `IntelligencePage.tsx` комментариев/докстрингов нет; баннеров, нарратива «Added for…» и дублирующих докстрингов нет.
- **Мёртвого кода и неиспользуемых импортов/экспортов нет:** `eslint .` чист; новые пропсы `contextKind`/`resolveContext`/`contextReady` используются в `CopilotEntryButton` и переданы из `IntelligencePage`; `fetchReportRunContext` импортируется и вызывается в `resolveReportContext`; `useReportRunContext` больше не импортируется в `IntelligencePage`; `tsc --noEmit` + `vite build` проходят.

## Что сохранено намеренно

- Оба why-комментария в `e2e/m12-copilot.spec.ts` (изоляция 422/буфера между спеками).
- Весь функциональный код, разметка, `data-testid`, тексты, стили, тесты и ассерты — без изменений.
- `docs/evidence/M12-UI-rework.md`, `generated.ts`, `client.ts`, `openapi.json`, backend — без изменений.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| `git diff --stat 46aaaf1..107eb90` | 6 файлов, +158/−34 (см. выше) |
| `git diff --check 46aaaf1..107eb90` / `git diff --check` | **exit 0** / **exit 0** |
| `pnpm --dir apps/analyst-web lint` | **exit 0** — `eslint .` без ошибок |
| `pnpm --dir apps/analyst-web test` | **exit 0** — `Test Files 22 passed (22)`, `Tests 139 passed (139)` |
| `pnpm --dir apps/analyst-web build` | **exit 0** — `tsc --noEmit && vite build`, `206 modules transformed`, `built in 382ms` (только pre-existing warning о chunk >500 kB) |
| `pnpm --dir apps/analyst-web exec playwright test e2e/m12-copilot.spec.ts` | **exit 0** — `1 passed (19.1s)` (БД/серверы были доступны, `m3-e2e-prepare` не потребовался) |
| `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **exit 0** — generated.ts не менялся |
| `git diff --exit-code 107eb90 -- apps/analyst-web/src/api/generated.ts` | **exit 0** |
| `git status --short` до коммита | пусто (код не менялся) |

## Примечания и риски

- CLEAN round 2 — только evidence-файл; ни строки кода, разметки, стилей, тестов или комментариев не изменено. В дельте `46aaaf1..107eb90` найден один комментарий (why, изоляция e2e-буфера) — сохранён; мёртвого кода и неиспользуемых импортов нет.
- Риск регресса — нулевой (рабочее дерево совпадает с `107eb90`; lint/test/build/e2e зелёные).
