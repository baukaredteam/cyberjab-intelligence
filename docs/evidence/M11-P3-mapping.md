# M11 P3-04 (M-5) — решение по LLM-маппингу полей в HTTP: вариант (b)

- **Тикет:** P3-04 — M-5: LLM-маппинг полей в HTTP.
- **Решение Engineer (2026-12-23):** **(b) — LLM-маппинг полей в HTTP-пути генерации явно отключён.** Действуют детерминированный `DETERMINISTIC`-fallback и `FAIL` на неоднозначных полях; в HTTP `LLM_PROPOSED` невозможен; 0 новых ключей в облачном запросе; 0 новых сетевых сокетов.
- **Рекомендация Architect:** (b) (дефолт в `M11-tickets.md §2 P3-04`). Вариант (a) не выбран: он расширяет поверхность облачного вызова (второй тип запроса — mapping — с тем же 4-полевым конвертом) и требует отдельного письменного GO владельца по OQ-09(a)/OQ-11; в P-3 такого GO нет.
- **База / ветка:** `m11-base-prep @ 0c60003e724ea3727eeeb31731e2eaa63b28e298`, ветка `m11-p3-m10-mediums`.

## Что изменено

| Файл | Изменение |
| --- | --- |
| `backend/app/modules/hunting/hunt_card_generator.py` | `LLM_MAPPING_ENABLED_IN_HTTP: Final[bool] = False`; `build_transpiled_aql_draft(..., allow_llm_mapping: bool = LLM_MAPPING_ENABLED_IN_HTTP)` — при `allow_llm_mapping=True` при закреплённом `False` бросает `CardRefused`; вызовы `transpile_sigma_to_aql` / `transpile_splunk_to_aql` идут с явными `model=None, context=None`; `generate_hunt_card(..., allow_llm_mapping: bool = LLM_MAPPING_ENABLED_IN_HTTP)` пробрасывает флаг. |
| `backend/app/modules/hunting/generation_service.py` | Явный комментарий-политика в HTTP-пути: `MappingContext`/mapping-модель не создаются; вложения маппятся только детерминированно. |
| `backend/tests/test_m10_sigma_aql.py` | +2 теста: `test_http_mapping_path_is_explicitly_deterministic_only`, `test_http_card_generation_never_asks_a_model_to_map_ambiguous_fields`. |
| `backend/tests/test_m10_demo.py` | +1 HTTP/DB тест: `test_http_ambiguous_mapping_uses_no_llm_and_returns_422`. |
| `docs/evidence/M11-P3-mapping.md` | этот файл. |

`cloud_model_adapter.py` (поля `CLOUD_REQUEST_KEYS`, `PROMPT_TEMPLATE`, `OUTBOUND_*`), `vault_writer.py`, контракты `HuntAqlDraft`/`HuntFieldMapping` и `0044` **не изменялись**. Новых сетевых вызовов нет.

## Поведение в HTTP (закреплено тестами)

1. Прикреплённый к отчёту Sigma/Splunk с неоднозначным полем (например, `NewProcessName`, отсутствующим в закрытой схеме инвентаря):
   - `build_transpiled_aql_draft(...)` (дефолт HTTP) → `staticCheck="FAIL"`, `mapping=[HuntFieldMapping(sigmaField="NewProcessName", qradarField="NewProcessName", source="DETERMINISTIC")]`, в `note` — `deterministic fallback; unresolved ambiguous mapping` и `No query was executed`;
   - `allow_llm_mapping=True` → `CardRefused` (fail-closed; `LLM_MAPPING_ENABLED_IN_HTTP is False`);
   - `generate_hunt_card(..., require_passing_aql=True)` (HTTP-путь `generation_service.generate_hunt_hypothesis`) → `CardRefused` **до** вызова модели: `spy.attempts == 0`, `spy.resolves == 0`;
   - `POST /api/analyst/v1/customers/{customer_id}/hunting/hypotheses/generate` → **HTTP 422**, в `hunting.hunt_hypotheses` 0 строк;
   - `generate_hunt_card(...)` без `require_passing_aql` (внутренний M10-usecase) сохраняет исторический FAIL-драфт в карточке, но mapping остаётся `DETERMINISTIC`, модель вызывается ровно один раз (только гипотеза, тело — ровно `CLOUD_REQUEST_KEYS`, `detect_forbidden == {}`, `socket_guard()` без сокетов, `NewProcessName` не уходит в облако).
2. Валидные детерминированные правила (`CommandLine|contains`, `Image|endswith`, известные алиасы `KNOWN_SIGMA_TO_QRADAR_MAPPINGS`) → `PASS`, `source="DETERMINISTIC"`, как раньше.
3. В in-contour API `transpile_sigma_to_aql(..., context=MappingContext(...), model=...)` остаётся доступным для тестов/будущего варианта (a), но **не достижим из HTTP-пути**: `generation_service`/`hunt_card_generator` не создают `MappingContext` и не передают модель в транспайлер.

## Вариант (a), если владелец даст отдельный GO

Понадобится: (1) отдельный письменный GO по OQ-09(a)/OQ-11; (2) HTTP-путь передаёт ровно существующий 4-полевой `build_mapping_request` (`organizationName`, `logSourceTypes`, `fieldNames`, `techniqueId`) с per-call `vault://` ключом аналитика; (3) тест egress-spy: тело каждого mapping-запроса == `CLOUD_REQUEST_KEYS`, `detect_forbidden == {}`, тело отчёта/значения Sigma не уходят; (4) переключатель `LLM_MAPPING_ENABLED_IN_HTTP` меняется только вместе с этим GO. В P-3 не реализуется.

## TDD RED → GREEN и exit codes

- **RED:** `uv run --directory backend pytest -q tests/test_m10_sigma_aql.py -k "mapping_path or never_asks"` → exit **1**, `1 failed, 1 passed, 52 deselected` — `build_transpiled_aql_draft() got an unexpected keyword argument 'allow_llm_mapping'` (явный флаг/путь отсутствовал).
- **GREEN:** `uv run --directory backend pytest -q tests/test_m10_sigma_aql.py tests/test_m10_demo.py` → exit **0**, `66 passed, 1 warning in 5.06s`.
- **Exec-grep:** `rg -n -i 'qradar.*(post|execute|fetch)' backend/app/modules/hunting` → exit **1** (0 совпадений).
- **Socket-guard:** все новые тесты выполняются внутри `socket_guard()`; HTTP-тест — с `spy.attempts == 0`, `spy.resolves == 0`, `status_code == 422`.
