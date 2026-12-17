# M10-04 — Карточка гипотезы: evidence-цитаты (код), Admiralty, ATT&CK, лог-источник

- **Статус:** реализовано в изолированной ветке `m10-04-card` от `a2dd661`; `main` (`c16fe47`) и `m9-integration` (`4772030`) не тронуты; push, merge, deploy и вызовы живых Vault/LLM/Threadlinqs/QRadar не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-04`.
- **База:** `a2dd661` (`docs(M10-03)`; содержит 0044 + M10-02 + M10-03).
- **Коммит реализации:** `6c1e55798d76c66cee1f3d05082e83c7575bfedc` (`feat(M10-04): hunt hypothesis card with verified evidence, weakest Admiralty and dedupe`).
- **Коммит evidence:** docs-коммит поверх реализации в этой же ветке (HEAD).
- **Источники:** `M10-tickets.md` §M10-04, §0 A-3/A-4/A-11, §2.3; `M10-hunt-hypotheses-prototype-grill-spec.md` §1 п.4–6, §3 FR-5/FR-6/FR-7/FR-8, §5.

## 1. Рабочие допущения (владелец спит; при возражении поправим точечно)

- **A-3 — цитаты не пишет модель.** Модель получает только замороженный `CloudHypothesisRequest` из 4 allowlisted-полей. Дословная цитата извлекается кодом в контуре (`evidence_verifier.py`) из текста одобренной ревизии репорта: детерминированный локатор (`split_sentences` → предложения с техникой/якорем) → точная проверка подстроки `quote in report_text` (без нормализации, case-sensitive, ≤2000 символов). Модель вызывается только после того, как ≥1 цитата найдена; если проверенной цитаты нет — `MissingVerifiedEvidence`, карточка не создаётся и ничего не пишется. Обычный `search`/FTS не используется (в `evidence_verifier.py` и `hunt_card_generator.py` нет импорта `app.modules.search`; тест подменяет `search.service.search` на `AssertionError`).
- **A-4 — few-shot только в контуре.** `CLOUD_REQUEST_KEYS`, `OUTBOUND_*`, `PROMPT_TEMPLATE` и `cloud_model_adapter.py` не изменены (diff от `a2dd661` пустой). Подтверждённые ACCEPT/EDIT-фидбек-строки читаются через definer-проекцию `hunting.authorized_hunt_hypothesis_feedback` и подмешиваются только в внутриконтурный `compose_statement` по `(sector, techniqueId)`; в облачный payload/prompt few-shot не попадает (тест с egress-spy).
- **A-11 — Admiralty weakest evidence.** Каноническая линия — `intel/admiralty.py`; добавлены `weakest_confidence()`/`weakest_admiralty()`: каждый из двух независимых кодов (`A–F`, `1–6`) отображается в дискретный tier (`HIGH/MODERATE/LOW`), итог — минимум двух tier'ов, без среднего/числового скоринга (ADR-009). Коды по умолчанию для репорта Threadlinqs: `sourceReliability=B` (консервативно), `informationCredibility=2` при ≥2 проверенных цитатах иначе `3`; вызывающий может передать явную пару (`admiralty_codes`).
- **Лог-источник (FR-8):** тип берётся из одобренного `HuntLogStructureOut.logSourceType` клиента и сверяется с `affected_platforms` репорта (нормализованное вхождение); при несовпадении карточка отклоняется (`CardRefused`). Если у репорта нет `affected_platforms`, остаётся тип клиента.
- **Внутренний usecase (A-8):** `generate_hunt_card_for_report()` в `hypothesis_bridge.py` — только внутренний вызов, HTTP-route не добавлен и `/hypotheses/from-feed` не используется. Три слоя 403 до чтения репорта и вызова модели: (1) `require_customer_access` (404) + `require_role` (ANALYST/REVIEWER/CUSTOMER_STEWARD/SECURITY_ADMIN); (2) `validate_tool_allowlist(..., role)` + `require_tool` по `ROLE_TOOLS` — `log_parser`/`field_mapper` не имеют `authorized_latest_report`; (3) `agent_enabled` / `definition_id` → `agents.authorized_agent_enabled` (disabled → 403).
- **AQL-черновик:** в M10-04 это минимальная заглушка `HuntAqlDraft` (`staticCheck="FAIL"`, `mapping=[]`, `note` указывает, что транспилятор — M10-05), т.к. контракт `HuntHypothesisCard` требует поле `aqlDraft`; `sigma_aql.py`/static-check не создавались.
- **Чтение репорта:** только через `intelligence.authorized_latest_report(report_id, customer_ids)` (SECURITY DEFINER, tenant-scoped) с обязательной сверкой `content_digest == expected_report_digest`; чужая ревизия → 404 до вызова модели; устаревший digest → 409 (Conflict) до вызова модели.
- **Идемпотентность:** `contentDigest` — sha256 канонического JSON содержимого карточки (без `id`/`createdAt`); запись — только через definer `hunting.insert_hunt_hypothesis` (`ON CONFLICT (customer_id, report_id, technique_id, content_digest) DO NOTHING` → возвращает существующий id) и `hunting.insert_hunt_hypothesis_evidence`; повторный вызов возвращает ту же строку, evidence-строки не дублируются.
- **Human gate:** карточка всегда создаётся со `status="PROPOSED"`; путей ACCEPT/REJECT/IN_REVIEW или self-review в M10-04 нет (очередь ревью — M10-06).

## 2. Изменённые файлы

| Файл | Тип | Что сделано |
| --- | --- | --- |
| `backend/app/modules/hunting/evidence_verifier.py` | new | `split_sentences` (точные подстроки, период внутри `T1059.001` не режет предложение), `verify_quote` (точное вхождение, ≤2000), `build_verified_quote` (только `verified=True`), `locate_sentences`, `extract_verified_evidence`; `MissingVerifiedEvidence`; без `search`/DB/сети |
| `backend/app/modules/hunting/hunt_card_generator.py` | new | `HuntReportRevision`, `FewShotExample`, `CardRefused`, `resolve_technique_id`, `resolve_log_source_type`, `build_cloud_request` (4 поля + `assert_outbound_safe`), `select_few_shot` (по sector+technique), `compose_statement` (in-contour few-shot), `build_minimal_aql_draft`, `generate_hunt_card` (код-цитаты → модель → Admiralty weakest → `PROPOSED` → `contentDigest`) |
| `backend/app/modules/agents/hypothesis_bridge.py` | edit (только новый внутренний usecase) | `authorize_hunt_card_generation` (3 слоя 403), `SqlAuthorizedReportRevisionReader` (definer + digest), `SqlHuntFewShotReader` (definer-проекции 0044), `InMemoryHuntCardStore`, `SqlHuntCardStore` (definer insert/read, без прямых таблиц), `generate_hunt_card_for_report`; существующий `HypothesisBridge` и route не изменены |
| `backend/app/modules/intel/admiralty.py` | edit (аддитивно) | `ConfidenceLabel`, `AdmiraltyWeakest`, `weakest_confidence`, `weakest_admiralty` (min двух независимых кодов, без арифметики) |
| `backend/app/modules/intel/report_link.py` | edit (аддитивно) | `ReportQueryAttachment`, `read_query_attachments` — read-only адаптер Sigma/Splunk-полей (строки/список строк, ≤20 × ≤20000, без мутации/исполнения) |
| `backend/tests/test_m10_hunt_card.py` | new | 31 тест: pure (цитаты, отсутствие цитаты, search не используется, weakest Admiralty ×9, 4-полевый payload, egress-spy 0, 403-слои, gate, техника/лог-источник, in-memory дедуп, few-shot in-contour, Sigma/Splunk adapter, отсутствие route, контракт) + DB (definer-читатель/digest/404/409, запись через definer, дедуп двух вызовов = одна строка, evidence без дублей, 0 записей без цитаты, прямой SELECT таблиц запрещён, ACCEPT-фидбек → in-contour few-shot) |
| `docs/evidence/M10-card.md` | new | этот отчёт |

`contracts.py`, `0044_m10_hunt_hypotheses.py`, `cloud_model_adapter.py`, `engine.py`, `vault_writer.py`, `agents/*` (кроме нового блока в `hypothesis_bridge.py`), route/OpenAPI, UI, `sigma_aql`/review не изменялись.

## 3. TDD RED → GREEN

- **RED:** `uv run --directory backend pytest -q tests/test_m10_hunt_card.py` → exit **2**, `ImportError: cannot import name 'HuntCardStore' from 'app.modules.agents.hypothesis_bridge'` (тесты написаны до кода).
- **GREEN (targeted):** `uv run --directory backend pytest -q tests/test_m10_hunt_card.py tests/test_m8d_cloud_model_adapter.py tests/test_m9_egress.py` → exit **0**, `106 passed, 1 warning in 2.51s` (31 новых + существующие M8-D/M9-05).
- **Связанный subset:** `tests/test_0044_m10_schema.py tests/test_m10_log_onboarding.py tests/test_m10_relevance_gate.py tests/test_m8f_tenant_report_revision.py` → exit **0**, `72 passed, 1 warning in 22.46s`.

### Покрытые RED-сценарии (все зелёные после GREEN)

1. **Цитата отсутствует в репорте → карточка не создаётся:** выдуманная цитата → `verify_quote=False`, `build_verified_quote=None`; репорт без локализуемой цитаты под технику → `MissingVerifiedEvidence`, в БД 0 строк `hunt_hypotheses`.
2. **Confidence выше weakest evidence:** `A+4 → LOW` (не среднее), `A+5 → LOW`, `C+2 → MODERATE`, `A+1 → HIGH`; в карточке ровно 3 ключа Admiralty, числового поля нет.
3. **Два вызова дают две строки:** DB-тест двух вызовов usecase → `count(*)=1`, тот же `id`/`contentDigest`, число evidence-строк не растёт; in-memory store возвращает существующую карточку.
4. **Облачный payload содержит тело репорта/IP/домен:** egress-spy видит ровно `{organizationName, logSourceTypes, fieldNames, techniqueId}`; `detect_forbidden(spy.sent_text()) == {}`; canary-маркеры/IP/домен/email/цитата отсутствуют; `socket_guard()` — 0 сокетов; `PROMPT_TEMPLATE`/`CLOUD_REQUEST_KEYS` не расширены.
5. **`log_parser`/`field_mapper` получают доступ к репорту:** `authorize_hunt_card_generation` и usecase с `agent_role="log_parser"|"field_mapper"`, пустой/неподходящей ролью, allowlist без `authorized_latest_report` или `agent_enabled=False` → `ForbiddenError` до обращения к сессии/репорту/модели (`spy.attempts == 0`, `_BoomSession` не вызывается).
6. **Проверка цитаты через `search`:** `search.service.search` подменён на `AssertionError`, генерация карточки проходит; статическая проверка исходников — 0 вхождений `modules.search`/`search_documents`.
7. **Репорт только через definer + digest:** `SqlAuthorizedReportRevisionReader` читает `intelligence.authorized_latest_report`; чужой тенант → `NotFoundError` (404) до модели; неверный digest → `ConflictError` (409) до модели; прямой `SELECT` из `hunting.hunt_hypotheses` ролью `cyberjab_app` → `DBAPIError`.
8. **Few-shot in-contour:** ACCEPT-фидбек по `(aviation, T1059.001)` попадает в `statement` следующей карточки; чужие sector/technique не влияют; в облачный payload/prompt не уходит.
9. **Gate/статус:** `SKIP`/`NEEDS_CONTEXT`, неподтверждённая редакция, чужой `HuntLogStructureOut` → `CardRefused` без вызова модели; успешная карточка `status=PROPOSED`; HTTP-route для usecase отсутствует.

## 4. Гейты и exit codes

| # | Команда | Exit | Наблюдаемый результат |
| --- | --- | --- | --- |
| C1 | `uv run --directory backend pytest -q tests/test_m10_hunt_card.py` (RED) | **2** | `ImportError: cannot import name 'HuntCardStore' from 'app.modules.agents.hypothesis_bridge'` |
| C2 | `uv run --directory backend pytest -q tests/test_m10_hunt_card.py tests/test_m8d_cloud_model_adapter.py tests/test_m9_egress.py` | **0** | `106 passed, 1 warning in 2.51s` |
| C3 | `uv run --directory backend pytest -q tests/test_0044_m10_schema.py tests/test_m10_log_onboarding.py tests/test_m10_relevance_gate.py tests/test_m8f_tenant_report_revision.py` | **0** | `72 passed, 1 warning in 22.46s` |
| C4 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **0** | prepare head `0044`; SQL-пробы 0027–0044 PASS (`ALL 0044 HUNT HYPOTHESIS CHECKS PASSED`); **1056 passed, 1 warning in 527.25s** (baseline 1025 на `a2dd661` + 31 новый); vitest `15 files / 69 tests passed`; Playwright `7 passed (1.3m)`; `All requested test suites passed.` |
| C5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C6 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 165 source files` |
| C7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C8 | `uv run --directory backend python export_openapi.py` + `git diff --ignore-cr-at-eol --exit-code -- contracts/analyst/openapi.json` | **0** / diff **0** | OpenAPI аддитивен: файл не изменился (после экспорта восстановлен без diff) |
| C9 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json backend/app/modules/hunting/evidence_verifier.py backend/app/modules/hunting/hunt_card_generator.py backend/app/modules/agents/hypothesis_bridge.py backend/app/modules/intel/admiralty.py backend/app/modules/intel/report_link.py backend/tests/test_m10_hunt_card.py` (`DENYLIST_TERMS` = 3 локальных синтетических термина, значения не выводятся) | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 7 text file(s).` |
| C10 | `git diff --exit-code a2dd661 -- backend/app/integrations/model_port/cloud_model_adapter.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/modules/relevance/engine.py backend/app/integrations/vault_writer.py backend/app/interfaces/analyst_api` | **0** | пустой diff: замороженный облачный контракт, 0044, engine, vault_writer и HTTP-слой не тронуты |
| C11 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** | пустой diff (UI не тронут) |

### Отчёт egress-spy (M10-04)

- Тест `test_egress_spy_reports_zero_forbidden_fields_or_values`: `forbidden_keys = set(captured.body) - set(CLOUD_REQUEST_KEYS) == set()`; `forbidden_values = detect_forbidden(spy.sent_text()) == {}`; `spy.attempts == 1`; `socket_guard()` не зафиксировал ни одного сокета (0).
- Тело запроса: `{"fieldNames":["CommandLine","Image","ParentImage"],"logSourceTypes":["windows_sysmon","zeek_dns"],"organizationName":"Client A","techniqueId":"T1059.001"}` — ровно 4 allowlisted-поля; тело/prompt не содержат тело репорта, IP, домен, email, текст цитаты или few-shot.
- Запрещённых полей: **0**; запрещённых значений: **0**.

## 5. Что осталось непроверенным / вне scope

- Remote CI (GitHub Actions) не запускался: push не выполнялся; локальный C4 зелёный на `6c1e557`.
- `main` и `m9-integration` не изменялись; merge/push/deploy — только по отдельному письменному GO владельца.
- Живые Vault, облачная LLM, Threadlinqs MCP и QRadar API не вызывались; все тесты на stub/LLMSpy, `socket_guard()`.
- Реальный приватный denylist-файл в worktree отсутствует: C9 прогнан с 3 локальными синтетическими терминами.
- M10-05 (Sigma→AQL транспилятор/static-check), M10-06 (review/accept/reject/self-review/CAS) и M10-07 (UI/OpenAPI) не реализовывались; в карточке M10-04 `aqlDraft` — честная заглушка `staticCheck="FAIL"`.
- Подтверждение владельцем допущений A-3/A-4/A-11 — за рамками ночной автономной сессии.

## 6. Воспроизведение

```powershell
$wt = "C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-04"
Set-Location $wt
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
$env:TEST_DATABASE_URL = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
uv run --directory backend pytest -q tests/test_m10_hunt_card.py tests/test_m8d_cloud_model_adapter.py tests/test_m9_egress.py
uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```
