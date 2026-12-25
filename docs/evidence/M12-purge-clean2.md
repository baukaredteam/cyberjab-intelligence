# M12 H-07 — CLEAN round 2 (`/unslop`)

- **Ветка:** `m12-07-purge`; HEAD до CLEAN — `973065cbd34de0904b17ee93ba5fac503f9d0ed9` (`d65089c` fix+tests, `973065c` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-07`.
- **Дельта:** `231ac2e..973065c` — `backend/scripts/purge_copilot.py` (+72/−11), `backend/tests/test_m12_purge.py` (+114/−2), `docs/evidence/M12-purge-rework.md` (+88, evidence Engineer'а — не трогался).
- `main` (`f0d87f3`) и `m12-integration` (`e6add9d`) не тронуты; merge и переписывание истории не выполнялись. Прежние evidence/verify, `retention.py`, миграции `0043–0047`, `backend/tests/sql/*`, `scripts/test.ps1`, `openapi.json`/`generated.ts` не изменялись.

## Результат: чистить нечего (код не менялся)

- **Добавленных/удалённых комментариев в дельте — 0** (`tokenize` Counter по `231ac2e` vs `973065c` для обоих `.py`). В `test_m12_purge.py` новых комментариев/докстрингов нет.
- **Докстринги:** единственное изменение — новый докстринг `sanitize_error`: `"""Redact the raw DSN, URL userinfo passwords and sensitive query values."""` — контрактная подпись санитайзера (что именно скрывается), **сохранён**. Остальные докстринги не менялись.
- Новый код (`_is_sensitive_key`, `_known_secrets`, `_mask_userinfo`, `_mask_pair`, `_USERINFO_IN_TEXT`, `_SENSITIVE_PAIR_IN_TEXT`, `_SENSITIVE_KEY_PATTERN`; ужесточённые условные ассерты в тесте) комментариев не содержит и в них не нуждается. Мёртвого кода и неиспользуемых импортов нет: `quote`, `quote_plus`, `unquote` используются; `ruff` чист.

## Что сохранено намеренно

- Контрактный модульный докстринг `purge_copilot.py` (dry-run по умолчанию, `--apply` → `copilot.purge_expired` батчами, `cyberjab_migrator`/`DATABASE_URL_MIGRATOR`, внешнее расписание H-01 O-01, примеры) и докстринги `parse_before`, `mask_dsn`, `count_candidates`, `apply_purge`, `sanitize_error`.
- `# Dry-run and apply share the same predicate: last_message_at < before.` — инвариант паритета dry-run/apply.
- `# noqa: E402` (импорты после настройки `sys.path`), `# type: ignore[attr-defined]` в тесте, модульный докстринг теста.
- Условные ассерты `if password: ... else: ...` в `test_dry_run_counts_candidates_without_deleting_or_calling_purge` — самодокументируемые (с password → маска `:***@`, без пароля → цель совпадает с DSN и `***` не появляется), комментарии не требуются.
- Весь функциональный код, CLI-сообщения, SQL-вызовы и тест-ассерты — без изменений.

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| `tokenize` (Counter комментариев) + `ast.get_docstring` по `231ac2e` vs `973065c` для `purge_copilot.py`, `test_m12_purge.py` | **exit 0** — комментариев +0/−0; новый докстринг только у `sanitize_error` (сохранён) |
| AST Python `973065c` vs рабочее дерево (`ast.dump` полностью) для `purge_copilot.py`, `test_m12_purge.py` | **exit 0**; `AST_EQ=True` для обоих |
| `node scripts/m3-e2e-prepare.mjs` (сброс disposable `cyberjab_test` на head `0047` перед прогонами) | **exit 0** — `M3 test database prepared at head 0047` |
| `uv run --directory backend pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` (URL без пароля, доступ через `pgpass.conf`) | **exit 0** — `33 passed, 1 warning in 26.43s` |
| то же с паролем из `pgpass.conf` в `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR` | **exit 0** — `33 passed, 1 warning in 26.40s` |
| `git diff --check` | **exit 0** |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 206 source files` |
| `uv run --directory backend mypy scripts/purge_copilot.py` | **exit 0** — `Success: no issues found in 1 source file` |
| `uv run --directory backend lint-imports` | **exit 0** — `Analyzed 206 files, 819 dependencies. Contracts: 2 kept, 0 broken.` |
| `rg -n "DELETE FROM\|UPDATE " backend/scripts/purge_copilot.py` | **exit 1** (`rg`: 0 совпадений — ожидаемо) |
| `git diff --exit-code 973065c -- apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json backend/app/modules/copilot backend/app/modules/copilot/retention.py` | **exit 0** — generated/openapi/frozen не менялись |
| `git diff --stat 231ac2e..HEAD` | `purge_copilot.py +72/−11`, `test_m12_purge.py +114/−2`, `M12-purge-rework.md +88` |

## Примечания и риски

- CLEAN round 2 — только evidence-файл; ни строки кода, комментариев, докстрингов, CLI-сообщений, SQL или ассертов не изменено. В дельте `231ac2e..973065c` нет добавленных комментариев, а единственный новый докстринг (`sanitize_error`) — контрактный и сохранён; мёртвого кода нет.
- Риск регресса — нулевой (рабочее дерево байт-в-байт совпадает с `973065c`, AST идентичен, 33 теста зелёные в обоих режимах подключения).
