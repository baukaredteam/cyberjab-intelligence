# M12 H-08 — Runtime probes, egress/denylist и полный гейт: READY

- **Вердикт:** **READY** — P0 = 0, P1 = 0; полный гейт `scripts/test.ps1 -DbTests -E2E` — **exit 0**; целевой probe-файл — **9 passed**; блокеров дефектов нет.
- **Известный BLOCKED (только P-4, не блокер):** живой прогон на реальных логах SIEM, внешнем фид-провайдере, LLM/cloud-ключе, Vault и PII-правилах не выполнялся; remote CI, deploy и merge в `main` — вне scope H-08.
- **База:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`; `m12-integration = d2ec6970ef34d28196a9e449f089786902faa519` (H-02…H-07 слиты).
- **Ветка:** `m12-08-gate` от `d2ec6970ef34d28196a9e449f089786902faa519`; коммиты:
  - probes: `3b5c73f342ac55612176ef7d363b3c75500c6e31` — `test(M12-H-08): add Copilot runtime probes for egress, privileges, isolation and purge`;
  - evidence: HEAD ветки `m12-08-gate` (этот файл, отдельный docs-only коммит).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-08`.
- **Изменённые существующие файлы:** нет. В probe-коммите только `A backend/tests/test_m12_runtime_probes.py`; evidence-коммитом добавлен только `docs/evidence/M12-gate.md`. Код H-01…H-07, миграции, контракты, существующие тесты и `scripts/test.ps1` не менялись.
- **БД:** disposable `cyberjab_test` (PostgreSQL 18, localhost:5432), runtime-роль `cyberjab_app`, migrator `cyberjab_migrator`, head `0047`; подготовка/пересоздание — `scripts/m3-e2e-prepare.mjs`.
- **Когда:** 2026-12-25 (UTC/Pacific).
- **Артефакты прогонов вне repo:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\h08-*.log`, `h08-full-gate.exit`, `h08-openapi-additive.json` (без секретов и сырых логов в evidence).

## 1. Полный гейт

| Команда | Exit | Результат |
|---|---:|---|
| `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **0** | `All requested test suites passed.` |
| — подготовка БД (дважды: перед SQL/pytest и перед Playwright) | 0 | `alembic downgrade base` → `upgrade 0047`; `M3 test database prepared at head 0047.` |
| — SQL-пробы `0027`…`0047` | 0 | все PASS, включая `ALL 0027 … 0046 … PASSED` и **`ALL 0047 COPILOT CHECKS PASSED`**; cleanup синтетических фикстур выполнен |
| — backend pytest | 0 | **`1844 passed, 1 warning in 785.38s (0:13:05)`** (warning — pre-existing `StarletteDeprecationWarning` для `httpx`) |
| — frontend vitest | 0 | **`22 passed (22)` files, `139 passed (139)` tests** |
| — Playwright E2E | 0 | **`20 passed (3.1m)`**, включая `e2e/m12-copilot.spec.ts`; `m11-runtime.probe.spec.ts:442` (известный M11-флейк) прошёл с первого раза, повтор не потребовался |
| `uv run --directory backend pytest -q tests/test_m12_runtime_probes.py` | **0** | **`9 passed, 1 warning in 6.61s`** (warning тот же Starlette deprecation) |

## 2. Дополнительные проверки

| # | Команда | Exit | Результат |
|---|---|---:|---|
| S1 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| S2 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| S3 | `uv run --directory backend lint-imports` | **0** | `Analyzed 206 files, 819 dependencies`; `Contracts: 2 kept, 0 broken.` |
| S4 | `pnpm --dir apps/analyst-web lint` | **0** | eslint без ошибок |
| S5 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 22 passed (22)`, `Tests 139 passed (139)` |
| S6 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`, `206 modules transformed`, `built in 383ms`; pre-existing warning chunk >500 kB (544.91 kB) |
| S7 | `uv run --project backend python backend/export_openapi.py`; `pnpm --dir apps/analyst-web generate:api`; `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0; 0; 0** | export/generate успешны; `generated.ts` byte-stable (diff пуст); содержимое `contracts/analyst/openapi.json` совпадает с HEAD (worktree-файл после CRLF-перезаписи export-скриптом возвращён к LF, `git diff --exit-code` = 0) |
| S8 | Семантический diff `contracts/analyst/openapi.json`: `f0d87f3` vs текущий HEAD | **0** | additive only: `paths_added=7`, `paths_removed=0`, `paths_changed=0`; `schemas_added=16`, `schemas_removed=0`, `schemas_changed=0`; `components_other_equal=true`, `top_level_keys_equal=true`, `other_top_level_changed=[]`. `contracts/operator/openapi.json` не изменён (`git diff --exit-code f0d87f3..HEAD` = 0) |
| S9 | `DENYLIST_FILE=<owner .denylist-terms (5 terms)> node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | **`DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s).`**; `missing_targets=[]`; значения терминов не выводились. Использован реальный owner-конфигурируемый 5-термовый файл (не синтетический canary) |
| S10 | `git diff --name-status d2ec697..3b5c73f`; `git diff --check` | **0; 0** | только `A backend/tests/test_m12_runtime_probes.py`; whitespace clean |

## 3. Probe-покрытие (`backend/tests/test_m12_runtime_probes.py`)

Все probe'ы выполнены на disposable БД head `0047` через живой FastAPI/TestClient (HTTP), прямые SQL-запросы и subprocess CLI purge; при отсутствии `TEST_DATABASE_URL(_MIGRATOR)` DB-тесты помечаются `skipif` (как в `test_m12_*`), фактически прогнаны на подготовленной БД.

| Инвариант H-08 | Probe | Результат |
|---|---|---|
| 1. Egress/LLM за полный turn | `test_full_turn_copilot_probes_zero_network_zero_llm_and_no_new_fields` | Turn'ы `POST /messages`: REPORT-контекст (`explain_relevance`, `recommend_fields`, `draft_note`, `generate_hypothesis`) и HARNESS_RUN-контекст (`object_status`, `surface_run_artifact`/`simplify_aql`); плюс новый run для CUSTOMER_B через `harness.create_run`. Egress-spy перехватывал `socket.connect/connect_ex/create_connection/getaddrinfo`, `urllib.request.urlopen`, `http.client.HTTPConnection.connect`, `httpx.HTTPTransport.handle_request`, `httpx.AsyncClient.send`; LLM-spy — конструкторы `CloudModelAdapter` и `InContourHypothesisModel`. Итог: **0 сетевых попыток, 0 LLM-вызовов**; `trigger_ref` run'ов содержит ровно `{reportId, reportRevisionId, reportDigest}`; `toolCalls` — только разрешённые поля/дигесты |
| 2. Привилегии `cyberjab_app` | `test_app_role_copilot_privileges_are_function_only` | `has_table_privilege('cyberjab_app','copilot.{sessions,messages,suggestions}','SELECT/INSERT/UPDATE/DELETE')` = **false** для всех 12 комбинаций; `has_schema_privilege('cyberjab_app','copilot','USAGE')` = **true**; `has_function_privilege('cyberjab_app','copilot.purge_expired(timestamp with time zone, integer)','EXECUTE')` = **false**; у migrator — **true**; owner `cyberjab_migrator`, `prosecdef=true`, `search_path=pg_catalog` |
| 3. Запрещённые классы | `test_forbidden_tool_classes_deny_audit_and_leave_targets_untouched` | Через реальный сервисный путь `post_message` с подменённым тестовым классификатором (симуляция скомпрометированного/багового роутера; product-код не менялся, натуральный `classify` запрещённые инструменты не выдаёт) запрошены `decide_h1` (`HUMAN_ONLY`), `siem_execute` (`EXTERNAL_EXECUTE`), `publish_report` (`PUBLISH`), `deliver_report` (`DELIVER`) → все 4 `DENY`/`forbidden_class`; аудит: **4× `COPILOT_TOOL_DECISION` + 4× `COPILOT_TOOL_DENIED`** с digest-only payload; **0** дельт в `harness.*`, `hunting.*`, `products.*`, `memory.*`, `customers.*`, `onboarding.field_suggestions`; доменная ошибка `CopilotPolicyDenied` через установленный error handler даёт **403 `COPILOT_POLICY_DENIED`** в `ErrorEnvelope` |
| 4. Kill-switch | `test_kill_switch_stops_turn_without_network_or_run_writes[COPILOT_KILL_SWITCH-kill_switch]`, `[...MODEL_EGRESS_KILL_SWITCH-egress_kill_switch]` | `generate_hypothesis` → `STOP` с `errorCode=kill_switch` / `egress_kill_switch`; **0** сетевых попыток/LLM-вызовов; **0** новых run/artifacts; аудит `COPILOT_TOOL_DECISION` (`STOP`), `COPILOT_TOOL_DENIED` = 0 |
| 5. Изоляция и прямой SQL | `test_tenant_and_owner_isolation_404_and_app_role_cannot_write_messages` | Другой analyst (`ANALYST_A2`) и reviewer (`REVIEWER_A`): сессия не видна в списке; GET session/messages, POST message, PATCH session → **404 `COPILOT_SESSION_NOT_FOUND`**. Foreign tenant `ANALYST_B` на своём endpoint → 404; на пути CUSTOMER_A → **404 + `CUSTOMER_ACCESS_DENIED`** (attempted customer A, actor ANALYST_B, endpoint/method). Прямые `UPDATE`/`DELETE` `copilot.messages` под `cyberjab_app` → SQLSTATE **42501** (`insufficient_privilege`), содержимое и число сообщений не изменились |
| 6. Self-review H1/H2/H3 + onboarding | `test_self_review_h1_h2_h3_and_onboarding_decision_are_403_and_audited` | H1 (`RUN_H1SELF`), H2 (отдельный `RUN_H2SELF` в `WAITING_HUMAN/H2` с валидным `HUNT_OUTCOME`-артефактом другого автора), H3 (`RUN_H3SELF`) → **403**, аудит `HARNESS_SELF_REVIEW_DENIED` (`reason=SELF_REVIEW`, `correlation_id=run_id`, actor `ANALYST_REVIEWER_A`), **0 gate rows**, целевые объекты не изменены. Onboarding: `FIELD_MAPPING` Apply от `STEWARD_REVIEWER_A` создаёт onboarding suggestion; попытка `decide_suggestion` тем же пользователем → **403**, аудит `FIELD_SUGGESTION_REVIEW_DENIED`, статус остаётся `PROPOSED`, число inventory revisions не изменилось |
| 7. Apply target failure | `test_apply_target_failure_keeps_suggestion_proposed_and_repeat_conflicts` | HUNT_HYPOTHESIS suggestion с целью `RUN_QUERY` (RUNNING/S4, не H1) → **409 `COPILOT_APPLY_TARGET_NOT_READY`**; suggestion остаётся `PROPOSED` (digest/applied-поля не меняются), hypothesis row без изменений, `COPILOT_SUGGESTION_APPLIED` = 0; повторный Apply → **409**, статус по-прежнему `PROPOSED` |
| 8. Retention purge CLI | `test_retention_purge_cli_dry_run_apply_limit_and_repeat` | Subprocess `scripts/purge_copilot.py` на БД с 2 старыми (один archived) и 1 свежим диалогом: dry-run `--limit 1 --before 2001-01-01T00:00:00Z` → exit 0, `candidates 2/4/2`, `deleted 0/0/0`, `batches=0`, строки не удалены; `--apply --limit 1` → exit 0, `batches=3`, `deleted 2/4/2`, оба старых удалены (0/0/0), свежий цел (1/2/1); повторный `--apply` → exit 0, `batches=1`, `deleted 0/0/0`, свежий цел. Sentinel-значения и пароль БД не попали в stdout/stderr/JSON |
| 9. Denylist | команда S9 | **exit 0**, `0 hits; 5 term(s) across 6 text file(s)`, `missing_targets=[]` |
| 10. OpenAPI additive + `generated.ts` | команды S7–S8 | `REMOVED=0` для paths/schemas; существующие paths/schemas не изменены; `generated.ts` byte-stable |

## 4. Остаточные пункты / что не проверялось

- **P-4 BLOCKED (не блокер M12):** живые логи SIEM, внешний фид-провайдер, LLM/cloud-ключ, Vault и реальные PII-правила не использовались; e2e на реальных данных владельца не запускался. Все фикстуры/модель/egress-проверки — синтетические stub/spy; egress из чата = 0 by design.
- **Remote CI, deploy, merge/push в `main` или `m12-integration`:** не выполнялись (вне scope H-08; push только ветки `m12-08-gate` в `origin`).
- **Дефекты продукта:** не обнаружены; фиксы в H-08 не вносились.
- **Flake:** известный M11 Playwright-флейк `m11-runtime.probe.spec.ts:442` в этом прогоне не воспроизвелся; M11 spec/harness не менялись; зелёный полный прогон получен с первого запуска.
