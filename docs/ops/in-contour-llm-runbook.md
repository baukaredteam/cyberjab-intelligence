# Ops-runbook — подъём и подключение in-contour LLM endpoint (M15-OPS-01)

- **Статус:** draft (docs-only). Endpoint **не развёрнут**; реквизиты владельца/модели/host/GPU — **TBD** (см. `docs/adr/ADR-011-in-contour-llm-deployment.md`, таблица параметров). Код/БД/ветки этим документом не меняются.
- **Назначение:** пошаговая процедура для инфраструктуры/клиента — как поднять OpenAI-совместимый LLM внутри контура, подключить его к `InContourLlmGateway` (M15-03), включить live-режим (M15-03a) и безопасно выключить/откатить.
- **Предусловие:** заполнена таблица параметров в ADR-011 и получен ★ GO на развёртывание. До этого endpoint считается отсутствующим и работает fail-closed (см. §7).
- **Не входит:** изменение кода, миграции, облачный fallback. Всё, что ниже, — конфигурация окружения и стенда.

## 1. Выбор serving-стека

Любой сервер с OpenAI Chat Completions API. Типовые варианты:

| Стек | Запуск (пример) | Базовый URL (за TLS-прокси) |
| --- | --- | --- |
| vLLM | `vllm serve <model> --host 0.0.0.0 --port 8000` | `https://<host>/v1` |
| Ollama | `ollama serve` (+ `ollama pull <model>`) | `https://<host>/v1` |
| Иной self-hosted | сервер с `POST /v1/chat/completions` | `https://<host>/v1` |

Вызов всегда идёт на `{base}/chat/completions`. Сервер должен возвращать ровно один JSON-объект с `candidates` (3–5) — см. §6.

## 2. TLS и DNS

- **Только `https`.** `validate_url` отклоняет `http`, встроенные в URL credentials и любой loopback/link-local/private/internal host (SSRF-защита). TLS терминируется reverse-proxy (nginx/traefik/ALB) перед LLM-сервером.
- **DNS.** Нужно **публичное DNS-имя, разрешаемое внутри контура** (split-horizon DNS), указывающее на внутренний адрес LLM. Полностью приватный IP-адрес не подходит — потребует отдельного изменения URL-политики (вне этого runbook).
- **Порт/сеть.** Открыт только из контура приложения к прокси; наружу LLM не публикуется.

## 3. Пинная конфигурация (переменные окружения)

Все значения — **серверные** (не клиентские). Имена и ограничения зафиксированы в `backend/app/modules/multiagent/model_gateway.py`.

| Переменная | Обязательна | Значение / ограничение | Пример (TBD) |
| --- | --- | --- | --- |
| `MULTIAGENT_LLM_BASE_URL` | да (иначе fail-closed) | абсолютный `https`, ≤300 символов, host не private/internal | `https://llm.<contour-domain>/v1` |
| `MULTIAGENT_LLM_ALLOWED_HOSTS` | да | CSV разрешённых хостов; host из `BASE_URL` обязан входить | `llm.<contour-domain>` |
| `MULTIAGENT_LLM_MODEL_REF` | нет | имя модели; default `in-contour-local` | `in-contour-local` |
| `MULTIAGENT_LLM_PRICE_TABLE` | нет | JSON-таблица цен; default — `in-contour-local` 0/0, `in-contour-hosted` 1e-6/2e-6 | `{"in-contour-local":{"promptPerToken":0.0,"completionPerToken":0.0}}` |
| `MULTIAGENT_LLM_TIMEOUT_MS` | нет | целое, 1000…60000; default 10000 | `10000` |
| `MULTIAGENT_LLM_KILL_SWITCH` | нет | truthy (`1/true/yes/on`) — выключает вызов до чтения секрета; default off | `0` |

Пример (PowerShell, значения — placeholder):

```powershell
$env:MULTIAGENT_LLM_BASE_URL      = "https://llm.<contour-domain>/v1"
$env:MULTIAGENT_LLM_ALLOWED_HOSTS = "llm.<contour-domain>"
$env:MULTIAGENT_LLM_MODEL_REF     = "in-contour-local"
$env:MULTIAGENT_LLM_TIMEOUT_MS    = "10000"
$env:MULTIAGENT_LLM_KILL_SWITCH   = "0"
```

## 4. Токен (per-analyst, через Vault)

- Аутентификация — заголовок `Authorization: Bearer <secret>`. Значение **не** хранится в конфиге gateway.
- Ключ выдаётся аналитику через Vault/secure card по образцу M9; в `multiagent.provider_keys` хранится только `vault://`-ссылка и маска `************`.
- `InContourLlmGateway` читает ключ **вызывающего** аналитика; server-side fallback отсутствует. Нет ключа → `403 NO_ANALYST_KEY` без fallback.
- В аудит (`multiagent.model_calls`) пишутся только `apiKeyRef` и маска; значение ключа не попадает в аудит/лог/DTO.

## 5. GPU и лимиты

- **Схема ответа (жёсткая):** один JSON с `candidates` (3–5), без `tool_calls`/`function_call`/`arguments`/неизвестных полей, ответ ≤32768 B, запрос ≤262144 B. Сервер/модель должны стабильно укладываться в эту схему.
- **Бюджет (`BudgetLimits`):** `maxTokens ≤1e6`, `maxCost ≤1000`, `maxToolCalls ≤64`, `maxDurationSeconds ≤3600`. Исчерпание → fail-closed `BUDGET_STOPPED` **до** следующего вызова (аудит).
- **GPU-класс, число реплик, RPS/TPS, месячные квоты — TBD** (заполняет владелец инфраструктуры в ADR-011). Дневных/месячных tenant-лимитов в MVP нет.

## 6. Формат ответа и отказы (fail-closed)

Матрица отказов (сводка `docs/evidence/M15-03.md` §1.1; код — `model_gateway.py`):

| Условие | HTTP | code / reason_code | Облачный fallback |
| --- | --- | --- | --- |
| `BASE_URL` не задан | 503 | `LLM_ENDPOINT_DENIED` / `ENDPOINT_NOT_CONFIGURED` | нет |
| URL не проходит `validate_url` / host вне пина | 503 | `LLM_ENDPOINT_DENIED` / `ENDPOINT_DENIED` | нет |
| `KILL_SWITCH` включён | 503 | `LLM_KILLED` / `KILLED` | нет |
| нет `vault://`-ключа аналитика | 403 | `NO_ANALYST_KEY` | нет |
| бюджет исчерпан | 409 | `LLM_BUDGET_STOPPED` / `BUDGET_STOPPED` | нет |
| timeout / 5xx / невалидный JSON / инъекция `score`/`contentDigest`/structured | 502 | `LLM_FAILED` / `TRANSPORT` · `SCHEMA_REFUSED` | нет |
| облачный alias + report/YAML/PIR | 422 | `PROVIDER_NOT_ALLOWED_FOR_REPORT_CONTEXT` | нет |

**Запрет облачного fallback (OQ-14):** ни при одном отказе выше система не переходит на облачного провайдера. Облачный путь (`CloudModelAdapter`) в M15 не вызывается; для отчёта/YAML/PIR облачные alias запрещены до чтения секрета и транспорта.

## 7. Поведение без endpoint (сейчас)

Пока §3 не заполнен, gateway работает строго fail-closed:
- `MULTIAGENT_LLM_BASE_URL` пуст → `503 ENDPOINT_NOT_CONFIGURED`, 0 вызовов;
- прогоны идут на `MockLlmGateway` + synthetic; результат маркируется **«integration proof, not quality proof»** (OQ-12);
- `M15-03a` (live transport) и live-метка `M15-DEMO-01` не включаются.

## 8. Проверка подключения (smoke)

1. Проверить доступность модели напрямую (значение токена — из Vault, не печатать в лог):

```bash
curl -sS -X POST "https://llm.<contour-domain>/v1/chat/completions" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"model":"<model>","messages":[{"role":"user","content":"ping"}]}'
```

2. Ожидать `200` и валидный JSON. `401/403` — проблема токена; `5xx`/таймаут — стенд; TLS-ошибка — прокси/DNS.
3. После этого — включение live-транспорта под флагом (`M15-03a`), отдельный ★ GO.

## 9. Включение / выключение / откат

- **Включить:** задать §3, перезапустить приложение, снять `MULTIAGENT_LLM_KILL_SWITCH` (`0`).
- **Немедленно выключить (kill-switch):** `MULTIAGENT_LLM_KILL_SWITCH=1` → `503 KILLED`, секрет не читается, транспорт не вызывается.
- **Откат без влияния на код/БД:** убрать `MULTIAGENT_LLM_BASE_URL` → `503 ENDPOINT_NOT_CONFIGURED`; при необходимости `git revert` тикета `M15-03a`. Код/БД/миграции не затрагиваются (документ откатывается отдельно).

## 10. Запрещено

- Любой облачный/внешний провайдер для контекста отчёта/YAML/PIR (OQ-14).
- Подстановка облака как «fallback» при недоступном endpoint.
- Хранение значения токена в конфиге gateway, аудите или логах.
- `http`-endpoint, встроенные в URL credentials, private/internal host без отдельного изменения URL-политики.
