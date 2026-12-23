# M9-REWORK — B1/B2/B3 fixes after VERIFY/REVIEW

- **Статус:** REWORK выполнен в изолированной ветке; `main @ c16fe47` не тронут.
- **База:** `7069745` (`m9-clean`).
- **Ветка:** `m9-rework`.
- **Worktree:** `C:\Users\b.tole\.openmausbot\task-workspaces\bfb7074c-20cb-4619-ae4a-3680e5518017\39753872-0513-4a3b-83ee-9518bf28b195\cyberjab-m9-rework`.
- **Коммит кода:** `e75f148a17ce08f7c3f744cb63a8fb3729d283d3` (`fix(M9-rework): refuse foreign run adoption and Vault redirects`).
- **Merge/push/deploy:** не выполнялись.
- **DDL 0043:** не изменён; `contracts/` не изменён.

## 1. B1 — чужой run не переиспользуется и не усыновляется

**Статус: ИСПРАВЛЕНО.**

Файлы: `backend/app/interfaces/analyst_api/agent_routes.py`, `backend/tests/test_agents_sessions.py`.

- Удалена fallback-вставка сессии после `session_for_run(...) is None`. Найденный `request_run`-ом run, у которого нет сессии текущего аналитика (чужая сессия или legacy-run), теперь даёт `409 CONFLICT` с явным сообщением; вторая строка не вставляется, ошибка `500` невозможна.
- Replay владельца по-прежнему возвращает ту же сессию (`201`, тот же `id`), потому что `authorized_sessions` уже отдаёт строку этого `user_id`.
- `user_id` и `api_key_ref` существующей сессии не меняются: вставки нет.

Regression-тесты:

- `test_a_peer_cannot_duplicate_or_adopt_another_analysts_run` — A создаёт run/сессию, B с тем же `RunRequest` получает 403/409, число `agent_sessions` = 1, `user_id` = A и `api_key_ref` не изменились; replay A возвращает тот же `session id`.
- `test_a_legacy_run_cannot_be_adopted_by_another_analyst` — legacy `POST /agents/runs` от A, затем B через `/agents/sessions` получает 403/409, `agent_sessions` = 0.

RED до фикса (route из `7069745`, тесты из `e75f148`):

```
E   psycopg.errors.UniqueViolation: duplicate key value violates unique constraint "uq_agents_sessions_run"
E   sqlalchemy.exc.IntegrityError: (psycopg.errors.UniqueViolation) duplicate key ...
# test_a_peer... -> HTTP 500
# test_a_legacy... -> assert 201 in (403, 409); response userId = ANALYST_B (усыновление legacy-run)
```

## 2. B2 — Vault-токен не уходит на другой хост

**Статус: ИСПРАВЛЕНО.**

Файлы: `backend/app/integrations/vault_writer.py`, `backend/tests/test_agents_keys.py`.

- `_UrllibTransport` строит собственный opener с `_NoRedirectHandler`: каждый 3xx немедленно поднимает `HTTPError`, редирект не выполняется, заголовок `X-Vault-Token` не пересылается на `Location`.
- Writer видит 3xx как non-retryable и падает с `VaultWriteError` (только `ref` и `status`), запись не подтверждается. Докстринг исправлен.
- Тесты: `test_writer_refuses_a_redirect_without_confirming_the_write` (инъектированный транспорт, 302 → ошибка, ни одного retry) и `test_the_stdlib_transport_never_forwards_the_token_across_a_redirect` (два локальных HTTP-сервера: origin отдаёт 302 на sink; ответ 302, sink не получил ни одного запроса).
- RED до фикса: transport возвращал `200` (302 был пройден), т.е. токен уходил на другой хост.

## 3. B3 — generated.ts byte-stable

**Статус: ИСПРАВЛЕНО.**

- `apps/analyst-web/src/api/generated.ts` перегенерирован из `contracts/analyst/openapi.json` (openapi-typescript 7.13.0, версия из lockfile).
- Diff — ровно 2 строки: в union ролей добавлены `log_parser` и `field_mapper`; других контрактных изменений нет.
- Повторная генерация: `GEN_EXIT=0`; SHA-256 до/после совпал: `0BC713D104BEE6C58BD2B3A82A088A7CAD424666A4CC7A73E89AA2778FAE98C6`.
- После коммита повторная генерация: `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` → `GENERATED_DIFF_EXIT=0`.

## 4. Гейты (exit codes)

| Гейт | Команда | Результат | Exit |
| --- | --- | --- | --- |
| Targeted pytest | `uv run pytest -q tests/test_0043_m9_schema.py tests/test_agents_roles.py tests/test_agents_sessions.py tests/test_agents_keys.py tests/test_agents_pool.py tests/test_m9_egress.py tests/test_m8d_cloud_model_adapter.py` | `131 passed, 1 warning in 16.81s` | `0` |
| Full backend pytest (БД пересобрана) | `node scripts/m3-e2e-prepare.mjs` + `uv run pytest -q` | `0043 (head)`; `959 passed, 1 warning in 505.59s` | `0` |
| ruff | `uv run ruff check app tests` | `All checks passed!` | `0` |
| mypy | `uv run mypy app` | `Success: no issues found in 160 source files` | `0` |
| import-linter | `uv run lint-imports` | `Contracts: 2 kept, 0 broken` | `0` |
| vitest | `pnpm vitest run` | `13 files / 64 tests passed` | `0` |
| generated.ts | regenerate + `git diff --exit-code` | пустой diff | `0` |

Baseline полного прогона до rework — `955 passed`; стало `959 passed` (+4 новых regression-теста).

## 5. Открытые Medium-замечания Reviewer (не расширяли дифф)

Не исправлялись по прямому указанию; остаются открытыми:

- `enabled` агента не гейтит запуск.
- Pre-M9 строки не проходят повторную проверку роль × tool.
- Keyless legacy `POST /agents/runs`.
- Vault-запись не атомарна с БД/аудитом.
