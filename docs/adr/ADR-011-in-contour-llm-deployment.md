# ADR-011 — Развёртывание in-contour LLM endpoint (M15-OPS-01)

- **Статус:** proposed (docs-only; **параметры стенда — TBD**: endpoint ещё не развёрнут, реквизиты владельца/модели/host/GPU не заданы; этим ADR код, БД и ветки не меняются; ★ GO на развёртывание и на live-метку даётся отдельно)
- **Дата:** 2026-01-02
- **База:** `main @ b84ef3cb5464072b4bd354fe6e452599f9ed66e8`
- **Связанные документы:**
  - `docs/adr/ADR-010-multiagent-hypothesis-generation.md` — OQ-01A (in-contour gateway), OQ-12 (endpoint отсутствует), OQ-14 (запрет облачных alias для отчёта/YAML/PIR), OQ-15 (бюджет)
  - `M15-tickets.md` § «M15-OPS-01» и §5 OQ-12/OQ-14/OQ-15
  - `docs/ops/in-contour-llm-runbook.md` — процедура подъёма/подключения (этот же тикет)
  - `docs/evidence/M15-03.md` — реализованный gateway (`InContourLlmGateway`, `MockLlmGateway`), порядок гвардов, аудит
- **Инварианты:** INV-3 (egress-граница: отчёт/YAML/PIR не покидают контур), INV-4 (per-user `vault://` ключ без server-side fallback), OQ-14 (облачный alias + report-контекст → отказ до секрета и транспорта)

## Контекст

По OQ-01A (решение владельца 2026-12-30) LLM работает через **in-contour OpenAI-совместимый endpoint** (vLLM / Ollama / self-hosted), который получает пинный отчёт, детерминированный YAML-снимок клиента и PIR **внутри границы контура**. Облачный путь (`CloudModelAdapter`) остаётся metadata-only (4 поля, ≤2048 B) и в M15 не вызывается; расширять облачный egress запрещено (OQ-14).

На 2026-01-02 (PT) endpoint **отсутствует**: staging/live PARKED (OQ-12). Поэтому M15 разрабатывается и проверяется на `MockLlmGateway` + synthetic-фикстурах — это доказывает **конвейер** (порядок гвардов, закрытую схему ответа, аудит, промоушен), но **не качество реальных LLM-гипотез**. Реальный качественный пилот и live-режим `M15-03a` / live-метка `M15-DEMO-01` ждут развёртывания endpoint и отдельного GO.

Код уже готов принять endpoint: `InContourLlmGateway` читает пинную конфигурацию из переменных окружения, строит URL `{base}/chat/completions`, требует per-analyst `vault://`-ключ и при отсутствии/непригодности endpoint **падает fail-closed** (`503 DENIED`) без какого-либо облачного fallback. Этот ADR фиксирует **решение о развёртывании** и его параметры; конкретные значения (владелец, модель, host, GPU) на дату ADR — **TBD**.

## Решение

1. **Только in-contour OpenAI-совместимый endpoint.** Модель вызывается по пути `/chat/completions` относительно пинного `base`-URL. Поддерживаются vLLM, Ollama (`/v1`-совместимый слой) или иной self-hosted сервер с OpenAI Chat Completions API. Никаких внешних (облачных) провайдеров для контекста отчёта/YAML/PIR — см. п. 3.

2. **Пиннинг host + path (жёсткая привязка).** Endpoint задаётся серверной конфигурацией и проверяется до транспорта:
   - `MULTIAGENT_LLM_BASE_URL` — база, проходящая `validate_url` (только абсолютный `https`, без встроенных credentials, **не** loopback/link-local/private/internal host);
   - `MULTIAGENT_LLM_ALLOWED_HOSTS` — список разрешённых хостов (CSV); host из `BASE_URL` обязан входить в него, иначе `ENDPOINT_DENIED`;
   - фактический URL вызова = `{base}/chat/completions`.
   Из-за SSRF-защиты `validate_url` полностью приватный IP-адрес не подходит: нужен **публичный DNS-имя, разрешаемое внутри контура** (split-horizon DNS), либо отдельное изменение политики URL (вне этого ADR).

3. **Запрет облачного fallback (OQ-14, жёстко).** Для `provider_alias != "in_contour"` запрос с report/YAML/PIR-контекстом отклоняется `PROVIDER_NOT_ALLOWED_FOR_REPORT_CONTEXT` (422) **до** чтения секрета и до транспорта. Если endpoint не сконфигурирован или вне пина — отказ (`503`), **без** подстановки облачного провайдера, без ретрая в облако, без «деградации к metadata-only». `cloud_model_adapter.py` / `vault_writer.py` не меняются и M15 их не вызывает.

4. **TLS и токен.** Транспорт — только `https` (TLS обязателен; `http` отклоняется `validate_url`). Аутентификация — заголовок `Authorization: Bearer <secret>`; секрет резолвится per-analyst из Vault по `vault://`-ссылке (`multiagent.provider_keys`, чтение только ключа вызывающего аналитика, **без server-side fallback**). В аудит пишутся только `apiKeyRef` и маска `************`; значение ключа не попадает ни в DTO, ни в аудит, ни в лог.

5. **GPU / квоты / лимиты.** Стенд должен обслуживать закрытую схему ответа gateway: 3–5 кандидатов, ответ ≤32768 B, запрос ≤262144 B, без `tool_calls`/`function_call`. Бюджет вызова ограничивается существующим `BudgetLimits` (`maxTokens ≤1e6`, `maxCost ≤1000`, `maxToolCalls ≤64`, `maxDurationSeconds ≤3600`); исчерпание → fail-closed `BUDGET_STOPPED` до следующего вызова. Конкретные GPU-класс, число реплик, RPS/TPS и месячные квоты — **TBD** (заполняет владелец инфраструктуры/клиента).

6. **Оплата (OQ-15).** Платит владелец инфраструктуры/клиент (self-hosted) либо аккаунт клиента (in-contour шлюз к провайдеру). Для локальной модели цена 0, и работают `maxTokens`/`maxDurationSeconds`/`maxToolCalls`; для hosted in-contour модели цена — по пинной `MULTIAGENT_LLM_PRICE_TABLE`. Значение «кто платит» для конкретного стенда — **TBD**.

7. **Fail-closed по умолчанию.** Пока endpoint не задан, поведение строго безопасное: `load_in_contour_config` → `None` → отказ `503 LLM_ENDPOINT_DENIED` / reason `ENDPOINT_NOT_CONFIGURED`; `MULTIAGENT_LLM_KILL_SWITCH` в truthy-значении отключает вызов до чтения секрета (`503 KILLED`). Матрица отказов — в runbook §6 и в `docs/evidence/M15-03.md` §1.1.

8. **MVP = integration proof, not quality proof (OQ-12).** До развёртывания endpoint пилот `M15-08`/`M15-10` идёт на `MockLlmGateway` + synthetic и маркируется «integration proof, not quality proof». Реальная LLM-генерация и качественный пилот не запускаются до endpoint и отдельного письменного GO.

## Параметры стенда (заполнить при развёртывании — сейчас TBD)

| Параметр | Значение | Кто заполняет | Статус |
| --- | --- | --- | --- |
| Владелец (ответственный со стороны инфраструктуры/клиента) | **TBD** | владелец / клиент | TBD |
| Модель (имя/версия, `MULTIAGENT_LLM_MODEL_REF`) | **TBD** | владелец инфраструктуры | TBD |
| Pinned host + path (`MULTIAGENT_LLM_BASE_URL`, `MULTIAGENT_LLM_ALLOWED_HOSTS`) | **TBD** | владелец инфраструктуры | TBD |
| Стенд (staging / prod) и DNS-имя в контуре | **TBD** | владелец инфраструктуры | TBD |
| Срок развёртывания | **TBD** | владелец / клиент | TBD |
| GPU (класс, число реплик) и квоты (RPS/TPS, месячные) | **TBD** | владелец инфраструктуры | TBD |
| Оплата (кто и как платит) | **TBD** | владелец / клиент | TBD |

Пока таблица не заполнена, endpoint считается не развёрнутым, и действует п. 7 (fail-closed).

## Матрица отказов (fail-closed; сводка)

| Условие | HTTP | code / reason_code | Облачный fallback |
| --- | --- | --- | --- |
| `MULTIAGENT_LLM_BASE_URL` не задан | 503 | `LLM_ENDPOINT_DENIED` / `ENDPOINT_NOT_CONFIGURED` | нет |
| URL не проходит `validate_url` или host вне пина | 503 | `LLM_ENDPOINT_DENIED` / `ENDPOINT_DENIED` | нет |
| `MULTIAGENT_LLM_KILL_SWITCH` включён | 503 | `LLM_KILLED` / `KILLED` | нет |
| нет `vault://`-ключа аналитика | 403 | `NO_ANALYST_KEY` | нет |
| бюджет исчерпан | 409 | `LLM_BUDGET_STOPPED` / `BUDGET_STOPPED` | нет |
| timeout / 5xx / невалидный JSON / инъекция полей | 502 | `LLM_FAILED` / `TRANSPORT` · `SCHEMA_REFUSED` | нет |
| облачный alias + report/YAML/PIR | 422 | `PROVIDER_NOT_ALLOWED_FOR_REPORT_CONTEXT` | нет |

## Последствия

- **Плюсы:** граница контура сохранена (отчёт/YAML/PIR не уходят в облако); отказ дешёвый и всегда аудируемый; конфигурация endpoint полностью серверная и пинная; per-user ключи без fallback; бюджет и kill-switch независимы от провайдера.
- **Цена:** нужен собственный LLM-стенд (GPU, TLS, DNS, реквизиты), ответственный и бюджет; полностью приватный адрес требует split-horizon DNS или отдельного изменения URL-политики.
- **Ограничения:** на дату ADR endpoint отсутствует; live-режим `M15-03a`, live-метка `M15-DEMO-01` и качественный пилот заблокированы до заполнения таблицы параметров и отдельного GO.

## Рассмотренные альтернативы

| Альтернатива | Почему отклонена |
| --- | --- |
| Облачный провайдер (OQ-01B) для контекста отчёта/YAML/PIR | Ломает data policy и GO OQ-01A; нарушает OQ-14; требует отдельного ADR, redaction и оценки утечки PII |
| «Деградация» к metadata-only облаку при отсутствии endpoint | Нарушает запрет облачного fallback (п. 3); маскирует отсутствие endpoint под успешный прогон |
| Полностью приватный IP без публичного DNS-имени | `validate_url` отклоняет loopback/private/internal host (SSRF-защита); потребует отдельного изменения политики URL |
| Отложить ADR/runbook до появления стенда | Блокирует `M15-03a`/`M15-DEMO-01` без письменной точки принятия решения; владелец просил зафиксировать контур заранее (M15-OPS-01) |

## Открытые вопросы

- **OQ-12 (открыт):** заполнить таблицу параметров стенда (владелец/модель/host/стенд/срок/GPU/оплата) и дать ★ GO на развёртывание.
- Отдельный GO на изменение URL-политики, если решено использовать полностью приватный адрес.
- Отдельный GO на live-транспорт (`M15-03a`) после развёртывания endpoint.
