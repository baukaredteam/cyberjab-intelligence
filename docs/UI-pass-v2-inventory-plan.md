# UI-pass v2 — inventory, registry plan, Engineer skills/MCP

- **Статус:** planning only; код, зависимости и registry **не установлены** — ждём GO владельца на mapping/установку
- **Ветка:** `ui-pass-v2` от `ui-redesign @ a6a8765` (worktree `wt-ui-pass-v2`); `main` = `2c2edf5`, не трогается
- **Основание:** сообщение владельца 2026-12-26: «UI-pass v2 — REJECT текущего light-shell как финал; CyberJab = CTI/hunt workbench, component density как UI Stacks / ops console»
- **Границы:** только UI composition + components для 4 экранов (H1 `/hunt-reviews`, Copilot, Run, Разведка `/`). API-контракты, гейты, tenant/RBAC, deterministic Copilot, H1/H2/H3, Apply≠approve — без изменений.
- **D-02/D-03 не смешиваются:** D-02 (уведомления из разведданных) и D-03 (`/ops`, Operator Console) не открываются, не добавляются в UI и не входят в этот UI-pass; `/ops` остаётся скрыт, 14 маршрутов сохраняются.

## 1. Inventory: что уже есть

| Слой | Факт | Вывод |
|---|---|---|
| React / сборка | React 19.3, React Router 8.5, TanStack Query 5, Vite 8, TypeScript 5.9, pnpm | подходит для shadcn/ui + UI Stacks (React 19 + Tailwind v4 + Motion) |
| shadcn/ui | `components.json` отсутствует; `shadcn` в зависимостях нет; `src/components/ui` нет | **ничего не установлено** — нужен `shadcn init` |
| Tailwind | `tailwindcss`, `@tailwindcss/vite` отсутствуют; CSS только ручные `styles.css`, `copilot.css`, `harness.css` | нужен Tailwind v4 + аккуратный ввод, чтобы не сломать 14 маршрутов |
| Сопутствующие | `@radix-ui/*`, `class-variance-authority`, `clsx`, `tailwind-merge`, `lucide-react`, `motion` отсутствуют | поставит `shadcn init` и UI Stacks (motion/lucide-react обязательны UI Stacks) |
| Alias | в `tsconfig.json` и `vite.config.ts` нет `@/*` | добавить `@/* → ./src/*` (как требует shadcn/UI Stacks) |
| Текущая тема | светлая тема + dark toggle из `ui-redesign`; custom CSS tokens | **не финал**; 4 экрана пересобираются на UI Stacks components/tokens, остальные маршруты остаются рабочими |
| UI Stacks free registry | `https://uistacks.dev/r/registry.json` — **73** free-компонента; лицензия MIT (проверено `LICENSE`: «MIT License, Copyright (c) 2026 UI Stacks (Meya Lab)») | free set доступен; Pro не покупаем и ключ не используем |
| UI Stacks docs | registry `@uistacks`: `https://uistacks.dev/r/{name}.json`; MCP: `https://uistacks.dev/mcp`; skill: `npx skills add https://uistacks.dev` | CLI-установка по имени + skill работают без ключа |
| Pro-only паттерны | `attention-queue`, `agent-inbox`, `run-card`, `checks-list`, `tool-call`, `prompt-input`, `message`, `human-checkpoint` — **Pro** (не входят в free registry) | **не устанавливаем**; собираем паттерн из free UI Stacks + shadcn primitives по skill-правилу «чего нет — compose из компонентов и токенов» |
| Free block | `approval-with-history` (Free) не имеет registry JSON (404) | в установку не берём; композируем из free `approval-request` + `timeline` + `badge` + `button` |

## 2. Engineer: skills / MCP сейчас и что подключим

**Сейчас (проверено `skill-state/bfb7074c-…/skills.json` и `mcp_server list`):**
- включены: `ui-ux-pro-max`, `design-taste-frontend`, `poteto-mode`, `swarm`, `implement`, `tdd`, `correct`, `interrogate`, `unslop`, `agent-browser`;
- **UI Stacks skill — НЕТ**; **UI Stacks MCP — НЕТ** (per-bot MCP servers: 0, `mcpServers` пуст);
- `design-taste-frontend` / `ui-ux-pro-max` разрешено использовать **только как anti-pattern/QA-чеклист**, не как источник собственного визуального языка. Визуальный язык v2 = UI Stacks (free) + shadcn/ui.

**План подключения (первый шаг реализации после GO):**
1. Установить официальный skill: `npx skills add https://uistacks.dev` в проект (`.claude/skills/uistacks/`), закоммитить skill + license notice; Engineer обязан прочитать `.claude/skills/uistacks/SKILL.md` и следовать 6 шагам (Sketch → Find → Install → Read props → Wire → Check).
2. MCP `https://uistacks.dev/mcp` (HTTP, free, без ключа): подключить per-bot, если harness это позволяет; сейчас такого per-bot канала нет. Официальный fallback UI Stacks для этого случая — **skill + shadcn CLI с registry `@uistacks`**; MCP не блокирует и ключ не нужен.
3. Pro не подключаем: в `components.json` только `@uistacks`, без `@uistacks-pro`/`UISTACKS_LICENSE_KEY`; `UISTACKS_LICENSE_KEY` не запрашиваем.
4. При начале реализации Engineer фиксирует в README: установленные UI Stacks компоненты (10), shadcn-компоненты (5), registry и skill.

## 3. Registry / install plan (после GO)

1. `pnpm --dir apps/analyst-web add -D tailwindcss @tailwindcss/vite`; добавить `@tailwindcss/vite` в `vite.config.ts`; `@/*` alias в `tsconfig.json` + Vite; стили Tailwind импортировать так, чтобы preflight не ломал legacy CSS (проверка всех 14 маршрутов + `/work`, 1440/360, light/dark).
2. `pnpm dlx shadcn@latest init` (style new-york, baseColor neutral, CSS variables, src, alias `@/*`); проверить, что `src/styles.css` не перезаписан без контроля; `components.json`:
   ```json
   "registries": { "@uistacks": "https://uistacks.dev/r/{name}.json" }
   ```
3. Установить shadcn base (5): `card`, `textarea`, `scroll-area`, `separator`, `table` → `src/components/ui/*`. Нативные `<select>` для `copilot-agent-select` и `harness-report-select` оставить (E2E используют `selectOption`), стилизовать токенами.
4. Установить UI Stacks free (10) в отдельную папку, чтобы не конфликтовать с shadcn `button`/`table` (skill: `--path`):
   ```bash
   npx shadcn@latest add @uistacks/approval-request --path src/components/uistacks
   npx shadcn@latest add @uistacks/button @uistacks/badge @uistacks/status-icon @uistacks/tabs \
     @uistacks/timeline @uistacks/search-input @uistacks/filter-chips @uistacks/empty-state @uistacks/code-block \
     --path src/components/uistacks
   ```
   (Если CLI не принимает список — ставить по одному те же 10 имён; в README зафиксировать фактические пути импорта и результат `shadcn` CLI.)
5. UI Stacks зависимости: `motion`, `lucide-react` (ставит CLI/пакетный менеджер). Новые пакеты — только эти; backend/contracts/scripts/fixtures/db не трогать, `generated.ts`/`openapi.json` байт-стабильны.
6. Порядок кода: `H1 → Copilot → Run → Разведка` атомарными коммитами; каждая install-команда и mapping — в README/evidence; без mapping и без реальной установки из registry UI не принимать.
7. Проверки после каждого этапа: `vitest`, `build`, `lint`, затронутые Playwright (`ui-pass`, `m11-demo`, `m11-runtime.probe`, `m12-copilot`, плюс m1/m10/m13 если меняются селекторы), `denylist`, API/JSON vs `72c513f` (или текущей базы `ui-redesign` — зафиксировать base SHA в спеке v2 до старта), скриншоты 1440×900/360×800.
8. Reviewer сверяет реализацию с `docs/UI-pass-v2-mapping.md`; Verifier гоняет те же H1/Copilot/Run/Разведка flows.

## 4. Ограничения приёмки v2

- Не принимать: пустые белые поля на 60% экрана, два поисковых инпута без списка, generic purple buttons без иерархии, самодельные «красивые» карточки вместо установленных `@uistacks/*`/shadcn blocks.
- Не использовать security-dashboard шаблоны с KPI-графиками угроз как референс.
- Pro не покупать; free MIT set; ключ не запрашивать.
- D-02/D-03 и новые фичи не примешивать; UI-pass v2 — только presentation/composition.
