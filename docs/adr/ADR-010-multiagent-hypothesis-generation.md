# ADR-010 — Мультиагентная генерация хант-гипотез (M15)

- **Статус:** proposed (docs-only; **OQ-01 = A подтверждено владельцем 2026-12-30**; код, миграции и merge в main не выполнялись; требуется письменное GO на реализацию и ★ DDL/OpenAPI)
- **Дата:** 2026-12-30
- **База:** `main @ b659fe18d93560c73a187ece1aeebb70743a1a75` (M14-01/02/03/06; head миграций `0048`)
- **Полная спецификация и тикеты:** `M15-multiagent-grill-spec.md`, `M15-tickets.md` в папке задачи `C:\Users\b.tole\.openmausbot\task-workspaces\f16bafc7-e02c-4127-a28a-b085d17583c5\f6baa646-b460-4dfb-9718-4605e4b78779\`
- **Инварианты:** INV-1 ( tenant-first RLS + definer), INV-2 (G0–G5/H1–H3, author ≠ reviewer), INV-3 (egress allowlist 4 поля ≤2048 B), INV-4 (Vault per-user key без server-side fallback), INV-5 (`EXTERNAL_EXECUTE = DENY`, AQL static-only), INV-6 (v1/v2 контракты M14 заморожены)

## Контекст

В `main b659fe1` гипотеза рождается детерминированным кодом: `hypothesis_v2.py:1-5` явно фиксирует, что облачный адаптер вызывается только для учёта бюджета, а его текст не входит ни в одно v2-поле (`hypothesis_v2.py:469-488`). Это даёт строгую проверяемость (точные цитаты, `assess_proposal`, G2 v2 → G3 → G4 → H1), но не соответствует требованию владельца «ИИ должен генерировать гипотезу» и «аналитик создаёт агентов с ролями, промптами, скиллами, памятью, MCP-инструментами, ключами, оркестрацией».

При этом существующий слой `agents.*` (M7-C/M9) уже содержит иммутабельные `agent_definitions`, `skills`, `workers`, `agent_runs`, `agent_sessions`, `analyst_keys`, `AgentPool`, `guardrails` и `agent_routes.py`. Переписывание проекта с нуля или создание второго агентского реестра нарушило бы требование 0 «не удалять существующее» и создало бы риск confused-deputy.

Главный конфликт: требование «модель получает отчёт + YAML клиента + PIR» противоречит действующему `CLOUD_REQUEST_KEYS` (`cloud_model_adapter.py:61-83`: 4 поля, ≤2048 B, `report_body`/`prompt_text`/`free_text` запрещены) и GO владельца по M14 OQ-01A.

## Решение

1. **Аддитивный слой, без переписывания.** Существующие 48 миграций (head `0048`), RLS ENABLE+FORCE, definer-проекции, multi-tenant, H1–H3, G0–G5, `CloudModelAdapter`, `VaultWriter`, `socket_guard`, denylist, 1269 backend + 366 frontend тестов сохраняются без изменений. M15 добавляет новый слой `backend/app/modules/multiagent/**`, новую миграцию `0049` (★ отдельный GO) и аддитивные API/UI.

2. **OQ-01 = A (решение владельца 2026-12-30): in-contour LLM gateway.** Модель получает пинный отчёт, детерминированный YAML-снимок контекста клиента и PIR **внутри границы контура** через OpenAI-совместимый endpoint (vLLM / Ollama / self-hosted) с pin host+path (`MULTIAGENT_LLM_BASE_URL`, `validate_url`), kill-switch `MULTIAGENT_LLM_KILL_SWITCH` до чтения секрета и транспорта, egress-аудит `multiagent.model_calls`. `cloud_model_adapter.py` и `vault_writer.py` не меняются; облачный путь остаётся metadata-only 4-полевым; отчёт/YAML/PIR/цитаты в облако не уходят; ключи провайдеров — per-user через Vault/secure card по образцу M9; новый in-contour адаптер — **отдельный порт**, не трогающий `cloud_model_adapter.py`. Вариант B (расширение облачного egress) зафиксирован как альтернатива только для отдельного ADR + письменного GO и **в M15 не закладывается**.

3. **Гибрид «LLM порождает → код проверяет» (OQ-04B).** In-contour модель возвращает 3–5 структурированных кандидатов по закрытой схеме `LlmCandidateDraft` (`extra="forbid"`, без tool/function output). Кандидаты — отдельные append-only строки `multiagent.hypothesis_candidates`; замороженные `HypothesisProposalV2`, `HypothesisAssessment`, `hypothesis_evaluation.py`, `hypothesis_v2.py` **не меняются**. Детерминированный промоушен пропускает кандидат через точную проверку цитат пинного отчёта и существующий `assess_proposal` (quality/coverage/novelty/score 20/55/25, band HIGH≥75/MEDIUM≥45); PASS → `HypothesisProposalBatch` v2 (`seal_hypothesis_proposal_v2`), FAIL → `reason_codes` вне H1-очереди. G2 ≠ G3, score ≠ gate.

4. **Единый human gate.** Промоушен ведёт в существующий `S2 → G2 v2 → S3 → G3 → S4 → G4 → H1`; аналитик REVIEWER (≠ author/requester) выбирает **одну** гипотезу через существующий `decide_h1` (`expectedArtifactDigest`, `expectedRevisionId`). После ACCEPT аналитик работает с ней в Copilot через существующий `HARNESS_RUN`-поток (`BUILTIN_TOOL_ALLOWLIST`). Новых авто-ACCEPT, публикаций и SIEM-исполнений нет.

5. **Переиспользование агентского слоя (OQ-05).** `multiagent.agent_profiles` ссылается на APPROVED `agents.agent_definitions` версию и добавляет `role_specialty` (`cti_analyst`, `threat_hunter`, `detection_engineer`, `soc_lead`), `provider_alias` и `routing_policy` **отдельной колонкой**, не расширяя role CHECK миграции `0043`. Скиллы — pinned APPROVED-текст из `agents.skills` (`skills.py:250-259`), не исполняемый код. Память — `multiagent.agent_memory` (per-agent, per-tenant, append-only, дайджесты/факты), **не** `memory.*` (сохраняется M5 accept-инвариант и M14 tenant-first novelty). Оркестратор использует `AgentPool` (`agent_pool.py:20-23`) и `BudgetLimits` (`workers.py:33-41`).

6. **Закрытые инструменты (OQ-06).** 5 типизированных детерминированных инструментов (`extract_ttps`, `map_to_attck`, `check_telemetry_coverage`, `draft_aql`, `find_chokepoints` по pinned каталогу 17 chokepoints) через `multiagent/tool_broker.py` с закрытыми JSON-схемами, digest входа/выхода, per-specialty allowlist. `HUMAN_ONLY_TOOLS`/`EXTERNAL_EXECUTE` → 403; AQL только static-check; Threadlinqs read-only через `egress_policy.py:36-51`; `codegraph` — dev-only.

7. **YAML без второго источника истины (OQ-09).** `TenantYamlSnapshot` — чистая детерминированная проекция пинных `report_revision_id`, `inventory_revision_id`, `pir_revision_id`, `profile_revision_id` с `yaml_snapshot_digest`; редактирование/загрузка YAML пользователем в MVP запрещены.

8. **Ключи (INV-4).** `multiagent.provider_keys` — новая append-only таблица с `vault://`-CHECK, `SecretStr → VaultWriter`, `key_mask = ************`, аудит `{apiKeyRef, keyMask}` без производных значения, чтение только ключа вызывающего аналитика, без server-side fallback. Существующая `agents.analyst_keys` не меняется.

9. **Безопасность harness (OQ-07, Zenodo 10.5281/zenodo.22283973).** Все 7 категорий (untrusted content re-entering loop, excessive agency, sandbox/execution, confused deputy, autonomous loop/reward hacking, supply chain, observability gaps) маппятся на конкретные контроли и негативные тесты в §11 спеки; пять слоёв защиты: tenant fence → tool allowlist → egress pin → HITL → append-only audit/kill-switch.

10. **Схема данных `0049` (OQ-03, ★ GO).** Новая схема `multiagent`: 8 append-only таблиц (`agent_profiles`, `agent_memory`, `provider_keys`, `candidate_runs`, `worker_tasks`, `hypothesis_candidates`, `model_calls`, `consolidations`), `ENABLE+FORCE RLS`, migrator-политика, `INSERT+SELECT` для `cyberjab_app`, триггер `app.forbid_mutation()`, 8 definer-проекций `authorized_*` с двойной проверкой `p_customer_ids`/`app.current_customer_ids()` и фиксированным `search_path`, составные FK с `customer_id`, `downgrade()` с waiver. `EXPECTED_HEAD` обновляется с `0048` на `0049` только в тикете M15-01 после GO.

11. **Контракт API (OQ-02, ★ GO).** Аддитивная регенерация `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts`: 0 изменений существующих путей/схем (golden-subset против `b659fe1`), новые объекты только additive; CI-гейт `ci.yml:322-323` проходит при закоммиченном сгенерированном файле. UI — существующие shadcn/ui + UI Stacks, dark, русские подписи, 1440×900 и 360×800.

12. **Включение без риска (OQ-08).** `HARNESS_HYPOTHESIS_MULTIAGENT` default `0`, fail-safe; default v1/v2 (`HARNESS_HYPOTHESIS_V2`) не меняется. Тикеты `M15-01…M15-08` пишут только новые файлы и могут идти параллельно с M14-04…08; точка входа в harness (`M15-09`) и финальный гейт (`M15-10`) — строго после merge M14-04…08 в main.

## Последствия

- **Плюсы:** ИИ реально порождает гипотезы; проверяемость и tenant/HITL-гарантии M14 сохраняются; агентская конфигурация, память и ключи не дублируются; каждый тикет обратим (`git revert`, `HARNESS_HYPOTHESIS_MULTIAGENT=0`, `0049 downgrade` с waiver).
- **Цена:** один новый DDL-пакет (`0049`) и аддитивный пересчёт analyst OpenAPI/generated.ts; новый in-contour LLM endpoint и per-user провайдер-ключи; 10 вертикальных тикетов с непересекающимися файлами.
- **Ограничения:** staging PARKED, OIDC не включён, живые Threadlinqs/Vault/LLM в гейтах не проверяются (продолжение OQ-14A); скриншоты до/после снимаются на этапе реализации после GO; merge в main — только после отдельного письменного GO владельца после просмотра спецификации и скриншотов.

## Рассмотренные альтернативы

| Альтернатива | Почему отклонена |
|---|---|
| Расширить `CLOUD_REQUEST_KEYS` и отправить отчёт/YAML/PIR в облако (OQ-01B) | Ломает data policy `b659fe1` и GO M14 OQ-01A; требует отдельного ADR, redaction, opt-in per tenant и оценки утечки PII |
| Переписать генератор/агентов с нуля | Нарушает требование 0; дублирует immutable definitions/skills/workers/keys, создаёт второй source of truth и confused-deputy |
| Писать LLM-текст прямо в `HypothesisProposalV2` | Меняет frozen M14-контракты и правила `contentDigest`; FAIL-кандидаты не имеют безопасного хранения |
| Расширять role CHECK `agents.agent_definitions` новыми 4 ролями | Требует правки инварианта `0043`; `role_specialty` в новой таблице решает задачу аддитивно |
| Хранить клиентский YAML как редактируемый файл | Второй источник истины, рассинхрон с pinned approved inventory и PIR |
| Разрешить агентам исполнять AQL/код | Нарушает `EXTERNAL_EXECUTE = DENY` и категории T-2/T-3 Zenodo |
