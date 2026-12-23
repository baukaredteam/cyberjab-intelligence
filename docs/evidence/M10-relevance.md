# M10-03 — Профиль клиента + детерминированный relevance-gate

- **Статус:** реализовано в изолированной ветке `m10-03-relevance` от `7f47d76`; `main` и `m9-integration` не тронуты; push, merge и deploy не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-03` (короткий путь, чтобы pnpm/vitest не упирались в MAX_PATH).
- **Ветка:** `m10-03-relevance`, база `7f47d76286b9d3fa1a819b8ab361715d792ded1e` (`docs(M10-02)`).
- **Коммит реализации:** `c868048b19dcbba663c8d681b8483175c7b3d029` (`feat(M10-03): deterministic relevance gate with typed profile fields`).
- **Коммит evidence:** следующий docs-коммит в этой же ветке (HEAD).
- **Источники:** `M10-tickets.md` §M10-03, `M10-hunt-hypotheses-prototype-grill-spec.md` §1 п.3, §3 FR-4, §5.

## 1. Рабочие допущения (зафиксированы, владелец спит)

- **A-5 (принято из брифа):**
  - генерация гипотез только при `outcome=MATCH` → `decision=GENERATE`;
  - `UNKNOWN` → `NEEDS_CONTEXT` без вызова модели; факторы пустые, `evaluate()` не вызывается;
  - `NO_MATCH` → `SKIP` с записью в `governance.audit_events` (идемпотентно по digest);
  - сектор и география остаются нейтральными, инвариант движка «sector alone never matches» не изменён;
  - `technologies`/вендоры маппятся в `org_platforms` детерминированного движка (объединение с `platforms`), сам `engine.py` не изменён.
- **A-6 (принято из брифа):** `website` и `technologies` аддитивны в `ProfileRevision.content` (JSONB, без DDL); `website` валидируется (http/https, реальный hostname, без credentials/пробелов, ≤2048), но в релевантности не участвует и не встречается в `backend/app/modules/relevance`.
- При возражении владельца эти допущения меняются точечно: маппинг технологий и аудит SKIP локализованы в gate/service.

## 2. Изменённые файлы

| Файл | Тип | Что сделано |
| --- | --- | --- |
| `backend/app/modules/customers/models.py` | edit (только валидация content) | `validate_website()`, `ProfileContent` (sector/geo/platforms/technologies/website/siem, `extra="allow"` сохраняет неизвестные ключи и `company`); DDL нет |
| `backend/app/modules/customers/importing.py` | edit (аддитивно) | `validate_profile()` проверяет `website` (`PROFILE_WEBSITE_INVALID`/`PROFILE_FIELD_TYPE`) и `technologies` (list[str]); YAML-импорт и форма используют одну валидацию |
| `backend/app/modules/hunting/relevance_gate.py` | new | `GateFactor`, `RelevanceGateOut`, `gate_relevance()`, `gate_evaluate()`, `decision_for()`, `profile_platforms()`; при `context_complete=False` возвращает `UNKNOWN/NEEDS_CONTEXT` с `factors=[]` без вызова `evaluate()` |
| `backend/app/modules/relevance/service.py` | edit (тонкая обёртка gate; `engine.py` не тронут) | `relevance_input_for_profile()` (маппинг `platforms + technologies`), `gate_report()` (MATCH/UNKNOWN/NO_MATCH → GENERATE/NEEDS_CONTEXT/SKIP + идемпотентный аудит `RELEVANCE_GATE_SKIP` только для SKIP), `recompute_all()` проводит всех клиентов через gate |
| `backend/app/interfaces/analyst_api/schemas.py` | edit (аддитивно) | `ProfileContentRequest.content` валидируется через `ProfileContent` → невалидный website/technologies даёт 422 на входе |
| `backend/tests/test_m10_relevance_gate.py` | new | 25 тестов: pure (technologies влияют, UNKNOWN→NEEDS_CONTEXT, sector alone ≠ MATCH, контракт/детерминизм/socket_guard, `evaluate()` не вызывается, website valid/invalid, изоляция website, 0 упоминаний в relevance) + DB (gate_report для всех клиентов + SKIP-аудит идемпотентен; HTTP PATCH профиля 422/200) |
| `docs/evidence/M10-relevance.md` | new | этот отчёт |

`engine.py`, `0044`, `reassessment_service.py` (v2 reassessment вне списка файлов тикета), `generated.ts`, UI, M9-контракты, M7-B дефолты не изменялись. Vault/LLM/Threadlinqs/QRadar не вызывались.

## 3. Контракт

```text
ProfileContentRequest{content:{sector,geo,platforms,technologies,website,siem,...},
                      expectedRevision}
  -> ProfileContent.model_validate (422 на невалидный website/типы)
  -> ProfileRevision.content (JSONB, без DDL; website и technologies аддитивны)

RelevanceInput (M1 engine, без изменений)
  -> gate_relevance(customerId, data)
       context_complete=False -> UNKNOWN / NEEDS_CONTEXT, factors=[], evaluate() НЕ вызван
       иначе evaluate(data):
         MATCH   -> GENERATE
         UNKNOWN -> NEEDS_CONTEXT
         NO_MATCH -> SKIP
  -> RelevanceGateOut{customerId, outcome, factors[], ruleVersion, decision}

gate_report(session, ...) — точка входа hunt-потока:
  NO_MATCH/SKIP -> governance.audit_events: action=RELEVANCE_GATE_SKIP,
  object_type=relevance_gate, object_id=report_revision_id, payload{outcome,decision,
  ruleVersion,reportRevisionId,gateDigest,factors}; повторный вызов с тем же
  digest не плодит строки; MATCH/UNKNOWN аудит не пишут.
```

- **Детерминизм:** 0 сетевых вызовов и 0 LLM; pure-тест обёрнут в `socket_guard()` и сравнивает два вызова побайтно.
- **Все клиенты:** `recompute_all()` прогоняет каждую пару (организация, отчёт) через `gate_evaluate`; `gate_report()` не имеет allowlist/фича-флага и покрыт тестом для клиентов A/B/C (MATCH/NO_MATCH/UNKNOWN).
- **website:** валиден → сохраняется в ревизии; невалидный → 422/PROFILE_WEBSITE_INVALID; сама `RelevanceInput` не содержит поля website, `relevance_input_for_profile` игнорирует его (одинаковый input/outcome при разных website).

## 4. TDD RED → GREEN

- **RED:** `uv run --directory backend pytest -q tests/test_m10_relevance_gate.py tests/test_relevance_engine.py` → exit **2**,
  `ImportError: cannot import name 'ProfileContent' from 'app.modules.customers.models'` (тесты написаны до кода).
- **GREEN (targeted):** та же команда → exit **0**, `34 passed, 1 warning in 1.86s` (25 новых + 9 существующих `test_relevance_engine.py`).
- **Связанные наборы:** `uv run --directory backend pytest -q tests/test_profile_import.py tests/test_intelligence_api.py tests/test_analysis_workflow.py tests/test_reassessment.py tests/test_m10_log_onboarding.py` → exit **0**, `84 passed, 1 warning in 34.49s`.
- **Контракты:** `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_analyst_contract_has_no_operator_surface.py` → exit **0**, `26 passed, 1 warning in 5.88s`.

### Покрытые RED-сценарии (все зеленые после GREEN)

1. **technologies влияют на решение:** профиль `platforms=["windows"], technologies=["Exchange"]`, отчёт `exchange` exhaustive → `MATCH/GENERATE`; без technologies → `NO_MATCH/SKIP`; регистр/пробелы нормализуются движком.
2. **UNKNOWN не уходит в генерацию:** partial disjoint → `UNKNOWN/NEEDS_CONTEXT != GENERATE`; `context_complete=False` → `UNKNOWN/NEEDS_CONTEXT`, `factors=[]`.
3. **сектор без platform не даёт MATCH:** sector factor `MATCH` при platform `UNKNOWN` → `UNKNOWN/NEEDS_CONTEXT`; exhaustive disjoint → `NO_MATCH/SKIP`; пустые platforms → `UNKNOWN`.
4. **невалидный website отвергается:** 12 невалидных вариантов (пустой, без схемы, `ftp://`, `javascript:`, credentials, пробелы, порт, >2048 и т.д.) → `ValueError`/`ValidationError` в `validate_website`, `ProfileContent`, `ProfileContentRequest`; `validate_profile` возвращает `PROFILE_WEBSITE_INVALID`; HTTP PATCH → 422; technologies-не-список → 422; валидный профиль PATCH → 200 и `website`/`technologies` сохранены в ревизии.
5. **evaluate() не вызывается при `context_complete=False`:** monkeypatch `app.modules.relevance.engine.evaluate` на `AssertionError` — pure gate и `gate_report` возвращают `UNKNOWN/NEEDS_CONTEXT` без вызова.
6. **website не влияет на outcome и 0 вхождений в relevance:** 4 профиля (без website, два разных, база) дают одинаковый `RelevanceInput` и `RelevanceGateOut`; статическая проверка `backend/app/modules/relevance/*.py` на подстроку `website` → 0.

## 5. Гейты и exit codes

| # | Команда | Exit | Наблюдаемый результат |
| --- | --- | --- | --- |
| C1 | `uv run --directory backend pytest -q tests/test_m10_relevance_gate.py tests/test_relevance_engine.py` (RED, до кода) | **2** | `ImportError: cannot import name 'ProfileContent' from 'app.modules.customers.models'` |
| C2 | `uv run --directory backend pytest -q tests/test_m10_relevance_gate.py tests/test_relevance_engine.py` | **0** | `34 passed, 1 warning in 1.86s` |
| C3 | `uv run --directory backend pytest -q tests/test_profile_import.py tests/test_intelligence_api.py tests/test_analysis_workflow.py tests/test_reassessment.py tests/test_m10_log_onboarding.py` | **0** | `84 passed, 1 warning in 34.49s` |
| C4 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `26 passed, 1 warning in 5.88s` |
| C5 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` (тот же коммит, worktree `wt-m10-03`) | **0** | prepare head `0044`; SQL-пробы 0027–0044 PASS (`ALL 0044 HUNT HYPOTHESIS CHECKS PASSED`); **1025 passed, 1 warning in 527.98s** (baseline 1000 на `7f47d76` + 25 новых); vitest `15 files / 69 tests passed`; Playwright `7 passed (1.2m)`; `All requested test suites passed.` |
| C6 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C7 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 163 source files` |
| C8 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C9 | `uv run --directory backend python export_openapi.py` + `git diff --ignore-cr-at-eol --exit-code -- contracts/analyst/openapi.json` | **0** (diff exit **0**) | OpenAPI без содержательных изменений (аддитивно; DTO-форма не менялась, валидатор добавлен в существующую модель) |
| C10 | `rg -n 'website' backend/app/modules/relevance` | **1** (ожидаемо 0 совпадений) | пустой вывод |
| C11 | `git diff --exit-code 7f47d76 -- backend/app/modules/relevance/engine.py backend/alembic/versions/0044_m10_hunt_hypotheses.py` | **0** | пустой diff: `engine.py` и `0044` не тронуты |
| C12 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json backend/app/modules/hunting/relevance_gate.py backend/app/modules/customers/models.py backend/app/modules/customers/importing.py backend/app/modules/relevance/service.py backend/app/interfaces/analyst_api/schemas.py backend/tests/test_m10_relevance_gate.py docs/evidence/M10-relevance.md` (`DENYLIST_TERMS` = 1 синтетический термин) | **0** | `DENYLIST PASS: 0 hits; 1 term(s) across 8 text file(s).` |

### Подготовка worktree для полного гейта

Свежий worktree не содержал `apps/analyst-web/node_modules`, поэтому перед C5 выполнен
`pnpm install --frozen-lockfile --filter @cyberjab/analyst-web...` → exit **0** (174 пакета, lockfile up to date). Код/ lockfile не изменялись.

## 6. Что остаётся непроверенным / вне scope

- **M2 v2 reassessment** (`backend/app/modules/relevance/reassessment_service.py:_evaluate`) не входил в список файлов тикета и не менялся: он по-прежнему передаёт в движок только `content["platforms"]` без `technologies`. Если владелец захочет, чтобы «технологии влияли на решение» и в v2 reassessment, это отдельный минимальный диф (1 строка через `profile_platforms`/`relevance_input_for_profile`).
- Remote CI (GitHub Actions) не запускался: push не выполнялся; локальный C5 зелёный на том же коммите.
- `main` и `m9-integration` не изменялись; merge/push/deploy — отдельным письменным GO владельца.
- Vault, облачная LLM, Threadlinqs MCP и QRadar API не вызывались (0 сетевых вызовов в gate; pure-тест под `socket_guard`).
- `apps/analyst-web/src/api/generated.ts` не менялся (OpenAPI аддитивен, UI — M10-07).

## 7. Воспроизведение

```powershell
$wt = "C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-03"
Set-Location $wt
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
$env:TEST_DATABASE_URL = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
uv run --directory backend pytest -q tests/test_m10_relevance_gate.py tests/test_relevance_engine.py
uv run --directory backend ruff check . ; uv run --directory backend mypy app ; uv run --directory backend lint-imports
rg -n 'website' backend/app/modules/relevance
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```
