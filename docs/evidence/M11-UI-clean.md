# M11 H-08 — CLEAN (`/unslop`)

- **Ветка:** `m11-08-ui`, коммит CLEAN поверх `473e29d`; база дельты `786a689` (`m11-integration`).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08`.
- `main` (`b52a1cc`) и `m11-integration` (`786a689`) не тронуты; push/merge не выполнялись.

## Diffstat чистки (`473e29d..CLEAN`)

| Файл | +/- |
|---|---|
| `apps/analyst-web/e2e/m11-demo.spec.ts` | +5 / −4 |
| `apps/analyst-web/src/features/harness/HarnessOutcomeResult.tsx` | +1 / −2 |
| `apps/analyst-web/src/features/harness/HarnessTimeline.tsx` | +0 / −5 |
| `apps/analyst-web/src/features/harness/mappers.ts` | +1 / −9 |
| `apps/analyst-web/src/pages/HuntRunPage.tsx` | +1 / −3 |
| `backend/tests/test_m11_report_memory.py` | +3 / −3 |
| **Итого** | **+11 / −26** (6 файлов) |

## Что удалено

- **Тикет-мета в комментариях/докстрингах:**
  - `e2e/m11-demo.spec.ts`: из шапки убран `M11-08`; сохранены смысловые инварианты (только синтетические данные, live SIEM/токены/ключ LLM не используются, harness не исполняет SIEM-запросы, AQL копируется вручную).
  - `backend/tests/test_m11_report_memory.py`: сняты префиксы `P3-6:` и `P3-5:` у двух explain-комментариев; текст про tenant-bound аудит и отказ экспорта `HUNT_REPORT` без `SAWarning` сохранён.
- **Мёртвый код:**
  - `HarnessTimeline.tsx`: удалена неиспользуемая экспортная `latestOutcomeArtifact` и ставший лишним импорт `latestArtifact`.
  - `mappers.ts`: удалена неиспользуемая `verdictLabel` (и импорт `VERDICT_LABELS`); удалена identity-обёртка `runStageLabel` (`return stage`), в `HuntRunPage.tsx` её вызов заменён на `selectedRun.currentStage` — вывод идентичен.
  - `HarnessOutcomeResult.tsx`: удалена избыточная проверка `item === firstOutcome` (при `index === 0` всегда истинна); бейдж «первая строка» показывается по тем же условиям `index === 0 && outcome.escalate`.

## Что сохранено намеренно

- **Why-комментарии и инварианты:** allowlist полей перед DOM (`mappers.ts`), отсутствие исполнения в SIEM, self-review→403, tenant-scope, 0 доставок, память только после ручного H3 — остались без изменений.
- **Docstring'и `router.py`** (`RunContextDraft`, `report_run_context`): входят в OpenAPI `description` (`contracts/analyst/openapi.json`), поэтому не трогались.
- **`data-testid` и селекторы** не менялись; UI-тексты и `ticket: "M11-08"` в evidence-метаданных E2E не трогались.
- **Замороженные файлы** (`0043`–`0046`, `cloud_model_adapter.py`, `vault_writer.py`, `agents/*`, `hunting/contracts.py`) — не трогались.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| `git diff --exit-code 473e29d -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json contracts/operator/openapi.json` | **exit 0** (пусто) |
| AST Python без docstring'ов для `backend/tests/test_m11_report_memory.py` vs `473e29d` | **равен** (`PY_AST_EQUAL: True`, exit 0) |
| TSX/TS diff — только комментарии, удалённые неиспользуемые экспорты и избыточное условие; логика/`data-testid` не изменены | подтверждено diff'ом |
| `git diff --check` | **exit 0** |
| Замороженные пути (`git diff --exit-code 473e29d -- …`) | **exit 0** (пусто) |
| `pnpm --dir apps/analyst-web lint` (`eslint .`) | **exit 0** |
| `pnpm --dir apps/analyst-web test` (`vitest run`) | **exit 0** — 19 файлов, 90 тестов passed |
| `pnpm --dir apps/analyst-web build` (`tsc --noEmit && vite build`) | **exit 0** (195 modules, предупреждение о размере чанка >500 kB — предсуществующее) |
| `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts` | **exit 0** — 2 passed (29.5s); стек поднимался самим спеком (`startAll`, disposable `cyberjab_test`) |
| `uv run --directory backend pytest -q tests/test_m11_report_memory.py tests/test_m11_s3_s4_h1.py tests/test_openapi_contract.py` | **exit 0** — 25 passed, 22 skipped (`TEST_DATABASE_URL(_MIGRATOR)` не заданы), 1 warning |
| `uv run --directory backend ruff check .` | **exit 0** — All checks passed |
| `uv run --directory backend mypy app` | **exit 0** — no issues in 193 source files |
| `uv run --directory backend lint-imports` | **exit 0** — 2 contracts kept, 0 broken |

## Примечания

- DB-тесты в pytest пропущены без `TEST_DATABASE_URL(_MIGRATOR)`; живой (с БД) прогон выполнен в Playwright E2E, где спек поднимает disposable `cyberjab_test`.
- `contracts/analyst/openapi.json` и `generated.ts` не изменялись (exit 0).
