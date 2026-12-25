# M12 H-04 — независимая проверка REWORK round 3 (Verifier, round 4)

- **Вердикт:** **READY** — **P0 = 0, P1 = 0, P2 = 0, P3 = 0 новых**. Оба блокера round 3 закрыты: embedded-IP domain/URL больше не оставляет сырой domain-суффикс ни в одном из 3 kind и ни в одном из stores; digest'ы/static-check после маскировки согласованы. Задокументированные остатки прошлых раундов (P2-3 долг H-05, P3-1 direct-definer, P3-2 дубли PROPOSED) вне H-04 и не являются новыми дефектами.
- **Проверенный HEAD:** `cb99af3e12e0205b41f7347a257c3a27d8c9364a` (`docs(M12-H-04): add CLEAN round 4 evidence (no comment changes)`), ветка `m12-04-api` = `origin/m12-04-api`.
- **Проверяемый код:** `93c8b035e48cc7f76e842dd31dbc10f0c572b5c2` (fix-коммит `b788f74987fadbd851a08082755919881a61a2ce` `fix(M12-H-04): mask embedded-IP hosts and refresh masked digests`); `git diff --exit-code 93c8b03 HEAD -- '*.py'` = **0**.
- **База:** `m12-integration @ 44276308f93d522565d699e7650a48f4b854e574`; `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`; `main`/`m12-integration` не изменялись, merge не выполнялся.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-04`.
- **БД:** disposable `cyberjab_test` (localhost:5432, PostgreSQL 18), runtime-роль `cyberjab_app`, владелец `cyberjab_migrator`, head `0047`; пересобрана `m3-e2e-prepare.mjs` (exit 0).
- **Дата:** 2026-12-25 UTC / 2026-12-24 Pacific.
- **Артефакты проверки (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-04-verify\` (probe-скрипты, логи; SHA-256 в §8); секретов/сырых логов/URL с паролями в evidence нет.

## 1. Дельта rework 3 и границы изменений

| Проверка | Exit | Факт |
| --- | ---: | --- |
| `git diff --stat 834c01c..93c8b03` | 0 | `backend/app/modules/copilot/redaction.py` (+58/−2), `backend/app/modules/copilot/service.py` (+55/−1), `backend/tests/test_m12_api.py` (+300/−0), `docs/evidence/M12-api-rework3.md`; и только |
| `git diff --numstat 834c01c..93c8b03 -- backend/tests/test_m12_api.py` | 0 | **300 добавлено, 0 удалено**; новых `skip`/`xfail`/`time.sleep` нет (только существующий `db = pytest.mark.skipif` на строке 159) |
| `git diff --exit-code 93c8b03 HEAD -- '*.py'` | **0** | CLEAN/evidence-коммиты код не меняли |
| `git diff --exit-code c83e846..93c8b03 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | 0 | контракт и `generated.ts` в rework не менялись |
| `git diff --exit-code m12-integration -- backend/alembic/versions/0043_m9_agent_control.py 0044_m10_hunt_hypotheses.py 0045_harness_schema.py 0046_hunt_report_product.py 0047_copilot_schema.py` | 0 | `0043–0047` не тронуты |
| `git diff --exit-code 4427630..HEAD -- <harness/hunting/customers/field_onboarding.py/memory/products/relevance + modules/copilot/{contracts,policy,intents,templates,agents,errors,retention}.py + 0047>` | 0 | прочие замороженные файлы не менялись |
| `git diff --exit-code 4427630..HEAD -- backend/app/modules/copilot/redaction.py` | **1** (ожидаемо) | **единственный ранее замороженный файл с diff**: `redaction.py` +58/−2 в отдельном fix-коммите `b788f74` с тестами — H-04 допускает аддитивный helper отдельным коммитом с тестом; CLEAN его не менял (подтверждено `M12-api-clean4.md` и diff `93c8b03` vs `834c01c`) |
| `git diff --exit-code HEAD -- backend/app/modules/copilot/redaction.py backend/app/modules/copilot/service.py backend/tests/test_m12_api.py` (после `93c8b03`) | 0 | рабочее дерево совпадает с `93c8b03` по этим файлам |

Новые тесты Engineer (4 DB/pure-теста: `test_redaction_masks_embedded_ip_domain_and_url_tokens`, `test_write_time_screening_masks_embedded_ip_domains_in_db`, `test_suggestion_digests_match_masked_text`, `test_simplify_aql_masked_query_fails_static_check_no_suggestion`) проверяют реальные БД-состояния и таблицы, без тавтологий/ослаблений; наши независимые пробы ниже воспроизводят и расширяют их.

## 2. Независимые команды и фактические exit codes (round 4)

| # | Команда (worktree; для БД экспортированы `TEST_DATABASE_URL(_MIGRATOR)` на `cyberjab_test`) | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| R0 | `EXPECTED_HEAD=0047 node scripts/m3-e2e-prepare.mjs` | **0** | `M3 test database prepared at head 0047.` |
| R1 | `uv run --directory backend pytest -q tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | **`465 passed, 2 warnings in 37.09s`** (ожидалось ≥465; Starlette deprecation + Pydantic alias warning в concurrent-тесте, не ошибки) |
| R2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.33s` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 204 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Analyzed 204 files, 789 dependencies`; `Contracts: 2 kept, 0 broken.` |
| R6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1 (raw rg), matches = 0** | 0 совпадений (`rg` exit 1 = нет матчей) |
| R7 | `uv run --project backend python backend/export_openapi.py` → нормализация CRLF→LF → `git diff --exit-code -- contracts/analyst/openapi.json`; `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0; 0 / 0** | export/generate exit 0, оба diff пусты |
| R8 | собственный `openapi_diff.py` (`4427630` vs `HEAD`) | **0** | `added_paths=5`, `removed_paths=0`, `changed_existing_paths=0`; `added_schemas=15`, `removed_schemas=0`, `changed_schemas=0`; `other_changed=[]` |
| R9 | `pnpm --dir apps/analyst-web lint`; `pnpm --dir apps/analyst-web build` | **0; 0** | eslint без ошибок; `tsc --noEmit && vite build`, `built in 377ms`, только pre-existing warning chunk >500 kB |
| R10 | прежний адаптированный `verify_probes_r3.py` (447 проверок) | **0** | **`SUMMARY checks_passed=447 sections_failed=0`** |
| R11 | прежний адаптированный `round2_probes_r3.py` (342 проверки) | **0** | **`ROUND2_CHECKS=342`**: >500 replay 200, 6-воркерная гонка `[200×5,201]`, 1 assistant/1 suggestion, per-session/разные cid, архив — без регрессий |
| R12 | адаптированный `round3_probes_r4.py` (493 проверки; под masked query PASS/FAIL и `previewDigest` в skip-keys) | **0** | **`ROUND3_CHECKS=493`**: все штатные PII/secret/unsafe/digest/replay/skip-keys/P2-1/P2-2/P2-3/P3-1 — PASS |
| R13 | новый `round4_probes.py` (517 проверок: redaction matrix 11×3 kind, benign controls, embedded-IP формы в API/БД, digest-refresh, replay, секрет/unsafe в query) | **0** | **`ROUND4_CHECKS=517`**, JSON в `r4-round4-probes.log` |

## 3. P1-1 residual — закрыт (embedded-IP domain/URL больше не сохраняется сырым)

**Проверено `round4_probes.py` (517 checks, exit 0):**

- **Чистая матрица redaction: 11 адверсариальных форм × 3 kind (`user`, `assistant`, `suggestion`) = 33 pass**, для каждой: точный маскированный результат, отсутствие IP/домена, идемпотентность (`screen_content(masked)==masked`):
  - `203.0.113.77.evil-title.example` → `***`; `Report 203.0.113.77.evil-title.example` → `Report ***`;
  - `https://203.0.113.77.evil-site.example/path` → `https://***/path`;
  - `c2.203.0.113.77.evil-field.example` → `***`; `evil.example/203.0.113.77.` → `***.`;
  - `https://[2001:db8::1]:8443/path` → `https://***/path`; `Report 2001:db8::1.evil-v6.example` → `Report ***`;
  - `prefix-203.0.113.77-suffix.evil.example` → `***`; `https://safe.example/path/203.0.113.77.evil-path.example` → `***`;
  - `https://user:203.0.113.77@evil-userinfo.example/path` → `https://***/path`; `***.evil.example` → `***`.
- **Benign-контроли не сломаны (3 kind):** `version 1.2.3`, `v1.2.3`, `2026-12-25`, `2026-12-25T00:00:00+00:00`, `00:00:00`, `12:30:45` остаются без изменений; обычный `example.com` → `***`, `https://safe.example/path` → `https://***/path`, plain IPv4/IPv6 → `***`. В HTTP-контроле `заметка: version 1.2.3 2026-12-25T00:00:00+00:00 12:30:45` user content и `NOTE.body.text` сохранены без изменений.
- **HTTP/DB интеграция (201):** report title + user message с `203.0.113.77.evil-title.example`, `https://203.0.113.77.evil-site.example/path`, `2001:db8::1.evil-v6title.example`, `https://203.0.113.77.evil-user.example/path` → `userMessage.content == "статус https://***/path"`, assistant/DB `copilot.messages.content` без сырых IP/доменов; egress-spy 0.
- **Suggestion bodies:** HUNT_PLAN `source = synthetic-vpn 203.0.113.77.evil-plan.example` + gap `203.0.113.77.evil-gap.example` → `Endpoint telemetry: synthetic-vpn ***` / `gap ***`; HUNT_HYPOTHESIS card statement → `Hypothesis ***`; REPORT_DRAFT title → `Report ***`; MEMORY_CANDIDATE statement → `Memory ***`; FIELD_MAPPING `logSourceType=203.0.113.88.evil-source.example` → `***` и поле `c2.203.0.113.77.evil-field.example` → `***`. Во всех случаях сырья нет в `copilot.messages`, `copilot.suggestions`, `governance.audit_events` и ответе; JSON id-поля остаются настоящими UUID; `contentDigest` совпадает с masked body.
- **Причина исправления:** `redaction.py:479-558` — pre-pass `_mask_embedded_ip_tokens` (URL authority с IP → `scheme://***`; whitespace-токен с IPv4/IPv6 → `***` с сохранением обрамляющей пунктуации) + post-check `_MASKED_DOMAIN_SUFFIX` (`:496`, `:550`); `screen_content` (`:563-576`) использует новый `redact_text` для всех kind. Frozen `field_onboarding.py` не менялся.

## 4. P2-1 — закрыт (digest'ы/static-check после маскировки)

**Проверено `round4_probes.py` + `round3_probes_r4.py` (exit 0):**

- **MEMORY_CANDIDATE:** statement `Memory 203.0.113.84.evil-memory.example` → masked `Memory ***`; `body.statementDigest == canonical_digest({"statement": "Memory ***"})`; `contentDigest == suggestion_content_digest(masked targetRef/body)`; в БД только masked digest/body; сырья нет.
- **QUERY_DRAFT PASS:** raw `SELECT * FROM events WHERE Image = 'evil-query.example'` → masked `SELECT * FROM events WHERE Image = '***'`; `staticCheck="PASS"`; `queryHash == sha256(masked_query)`; `staticCheckDigest == canonical_digest({query: masked_query, status:"PASS", inventoryRevisionId: INVENTORY_A1})`; `contentDigest` совпадает с masked body; **независимый** `aql_static_check.static_check_aql(masked_query, closed_schema)` → **PASS**; в БД/аудите сырья нет.
- **QUERY_DRAFT FAIL:** raw query с PII-username → после маскировки `static_check_aql` → FAIL; **0 suggestions**, assistant-текст содержит `FAIL` и `не создано`, `suggestions` в БД 0, сырья нет в ответе/сообщениях/аудите. Секрет (`password: hunter2 …`) и unsafe (`<script>…`) в query → tool outcome `content_rejected`, 0 suggestions, сырья нет.
- **FIELD_MAPPING:** `previewDigest == canonical_digest({uploadId, logSourceType, inventoryRevisionId, fields})` по masked полям; `contentDigest` по masked body; `previewDigest` добавлен в `_SUGGESTION_SCREEN_SKIP_KEYS` (теперь 29 ключей: 12 UUID-ссылок, 10 digest/hex, 7 чисел/enum'ов; текстовых ключей нет).
- **Затронутые места:** `service.py:195-223` (skip-keys, +`previewDigest`), `:241-277` (`_refresh_suggestion_digests` для MEMORY_CANDIDATE/QUERY_DRAFT/FIELD_MAPPING), `:280-299` (вызов после masked body, до `_create_suggestion`/`content_digest`), `:2003-2014` (screen `draft.query` до `static_check_aql`), `:3071-3082` (`_create_suggestion` уже с refreshed body).
- **Replay masked turn:** 201 → 200, `created=[true,false]`, те же user/assistant/suggestion id, те же masked body/digests, `screen_content` при повторе не вызывается (`["user","suggestion","assistant"]` без изменений), новых строк/аудита нет.

## 5. Прежние фиксы (регресс round 2/3) — подтверждены

- **P2-1 N+1 `list_sessions`:** `GET /sessions?limit=100` при 40 сессиях → **9 SQL** (3 auth + 4 `set_config` + список + 1 агрегатный count), сервисный вызов **4 SQL ≤ 6**, 1 агрегатный `count(*)`, 0 per-session count; `messageCount`/`suggestionCount` всех 40+ сессий сверены с `COUNT(*)` в БД.
- **P2-2 archive race vs POST:** детерминированная интерливинья (отдельный commit `ARCHIVED` в `_agent_for` после проверки статуса): без context и с `context=REPORT` → **409 `COPILOT_SESSION_ARCHIVED`**, 0 messages/suggestions/audit, статус ARCHIVED.
- **P2-3 `simplify_aql`:** PROPOSED-only фильтр (более новый `SUPERSEDED` S4 игнорируется, выбирается PROPOSED), текст PASS «перепроверен … без изменений» без «упрощён», FAIL без suggestion, S4 без PROPOSED → `errorCode=draft_missing`, 0 suggestions; AQL не исполняется. Транспиляция `sigma_aql.transpile_*` по-прежнему не реализована — согласованный долг H-05.
- **P3-1 archive vs PATCH title:** 3/3 детерминированных прогонов → archive 200, title **409 `COPILOT_SESSION_ARCHIVED`**, в БД `ARCHIVED` + исходный title.
- **P1-1 основные сценарии:** report title PII/secret/unsafe, HUNT_PLAN `source`/`telemetryGaps` PII/secret/unsafe, S7 REPORT_DRAFT/MEMORY_CANDIDATE PII/частичное отклонение, HUNT_HYPOTHESIS card/hunting row, FIELD_MAPPING поля/logSourceType — всё masked/отклонено без сырья; egress-spy 0, LLM calls 0; `screen_content`/`assert_safe_content`/secret rejection не ослаблены.

## 6. Issues

- **P0:** нет.
- **P1:** нет. **P1-1 residual round 3 закрыт** (см. §3).
- **P2:** нет. **P2-1 (digest/static-check после маскировки) закрыт** (см. §4); **P2-1 N+1**, **P2-2**, **P2-3** (в части формулировки/фильтра) подтверждены (см. §5).
- **P3:** новых нет. Известные задокументированные остатки вне H-04: **P2-3 долг H-05** (нет `sigma_aql.transpile_*`), **P3-1** (DB-level `p_title` у ARCHIVED в `0047_copilot_schema.py:754-761` при прямом вызове definer'а без API lock; HTTP-путь защищён), **P3-2** (дубли `PROPOSED` на повторных turn'ах — зона H-05).

## 7. Что не проверялось / вне scope H-04

- H-05 (`apply`/`discard`, Apply-матрица, CAS, self-review 403, target-адаптеры, реальное применение masked QUERY_DRAFT/MEMORY/FIELD_MAPPING) — эндпоинтов в H-04 нет.
- H-06 UI/Vitest/Playwright E2E; H-07 purge CLI; H-08 полный runtime gate `scripts/test.ps1 -DbTests -E2E` — не запускались.
- Живые внешние контуры QRadar/SIEM-execute, Threadlinqs, LLM/Vault, реальные PII-правила — **P-4 BLOCKED** (вне H-04; egress-спай/LLM-вызовы 0 по прежним наборам).
- Remote CI, merge/push в `main`/`m12-integration`, deploy — не выполнялись; push только `origin m12-04-api` с этим evidence.
- Не проверялись отдельно: legacy-ветка `draft_field_mapping` для обычного onboarding upload, production timezone/SSL; прямой вызов definer'а `update_session` в обход API (P3-1) не воспроизводился.

## 8. Артефакты проверки (вне репозитория)

`C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-04-verify\`:

- `round4_probes.py` — SHA-256 `399F041844FC99FD1E5BFEF470CFEBCE177AB742307EB5A5BF8E89FBD0B30E81` (517 checks, exit 0)
- `round3_probes_r4.py` — SHA-256 `04364CABA9B6B1007390A6876769B3D9ACDE0FDD27C9008EEF919EBC37CDB18B` (493 checks, exit 0)
- `verify_probes_r3.py` — SHA-256 `CD95978E6CA51CA2F1D61CB86A9FB6E7676388E2ABC35E276A9FA65E8408D78B` (447 checks, exit 0)
- `round2_probes_r3.py` — SHA-256 `B7834322B8962D7C2C252888615F1AC2EA414573F23A3A45599F3F18C88AFB18` (342 checks, exit 0)
- `r4-round4-probes.log` — SHA-256 `EA46E5BA45F4B2F18359CE0DA669999DEB384C68ACDDECFD88445F7E1A3023AE`
- `r4-round3-adapted.log` — SHA-256 `1D69FDC50366CCD4EF81193EC906F754A47B89333E278B10326097900BEFBE6F`
- `r4-probes-old-adapted.log` — SHA-256 `377789D1A7BCE548F65BC317A51403F2F218F09E782F92BA99040BB9A930CFD9`
- `r4-round2-adapted.log` — SHA-256 `31BE6592999CC3817A2811E318262FC849801347703365E82792B2C59CDAE268`
- `r4-pytest-g1.log` — SHA-256 `87A1A7472DF21B86C2764BB4204C73818EC9B5E12D44CB64AFB2B3C898C6C186` (`465 passed`)
- `r4-pytest-g2.log` — SHA-256 `69E6D48677CC7E15B06E1B8DCDC228FAE97E05319753CC33F13F63A2237A9495` (`23 passed`)
- прочие логи: `r4-prepare.log`, `r4-ruff.log`, `r4-mypy.log`, `r4-lint-imports.log`, `r4-network-tokens-rg.log`, `r4-export-openapi.log`, `r4-generate-api.log`, `r4-openapi-additive.json`, `r4-web-lint.log`, `r4-web-build.log`

## 9. Итог

**READY.** Fix-коммит `b788f74` (HEAD `cb99af3`) закрывает оба блокера round 3: embedded-IP domain/URL маскируются целиком во всех kind и на всех write-time путях (assistant/suggestions, user, audit не содержат сырья; benign dates/versions не сломаны), а `statementDigest`/`queryHash`/`staticCheckDigest`/`previewDigest` пересчитываются от masked текста, masked AQL проходит независимый static-check либо suggestion не создаётся при FAIL. Все гейты и регресс (465 pytest, 23 контрактных, 447+342+493+517 независимых проверок) — exit 0. Замечание к границам: `modules/copilot/redaction.py` — единственный ранее замороженный файл с diff (+58/−2), изменён отдельным fix-коммитом с тестами в рамках H-04-исключения для аддитивного helper'а; остальные frozen/0043–0047 — diff 0. Evidence-коммит только добавляет этот файл и пушится в `origin/m12-04-api`.
