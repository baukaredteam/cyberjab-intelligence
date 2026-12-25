# M12 H-04 — REWORK round 3: residual embedded-IP domain mask + masked digest consistency

- **Дата:** 2026-12-25
- **Ветка:** `m12-04-api` (поверх `834c01c`; история не переписана)
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`
- **Коммит исправления:** `b788f74987fadbd851a08082755919881a61a2ce` `fix(M12-H-04): mask embedded-IP hosts and refresh masked digests`
- **HEAD:** коммит с этим evidence поверх `b788f74`
- **База:** `m12-integration @ 4427630`; `main` / `m12-integration` не изменялись, merge не выполнялся, `0047` не тронута.

## P1-1 residual — домен/IP внутри URL/host-токена

Реализовано в `backend/app/modules/copilot/redaction.py` (единственная точка входа `redact_text`/`screen_content`, все kind: user/assistant/suggestion); `customers/field_onboarding.py` не изменялся.

1. **Pre-pass `_mask_embedded_ip_tokens(text)`** (при `mask_ips=True`, до `_mask_text`):
   - URL с authority (`scheme://authority`): если authority содержит IPv4 или IPv6 литерал (в т.ч. `[2001:db8::1]:8443`), весь authority заменяется на `***` с сохранением схемы и пути: `https://203.0.113.77.evil-site.example/path` → `https://***/path`; `https://[2001:db8::1]:8443/path` → `https://***/path`.
   - Любой whitespace-токен, содержащий IPv4/IPv6 литерал в любой позиции (embedded-домен, `evil.example/203.0.113.77.`, `c2.203.0.113.77.evil-field.example`, `203.0.113.77.evil-title.example`), заменяется целиком на `***`; окружающая пунктуация/кавычки сохраняются: `Report 203.0.113.77.evil-title.example` → `Report ***`, `evil.example/203.0.113.77.` → `***.`.
   - IPv6-паттерн требует полную 8-групповую запись или `::`, поэтому ISO-время/даты (`2026-12-01T00:00:00+00:00`) и `version 1.2.3` не маскируются.
2. **Post-check:** после `_mask_text` остаточные `***.<domain>` суффиксы дополнительно маскируются `_MASKED_DOMAIN_SUFFIX.sub("***", masked)`.
3. Обычные домены без IP маскируются как прежде (`example.com` → `***`), одиночный IP → `***`, `version 1.2.3` без изменений; маскированный текст идемпотентен (`screen_content(masked) == masked`), benign-набор H-03 не затронут (immutable probe ниже).

## P2-1 — digest'ы/static-check после маскировки

`backend/app/modules/copilot/service.py`:

1. Добавлен `_refresh_suggestion_digests(target_kind, body, target_ref)` — вызывается в `_screen_pending_suggestion` **после** рекурсивной маскировки `body`/`target_ref` и **до** `_create_suggestion`/`content_digest`:
   - `MEMORY_CANDIDATE`: `statementDigest = canonical_digest({"statement": masked_statement})`;
   - `QUERY_DRAFT`: `queryHash = query_digest(masked_query)`, `staticCheckDigest = canonical_digest({"query": masked_query, "status": "PASS", "inventoryRevisionId": ...})`;
   - `FIELD_MAPPING`: `previewDigest = canonical_digest({"uploadId", "logSourceType", "inventoryRevisionId", "fields"})` по уже маскированным значениям;
   - `previewDigest` добавлен в `_SUGGESTION_SCREEN_SKIP_KEYS` (наряду с остальными digest/enum/id-ключами).
   - `contentDigest` как и раньше считается в `_create_suggestion` по финальному (masked + refreshed) `target_ref/body`.
2. **Политика `QUERY_DRAFT`/`simplify_aql`:** исходный query сначала проходит `redaction.screen_content(draft.query.strip(), kind="suggestion")`.
   - секрет/unsafe/слишком длинный query → suggestion не создаётся, `errorCode=content_rejected`, честный текст без сырья;
   - затем `aql_static_check.static_check_aql(masked_query, closed_schema)` **по masked query**: `PASS` → suggestion с masked query, `queryHash`/`staticCheckDigest` от masked query; `FAIL` → suggestion не создаётся, честный текст «AQL не прошёл static-check (FAIL)… не создано», без сырья;
   - `staticCheck="PASS"` никогда не заявляется для невалидного masked query.
3. `HUNT_PLAN`, `HUNT_HYPOTHESIS`, `REPORT_DRAFT`, `NOTE` не имеют внутренних hash-bound полей от свободного текста (`cardDigest` — digest артефакта, не текста); их `contentDigest` считается уже по masked body.

## Тесты (новые, `backend/tests/test_m12_api.py`)

- `test_redaction_masks_embedded_ip_domain_and_url_tokens` (pure): все 3 kind × `203.0.113.77.evil-title.example`, `Report …`, URL с embedded IPv4, `c2.<ip>.evil-field.example`, `evil.example/203.0.113.77.`, `https://[2001:db8::1]:8443/path`; проверка идемпотентности, `version 1.2.3` неизменен, `example.com` → `***`.
- `test_write_time_screening_masks_embedded_ip_domains_in_db` (DB): report title с `203.0.113.77.evil-title.example` + URL, HUNT_PLAN `source` с `203.0.113.77.evil-plan.example`, HUNT_HYPOTHESIS statement с `203.0.113.77.evil-hypothesis.example`, user-сообщение с URL `https://203.0.113.77.evil-user.example/path` → в ответе, `copilot.messages.content` и `copilot.suggestions.body` нет ни IP, ни domain-суффикса; URL → `https://***/path`; 201.
- `test_suggestion_digests_match_masked_text` (DB): MEMORY_CANDIDATE statement masked → `statementDigest == canonical_digest({"statement": masked})`; QUERY_DRAFT с PII в query → masked query PASS, `queryHash == sha256(masked_query)`, `staticCheckDigest` от masked, body/DB без сырья; FIELD_MAPPING с `evil-field.example` → поле `***`, `previewDigest` от masked preview, body/DB без сырья.
- `test_simplify_aql_masked_query_fails_static_check_no_suggestion` (DB): PII-query после маскировки не проходит static-check → 0 suggestions, `FAIL` в ответе, 0 новых сообщений-сырья/аудита, сырья нет.
- Существующие happy-path тесты (NOTE, QUERY_DRAFT, HUNT_PLAN, REPORT_DRAFT, MEMORY_CANDIDATE, FIELD_MAPPING, HUNT_HYPOTHESIS, replay) остались зелёными.

## RED → GREEN и проверки (фактические exit codes)

| # | Команда | Exit | Результат |
|---|---|---:|---|
| R1 | RED (Verifier round 3, `834c01c`, `round3_edge.py` / отчёт `M12-api-reverify2.md`) | диагностика exit 0 | Воспроизведены P1-1 residual (`***.evil-title.example`, `***.evil-plan.example`) и P2-1 (raw `statementDigest`/`queryHash`/FAIL masked query); локальный pre-fix прогон новых тестов не снимался (тесты добавлены с фиксом) |
| G1 | Новые round-3 тесты: `pytest -q tests/test_m12_api.py -k "redaction_masks_embedded or embedded_ip_domains_in_db or suggestion_digests_match or simplify_aql_masked_query"` | **0** | `4 passed, 25 deselected, 1 warning in 3.92s` |
| G2 | `pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | **`465 passed, 1 warning in 35.91s`** |
| G3 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` | **0** | `TOTAL CHECKS=1273 FAILURES=0`; `ALL PROBES PASSED` (≥ ожидаемых 1195, immutable probe не ослаблялась) |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies`; `Contracts: 2 kept, 0 broken.` |
| G7 | `git diff --exit-code HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | контракт не менялся |
| G8 | `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0** | `openapi-typescript 7.13.0`, diff пуст (byte-stable) |
| G9 | `git diff --exit-code m12-integration -- <0043..0047 + frozen modules: customers/field_onboarding.py, hunting/*, memory/*, products/*, agents/*, harness/*>` | **0** | замороженные модули и миграции не изменены; `modules/copilot/redaction.py` изменён согласно brief round 3 |
| G10 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 (raw rg), 0 matches** | `forbidden_matches=0` |

## Изменённые файлы

- `backend/app/modules/copilot/redaction.py` — pre-mask embedded-IP URL/host-токенов + residual post-check (все kind).
- `backend/app/modules/copilot/service.py` — `_refresh_suggestion_digests`, `previewDigest` skip-key, masked-query screening/recheck в `simplify_aql`.
- `backend/tests/test_m12_api.py` — 4 новых регресс-теста (pure redaction + DB residual + digest consistency + simplify masked FAIL).
- `docs/evidence/M12-api-rework3.md` — этот файл.

`customers/field_onboarding.py`, `hunting/*`, `memory/*`, `products/*`, `agents/*`, `harness/*`, `0043–0047`, `contracts/analyst/openapi.json`, `generated.ts`, `templates.py` не изменялись.

## Остаточные advisory (вне H-04)

- **P2-3 (H-05):** `simplify_aql` по-прежнему не выполняет `sigma_aql.transpile_*`, а перепроверяет существующий PROPOSED `QUERY_DRAFT` (теперь по masked query); Apply в H-05 продвинет неизменённый/маскированный черновик — согласованный долг перед H-05.
- **P3-1 (H-05/0047):** DB-level `p_title` на archived в `0047.copilot.update_session` не менялся (миграция заморожена); HTTP API-путь сериализован `_lock_session`, прямой вызов definer'а в обход сервиса — отдельный тикет.
- **P3-2 (H-05):** дубли `PROPOSED` при повторных turn'ах не дедуплицируются в H-04; зона H-05.
