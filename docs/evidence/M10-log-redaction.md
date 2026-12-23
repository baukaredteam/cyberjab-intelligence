# M10-02 — Онбординг логов QRadar под хант: EVENT NAME + редакция + подтверждение

- **Статус:** реализовано и закоммичено в изолированной ветке. `main` и `m9-integration` не тронуты;
  push, merge и deploy не выполнялись. Живых вызовов Vault, LLM-провайдера, Threadlinqs и QRadar не было.
- **Worktree:** `C:\Users\b.tole\.openmausbot\task-workspaces\bfb7074c-20cb-4619-ae4a-3680e5518017\d0ad3f3e-062b-438a-93ad-59772f9fe04c\cyberjab-m10-02\cyberjab-m10-02-onboarding`
- **Ветка:** `m10-02-onboarding`, база `97c443b0eda84bcead5699746ef90d815c11b25c` (`docs(M10-01)` поверх `0044`).
- **Коммит реализации:** `22e8856ed89d86d059b9a183bd43e8305dc82142`
  (`feat(M10-02): hunt log onboarding with EVENT NAME groups and structure-only port`).
- **Спецификация:** `M10-tickets.md` §M10-02, `M10-hunt-hypotheses-prototype-grill-spec.md` §1 п.11–12, §2 п.2.

## 1. Изменённые файлы

| Файл | Что |
| --- | --- |
| `backend/app/modules/hunting/log_onboarding.py` | new — тонкая обёртка над M7-B: hunt-профиль редакции, группировщик EVENT NAME, structure-only DTO и port payload, подтверждение редакции, preview по всем атрибутам, статус из audit |
| `backend/app/modules/customers/field_onboarding.py` | edit — только `RedactionProfile` + `HUNT_ONBOARDING_PROFILE`/`LEGACY_ONBOARDING_PROFILE`, флаги `mask_domains`/`mask_uuids` (по умолчанию `False`) и параметр `profile` у `store_upload` (по умолчанию legacy). Дефолты M7-B не изменены |
| `backend/app/interfaces/analyst_api/onboarding_routes.py` | edit — 7 аддитивных маршрутов `/customers/{customer_id}/hunting/log-onboarding/...` |
| `backend/tests/test_m10_log_onboarding.py` | new — 16 тестов: pure-контракт + БД + HTTP |
| `contracts/analyst/openapi.json` | edit — регенерация `export_openapi.py`, семантически аддитивная (только новые пути/схемы) |
| `docs/evidence/M10-log-redaction.md` | new — этот файл |

`0044`, `M9`-контракты, `generated.ts`, UI и домены следующих тикетов (relevance/card/review) не менялись.

## 2. Что реализовано

### Контур данных

```text
UploadIn{filename,contentType,contentBase64} + logSourceType
  → POST .../hunting/log-onboarding/uploads
  → hunt-профиль: redact_text(mask_ips, mask_usernames, mask_domains, mask_uuids; секреты всегда)
  → onboarding.uploaded_files.payload (маскировано AT REST) + audit HUNT_LOG_UPLOADED
  → HuntLogStructureOut{uploadId,threadId,customerId,logSourceType,sourceCategory,product,
                        detectedFormat,eventNames[],fields[{name,type,examples:["***"],pii}],
                        sourceDigest,redactionConfirmed:false,status:"PROPOSED"}
```

- **EVENT NAME-группировка:** `group_event_names()` понимает ключи `eventName`, `event_name`, `EVENT NAME`,
  `qidname` (нормализация регистра/разделителей), возвращает отсортированный уникальный `eventNames[]`.
- **DTO только структура:** `HuntFieldOut` — frozen-модель с валидатором `examples == ["***"]`; сырые
  IP/домен/UUID/username/значения в DTO не представимы. `HuntSuggestionOut` — такой же инвариант на `fields`.
- **Человеческое подтверждение редакции:** `POST .../uploads/{upload_id}/redaction-confirmations`
  с `RedactionConfirmIn{reviewerId, expectedSourceDigest, rationale?}`: требуется роль `REVIEWER`
  (иначе 403), `reviewerId` обязателен (без него 422) и должен совпадать с вызывающим (иначе 403),
  digest связывает подтверждение с конкретной редакцией (несовпадение → 409), повтор → 409.
  Audit `HUNT_LOG_REDACTION_CONFIRMED` без сырых значений.
- **Structure-only port:** `POST .../uploads/{upload_id}/proposals` до подтверждения → 403
  (`RedactionNotConfirmed`), порт не вызывается. После подтверждения в `FieldSuggestionPort.propose()`
  уходит компактный JSON структуры (`sourceCategory`, `product`, `logSourceType`, `eventNames`,
  `fields[{name,type,examples:["***"],pii}]`), не текст лога; ответ порта санитизируется
  (все `examples` принудительно `["***"]`, `pii` усиливается для IP/PII-имён, scope/product — из hunt-структуры).
- **Подтверждение полей и ревизия инвентаря:** `POST .../suggestions/{suggestion_id}/decisions`
  делегирует M7-B `decide_suggestion` (REVIEWER, CAS `expectedRevisionId`, self-review запрещён,
  author ≠ reviewer). Accept добавляет `customers.inventory_revisions` + `m6.environment_declarations`
  + `revision_approvals`; ревизия append-only (триггер `forbid_mutation` проверен тестом UPDATE/DELETE).
- **Статус не заморожен:** `HuntSuggestionOut.status` и `HuntLogStructureOut.status` вычисляются из
  append-only audit-решения (`PROPOSED` → `ACCEPTED`/`REJECTED`); после accept API отдаёт `ACCEPTED`.
- **Preview:** `GET .../suggestions/{suggestion_id}/preview` сравнивает `type`, `examples`, `aliases`, `pii`
  с предыдущей принятой hunt-структурой того же scope и с инвентарём; для каждого поля
  `HuntPreviewEntry{field,op,before,after,changes[]}`; `compare_hunt_fields()` — чистая функция.
- **Мультитенантность:** загрузки hunt живут в треде `hunt:<logSourceType>`; чужой tenant получает 404
  на structure/confirm/propose (RLS + definer-проекции M7-B без изменений).

### Аддитивные HTTP-маршруты (prefix `/api/analyst/v1`)

| Метод | Путь | Ответ |
| --- | --- | --- |
| POST | `/customers/{customer_id}/hunting/log-onboarding/uploads` | 201 `HuntLogStructureOut` |
| GET | `/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/structure` | 200 `HuntLogStructureOut` |
| POST | `/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/redaction-confirmations` | 200 `HuntLogStructureOut` |
| POST | `/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/proposals` | 201 `HuntSuggestionOut` |
| GET | `/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}` | 200 `HuntSuggestionOut` |
| GET | `/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}/preview` | 200 `HuntSuggestionPreviewOut` |
| POST | `/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}/decisions` | 200 `OnboardingDecisionOut` |

## 3. TDD RED → GREEN

- **RED:** `uv run pytest -q tests/test_m10_log_onboarding.py` (тест написан до модуля) → exit **2**,
  `ImportError: cannot import name 'log_onboarding' from 'app.modules.hunting'` (ошибка коллекции).
- **GREEN:** `uv run pytest -q tests/test_m10_log_onboarding.py` → exit **0**, `16 passed, 1 warning in 3.69s`.
- Целевой гейт: `uv run pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` → exit **0**,
  `60 passed, 1 warning in 4.70s` (16 новых + 44 M7-B без падений).

### Покрытые RED-кейсы (все GREEN)

1. Загрузка с EVENT NAME-группировкой и IP/username/доменом/UUID в логе → `eventNames == ["Password Reset", "User Login"]`,
   все `fields[].examples == ["***"]`, PII-флаги; в `uploaded_files.payload` нет ни одного сырого canary, есть `***`.
2. Подтверждение без reviewer: DTO без `reviewerId` → `ValidationError` (HTTP 422); steward без роли `REVIEWER` → 403;
   чужой `reviewerId` → 403; до подтверждения `propose_hunt_fields` → `RedactionNotConfirmed` (HTTP 403), `port.calls == []`.
3. Сырые IP/домен/UUID в `FieldSuggestionOut.examples`: порт-шпион намеренно возвращает сырые примеры — после
   санитизации `get_suggestion()` (M7-B DTO) и `HuntSuggestionOut` отдают только `["***"]`; сырых canary нет
   в DTO, `field_suggestions.suggestion::text` и `governance.audit_events.payload::text`.
4. В `FieldSuggestionPort.propose()` уходит JSON структуры (ключи `sourceCategory/product/logSourceType/eventNames/fields`,
   `fields[].examples == ["***"]`, длина < 4000), а не 4000 символов сырого текста; повторный вызов порт не дёргает.
5. Preview: первая заявка → все поля `added`; вторая заявка с изменёнными `type/aliases/pii` → `action` имеет
   `op="changed"`, `changes == ["type","aliases","pii"]`, `before/after` полные; `eventName` → `["aliases"]`;
   `srcip` → `unchanged`; чистая `compare_hunt_fields` покрывает и `examples`.
6. Approve: self/без роли/чужой reviewerId → 403; корректный REVIEWER → `ACCEPTED`, inventory + declaration revision;
   `get_hunt_suggestion().status == "ACCEPTED"`, `get_hunt_structure().status == "ACCEPTED"`; повторное решение → 409;
   UPDATE/DELETE `customers.inventory_revisions` как migrator → `DBAPIError` (append-only).
7. HTTP-сценарий (dev identity): upload 201 → confirm без reviewerId 422 → confirm не-REVIEWER 403 → propose до
   подтверждения 403 и порт не вызван → confirm 200 → propose 201 → preview 200 → decision 200 ACCEPTED →
   GET suggestion/structure отдают `ACCEPTED`, в ответах нет ни одного сырого canary.
8. `HuntFieldOut(examples=[<raw>])` → `ValidationError`; M7-B дефолты (`SuggestionRequest()`, `LEGACY_ONBOARDING_PROFILE`,
   `redact_text` без флагов) не изменились.

## 4. Команды и exit codes

| # | Команда | Exit | Ключевой вывод |
| --- | --- | --- | --- |
| C1 | `uv run --directory backend pytest -q tests/test_m10_log_onboarding.py` (RED, до кода) | **2** | `ImportError: cannot import name 'log_onboarding' from 'app.modules.hunting'` |
| C2 | `uv run --directory backend pytest -q tests/test_m10_log_onboarding.py` | **0** | `16 passed, 1 warning in 3.69s` |
| C3 | `uv run --directory backend pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` | **0** | `60 passed, 1 warning in 4.70s` |
| C4 | `uv run --directory backend pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m7d_contract.py tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m8e_contract.py tests/test_m7d_hardening.py` | **0** | `109 passed, 1 warning in 10.32s` |
| C5 | `uv run --directory backend python export_openapi.py` | **0** | `wrote contracts/analyst/openapi.json`; семантическая сверка: `paths_added=7`, `paths_removed=[]`, `paths_changed=[]`, `schemas_added=7`, `schemas_removed=[]`, `schemas_changed=[]`, `other_changed=[]` |
| C6 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C7 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 162 source files` |
| C8 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C9 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` (короткий same-commit worktree, см. §5) | **0** | prepare head `0044`; SQL-пробы 0027–0044 PASS (`ALL 0044 HUNT HYPOTHESIS CHECKS PASSED`); **1000 passed, 1 warning in 520.05s** (baseline 984 + 16 новых); vitest `15 files / 69 tests passed`; Playwright `7 passed (1.3m)`; `All requested test suites passed.` |
| C10 | `git diff --exit-code HEAD~1 -- apps/analyst-web/src/api/generated.ts backend/alembic/versions/0044_m10_hunt_hypotheses.py` | **0** | пустой diff (не изменялись) |
| C11 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json backend/app/modules/hunting/log_onboarding.py docs/evidence/M10-log-redaction.md` (3 локальных синтетических термина через `DENYLIST_TERMS`) | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across ...` |
| C12 | `rg -n 'SYNTHETIC_RAW_[A-Z]+|([0-9]{1,3}\.){3}[0-9]{1,3}' docs/evidence/M10-log-redaction.md` | **1** (совпадений 0) | пустой вывод: в evidence нет ни canary-маркера, ни IPv4-подобной строки |

### Grep-проверка canary в тестах и коде

- Сырые canary-значения заданы только в `backend/tests/test_m10_log_onboarding.py` (IP, username, домен, UUID);
  тесты проверяют их отсутствие в `HuntLogStructureOut`, `HuntSuggestionOut`, `FieldSuggestionOut`,
  port payload, `onboarding.uploaded_files.payload`, `onboarding.field_suggestions.suggestion::text` и
  `governance.audit_events.payload::text`.
- В `docs/evidence/M10-log-redaction.md` сырых значений нет (C12 → 0 совпадений).

## 5. Окружение полного гейта

Полный `scripts/test.ps1 -DbTests -E2E` запускался на том же коммите `22e8856` в отдельном
detached-worktree по короткому пути `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-02`
(тот же SHA, `git rev-parse HEAD` = `22e8856ed89d86d059b9a183bd43e8305dc82142`). Причина: в длинном
пути основного worktree pnpm ставит junction в `node_modules/.pnpm`, и vitest 5.1.2 падает на старте
(`ERR_PACKAGE_IMPORT_NOT_DEFINED`) из-за превышения Windows MAX_PATH — к коду отношения не имеет.
В основном worktree прогнаны C1–C4, C6–C8; БД-тесты идут против того же disposable `cyberjab_test` на head `0044`.

## 6. Что не проверялось

- Remote CI (GitHub Actions) не запускался: push не выполнялся; локальный полный гейт C9 зелёный.
- `main` и `m9-integration` не изменялись; merge/push/deploy не выполнялись (нужны отдельные письменные GO).
- Живые Vault, LLM-провайдер, Threadlinqs и QRadar не вызывались; порт в тестах — локальный spy/mock,
  сетевых вызовов из модуля нет.
- Реальный приватный denylist-файл в worktree отсутствует: C11 прогнан с тремя локальными синтетическими
  терминами (маркер вида SYNTHETIC_RAW_*, префикс ключа и заголовок приватного ключа), не с
  владельческим списком.
- `apps/analyst-web/src/api/generated.ts` не перегенерировался (UI — M10-07); `generated.ts` не изменён.

## 7. Воспроизведение

```powershell
$wt = "C:\Users\b.tole\.openmausbot\task-workspaces\bfb7074c-20cb-4619-ae4a-3680e5518017\d0ad3f3e-062b-438a-93ad-59772f9fe04c\cyberjab-m10-02\cyberjab-m10-02-onboarding"
Set-Location $wt
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
$env:TEST_DATABASE_URL = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
uv run --directory backend pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py
uv run --directory backend ruff check . ; uv run --directory backend mypy app ; uv run --directory backend lint-imports
rg -n 'SYNTHETIC_RAW_[A-Z]+|([0-9]{1,3}\.){3}[0-9]{1,3}' docs/evidence/M10-log-redaction.md
```

## 8. P3-02 (M11 P-3, Medium M-3) — IPv6/free-text PII и нормализованные EVENT NAME

- **Ветка / коммит:** `m11-p3-m10-mediums`, коммит P3-02 (SHA — в `docs/evidence/M11-P3.md`).
- `backend/app/modules/customers/field_onboarding.py`:
  - `RedactionProfile` + `redact_text(..., mask_event_names=False)`: новый флаг по умолчанию `False`; `LEGACY_ONBOARDING_PROFILE` не изменён, `HUNT_ONBOARDING_PROFILE.mask_event_names=True`; `store_upload` передаёт флаг профиля.
  - `mask_ips=True`: IPv6 (полные, сжатые `::`, IPv4-embedded) маскируется до IPv4; `mask_usernames`/`mask_domains=True`: дополнительно email в свободном тексте, `key: value`-формы username, username после `user/account/login/for/by/as` (со стоп-словами), домены в свободном тексте; `mask_uuids` по-прежнему маскирует UUID везде.
  - `mask_event_names=True`: значения `eventName` / `event_name` / `EVENT NAME` / `qidname` (KV и JSON) заменяются до хранения на непрозрачные метки `event-1..N` (детерминированно по отсортированным исходным значениям).
- `backend/app/modules/hunting/log_onboarding.py`: `group_event_names(parsed)` возвращает только метки `event-1..N` (сырые значения не представимы в `eventNames`), сохраняя число и группировку; `HuntFieldOut.examples` остаётся ровно `["***"]`.
- Тесты (`backend/tests/test_m10_log_onboarding.py`): `test_redact_text_masks_ipv6_free_text_pii_and_event_names_only_in_hunt_profile`, `test_group_event_names_never_expose_raw_event_names`, `test_upload_redacts_ipv6_free_text_and_raw_event_names_at_rest` (payload at rest, DTO, audit, port payload, suggestion DTO); существующие M10-тесты обновлены на метки `event-N`; `test_m10_demo.py`, `test_m10_review.py`, `test_m10_sigma_aql.py`, `apps/analyst-web/e2e/m10-demo.spec.ts` — фикстуры/ожидания `event-1`.
- **TDD RED:** `uv run --directory backend pytest -q tests/test_m10_log_onboarding.py` → exit **1**, `9 failed, 10 passed` (сырые event names в DTO/payload; отсутствует `mask_event_names`; IPv6/free-text не маскируются).
- **TDD GREEN:** `uv run --directory backend pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` → exit **0**, `63 passed, 1 warning in 4.75s`.
- **Расширенный targeted:** `uv run --directory backend pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_demo.py tests/test_m10_review.py tests/test_m10_sigma_aql.py tests/test_m10_hunt_card.py` → exit **0**, `171 passed, 1 warning in 11.55s`.
- **Canary grep:** поиск трёх синтетических маркеров (raw-log, IPv6, event-name) по этому файлу в `docs/evidence/M11-P3.md` → exit **1** (0 совпадений).
- Дефолты M7-B (`LEGACY_ONBOARDING_PROFILE`, `SuggestionRequest().maskIps/maskUsernames == False`, `redact_text` без флагов) не изменены.
