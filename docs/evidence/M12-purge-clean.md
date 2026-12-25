# M12 H-07 — CLEAN (`/unslop`)

- **Ветка:** `m12-07-purge`; HEAD до CLEAN — `cd85194dc3946b965e5ef7e97297248e385512ff` (`596321e` feat+tests, `cd85194` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-07`.
- **Дельта:** `e6add9d..cd85194` — ровно 3 новых файла: `backend/scripts/purge_copilot.py` (+351), `backend/tests/test_m12_purge.py` (+869), `docs/evidence/M12-purge.md` (+131, не трогался).
- `main` (`f0d87f3`) и `m12-integration` (`e6add9d`) не тронуты; merge и переписывание истории не выполнялись. `backend/app/modules/copilot/*`, миграции `0043–0047`, `backend/tests/sql/*`, `scripts/test.ps1`, `openapi.json`/`generated.ts`, прежние evidence не изменялись.

## Diffstat чистки (`cd85194..CLEAN`)

| Файл | +/- |
|---|---|
| `backend/tests/test_m12_purge.py` | +0 / −9 |
| `docs/evidence/M12-purge-clean.md` | новый |

## Что удалено

- `backend/tests/test_m12_purge.py` — 3 секционных баннера (вместе с лишними пустыми строками вокруг):
  - `# --- pure contract tests ---------------------------------------------------`
  - `# --- database fixtures and helpers ----------------------------------------`
  - `# --- database tests --------------------------------------------------------`

Больше в дельте AI-слопа нет: в `purge_copilot.py` один короткий why-комментарий и контрактные докстринги; в `test_m12_purge.py` кроме баннеров только `# type: ignore[attr-defined]` (нужны) и модульный докстринг; мёртвых функций/неиспользуемых импортов и констант нет.

## Что сохранено намеренно

- **`backend/scripts/purge_copilot.py`:**
  - модульный докстринг — контракт CLI (dry-run по умолчанию, `--apply` → `copilot.purge_expired` батчами, запуск под `cyberjab_migrator` через `DATABASE_URL_MIGRATOR`, внешнее расписание H-01 O-01, примеры).
  - `# Dry-run and apply share the same predicate: last_message_at < before.` — инвариант паритета dry-run и apply.
  - докстринги `parse_before` (UTC + warning для naive), `mask_dsn` (не эхо сырого DSN), `count_candidates` (read-only, не вызывает purge), `apply_purge` (definer-функция, одна транзакция на батч).
  - `# noqa: E402` (импорты после настройки `sys.path`).
- **`backend/tests/test_m12_purge.py`:** модульный докстринг (что пиннят pure-тесты и что DB-тесты гоняются на disposable БД) и `# type: ignore[attr-defined]` (доступ к приватным атрибутам SQLAlchemy event).
- Весь функциональный код, CLI-сообщения, SQL-вызовы и тест-ассерты — без изменений.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| AST Python `cd85194` vs рабочее дерево (`ast.dump` полностью) для `purge_copilot.py`, `test_m12_purge.py` | **exit 0**; `AST_EQ=True` для обоих (удалены только комментарии) |
| `git diff --check` | **exit 0** |
| `uv run --directory backend pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` (пароли из `pgpass.conf` в `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR`) | **exit 0** — `29 passed, 1 warning in 27.20s` |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 206 source files` |
| `uv run --directory backend mypy scripts/purge_copilot.py` | **exit 0** — `Success: no issues found in 1 source file` |
| `uv run --directory backend lint-imports` | **exit 0** — `Analyzed 206 files, 819 dependencies. Contracts: 2 kept, 0 broken.` |
| `rg -n "DELETE FROM\|UPDATE " backend/scripts/purge_copilot.py` | **exit 1** (`rg`: 0 совпадений — ожидаемо) |
| `git diff --exit-code cd85194 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **exit 0** |
| `git diff --stat e6add9d..HEAD` | `purge_copilot.py +351`, `test_m12_purge.py +869`, `M12-purge.md +131` |

## Примечания и риски

- Первый прогон pytest с URL без пароля (подключение через `pgpass.conf`) дал `1 failed, 28 passed`: `test_dry_run_counts_candidates_without_deleting_or_calling_purge` ожидает маскировку `:***@` в DSN, а в URL без пароля маскировать нечего. Это артефакт окружения, не правки: AST идентичен `cd85194` (`AST_EQ=True`), изменены только комментарии. Повторный прогон с паролями из `pgpass.conf` в URL — `29 passed` (exit 0).
- Менялись только 3 комментария-баннера в тесте; поведение, CLI-сообщения, SQL и ассерты не тронуты. Риск регресса — нулевой.
