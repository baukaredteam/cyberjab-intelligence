# V3-01 — VaultSecretResolver + discovery-скрипт Threadlinqs (preflight)

- **Статус:** РЕАЛИЗОВАНО в изолированной ветке; unit-acceptance AC-1/AC-2 выполнены, AC-4 выполнен по линтерам/типам/контрактам и с оговоркой по denylist (§3.1). **Реальный запуск AC-3 — BLOCKED / NEEDS INPUT** (в окружении нет Vault-реквизитов и ключа `tl_`; сеть не использовалась). `main` не тронут; push, merge и deploy не выполнялись.
- **База:** `origin/main` = `6e227f7eff4b37aee2c8d74ef4d7fe0e4e5ad553`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v3-01`.
- **Ветка:** `v3-01-vault-discovery`.
- **Коммит кода и тестов:** `5d3548d099daf691e8b70cdb284d5cef8f6640d2`; HEAD ветки — коммит с этим файлом.
- **Дата проверок:** 2026-12-27 (America/Los_Angeles).

## 1. Что сделано

| Компонент | Файл | Инвариант |
| --- | --- | --- |
| `VaultReadError(ref, *, status)` и `VaultSecretResolver(settings, *, transport)` | `backend/app/integrations/vault_reader.py` (новый) | Только чтение KV v2: `GET {addr}/v1/{mount}/data/{path}` с `X-Vault-Token`; редиректы не выполняются; `ref` по `REF_PATTERN` и `mount ∈ settings.mounts` проверяются до сети; ретраи 429/5xx/сети до `max_attempts`; значение — непустая строка `payload["data"]["data"]["value"]`; ни значение, ни токен не попадают в `str`/`repr`/исключения/логи; типы `VaultSettings`, `VaultTransport`, `VaultHttpResponse`, `load_vault_settings` переиспользованы из `vault_writer.py`, сам `vault_writer.py` не изменён |
| Discovery preflight (operator-only, вне рантайма API) | `backend/scripts/threadlinqs_discover.py` (новый) | Запуск только при `THREADLINQS_DISCOVERY ∈ {1,true,yes,on}`, иначе exit 2 без сети; захардкоженный `https://intel.threadlinqs.com/mcp`; токен из `VaultSecretResolver` по `--secret-ref` (default `vault://cyberjab/threadlinqs/mcp`) или `THREADLINQS_API_KEY` (только discovery); `initialize` (`protocolVersion:"2025-06-18"`, `capabilities:{}`, `clientInfo`) → при наличии `Mcp-Session-Id` `notifications/initialized` и передача заголовка в `tools/list` → `tools/list`; `MCP-Protocol-Version: 2025-06-18` и `Authorization: Bearer` на каждом POST; `tools/call` не вызывается нигде; `--out` пишет только `protocolVersion`, HTTP-статусы шагов, флаг наличия сессии, имена инструментов и очищенные от `description`/`examples` схемы `search_threats`/`get_threat`; exit 0 только если в списке есть `search_threats`, иначе exit 3; отказ Bearer (`-32001`/`-32002`/HTTP 401/403) → exit 4 и `STOP ... -> NEEDS INPUT`; если `q` отсутствует в схеме `search_threats` — предупреждение `STOP ... -> NEEDS INPUT` в stderr |
| Unit-тесты (только fake transport/opener, 0 сетевых вызовов) | `backend/tests/test_v3_vault_discovery.py` (новый) | 41 тест: `socket_guard()` вокруг вызовов; проверка редиректа, ретраев, исчерпания попыток, битых `ref`/mount до транспорта, отсутствия утечек в `caplog`/`str`/`repr`/stdout/stderr/JSON; сценарии discovery: без флага (exit 2, 0 запросов, включая запуск процесса), stateful с `Mcp-Session-Id`, stateless без него, Vault-резолвер по умолчанию и с явным `--secret-ref`, отсутствие Vault/ключа, отсутствие `search_threats` (exit 3), отказ `-32001` и HTTP 401 (exit 4 / NEEDS INPUT), SSE-ответ, отсутствие `q`, сетевая ошибка и битый `tools/list` |

Non-goals соблюдены: запись в Vault, OAuth/CIMD, `tools/call` в discovery, подключение к `create_app`, OpenAPI/контракты, миграции — не трогались. `vault_writer.py`, `backend/app/main.py`, `contracts/`, `apps/` — без изменений (`git diff --stat origin/main...HEAD -- <эти пути>` пуст, exit 0).

## 2. RED → GREEN

| Фаза | Команда | Наблюдаемый результат | Exit |
| --- | --- | --- | --- |
| RED | `uv run --directory backend pytest tests/test_v3_vault_discovery.py -q` | `ModuleNotFoundError: No module named 'app.integrations.vault_reader'` — тесты написаны до кода | `2` |
| GREEN | `uv run --directory backend pytest tests/test_v3_vault_discovery.py -q` | `41 passed, 1 warning in 0.74s` (предупреждение — внешнее `StarletteDeprecationWarning` из `fastapi.testclient`) | `0` |

## 3. Верификация (финальное состояние)

| Проверка | Команда | Результат | Exit |
| --- | --- | --- | --- |
| Unit-AC | `uv run --directory backend pytest tests/test_v3_vault_discovery.py -q` | `41 passed, 1 warning in 0.74s` | `0` |
| Ruff | `uv run --directory backend ruff check .` | `All checks passed!` | `0` |
| Mypy (strict) | `uv run --directory backend mypy app` | `Success: no issues found in 211 source files` | `0` |
| Import Linter | `uv run --directory backend lint-imports` | `Analyzed 211 files, 845 dependencies. Contracts: 2 kept, 0 broken.` | `0` |
| Denylist (новый `vault_reader.py`) | `DENYLIST_FILE=<main>/.denylist-terms node scripts/denylist-scan.mjs --require-all backend/app/integrations/vault_reader.py` | `DENYLIST PASS: 0 hits; 5 term(s) across 1 text file(s).` | `0` |
| Denylist (весь `docs/evidence backend`, как в тикете) | `DENYLIST_FILE=<main>/.denylist-terms node scripts/denylist-scan.mjs --require-all docs/evidence backend` | см. §3.1 — **не 0 hits**: baseline уже 367 hits; новые файлы дают только совпадения по публичным литералам Threadlinqs/домена, обязательным тикетом | `1` |

### 3.1 Denylist: оговорка по AC-4

Приватный список `.denylist-terms` (5 терминов, одинаковый во всех worktree) содержит термины, совпадающие с публичным названием/доменом Threadlinqs, которые тикет V3-01 обязывает использовать буквально: имя скрипта/evidence, URL `https://intel.threadlinqs.com/mcp`, default `--secret-ref vault://cyberjab/threadlinqs/mcp`, имя инструмента/сервиса. Поэтому буквальные «0 hits» на области `docs/evidence backend` с этим списком недостижимы и на baseline:

- baseline (`main @ 6e227f7`, без наших файлов): `docs/evidence backend` → `terms_loaded=5`, `files_scanned=933`, `total_hits=367`, exit `1` (исторические файлы).
- ветка до этого evidence-файла: `files_scanned=936`, `total_hits=403` = baseline `367` + `36`; все 36 новых hits — только в `backend/scripts/threadlinqs_discover.py` (`term_index` 0/1/2 = 11/1/1) и `backend/tests/test_v3_vault_discovery.py` (21/1/1); это 3 из 5 терминов, совпадающие с публичными литералами Threadlinqs/домена. Два остальных приватных термина (индексы 3 и 4) в новых файлах — **0 hits**. `vault_reader.py` — **0 hits**.
- финальный прогон ветки (включая этот файл): `terms_loaded=5`, `files_scanned=937`, `total_hits=438` (= 403 + 35 в этом файле: `term_index` 0/1/2 = 27/4/4), exit `1`; новых приватных терминов (не публичный бренд/домен) в новых файлах — 0.

Итог: секретов/приватных терминов, не являющихся публичным названием/доменом из тикета, новые файлы не содержат; буквальный AC-4 «denylist 0 hits» в полной области не выполнен из-за baseline и обязательных тикетных литералов. Вынесено как вопрос/оговорка в §7.

### 3.2 Security-пробы

| Проба | Команда | Результат |
| --- | --- | --- |
| Нет ссылок на product-код (create_app/OpenAPI/generated) в новых файлах | `git grep -nE "create_app\|openapi\|generated\.ts" -- backend/app/integrations/vault_reader.py backend/scripts/threadlinqs_discover.py` | exit `1`, 0 совпадений |
| Нет литералов токенов в коде | `git grep -nE "tl_[A-Za-z0-9_]{16,}\|hvs\.[A-Za-z0-9]" -- backend/app/integrations/vault_reader.py backend/scripts/threadlinqs_discover.py` | exit `1`, 0 совпадений |
| Нет вызовов логирования в новых модулях | `git grep -nE "\blogger\b\|\blogging\." -- backend/app/integrations/vault_reader.py backend/scripts/threadlinqs_discover.py` | exit `1`, 0 совпадений (сообщения об ошибках — только ref/status/код, без значения и токена) |
| Запуск CLI без флага (локально, без сети) | `uv run --directory backend python scripts/threadlinqs_discover.py --out <temp>` | `STOP: THREADLINQS_DISCOVERY is not enabled (expected one of 1,true,yes,on)`; exit `2`; файл `--out` не создан |
| Изоляция тестов от сети | `socket_guard()` вокруг всех вызовов резолвера/discovery + fake transport/opener | 41/41 passed; реальные сокеты не открывались |
| Утечки значения/токена | unit-тесты: `str(exc)`, `repr(resolver)`, `caplog`, stdout/stderr, `--out` JSON, заголовки не пишутся в JSON; кириллица/описания инструмента удалены из схем | 0 вхождений `SECRET_VALUE`, `VAULT_TOKEN_VALUE`, `Authorization`, `Bearer`, `Mcp-Session-Id` в выводе/JSON |
| Границы изменений | `git diff --stat origin/main...HEAD -- backend/app/integrations/vault_writer.py backend/app/main.py contracts apps` | пусто, exit `0` |

## 4. Покрытие Acceptance Criteria

- **AC-1 (unit VaultSecretResolver) — ВЫПОЛНЕН.** `GET → value`, ровно один запрос на `/v1/cyberjab/data/threadlinqs/mcp` с `X-Vault-Token`; 404/403 → `VaultReadError(ref, status=…)`; отсутствие/пустое/нестроковое `value` и битый JSON → `VaultReadError(status=None)`; unknown mount/битый `ref` → ошибка до транспорта (0 вызовов); 503→200, 429→200 и сетевой сбой→200 успешны (ретрай ≤ `max_attempts`); исчерпание 503/429/сети → `VaultReadError`; 4xx кроме 429 не ретраится; 302 не ретраится; значение и `VAULT_TOKEN` отсутствуют в `str(exc)`, `repr(resolver)`, `caplog`.
- **AC-2 (unit discovery, fake opener) — ВЫПОЛНЕН.** Без флага exit 2 и 0 сетевых вызовов (включая отдельный запуск процесса); с флагом последовательность `initialize → (notifications/initialized) → tools/list`, `MCP-Protocol-Version: 2025-06-18` и `Authorization: Bearer` на всех запросах, `Mcp-Session-Id` передаётся в `notifications/initialized` и `tools/list` при наличии и не передаётся в stateless-режиме; JSON содержит только статусы/имена/схемы, без `Authorization`, значения токена и `description`-простыней; exit 0 при наличии `search_threats`, exit 3 иначе; отказ Bearer → exit 4 с `NEEDS INPUT`.
- **AC-3 (реальный запуск против `intel.threadlinqs.com`) — BLOCKED / NEEDS INPUT.** См. §5.
- **AC-4 (`ruff`, `mypy`, `lint-imports` exit 0; denylist 0 hits; `create_app`/OpenAPI не изменены) — ВЫПОЛНЕН ЧАСТИЧНО.** Линтеры/типы/контракты импортов — exit 0; `create_app`/OpenAPI не изменены; denylist — см. §3.1 (буквальный 0 hits в полной области недостижим; `vault_reader.py` 0 hits, приватные термины вне публичного бренда/домена — 0 hits).

## 5. AC-3 — реальный запуск: BLOCKED / NEEDS INPUT

На 2026-12-27 в окружении проверено (значения не выводились, только факт наличия): `VAULT_ADDR=UNSET`, `VAULT_TOKEN=UNSET`, `VAULT_HOST_ALLOWLIST=UNSET`, `VAULT_KV_MOUNTS=UNSET`, `THREADLINQS_API_KEY=UNSET`. Реальный запуск не выполнялся, сетевые сокеты не открывались, мок вместо реального запуска не подставлялся.

Что нужно, чтобы выполнить AC-3:

1. `VAULT_ADDR` — абсолютный `https://` URL Vault, хост которого входит в `VAULT_HOST_ALLOWLIST`.
2. `VAULT_TOKEN` — токен с read-capability на KV v2 путь `cyberjab/data/threadlinqs/mcp` (или на нужный mount/path).
3. `VAULT_HOST_ALLOWLIST` — список хостов Vault через запятую (в нижнем регистре), включающий хост `VAULT_ADDR`.
4. `VAULT_KV_MOUNTS=cyberjab` (закрытый список mount'ов).
5. Ключ `tl_` владельца, положенный в Vault KV v2 по пути `vault://cyberjab/threadlinqs/mcp` в поле `value` (`{"data":{"value":"<tl_…>"}}`); альтернатива только для discovery — `THREADLINQS_API_KEY` в окружении оператора (тогда Vault не нужен).
6. Сетевой доступ с машины запуска к Vault и к `https://intel.threadlinqs.com` (443).

Runbook после выдачи реквизитов (оператор/Verifier; токен не печатать в отчёт):

```powershell
$env:THREADLINQS_DISCOVERY = "1"
uv run --directory backend python scripts/threadlinqs_discover.py --out <task-evidence>\v3-01-discovery.json
```

Что зафиксировать в этом файле после реального запуска: дату; exit code (0 — успех; 3 — `search_threats` нет; 4 — Bearer отвергнут → STOP/NEEDS INPUT, не обходить; 1 — иная ошибка); HTTP-статусы `initialize`, `notifications/initialized` (если была), `tools/list`; `toolNames` и их количество (ожидается 25 по каталогу v9.0.2 или фактическое число); `tools.search_threats.inputSchema.properties` (в частности `q`; если `q` нет — STOP `NEEDS INPUT` до маппинга V3-03); `tools.get_threat.inputSchema.required == ["id"]`; `sessionIdPresent` (ожидается `false` для stateless); подтверждение, что токен/`Authorization`/`Mcp-Session-Id` отсутствуют в JSON, stdout и stderr. Сам JSON без токена положить в задачную evidence-папку или `docs/evidence/assets/`.

## 6. Rollback

`git revert <merge-sha>` (или удаление ветки `v3-01-vault-discovery`): все изменения аддитивны — 3 новых файла кода/тестов + этот evidence; секрет в Vault не создавался и не трогался, запись в Vault, миграции, контракты и БД отсутствуют, сетевых следов нет.

## 7. Открытые вопросы / оговорки

- **AC-3:** заблокирован до выдачи Vault-реквизитов/ключа `tl_` и сетевого доступа (см. §5). Нужен запуск владельцем или Verifier; до этого V3-03 (маппинг v9) опирается только на публичный каталог.
- **AC-4 / denylist:** прошу подтвердить трактовку «0 hits» как «0 hits по приватным терминам вне публичного названия/домена продукта из тикета» (или выдать отдельный список/область сканирования без брендовых литералов): текущий приватный список содержит сами литералы Threadlinqs/домена, а baseline `docs/evidence backend` уже даёт 367 hits с exit 1.
