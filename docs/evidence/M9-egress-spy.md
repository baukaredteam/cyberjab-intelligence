# M9-05 — M8-D bridge: per-call ref, fail closed

- **Статус:** РЕАЛИЗОВАНО, изолированная ветка. `main @ c16fe47` не тронут; merge, push и deploy не выполнялись.
- **База:** `3ceff98` (`m9-04-sessions`).
- **Ветка:** `m9-05-bridge`.
- **Код и тесты:** `8285aeb` — `feat(M9-05): per-call analyst key bridge, fail closed` (5 файлов, +762/−8).
- **Файл этого evidence:** HEAD ветки (`docs(M9-05): egress spy evidence`).
- **DDL:** нет. `contracts/`, `apps/`, `ui`, `generated.ts` не тронуты.

## 1. Что сделано

| Компонент | Файл | Инвариант |
| --- | --- | --- |
| Единая форма `vault://` ref + `validate_api_key_ref` | `backend/app/integrations/model_port/cloud_model_config.py` | Один паттерн для серверного и пер-аналитического ключа; невалидный ref → 422 до транспорта |
| `CloudModelAdapter(..., api_key_ref=...)`; `api_key_ref` property | `backend/app/integrations/model_port/cloud_model_adapter.py` | Ref живёт в объекте адаптера один запуск; резолвится ключ только в кадре вызова; значение на `self` не сохраняется |
| `select_hypothesis_model(..., api_key_ref=...)` | там же | Cloud-ветка без ref → `ForbiddenError` (403); серверный `CLOUD_MODEL_API_KEY_REF` не fallback; kill-switch и флаги остаются раньше |
| `build_analyst_hypothesis_model(request, identity, session, *, api_key_ref, ...)` | `backend/app/interfaces/analyst_api/cloud_deps.py` | Пер-аналитический вход: нет/битый ref → 403/422 до `select`, транспорта и модели; sink — `SqlCloudAuditSink(session, actor_id=identity.user_id)` |
| `HypothesisBridge(model_factory=..., propose(api_key_ref=...))` | `backend/app/modules/agents/hypothesis_bridge.py` | Модель и ref создаются до чтения репорта; нет ключа → 403 и репорт не читается; каждому запуску — свой объект модели |
| `test_m9_egress.py` (new, 14 тестов) | `backend/tests/test_m9_egress.py` | per-call изоляция, fail closed, три слоя, tenant-gate, egress-spy, human gate |

`build_hypothesis_model` сохранён как **legacy M8-E E6 preview wiring**: при отсутствии `api_key_ref` он явно передаёт серверный `config.apiKeyRef` и **не используется** путём аналитика. Путь `hypothesis_generator` — только `build_analyst_hypothesis_model` + `HypothesisBridge(model_factory=...)`; fallback там отсутствует.

## 2. Contract

- **Вход:** `api_key_ref` из `agents.analyst_keys` (через `analyst_keys.key_ref_for_run` → 403, если строки нет), `Identity.user_id` для аудита, `ReportContext` из `SqlTenantReportReader`.
- **Выход:** `select_hypothesis_model(config, transport, resolver, audit_sink, api_key_ref=...)` → `CloudModelAdapter`. При `api_key_ref=None` cloud-ветка закрыта 403; при невалидном ref — 422.
- **Ключ:** ref — в объекте адаптера на один запуск; разрешённое значение — только локальная переменная/`Authorization` заголовок; в DTO, БД, аудите, логах и теле пейлоада его нет.
- **Outbound:** ровно `organizationName`, `logSourceTypes`, `fieldNames`, `techniqueId`.
- **Report path:** `SqlTenantReportReader` → tenant-gate `intel.authorized_feed_items` → `intelligence.authorized_latest_report(report_id, uuid[])`; чужой тенант → 404, функция не вызывается.
- **Human gate:** `PROPOSED` пишется мостом; `ACCEPT`/`REJECT` — только `decide()` с ролью `REVIEWER`, CAS по `expectedRevisionId`, self-review запрещён.

## 3. RED → GREEN

| RED (тест, который падал бы) | GREEN |
| --- | --- |
| Два аналитика с разными refs видят чужой ключ | `CloudModelAdapter.api_key_ref`; тест A/B: `spy_a.refs == [REF_A]`, `spy_b.refs == [REF_B]`, перекрёстных refs нет |
| Нет ключа → fallback на `CLOUD_MODEL_API_KEY_REF` | `select_hypothesis_model(..., api_key_ref=None)` → 403; `build_analyst_hypothesis_model(api_key_ref="")` → 403; `spy.refs == []`, `attempts == 0` |
| `log_parser` получает `authorized_latest_report` | `validate_tool_allowlist([...], "log_parser")` и `"field_mapper"` → 403; `require_tool(("read_raw_log",), ...)` → 403; только `hypothesis_generator` проходит |
| Egress-spy находит raw/IP/домен/PII | Отчёт ниже: `DETECTORS={}` на теле и промпте; `SYNTHETIC_RAW_LOG_`, `203.0.113.7`, `bad.example.org`, `ivan@example.com`, `SYNTHETIC_REPORT_BODY_` отсутствуют |
| Мост читает репорт без ключа | `propose(api_key_ref=None)` → 403 **до** `feed_reader.calls`/`report_reader.calls`; битый ref → 422, те же нули |

## 4. Egress-spy (0 запрещённых полей/значений)

Тест `test_bridge_egress_carries_only_allowlisted_metadata` прогоняет реальный `HypothesisBridge` → `CloudModelAdapter` → in-memory `LLMSpy` (без сокета, `socket_guard`). Вход моста содержит синтетические raw-log/report-body маркеры, IP, домен и email; в отчёт попадает только техника.

Каноническое тело, которое увидел бы провайдер:

```json
{"fieldNames":["CommandLine","ParentImage","query"],"logSourceTypes":["windows_sysmon","zeek_dns"],"organizationName":"Client A","techniqueId":"T1059.001"}
```

Скан этого тела детекторами `tests/m8_llm_spy.py`:

```text
DETECTORS={}
```

- Ключи тела: ровно 4 allowlisted; deny-list (`raw_logs`, `report_body`, `pii`, `ip_addresses`, `domains`, `usernames`, `tokens`, `passwords`, `customer_id`, …) отсутствует.
- `Authorization` в spy маскируется как `<MASKED>`; сырой ключ не в теле, промпте или аудите.
- Аудит (`InMemoryHypothesisStore.audit` в тесте; в production — `SqlCloudAuditSink`): `detect_forbidden(json.dumps(...)) == {}`.
- Промпт (`PROMPT_TEMPLATE`) содержит только эти 4 значения; инструкционная строка в теле репорта не попадает в промпт.

## 5. Evidence (точные команды и коды)

База тестов пересобрана санкционированным скриптом гейта:

```powershell
$env:EXPECTED_HEAD='0043'; node scripts/m3-e2e-prepare.mjs
# -> 0043 (head); "M3 test database prepared at head 0043."; PREPARE_EXIT=0
```

Целевой прогон (14 новых + 61 M8-D):

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
uv run pytest -q tests/test_m9_egress.py tests/test_m8d_cloud_model_adapter.py
# -> 75 passed, 1 warning in 1.89s
# EXIT=0
```

Примечание: шаблон из тикета `backend/tests/test_cloud_model*.py` в этом дереве не соответствует ни одному файлу; реальный M8-D suite — `test_m8d_cloud_model_adapter.py`, он и прогнан. Отдельного `test_cloud_model*.py` не создавалось, чтобы не дублировать 61 существующий тест.

Полный backend-прогон на чистой БД:

```powershell
uv run pytest -q
# -> 955 passed, 1 warning in 508.54s (0:08:28)
# EXIT=0
```

Линтеры/типы:

```powershell
uv run ruff check app tests/test_m9_egress.py
# -> All checks passed!; RUFF=0
uv run mypy app
# -> Success: no issues found in 160 source files; MYPY=0
uv run lint-imports
# -> Contracts: 2 kept, 0 broken; IMPORTS=0
```

## 6. Три слоя enforcement (не тронуты)

1. **Definitional:** `validate_tool_allowlist(values, role)`; `authorized_latest_report` есть только в `ROLE_TOOLS["hypothesis_generator"]`.
2. **Structured:** `ALLOWED_TOOLS` содержит инструмент, `ROLE_TOOLS` не даёт его `log_parser`/`field_mapper`; `SqlTenantReportReader` — единственный путь чтения репорта.
3. **Runtime:** `require_tool(plan.tool_allowlist, tool)` по-прежнему последний барьер; tool-calls в `agent_runs` — диджесты.

Human gate `PROPOSED → ACCEPT/REJECT` не менялся; тест `test_human_gate_is_preserved` подтверждает `PROPOSED`, запрет self-review и `ACCEPTED` только ревьюером.

## 7. AgentPool → HTTP-роут: осознанно оставлено в M9-06

Пул создаётся и стартует в lifespan, юнит-тесты M9-04 зелёные. Подключение к `POST /agents/runs`/`/agents/sessions` в этом билете **не сделано** и не может быть сделано без изменения контракта:

- `runs.request_run` принимает живой `Session` и пишет run+session в транзакции запроса. `AgentPool.submit` исполняет callable в отдельном потоке (`asyncio.to_thread`); SQLAlchemy `Session` не потокобезопасна.
- Аддитивное подключение требует async-роута, второй сессии, созданной в воркере, и переноса commit/rollback в роут — это меняет транзакционный контракт и error-mapping, которые пиннят M7-C/M9-04.
- Бюджеты уже проверяются внутри `request_run`/executor; пул — дополнительный admission-предел, не замена бюджетов.

Поэтому HTTP-подключение пула относится к M9-06 (контракт/OpenAPI/E2E). Scope облачного моста этим билетом не увеличен.

## 8. Что не сделано / не проверено

- **Живой Vault/провайдер/Threadlinqs:** не вызывались. Проверены `LLMSpy`/`InMemoryAuditSink`; реальный Vault-writer и провайдер — инфраструктура владельца, запуск требует отдельного GO.
- **HTTP-роут `hypothesis_generator`:** в этом дереве нет роута, который монтирует `HypothesisBridge`; мост готов как сервис, публикация/route — M9-06. `hunting_routes.py` не тронут: его `generate_hypothesis` — M6-R4 environment-check pipeline без cloud-модели, добавление туда cloud-ветки было бы новым контрактом вне M9-05.
- **AgentPool → route:** см. §7, M9-06.
- **Merge/push/deploy:** не выполнялись; `main @ c16fe47` не тронут.

## 9. Rollback

`git revert 8285aeb` (и коммита evidence). `api_key_ref` в адаптере/селекте по умолчанию `None`, `model_factory` в мосте опционален, `propose(api_key_ref=None)` для legacy-модели сохраняет старое поведение; серверный `CLOUD_MODEL_API_KEY_REF` остаётся в конфиге, но analyst-путь его не использует.
