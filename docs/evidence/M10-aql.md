# M10-05 — Sigma→AQL: детерминированный транспилятор + static-check

- **Ветка:** `m10-05-aql` от `3577007` (`docs(M10-04)`); `main` (`c16fe47`) и `m9-integration` (`4772030`) не тронуты; push, merge, deploy не выполнялись; живые Vault/LLM/Threadlinqs/QRadar не вызывались.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-05`.
- **Коммит реализации:** `237f1ca3637713abba8a91c08fd2ecb13c916f01` (`feat(M10-05): deterministic Sigma-to-AQL draft transpiler with inventory static-check`).
- **Коммит evidence:** docs-коммит поверх реализации (HEAD ветки).
- **Вход:** `M10-tickets.md` §M10-05; `M10-hunt-hypotheses-prototype-grill-spec.md` §1 п.8-9, §3 FR-9, §5.

## 1. Решения реализации

- **Контракт выхода:** существующий `HuntAqlDraft{query, mapping[{sigmaField, qradarField, source}], staticCheck: "PASS"|"FAIL", note}` из `contracts.py` без изменений; `source ∈ DETERMINISTIC|LLM_PROPOSED`. `contracts.py`, `cloud_model_adapter.py`, `0044`, `engine.py`, `vault_writer.py`, `agents/*` не изменялись.
- **Известные маппинги:** read-only `KNOWN_SIGMA_TO_QRADAR_MAPPINGS` (`MappingProxyType`, 40 алиасов) в `backend/app/integrations/mcp_source/config.py`; ключи сравниваются case-insensitive, значения — канонические QRadar-имена, которые затем проверяются по инвентарю клиента. Известный маппинг никогда не уходит в LLM.
- **Детерминированный транспилятор (`sigma_aql.py`):**
  - Sigma YAML парсится bounded-парсером `app.core.parsing.load_bounded_yaml` (лимиты размера/глубины/узлов, без алиасов и дублей ключей); принимается также уже разобранный `Mapping`.
  - Известные конструкции: `selection`-блоки «поле: значение/список», модификаторы `equals` (по умолчанию), `contains`, `startswith`, `endswith`, `all`; условия `and/or/not`, скобки, `1 of ...`, `all of ...`, `... of them`, `... of prefix*`. Порядок полей и значений нормализуется (сортировка), поэтому один и тот же вход даёт один и тот же `query`/`mapping` и один и тот же `aql_draft_digest` (sha256 канонического JSON).
  - Рендер AQL: `SELECT * FROM events WHERE ...`; равенство `=`, список `IN (...)`, `!=`, строковые `LIKE` для `contains/startswith/endswith`; строковые литералы экранируются удвоением `'`.
  - Неподдерживаемые конструкции (неизвестный модификатор, `keywords`-список, `timeframe`, агрегация в condition, комбинация двух операторов, битый YAML, Splunk pipeline `|`) не угадываются: возвращается детерминированный `FAIL`-черновик с `query="SELECT * FROM events"`, `mapping=[]` и причиной в `note`.
  - Splunk-подмножество: простые `key=value`, `key="value"`, `key!=value`, `AND/OR/NOT`, скобки, `*`-wildcard → `LIKE`; `index=...` считается метаданным и не попадает в AQL; `|`-команды → `FAIL`-черновик.
  - `PASS` требует, чтобы каждое поле в `query` было точным элементом closed schema, построенной из `HuntLogStructureOut` (`closed_schema`); неизвестное поле → `FAIL` + `unknownFields`.
- **Static-check (`aql_static_check.py`):** чистый парсер одного read-only запроса `SELECT * FROM events WHERE ...` по закрытой грамматике (сравнения с литералом, `LIKE/ILIKE/IMATCHES`, `IN/NOT IN`, `BETWEEN`, `IS [NOT] NULL`, булевы связки и скобки). Отклоняет другие таблицы/колонки, несколько statement'ов, `--`/`/* */`, функции, подзапросы, неизвестные поля. Никаких импортов сети/сокетов/процессов и никакого исполнения запроса.
- **LLM только для неоднозначных маппингов:** если поле не найдено ни в known-таблице, ни в инвентаре (точное или case-insensitive совпадение), и передан `model` + `MappingContext`, строится `CloudHypothesisRequest` ровно из 4 allowlisted-полей (`organizationName`, `logSourceTypes`, `fieldNames` из одобренного инвентаря, `techniqueId`) через `build_mapping_request` + `assert_outbound_safe`; повторно проверяется, что ключи совпадают с `CLOUD_REQUEST_KEYS`. В payload не попадают Sigma/Splunk-текст, значения полей, имя неоднозначного Sigma-поля, raw-логи. Ответ модели используется только для выбора имени из closed schema (поиск целого токена, case-insensitive); если модель не назвала одобренное поле, упала или контекста/модели нет — детерминированный fallback: `qradarField=sigmaField`, `source=DETERMINISTIC`, `staticCheck=FAIL` (если поля нет в инвентаре). Текст ответа модели не попадает ни в `query`, ни в `note`.
- **Объяснение маппинга:** `note` содержит `Static check: PASS/FAIL ...`, причину отказа/unsupported, строку «No query was executed; this is a draft for analyst review only.» и по каждой строке `mapping`: `sigmaField -> qradarField (SOURCE: причина)` — known mapping / exact inventory field / case-insensitive inventory field / LLM proposal accepted from allowlisted metadata request / deterministic fallback; unresolved ambiguous mapping.

## 2. Изменённые файлы

| Файл | Тип | Назначение |
| --- | --- | --- |
| `backend/app/modules/hunting/aql_static_check.py` | new | `ClosedField`, `ClosedFieldSchema`, `AqlStaticCheckResult`, `closed_schema`, `static_check_aql`; закрытая грамматика AQL, извлечение и проверка полей без исполнения |
| `backend/app/modules/hunting/sigma_aql.py` | new | `MappingContext`, `build_mapping_request`, `aql_draft_digest`, `parse_sigma_rule`, `transpile_sigma_to_aql`, `transpile_splunk_to_aql`; known-маппинги, детерминированный рендер, LLM_PROPOSED только для неоднозначных полей, детерминированный fallback |
| `backend/app/integrations/mcp_source/config.py` | edit (read-only список) | `KNOWN_SIGMA_TO_QRADAR_MAPPINGS` (40 алиасов, `MappingProxyType`) + экспорт в `__all__` |
| `backend/tests/test_m10_sigma_aql.py` | new | 48 тестов: RED-сценарии, static-check, детерминизм/digest, LLM allowlist/egress, socket_guard, AST-проверка отсутствия сети/исполнения, Splunk-подмножество, fixtures |
| `fixtures/hunt/sigma_samples.json` | new | STRUCTURE only: 4 примера (Sigma/Splunk-фрагменты + инвентарь поля/типы), без значений логов, хостов, пользователей, адресов и текста отчётов |
| `docs/evidence/M10-aql.md` | new | этот файл |

## 3. TDD RED → GREEN

- **RED:** `uv run --directory backend pytest -q tests/test_m10_sigma_aql.py` → exit **2** (collection error): `ImportError: cannot import name 'KNOWN_SIGMA_TO_QRADAR_MAPPINGS' from 'app.integrations.mcp_source.config'` — тесты и fixtures написаны до реализации.
- **GREEN (targeted):** `uv run --directory backend pytest -q tests/test_m10_sigma_aql.py` → exit **0**, `48 passed, 1 warning in 0.42s`.
- **Связанный subset:** `tests/test_m10_sigma_aql.py tests/test_m10_hunt_card.py tests/test_m8d_cloud_model_adapter.py tests/test_m9_egress.py` → exit **0**, `146 passed, 8 skipped` (DB-тесты пропущены без env в этом вызове; полный прогон с БД — C3 ниже).
- **REFACTOR:** нормализованы сортировки полей/значений (детерминированный query), вынесены общие `_render_term`/`_compose_note`; исполнение запроса не добавлялось.

### Покрытые RED-сценарии (в тестах)

1. **Поле не из инвентаря не даёт PASS:** `test_static_check_passes_only_when_all_query_fields_are_in_inventory`, `test_known_mapping_missing_from_inventory_fails_static_check`, `test_field_absent_from_inventory_never_passes` — `FAIL`, `unknownFields` содержит поле; exact membership (неверный регистр → FAIL).
2. **Неоднозначный маппинг не уходит в LLM без allowlist-фильтра:** `test_ambiguous_mapping_uses_llm_with_only_four_allowlisted_fields` — захваченный body имеет ровно 4 ключа `CLOUD_REQUEST_KEYS`, `fieldNames` = только поля инвентаря; Sigma-имя, title и значение-канарейка отсутствуют в отправленном тексте; `detect_forbidden(sent) == {}`; `source=LLM_PROPOSED`. `test_known_mappings_never_call_llm_even_when_model_is_injected` — `attempts == 0`.
3. **Транспилятор не открывает сокет/не звонит в QRadar:** все pure-тесты обёрнуты в `socket_guard()`; `test_transpiler_modules_have_no_network_or_query_execution_paths` — AST-проверка новых модулей: нет импортов `socket/requests/httpx/urllib/subprocess/http/aiohttp/os` и вызовов `execute/exec/eval/system/popen/run_query/fetch`; `test_hunting_sources_match_no_qradar_request_or_exec_pattern` — regex-проверка всех `hunting/*.py` → 0 совпадений.
4. **AQL не исполняется:** в `sigma_aql.py`/`aql_static_check.py` нет функции исполнения и сетевых путей; результат — только `HuntAqlDraft`; тесты проверяют отсутствие атрибутов с `execute`/`run_query`.
5. **LLM_PROPOSED только при валидном одобренном поле:** `test_llm_proposal_outside_inventory_falls_back_deterministically_to_fail`, `test_ambiguous_mapping_without_model_or_context_fails_closed`, `test_llm_transport_failure_falls_back_deterministically`, `test_llm_response_text_cannot_inject_aql_syntax` (ответ модели не попадает в query/note).
6. **Воспроизводимость:** `test_mapping_values_sorted_and_digest_reproducible` — разный порядок полей/значений и `title` дают равные `HuntAqlDraft` и одинаковый `aql_draft_digest` (64 hex).
7. **Unsupported-конструкции:** параметризованный тест на 7 случаев → `FAIL`-черновик без угадывания; битый YAML не роняет транспилятор (возвращает `FAIL`), `parse_sigma_rule` бросает `UnsupportedSigmaConstruct`.

## 4. Гейты и exit codes

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| C1 | `uv run --directory backend pytest -q tests/test_m10_sigma_aql.py` (RED) | **2** | `ImportError: cannot import name 'KNOWN_SIGMA_TO_QRADAR_MAPPINGS'` |
| C2 | `uv run --directory backend pytest -q tests/test_m10_sigma_aql.py` (GREEN) | **0** | `48 passed, 1 warning in 0.42s` |
| C3 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **0** | prepare head `0044`; SQL-пробы 0027–0044 PASS (`ALL 0044 HUNT HYPOTHESIS CHECKS PASSED`); **1104 passed, 1 warning in 525.73s** (baseline 1056 на `3577007` + 48 новых); vitest `15 files / 69 tests passed`; Playwright `7 passed (1.2m)`; `All requested test suites passed.` |
| C4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 167 source files` |
| C6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C7 | `uv run --directory backend python export_openapi.py` + `git diff --ignore-cr-at-eol --exit-code -- contracts/analyst/openapi.json contracts/operator/openapi.json` | **0** / diff **0** | OpenAPI без семантических изменений (рабочая копия восстановлена после генерации CRLF) |
| C8 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** | generated.ts не изменён (UI вне scope) |
| C9 | `DENYLIST_TERMS=<3 синтетических термина> node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json backend/app/modules/hunting/sigma_aql.py backend/app/modules/hunting/aql_static_check.py backend/app/integrations/mcp_source/config.py backend/tests/test_m10_sigma_aql.py fixtures/hunt/sigma_samples.json` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 6 text file(s).` Реальный denylist-набор в worktree отсутствует, поэтому использованы 3 синтетических тестовых термина (как в M10-04) |
| C10 | `rg -n -i 'qradar.*(post|execute|fetch)\|requests\.(post\|get)' backend/app/modules/hunting` | **1** (совпадений 0) | пустой вывод; 0 совпадений |
| C11 | `git diff --exit-code 3577007 -- backend/app/integrations/model_port/cloud_model_adapter.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/modules/relevance/engine.py backend/app/integrations/vault_writer.py backend/app/modules/agents` | **0** | запретные файлы не изменены |
| C12 | `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` и `git status --short` перед коммитом | **0** | изменены только файлы M10-05 + evidence |

### Egress / LLM (M10-05)

- Вызов с неоднозначным полем `NewProcessName`, инвентарь `["Image", "ProcessName"]`, Sigma-значение `CANARY-7f3a`: `spy.attempts == 1`; body = `{"organizationName":"Client A","logSourceTypes":["windows_sysmon"],"fieldNames":["Image","ProcessName"],"techniqueId":"T1059.001"}` — ровно 4 allowlisted-ключа; `set(body) - set(CLOUD_REQUEST_KEYS) == set()`; `detect_forbidden(spy.sent_text()) == {}`; `"CANARY-7f3a"`, `"NewProcessName"`, `"Ambiguous field"` отсутствуют в отправленном тексте; `socket_guard()` — 0 сокетов.
- Ответ модели `EvilUnlistedField` отвергнут: `source=DETERMINISTIC`, `staticCheck=FAIL`, `EvilUnlistedField` отсутствует в query/note.
- Ответ `ProcessName' OR 1=1 -- DROP TABLE events` даёт ровно `SELECT * FROM events WHERE ProcessName LIKE '%value%'` и `PASS`.

## 5. Допущения, границы и что осталось непроверенным

- **Облачная LLM не видит имя неоднозначного Sigma-поля** (иначе это было бы пятое поле вне allowlist): модель получает только 4 разрешённых поля и может предложить лишь имя из одобренного инвентаря; код принимает предложение только как имя поля closed schema. Это осознанное ограничение data policy (A-3/A-4), зафиксировано в docstring и тестах.
- **Known-таблица** — 40 распространённых Sigma/Splunk-алиасов; расширение — только через read-only `KNOWN_SIGMA_TO_QRADAR_MAPPINGS`. Поля вне таблицы, но точно/без учёта регистра присутствующие в инвентаре, маппятся детерминированно на инвентарное имя.
- **Формат AQL** не проверялся исполнением на живом QRadar (API/исполнение запрещены); static-check проверяет закрытую грамматику и поля инвентаря, но не семантику конкретной версии QRadar.
- **Splunk** поддержан только для простого подмножества `key=value`/`AND/OR/NOT`/скобки/`*`; `|`-конвейер → `FAIL`-черновик.
- **Интеграция в `generate_hunt_card` не менялась:** `build_minimal_aql_draft` в `hunt_card_generator.py` (вне списка файлов M10-05) остаётся placeholder M10-04 с `staticCheck="FAIL"`; `sigma_aql`/`aql_static_check` — самостоятельные модули контракта для последующего подключения (M10-08/интеграция).
- **Remote CI не запускался** (push не выполнялся); C3 подтверждён локально на `237f1ca`.
- Живые Vault/LLM/Threadlinqs/QRadar не вызывались; использованы stub/`LLMSpy` и `socket_guard()`.
