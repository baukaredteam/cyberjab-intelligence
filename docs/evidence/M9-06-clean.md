# M9-06-clean — /unslop финального среза M9-06

- **Статус:** РЕАЛИЗОВАНО в изолированной ветке. `main @ c16fe477044c9fb777f4630e84876658399d3947` не тронут; merge, push и deploy не выполнялись.
- **База:** `f529c9a90bcf1e3d716f88bed8732f6177adecd3` (`m9-06-gate-fix`).
- **Ветка:** `m9-06-clean`.
- **Worktree:** `C:\Users\b.tole\.openmausbot\task-workspaces\d586636b-8e2d-4d1d-b969-0b1fed7d25f5\d58734d4-daef-4d66-89bf-dbf1e36a4f00\cyberjab-m9-06-clean`.
- **Диапазон очистки:** `a046f7b..f529c9a` (M9-06 + evidence + gate-fix).
- **Коммит очистки:** `00c727d9f0182da39f9400f394070302daca5ec9`.

## 1. Что убрано

| Файл | Удалено | Причина |
| --- | --- | --- |
| `backend/app/interfaces/analyst_api/agent_routes.py` | `# The toggle endpoints became part of the frozen OpenAPI snapshot in M9-06.` | История тикета/контракта, не инвариант |
| `backend/app/interfaces/analyst_api/agent_routes.py` | `# Analyst-key and session endpoints are published by M9-06.` | То же |
| `backend/tests/test_m9_06_wiring.py` | Мета-докстринг про «this ticket», «existed before», M7-C/M9-04 | Пересказ истории вместо инварианта |

Итог: 2 файла, **+3 / −7**. Никаких изменений кода, сигнатур, DDL и assertions.

## 2. Что сохранено как high-signal

- `AnalystKeyCard`: маска, очистка raw key из state до ответа, «never rendered/logged/kept».
- `agents-api.ts`: `AGENTS_BASE` — пути не строятся вне общего V1-base.
- `build_hypothesis_bridge` / `propose_hypothesis_from_feed`: per-call `vault://` ref, tenant-scoped reader, PROPOSED-only human gate, закрытый 403 до чтения при отсутствии ключа.
- `0042_tenant_report_seed.sql`: head-pin `IN ('0042','0043')` и комментарий о причинах аддитивности — не тронуты.
- Docstrings HTTP-хендлеров не тронуты: FastAPI кладёт их в `description` операций, то есть они являются текстом публичного контракта.

## 3. Гейты (exit codes)

```text
scripts/test.ps1 -DbTests -E2E
  SQL-пробы 0027–0043 ............... PASS (включая 0042 head-pin на head 0043)
  pytest ........................... 964 passed; EXIT=0
  vitest ........................... 15 files / 69 tests passed; EXIT=0
  Playwright ....................... 7 passed (1.2m); EXIT=0
  итог скрипта ..................... All requested test suites passed; EXIT=0

uv run ruff check app tests ........ All checks passed!; EXIT=0
uv run mypy app .................... Success: no issues found in 160 source files; EXIT=0
uv run lint-imports ................ Contracts: 2 kept, 0 broken; EXIT=0
pnpm --dir apps/analyst-web build .. tsc --noEmit + vite build; EXIT=0
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts   EXIT=0
uv run python export_openapi.py
git diff --exit-code -- contracts/analyst/openapi.json          EXIT=0
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist
  DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s).       EXIT=0
```

Детерминизм: `generated.ts` и `contracts/analyst/openapi.json` после регенерации байт-стабильны (`git diff --exit-code` = 0).

## 4. Проверка zero behavior change

- В рабочем дереве изменены только два файла; AST/сигнатуры/ветвления не менялись.
- Первый прогон гейта выявил, что сокращение docstring `request_pooled_run` меняет `description` операции в OpenAPI (6 contract-тестов упали). Изменение откачено; финальный прогон — зелёный. Это подтверждает: route docstrings — часть контракта, их трогать нельзя.
- `git diff` пуст для `apps/analyst-web/src/api/generated.ts`, `contracts/analyst/openapi.json`, DDL `0043`, SQL 0027–0043, `contracts/operator/openapi.json`.

## 5. Не проверялось

- Живой Vault, провайдер LLM и Threadlinqs не вызывались: CLEAN не выходит за пределы репозитория.
- Merge/push/deploy не выполнялись — нужен отдельный письменный GO.
