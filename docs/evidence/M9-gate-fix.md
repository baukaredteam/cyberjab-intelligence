# M9-gate-fix — head-pin 0042 seed на head 0043

- **Статус:** РЕАЛИЗОВАНО в изолированной ветке. `main @ c16fe47` не тронут; merge, push и deploy не выполнялись.
- **База:** `ee78064` (`m9-06-ui`).
- **Ветка:** `m9-06-gate-fix`.
- **Worktree:** `C:\Users\b.tole\.openmausbot\task-workspaces\bfb7074c-20cb-4619-ae4a-3680e5518017\72f09047-332d-44c9-9e12-8370e0cbe4e8\cyberjab-gate-fix`.
- **Область:** только head-pin в тестовом SQL. DDL 0043, `contracts/` и приложение не тронуты.

## 1. Проблема и дифф

`backend/tests/sql/0042_tenant_report_seed.sql` требовал ровно `alembic_version = '0042'`. На штатном head `0043` (аддитивен к проекции 0042) проба падала, и `scripts/test.ps1 -DbTests -E2E` был красным.

| Файл | Изменение |
| --- | --- |
| `backend/tests/sql/0042_tenant_report_seed.sql` | `= '0042'` → `IN ('0042', '0043')` + комментарий; 3 строки |

```diff
-  AND (SELECT version_num FROM public.alembic_version) = '0042'
+  -- 0043 is additive to the 0042 projection, so the fixtures stay valid on
+  -- either head; extend this list when the next migration lands.
+  AND (SELECT version_num FROM public.alembic_version) IN ('0042', '0043')
```

`git diff --stat`: `1 file changed, 3 insertions(+), 1 deletion(-)`.

## 2. Аудит других head-пинов

`grep -rn "alembic_version"` по репозиторию и `grep "'004[0-9]'"` по `*.sql`:

- `backend/tests/sql/0042_tenant_report_seed.sql` — исправлен.
- `backend/tests/sql/0043_agent_control_seed.sql:80` — `= '0043'`, это текущий head, корректен.
- Остальные вхождения (`backend/tests/test_*.py`, `scripts/*.mjs`) читают `version_num` для проверок схемы/guard'ов и не сравнивают его с захардкоженным head как условие прохождения 0042-пробы.

Других хардкодных head-пинов нет.

## 3. RED → GREEN на head 0043

Исходный файл из `ee78064` против БД на head `0043`:

```text
$ psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f <0042 seed @ ee78064>
0042 seed: fixtures or 0042 schema are missing
ERROR:  0042 seed failed
EXIT=3
```

После правки:

```text
$ psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0042_tenant_report_seed.sql
0042 seed: rows, functions and head are in place      # EXIT=0
$ psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0042_tenant_report_probe.sql
ALL 0042 TENANT REPORT CHECKS PASSED                  # EXIT=0
$ psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0042_tenant_report_cleanup.sql
0042 cleanup: synthetic fixtures removed              # EXIT=0
```

## 4. Полный гейт

БД пересобрана с нуля (`scripts/m3-e2e-prepare.mjs`, `downgrade base → upgrade 0043`, seed, fixtures, relevance; `alembic current` = `0043 (head)`).

```powershell
$env:TEST_DATABASE_URL="postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
$env:TEST_DATABASE_URL_MIGRATOR="postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

| Шаг | Результат | Exit |
| --- | --- | --- |
| Disposable DB rebuild → head 0043 | `M3 test database prepared at head 0043.` | 0 |
| SQL-пробы 0027–0043, включая 0042 и 0043 | все `PASS`, `ALL ... CHECKS PASSED` | 0 |
| `uv run pytest` | `964 passed, 1 warning in 508.97s` | 0 |
| `pnpm vitest run` | `15 passed (15)`, `69 passed (69)` | 0 |
| `pnpm playwright test` | `7 passed (1.3m)` | 0 |
| `scripts/test.ps1 -DbTests -E2E` | `All requested test suites passed.` | **0** |

Дополнительные проверки:

```powershell
uv run ruff check app tests     # All checks passed!;                     EXIT=0
uv run mypy app                 # Success: no issues found in 160 source files; EXIT=0
uv run lint-imports             # Contracts: 2 kept, 0 broken;            EXIT=0
pnpm --dir apps/analyst-web build                 # tsc --noEmit + vite build; EXIT=0
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts   # EXIT=0
uv run python export_openapi.py
git diff --exit-code -- contracts/analyst/openapi.json          # EXIT=0
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist
# DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s).       # EXIT=0
```

`generated.ts` и `openapi.json` после регенерации байт-стабильны; `contracts/` в диффе отсутствует.

## 5. Что не проверялось

- Remote CI (GitHub Actions) не запускался: push не выполнялся.
- Merge в `m9-06-ui`/`main` не выполнялся — отдельный GO.
