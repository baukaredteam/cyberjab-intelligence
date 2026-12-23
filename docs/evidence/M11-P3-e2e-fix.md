# M11 P-3 — E2E DOM expectations fix (RED → GREEN)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Ветка:** `m11-p3-m10-mediums`; база `2d75403a5b317fab71b3ae66e9105aa215b9686b` (VERIFY receipt поверх CLEAN `f44e221`; дерево = `main b52a1cc`).
- **Причина BLOCKED (из `M11-P3-verify.md`):** P3-02 заменяет сырые `EVENT NAME` непрозрачными метками `event-1…N`. Три DOM-ожидания в Playwright остались на сырых именах, из-за `serial`-режима 4 теста не запускались.

## 1. Изменения (только E2E-спеки, runtime-код P-3 не тронут)

| Файл : строка | Было | Стало |
| --- | --- | --- |
| `apps/analyst-web/e2e/m10-demo.spec.ts:429` | `hunt-log-event-names` содержит `"Process Creation"` | содержит `"event-1"` |
| `apps/analyst-web/e2e/m10-hunt-ui.spec.ts:356` | `hunt-log-event-names` содержит `"User Login"` | содержит `"event-1"` |
| `apps/analyst-web/e2e/m10-hunt-ui.spec.ts:357` | `hunt-log-event-names` содержит `"Password Reset"` | содержит `"event-2"` |

Canary (сырое имя не попало в отрендеренную структуру):
- `m10-demo.spec.ts:442`: `expect(await structure.innerHTML()).not.toContain("Process Creation")`.
- `m10-hunt-ui.spec.ts:370-371`: `expect(structureHtml).not.toContain("User Login")` и `not.toContain("Password Reset")`.

Проверка `rg -n "Process Creation|User Login|Password Reset|hunt-log-event-names|eventNames" apps/analyst-web/e2e`: сырые имена остались только во входных `RAW_LOG`-фикстурах (`m10-demo.spec.ts:36,38`, `m10-hunt-ui.spec.ts:22,24,25`); других ожиданий сырых имён в DOM/API нет. `docs/evidence/M11-P3-verify.md` не изменялся.

## 2. Изоляция БД

Гейт и Playwright выполнялись на отдельной disposable-БД **`cyberjab_m5b_test`** (владелец `cyberjab_migrator`, `alembic_version=0044`), не на общей `cyberjab_test` (её использует H-02). Worktree H-02 и `cyberjab_test` не затрагивались.

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
$env:EXPECTED_HEAD = "0044"
```

## 3. Прогоны и exit codes

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| T1 | `pnpm playwright test e2e/m10-demo.spec.ts e2e/m10-hunt-ui.spec.ts` (после подготовки БД `node scripts/m3-e2e-prepare.mjs`, exit 0, `0044 (head)`) | **1** | `1 failed, 5 passed, 2 did not run` — canary по всему DOM поймал статический placeholder поля ввода (`eventName="User Login" …`), не данные лога; canary сужен до `hunt-log-structure` |
| T2 | `node scripts/m3-e2e-prepare.mjs` + `pnpm playwright test e2e/m10-demo.spec.ts e2e/m10-hunt-ui.spec.ts` | **0** | `8 passed (44.8s)` |
| G1 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **0** | SQL-пробы `0027…0044` все PASS; `1149 passed, 1 warning in 580.72s`; vitest `18 passed (18), 85 passed (85)`; Playwright `15 passed (2.0m)` |

Команды target Playwright (из `apps/analyst-web`): `pnpm playwright test e2e/m10-demo.spec.ts e2e/m10-hunt-ui.spec.ts`.
Перед E2E гейт повторно пересобрал БД: `m3-e2e-prepare.mjs` → `0044 (head)`.

## 4. Итог

- Дифф: `apps/analyst-web/e2e/m10-demo.spec.ts` (+2/−1), `apps/analyst-web/e2e/m10-hunt-ui.spec.ts` (+5/−2), этот документ.
- Коммит с исправлением и этим evidence — HEAD ветки `m11-p3-m10-mediums` (SHA — в отчёте Engineer; push/merge не выполнялись).
- `main` = `b52a1cc` не тронут; `docs/evidence/M11-P3-verify.md` не изменялся.
