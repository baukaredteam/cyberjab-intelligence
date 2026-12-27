# V3-01 — VaultSecretResolver + discovery-скрипт Threadlinqs (preflight)

- **Статус:** РЕАЛИЗОВАНО в изолированной ветке; unit-acceptance AC-1/AC-2 выполнены, AC-4 выполнен по линтерам/типам/контрактам и с оговоркой по denylist (§3.1). **Реальный запуск AC-3 — BLOCKED / NEEDS INPUT** (в окружении нет Vault-реквизитов и ключа `tl_`; сеть не использовалась). `main` не тронут; push, merge и deploy не выполнялись.
- **База:** `origin/main` = `6e227f7eff4b37aee2c8d74ef4d7fe0e4e5ad553`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v3-01`.
- **Ветка:** `v3-01-vault-discovery`.
- **Коммиты ветки (диапазон `6e227f7..HEAD`):** `5d3548d` — код и тесты v1; `23bf0c4` — evidence v1; `50541d5` — CLEAN; `8313d038f559a38c7e780ec72aef1625efe2fc87` — rework P2-1/P2-2/P3-2/P3-3/P3-4 + тесты; HEAD ветки — коммит с этим evidence-файлом (rework evidence).
- **Дата проверок:** 2026-12-27 (America/Los_Angeles).

## 1. Что сделано

| Компонент | Файл | Инвариант |
| --- | --- | --- |
| `VaultReadError(ref, *, status)` и `VaultSecretResolver(settings, *, transport)` | `backend/app/integrations/vault_reader.py` (новый) | Только чтение KV v2: `GET {addr}/v1/{mount}/data/{path}` с `X-Vault-Token`; редиректы не выполняются; `ref` по `REF_PATTERN` и `mount ∈ settings.mounts` проверяются до сети; ретраи 429/5xx/сети/частичных HTTP-ответов (`OSError`, `TimeoutError`, `http.client.HTTPException`: `IncompleteRead`, `BadStatusLine` и др.) до `max_attempts`; частичный/битый ответ после исчерпания попыток → `VaultReadError(ref, status=None)`; `HTTPError`-ответ закрывается (`exc.close()`); ответ читается с жёстким лимитом `MAX_VAULT_RESPONSE_BYTES = 64 KiB` через `read(limit + 1)`, превышение → `VaultReadError(ref, status=None)` без разбора тела и без ретрая; значение — непустая строка `payload["data"]["data"]["value"]`; ни значение, ни токен не попадают в `str`/`repr`/исключения/логи; типы `VaultSettings`, `VaultTransport`, `VaultHttpResponse`, `load_vault_settings` переиспользованы из `vault_writer.py`, сам `vault_writer.py` не изменён |
| Discovery preflight (operator-only, вне рантайма API) | `backend/scripts/threadlinqs_discover.py` (новый) | Запуск только при `THREADLINQS_DISCOVERY ∈ {1,true,yes,on}`, иначе exit 2 без сети; захардкоженный `https://intel.threadlinqs.com/mcp`; токен: явный `--secret-ref` всегда приоритетнее `THREADLINQS_API_KEY` и резолвится через Vault; если флаг не передан — `THREADLINQS_API_KEY` (только discovery), иначе Vault по default `vault://cyberjab/threadlinqs/mcp`; `initialize` (`protocolVersion:"2025-06-18"`, `capabilities:{}`, `clientInfo`) → при наличии `Mcp-Session-Id` `notifications/initialized` и передача заголовка в `tools/list` → `tools/list`; `MCP-Protocol-Version: 2025-06-18` и `Authorization: Bearer` на каждом POST; `tools/call` не вызывается нигде; `--out` пишет только `protocolVersion`, HTTP-статусы шагов, флаг наличия сессии, имена инструментов и очищенные от `description`/`examples` схемы `search_threats`/`get_threat`; exit 0 только если в списке есть `search_threats` и в его `inputSchema.properties` есть `q`; нет `search_threats` → exit 3; `search_threats` без `q` → exit 5 и `STOP ... -> NEEDS INPUT`; отказ Bearer (`-32001`/`-32002`/HTTP 401/403) → exit 4 и `STOP ... -> NEEDS INPUT`; частичный/битый HTTP-ответ (`IncompleteRead`, `BadStatusLine`, обрыв) → exit 1 с коротким сообщением `error: MCP <шаг> failed: network error` без traceback и секретов |
| Unit-тесты (только fake transport/opener, 0 сетевых вызовов; `monkeypatch` подменяет `build_opener` для проверки stdlib-транспорта) | `backend/tests/test_v3_vault_discovery.py` (новый) | 50 тестов: `socket_guard()` вокруг вызовов; проверка редиректа, ретраев (включая `IncompleteRead`/`BadStatusLine`/обрыв/таймаут, включая путь `_UrllibTransport` через monkeypatch), исчерпания попыток, лимита ответа Vault (`limit-1`/`limit`/`limit+1`, `read(limit+1)`, без ретрая), закрытия `HTTPError`-fp, битых `ref`/mount до транспорта, отсутствия утечек в `caplog`/`str`/`repr`/stdout/stderr/JSON; сценарии discovery: без флага (exit 2, 0 запросов, включая запуск процесса), stateful с `Mcp-Session-Id`, stateless без него, Vault-резолвер по умолчанию, явный `--secret-ref` приоритетнее env-ключа, env-ключ при опущенном флаге, отсутствие Vault/ключа, отсутствие `search_threats` (exit 3), отсутствие `q` (exit 5 / NEEDS INPUT), отказ `-32001` и HTTP 401 (exit 4 / NEEDS INPUT), SSE-ответ, частичные HTTP-ответы на opener/read (exit 1, без traceback), сетевая ошибка и битый `tools/list` |

Non-goals соблюдены: запись в Vault, OAuth/CIMD, `tools/call` в discovery, подключение к `create_app`, OpenAPI/контракты, миграции — не трогались. `vault_writer.py`, `backend/app/main.py`, `contracts/`, `apps/` — без изменений (`git diff --stat origin/main...HEAD -- <эти пути>` пуст, exit 0).

### 1.1 Rework после Reviewer (`8313d03`)

| Находка | Исправление | Тесты |
| --- | --- | --- |
| **P2-1** частичный/битый HTTP-ответ (`IncompleteRead`/`BadStatusLine`/`HTTPException`) выходил сырым из резолвера и давал traceback в discovery | `vault_reader._read` ловит `(OSError, TimeoutError, http.client.HTTPException)` и ретраит как транспортную ошибку ≤ `max_attempts` → `VaultReadError(ref, status=None)`; discovery ловит `(OSError, http.client.HTTPException)` на каждом шаге и в `main()` → exit 1 с коротким сообщением без traceback/секретов | `test_resolver_retries_partial_http_responses_and_connection_aborts`, `test_stdlib_transport_retries_bad_status_line`, `test_stdlib_transport_retries_incomplete_read_with_bounded_reads`, `test_discovery_partial_http_response_exits_1_without_traceback` |
| **P2-2** нет лимита размера ответа Vault | `MAX_VAULT_RESPONSE_BYTES = 64 KiB` (значение KV v2 ≤512 символов, конверт — единицы KiB; запас >100x), чтение `read(limit + 1)` в `_UrllibTransport`, проверка `len(body) > limit` до разбора → `VaultReadError(ref, status=None)` без ретрая | `test_resolver_enforces_vault_response_size_limit`, `test_stdlib_transport_reads_at_most_limit_plus_one` |
| **P3-3** отсутствие `q` в схеме давало exit 0 | добавлен `EXIT_NEEDS_INPUT = 5`; при наличии `search_threats` без `inputSchema.properties.q` скрипт пишет `STOP ... -> NEEDS INPUT` и выходит с кодом 5; отражено в docstring и §5 | `test_discovery_missing_q_exits_5_needs_input` |
| **P3-4** env `THREADLINQS_API_KEY` перебивал явный `--secret-ref` | default `--secret-ref` = `None`: явный флаг всегда идёт через Vault; env-ключ используется только когда флаг опущен; поведение отражено в docstring/help/§5 | `test_discovery_explicit_secret_ref_wins_over_env_api_key`, `test_discovery_env_key_used_when_secret_ref_flag_is_omitted` |
| **P3-2** `HTTPError`-ответ не закрывался в `_UrllibTransport` | `exc.close()` перед возвратом статуса | `test_stdlib_transport_closes_http_error_response` |
| **P3-7** устаревший SHA в шапке evidence | шапка обновлена: диапазон коммитов и фактический rework SHA `8313d038f559a38c7e780ec72aef1625efe2fc87` | — |

Принятые advisory (не исправлялись в этом rework): **P3-1** backoff/jitter для ретраев; **P3-5** санитизация имён инструментов в stdout; **P3-6** пагинация `tools/list` по `nextCursor`; **P3-8** pre-existing `REF_PATTERN` допускает `..` в path (общий `vault_writer.py` не трогался).

## 2. RED → GREEN

| Фаза | Команда | Наблюдаемый результат | Exit |
| --- | --- | --- | --- |
| RED (v1) | `uv run --directory backend pytest tests/test_v3_vault_discovery.py -q` | `ModuleNotFoundError: No module named 'app.integrations.vault_reader'` — тесты написаны до кода | `2` |
| GREEN (v1) | `uv run --directory backend pytest tests/test_v3_vault_discovery.py -q` | `41 passed, 1 warning in 0.74s` | `0` |
| RED (rework) | `uv run --directory backend pytest tests/test_v3_vault_discovery.py -q` | `ImportError: cannot import name 'MAX_VAULT_RESPONSE_BYTES' from 'app.integrations.vault_reader'` — новые тесты P2/P3 написаны до кода | `2` |
| GREEN (rework) | `uv run --directory backend pytest tests/test_v3_vault_discovery.py -q` | `50 passed, 1 warning in 0.65s` (предупреждение — внешнее `StarletteDeprecationWarning` из `fastapi.testclient`) | `0` |

## 3. Верификация (финальное состояние)

| Проверка | Команда | Результат | Exit |
| --- | --- | --- | --- |
| Unit-AC | `uv run --directory backend pytest tests/test_v3_vault_discovery.py -q` | `50 passed, 1 warning in 0.65s` | `0` |
| Ruff | `uv run --directory backend ruff check .` | `All checks passed!` | `0` |
| Mypy (strict) | `uv run --directory backend mypy app` | `Success: no issues found in 211 source files` | `0` |
| Import Linter | `uv run --directory backend lint-imports` | `Analyzed 211 files, 845 dependencies. Contracts: 2 kept, 0 broken.` | `0` |
| Denylist (новый `vault_reader.py`) | `DENYLIST_FILE=<main>/.denylist-terms node scripts/denylist-scan.mjs --require-all backend/app/integrations/vault_reader.py` | `DENYLIST PASS: 0 hits; 5 term(s) across 1 text file(s).` | `0` |
| Denylist (весь `docs/evidence backend`, как в тикете) | `DENYLIST_FILE=<main>/.denylist-terms node scripts/denylist-scan.mjs --require-all docs/evidence backend` | см. §3.1 — **не 0 hits**: baseline уже 367 hits; новые файлы дают только совпадения по публичным литералам Threadlinqs/домена, обязательным тикетом | `1` |

### 3.1 Denylist: оговорка по AC-4

Приватный список `.denylist-terms` (5 терминов, одинаковый во всех worktree) содержит термины, совпадающие с публичным названием/доменом Threadlinqs, которые тикет V3-01 обязывает использовать буквально: имя скрипта/evidence, URL `https://intel.threadlinqs.com/mcp`, default `--secret-ref vault://cyberjab/threadlinqs/mcp`, имя инструмента/сервиса. Поэтому буквальные «0 hits» на области `docs/evidence backend` с этим списком недостижимы и на baseline:

- baseline (`main @ 6e227f7`, без наших файлов): `docs/evidence backend` → `terms_loaded=5`, `files_scanned=933`, `total_hits=367`, exit `1` (исторические файлы).
- ветка после rework (до обновления этого evidence-файла): `files_scanned=937`, `total_hits=442` = baseline `367` + `75`; новые hits — только `term_index` 0/1/2 (публичные литералы Threadlinqs/домена): `backend/scripts/threadlinqs_discover.py` 11/1/1, `backend/tests/test_v3_vault_discovery.py` 25/1/1, прежний evidence 27/4/4. Два остальных приватных термина (индексы 3 и 4) в новых файлах — **0 hits**. `vault_reader.py` — **0 hits**.
- финальный прогон ветки (включая обновлённый evidence-файл): `terms_loaded=5`, `files_scanned=937`, `total_hits=446` (`term_index` 0/1/2 в evidence: 31/4/4), exit `1`; новых приватных терминов (не публичный бренд/домен) в новых файлах — 0.

Итог: секретов/приватных терминов, не являющихся публичным названием/доменом из тикета, новые файлы не содержат; буквальный AC-4 «denylist 0 hits» в полной области не выполнен из-за baseline и обязательных тикетных литералов. Вынесено как вопрос/оговорка в §7.

### 3.2 Security-пробы

| Проба | Команда | Результат |
| --- | --- | --- |
| Нет ссылок на product-код (create_app/OpenAPI/generated) в новых файлах | `git grep -nE "create_app\|openapi\|generated\.ts" -- backend/app/integrations/vault_reader.py backend/scripts/threadlinqs_discover.py` | exit `1`, 0 совпадений |
| Нет литералов токенов в коде и evidence | `git grep -nE "tl_[A-Za-z0-9_]{16,}\|hvs\.[A-Za-z0-9]" -- backend/app/integrations/vault_reader.py backend/scripts/threadlinqs_discover.py docs/evidence/V3-01-threadlinqs-discovery.md` | exit `1`, 0 совпадений |
| Нет вызовов логирования в новых модулях | `git grep -nE "\blogger\b\|\blogging\." -- backend/app/integrations/vault_reader.py backend/scripts/threadlinqs_discover.py` | exit `1`, 0 совпадений (сообщения об ошибках — только ref/status/код, без значения и токена) |
| Запуск CLI без флага (локально, без сети) | `uv run --directory backend python scripts/threadlinqs_discover.py --out <temp>` | `STOP: THREADLINQS_DISCOVERY is not enabled (expected one of 1,true,yes,on)`; exit `2`; файл `--out` не создан |
| Изоляция тестов от сети | `socket_guard()` вокруг всех вызовов резолвера/discovery + fake transport/opener | 50/50 passed; реальные сокеты не открывались |
| Утечки значения/токена | unit-тесты: `str(exc)`, `repr(resolver)`, `caplog`, stdout/stderr, `--out` JSON, заголовки не пишутся в JSON; кириллица/описания инструмента удалены из схем | 0 вхождений `SECRET_VALUE`, `VAULT_TOKEN_VALUE`, `Authorization`, `Bearer`, `Mcp-Session-Id` в выводе/JSON |
| Границы изменений | `git diff --stat origin/main...HEAD -- backend/app/integrations/vault_writer.py backend/app/main.py contracts apps` | пусто, exit `0` |

## 4. Покрытие Acceptance Criteria

- **AC-1 (unit VaultSecretResolver) — ВЫПОЛНЕН.** `GET → value`, ровно один запрос на `/v1/cyberjab/data/threadlinqs/mcp` с `X-Vault-Token`; 404/403 → `VaultReadError(ref, status=…)`; отсутствие/пустое/нестроковое `value` и битый JSON → `VaultReadError(status=None)`; unknown mount/битый `ref` → ошибка до транспорта (0 вызовов); 503→200, 429→200, сетевой сбой→200 и частичный HTTP-ответ→200 успешны (ретрай ≤ `max_attempts`); исчерпание 503/429/сети/`HTTPException` → `VaultReadError(status=None/код)`; 4xx кроме 429 не ретраится; 302 не ретраится; ответ > `MAX_VAULT_RESPONSE_BYTES` (64 KiB) → `VaultReadError(status=None)` за 1 вызов без разбора тела, ровно на лимите и ниже — успех; `HTTPError`-fp закрывается; значение и `VAULT_TOKEN` отсутствуют в `str(exc)`, `repr(resolver)`, `caplog`.
- **AC-2 (unit discovery, fake opener) — ВЫПОЛНЕН.** Без флага exit 2 и 0 сетевых вызовов (включая отдельный запуск процесса); с флагом последовательность `initialize → (notifications/initialized) → tools/list`, `MCP-Protocol-Version: 2025-06-18` и `Authorization: Bearer` на всех запросах, `Mcp-Session-Id` передаётся в `notifications/initialized` и `tools/list` при наличии и не передаётся в stateless-режиме; JSON содержит только статусы/имена/схемы, без `Authorization`, значения токена и `description`-простыней; exit 0 при наличии `search_threats` с `q` в схеме, exit 3 без `search_threats`, exit 5 при отсутствии `q` (STOP/NEEDS INPUT); явный `--secret-ref` приоритетнее `THREADLINQS_API_KEY`, env-ключ используется только без флага; отказ Bearer → exit 4 с `NEEDS INPUT`; частичный HTTP-ответ → exit 1 с коротким сообщением без traceback/секретов.
- **AC-3 (реальный запуск против `intel.threadlinqs.com`) — BLOCKED / NEEDS INPUT.** См. §5.
- **AC-4 (`ruff`, `mypy`, `lint-imports` exit 0; denylist 0 hits; `create_app`/OpenAPI не изменены) — ВЫПОЛНЕН ЧАСТИЧНО.** Линтеры/типы/контракты импортов — exit 0; `create_app`/OpenAPI не изменены; denylist — см. §3.1 (буквальный 0 hits в полной области недостижим; `vault_reader.py` 0 hits, приватные термины вне публичного бренда/домена — 0 hits).

## 5. AC-3 — реальный запуск: BLOCKED / NEEDS INPUT

На 2026-12-27 в окружении проверено (значения не выводились, только факт наличия): `VAULT_ADDR=UNSET`, `VAULT_TOKEN=UNSET`, `VAULT_HOST_ALLOWLIST=UNSET`, `VAULT_KV_MOUNTS=UNSET`, `THREADLINQS_API_KEY=UNSET`. Реальный запуск не выполнялся, сетевые сокеты не открывались, мок вместо реального запуска не подставлялся.

Что нужно, чтобы выполнить AC-3:

1. `VAULT_ADDR` — абсолютный `https://` URL Vault, хост которого входит в `VAULT_HOST_ALLOWLIST`.
2. `VAULT_TOKEN` — токен с read-capability на KV v2 путь `cyberjab/data/threadlinqs/mcp` (или на нужный mount/path).
3. `VAULT_HOST_ALLOWLIST` — список хостов Vault через запятую (в нижнем регистре), включающий хост `VAULT_ADDR`.
4. `VAULT_KV_MOUNTS=cyberjab` (закрытый список mount'ов).
5. Ключ `tl_` владельца, положенный в Vault KV v2 по пути `vault://cyberjab/threadlinqs/mcp` в поле `value` (`{"data":{"value":"<tl_…>"}}`); альтернатива только для discovery — `THREADLINQS_API_KEY` в окружении оператора (тогда Vault не нужен). Если передан явный `--secret-ref`, он приоритетнее env-ключа и читается из Vault.
6. Сетевой доступ с машины запуска к Vault и к `https://intel.threadlinqs.com` (443).

Runbook после выдачи реквизитов (оператор/Verifier; токен не печатать в отчёт):

```powershell
$env:THREADLINQS_DISCOVERY = "1"
uv run --directory backend python scripts/threadlinqs_discover.py --out <task-evidence>\v3-01-discovery.json
```

Что зафиксировать в этом файле после реального запуска: дату; exit code (0 — успех: `search_threats` есть и `q` в схеме; 3 — `search_threats` нет; 4 — Bearer отвергнут → STOP/NEEDS INPUT, не обходить; 5 — `q` отсутствует → STOP/NEEDS INPUT до маппинга V3-03; 1 — иная ошибка, включая частичный HTTP-ответ); HTTP-статусы `initialize`, `notifications/initialized` (если была), `tools/list`; `toolNames` и их количество (ожидается 25 по каталогу v9.0.2 или фактическое число); `tools.search_threats.inputSchema.properties` (в частности `q`); `tools.get_threat.inputSchema.required == ["id"]`; `sessionIdPresent` (ожидается `false` для stateless); подтверждение, что токен/`Authorization`/`Mcp-Session-Id` отсутствуют в JSON, stdout и stderr. Сам JSON без токена положить в задачную evidence-папку или `docs/evidence/assets/`.

## 6. Rollback

`git revert <merge-sha>` (или удаление ветки `v3-01-vault-discovery`): все изменения аддитивны — 3 новых файла кода/тестов + этот evidence; секрет в Vault не создавался и не трогался, запись в Vault, миграции, контракты и БД отсутствуют, сетевых следов нет.

## 7. Открытые вопросы / оговорки

- **AC-3:** заблокирован до выдачи Vault-реквизитов/ключа `tl_` и сетевого доступа (см. §5). Нужен запуск владельцем или Verifier; до этого V3-03 (маппинг v9) опирается только на публичный каталог.
- **AC-4 / denylist:** прошу подтвердить трактовку «0 hits» как «0 hits по приватным терминам вне публичного названия/домена продукта из тикета» (или выдать отдельный список/область сканирования без брендовых литералов): текущий приватный список содержит сами литералы Threadlinqs/домена, а baseline `docs/evidence backend` уже даёт 367 hits с exit 1.
- **Принятые advisory Reviewer:** P3-1 (backoff), P3-5 (санитизация stdout), P3-6 (`nextCursor`), P3-8 (pre-existing `REF_PATTERN` с `..`) — сознательно не исправлялись в этом rework; кандидаты в отдельные тикеты/defense-in-depth.
