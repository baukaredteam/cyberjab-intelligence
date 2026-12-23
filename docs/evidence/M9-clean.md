# M9-CLEAN — unslop диффа M9-02…05

- **Статус:** CLEAN выполнен в изолированной ветке. `main @ c16fe47` не тронут; merge, push и deploy не выполнялись.
- **База:** `7c3e472` (`m9-05-bridge`).
- **Ветка:** `m9-clean`, worktree `C:\Users\b.tole\.openmausbot\task-workspaces\d586636b-8e2d-4d1d-b969-0b1fed7d25f5\3f5ab702-2120-47ff-aeeb-709b9691baf8\cyberjab-m9-clean`.
- **Коммит очистки:** `98bba7db8e481e9fd3501e5ee13493accba03152`.
- **DDL, контракты, сигнатуры, тестовые assertions:** не изменялись. `backend/alembic/`, `contracts/`, `apps/`, `scripts/`, `.github/` в коммите отсутствуют.

## 1. Что зачищено

| Файл | Что удалено/сжато | Почему это слоп |
| --- | --- | --- |
| `backend/app/integrations/vault_writer.py` | `try/finally` в `HttpVaultWriter.write` с `body = b""` и комментарий «Best-effort…» | присваивание локальной неизменяемой `bytes` после кадра — мёртвый код; комментарий описывал несуществующий эффект |
| `backend/app/modules/agents/hypothesis_bridge.py` | комментарий над `HypothesisModelFactory` | пересказывал имя типа; инвариант уже в `_model_for` |
| `backend/app/modules/agents/runs.py` | комментарий над `PersistHook`; историю «M9-04 adds two keyword-only arguments… Every legacy call…» в докстринге `request_run` | сигнатура и так показывает аргументы; оставлен только инвариант fail-closed и savepoint |
| `backend/app/integrations/model_port/cloud_model_adapter.py` | развёрнутый абзац «M9-05: …» в докстринге `select_hypothesis_model` | дублировал `cloud_deps`; сжат до контракта: ref обязателен, серверный ключ не fallback |
| `backend/app/interfaces/analyst_api/cloud_deps.py` | абзац «M9-05 adds the analyst path… build_hypothesis_model remains…» | третий пересказ того же контракта; детали остались в докстрингах обеих функций |
| `backend/app/interfaces/analyst_api/agent_routes.py` | трёхстрочный комментарий про M9-04 surfaces | пересказывал `SecretStr`/fail-closed; оставлена только причина `include_in_schema=False` |
| `backend/app/modules/agents/agent_pool.py` | «…and the stats are what the tests and evidence assert» | мета-шум про тесты, не факт о коде |
| `backend/app/modules/agents/analyst_keys.py` | ссылка на несуществующий `record_key_event` | битый докстринг; заменён на фактический `audit_payload` |
| `backend/app/modules/agents/definitions.py` | «A row written before this ticket…» → «A row written by any other path…» | история тикета вместо инварианта |

Всего: 9 файлов, `+25 / −39`.

## 2. Что сохранено намеренно

- Data policy и egress: allowlist, metadata-only, «серверный `CLOUD_MODEL_API_KEY_REF` не fallback».
- RLS/SECURITY DEFINER: fixed `search_path`, tenant + user фильтры, отсутствие прямых грантов, `ENABLE+FORCE RLS`.
- Human gate, waiver'ы и downgrade-guard-обоснования в `0043`.
- TDD-контракты и причины ограничений: `ROLE_TOOLS`, маска ключа, audit payload из двух полей, «чужая строка = 404».
- Section-разделители и комментарии-инварианты в тестах и SQL-пробах.

## 3. Evidence (точные команды и коды)

Окружение: Python 3.11 (`uv sync --frozen`), PostgreSQL 18.4, disposable `cyberjab_test`, роли `cyberjab_migrator` / `cyberjab_app`.

Пересборка БД перед полным прогоном:

```powershell
$env:EXPECTED_HEAD='0043'; node scripts/m3-e2e-prepare.mjs
# -> 0043 (head); "M3 test database prepared at head 0043."
# PREPARE_EXIT=0
```

Линтеры и типы:

```powershell
uv run ruff check app tests
# -> All checks passed!; RUFF=0
uv run mypy app
# -> Success: no issues found in 160 source files; MYPY=0
uv run lint-imports
# -> Contracts: 2 kept, 0 broken; IMPORTS=0
```

Целевой прогон:

```powershell
uv run pytest -q tests/test_0043_m9_schema.py tests/test_agents_roles.py \
  tests/test_agents_sessions.py tests/test_agents_keys.py tests/test_agents_pool.py \
  tests/test_m9_egress.py tests/test_m8d_cloud_model_adapter.py
# -> 127 passed, 1 warning in 13.69s
# TARGETED_EXIT=0
```

Полный backend-прогон на чистой пересобранной БД:

```powershell
uv run pytest -q
# -> 955 passed, 1 warning in 504.93s (0:08:24)
# FULL_EXIT=0
```

Baseline `7c3e472` — 955 passed; падений и новых skip нет.

SQL-проба 0043 (DDL не менялся, проба подтверждает границы):

```powershell
psql $MIGRATOR_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0043_agent_control_seed.sql
# SEED=0
psql $APP_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0043_agent_control_probe.sql
# -> ALL 0043 AGENT CONTROL CHECKS PASSED; PROBE=0
psql $MIGRATOR_URL -v ON_ERROR_STOP=1 -f backend/tests/sql/0043_agent_control_cleanup.sql
# -> 0043 cleanup: synthetic fixtures removed; CLEANUP=0
```

## 4. Границы и что не проверено

- Поведение не менялось: единственная правка кода вне комментариев — удаление no-op `finally` в `HttpVaultWriter.write`; HTTP-вызов, тело, ретраи и ошибки идентичны.
- `contracts/analyst/openapi.json`, `generated.ts`, UI и E2E (M9-06) не трогались.
- Живой Vault, провайдеры и Threadlinqs не вызывались.
- Merge/push/deploy не выполнялись.
