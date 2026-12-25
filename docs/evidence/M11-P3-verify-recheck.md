# M11 P-3 — повторная VERIFY (recheck после BLOCKED): READY

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Проверяемая ветка / SHA:** `m11-p3-m10-mediums` @ `06a0d7a2df82523a924c6ceeebf3dc248939e3b5` — rework-коммит `fix(M11-P3): update E2E DOM expectations to redacted event labels` поверх receipt `2d75403` (дерево P3-кода = CLEAN `f44e221`, база `0c60003` / `main b52a1cc`).
- **Роль:** Verifier (независимо; код и e2e-спеки Verifier не правил, изменён только этот docs-файл).
- **ВЕРДИКТ: READY** — полный гейт `scripts/test.ps1 -DbTests -E2E` на изолированной disposable-БД @ `0044` завершился **exit 0**: SQL-пробы `0027–0044` PASS, `pytest 1149 passed`, `vitest 85 passed`, `Playwright 15 passed`; 6/6 runtime-проб PASS; P3-код относительно `f44e221` не изменён; причина прошлого BLOCKED закрыта.

---

## 1. Аудит диффа `2d75403..06a0d7a`

```text
M  apps/analyst-web/e2e/m10-demo.spec.ts      (+2 / −1)
M  apps/analyst-web/e2e/m10-hunt-ui.spec.ts   (+5 / −2)
A  docs/evidence/M11-P3-e2e-fix.md            (+46)
```

| Проверка | Exit | Результат |
| --- | --- | --- |
| `git diff --name-status 2d75403..06a0d7a` | 0 | ровно 3 файла: две e2e-спеки + `M11-P3-e2e-fix.md`; других изменений нет |
| `git diff --exit-code f44e221..06a0d7a -- backend apps/analyst-web/src contracts` | **0** | runtime-код P3, `apps/analyst-web/src`, OpenAPI/контракты не менялись (относительно `f44e221` изменены только 2 e2e-спеки и 2 docs-evidence-файла) |
| `git diff --exit-code 2d75403..06a0d7a -- docs/evidence/M11-P3-verify.md` | **0** | прежний BLOCKED-receipt не изменён |
| `rg -n 'Process Creation\|User Login\|Password Reset\|hunt-log-event-names' apps/analyst-web/e2e` | 0 | сырые имена остались только во входных `RAW_LOG`-фикстурах (`m10-hunt-ui.spec.ts:22,24,25`, `m10-demo.spec.ts:36,38`); DOM-ожидания — `event-1`/`event-2` (`m10-demo.spec.ts:429`, `m10-hunt-ui.spec.ts:356-357`), canary отсутствия сырых имён в `hunt-log-structure` (`m10-demo.spec.ts:442`, `m10-hunt-ui.spec.ts:371-372`) |

Исправленные ассерты соответствуют причине BLOCKED из `M11-P3-verify.md §2`:
- `m10-demo.spec.ts:429`: `"Process Creation"` → `"event-1"` + `expect(await structure.innerHTML()).not.toContain("Process Creation")`.
- `m10-hunt-ui.spec.ts:356-357`: `"User Login"` / `"Password Reset"` → `"event-1"` / `"event-2"` + canary `structureHtml` на отсутствие обоих сырых имён.

---

## 2. Полный гейт на изолированной disposable-БД

Изоляция: использована отдельная disposable-БД **`cyberjab_m5b_test`** (владелец `cyberjab_migrator`, head `0044`; не общая `cyberjab_test`, которую занимает H-02/`0045`). Перед прогоном: `alembic_version = 0044`. Гейт сам пересобрал её `m3-e2e-prepare.mjs` (downgrade base → upgrade 0044 → seed → fixtures → relevance) перед pytest и повторно перед Playwright.

```powershell
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_m5b_test"
$env:TEST_DATABASE_URL          = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_m5b_test"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```

| Этап | Exit | Результат |
| --- | --- | --- |
| `m3-e2e-prepare.mjs` (EXPECTED_HEAD=0044) | 0 | `0044 (head)` |
| SQL-пробы `0027…0044` | 0 | все PASS: `0027` (assessment + review policy), `0028`, `0029`, `0030`, `0031`, `0032`, `0033`, `0034`, `0035`, `0036`, `0037`, `0040`, `0041`, `0042`, `0043`, `0044` |
| `uv run pytest` | 0 | **1149 passed, 1 warning** in 547.64s (0:09:07) |
| `pnpm vitest run` | 0 | **Test Files 18 passed (18), Tests 85 passed (85)** |
| `m3-e2e-prepare.mjs` перед E2E | 0 | `0044 (head)` |
| `pnpm playwright test` | **0** | **15 passed (1.9m)** — 0 failed, 0 skipped/did not run |
| **Итог `scripts/test.ps1 -DbTests -E2E`** | **0** | `All requested test suites passed.` |

### Playwright: 15/15 passed (все шаги)

| # | Спека : строка | Шаг | Время |
| --- | --- | --- | --- |
| 1 | `m1-runtime.spec.ts:138` | M1-07 runtime release gate | 14.6s |
| 2 | `m10-demo.spec.ts:363` | M10-08: client profile and log onboarding produce approved context and a masked structure | 4.5s |
| 3 | `m10-demo.spec.ts:472` | M10-08: authorized report generates a verified card with AQL; reviewer accepts | 3.9s |
| 4 | `m10-demo.spec.ts:619` | M10-08: next generation reuses accepted few-shot; reviewer rejects with a note | 2.6s |
| 5 | `m10-hunt-ui.spec.ts:220` | M10-07: hunt hypothesis card shows statement, Admiralty, verified quotes, ATT&CK, log source and AQL | 1.5s |
| 6 | `m10-hunt-ui.spec.ts:271` | M10-07: review queue accepts with note and asset linkage and rejects with a note | 3.2s |
| 7 | `m10-hunt-ui.spec.ts:339` | M10-07: hunt log onboarding redacts raw values before the DOM; EVENT NAME, proposal and inventory work | 2.9s |
| 8 | `m10-hunt-ui.spec.ts:429` | M10-07: customer profile edits sector, geo, technologies and website; reviewer approves | 2.7s |
| 9 | `m10-hunt-ui.spec.ts:490` | M10-07: 360px viewport has no horizontal scroll on the M10 sheets | 4.2s |
| 10 | `m2-customer-knowledge.spec.ts:224` | M2-07 customer knowledge runtime release gate | 18.7s |
| 11 | `m6-r4-commit-before-response.spec.ts:90` | profile approval is visible to the next GET under a slow commit | 817ms |
| 12 | `m7-feed-onboarding-agents.spec.ts:113` | M7-D: feed fetch, Admiralty proposal and human decision | 338ms |
| 13 | `m7-feed-onboarding-agents.spec.ts:258` | M7-D: raw log upload, field suggestion and human approval | 397ms |
| 14 | `m7-feed-onboarding-agents.spec.ts:364` | M7-D: agent version, human approval, budgeted mock run | 311ms |
| 15 | `m9-06-ui.spec.ts:55` | M9-06: Agents and Sessions sheets work; the raw key never appears | 3.9s |

Ранее не выполнявшиеся из-за `serial` 4 теста (`m10-demo.spec.ts` шаги 3–4, `m10-hunt-ui.spec.ts` шаги 8–9) теперь прошли.

---

## 3. Runtime-пробы P3-01…P3-06 (повторный прогон на `06a0d7a`)

Независимый пробник Verifier (`probe_p3.py`, вне репозитория) повторно запущен против `cyberjab_m5b_test` @ `0044` после гейта:
`backend\.venv\Scripts\python.exe probe_p3.py probe_p3_results_recheck.json` → **exit 0, SUMMARY passed=6 failed=0**.

| Проба | Итог | Ключевые факты |
| --- | --- | --- |
| P3-01 | **PASS** | 5 видов подделки цитаты → `ValidationError`, 0 строк; легальная цитата → 1 гипотеза + 1 `verified=true` + 1 в tenant-проекции. SQL-спека есть в `M11-P3.md`; definer `0044` без substring-guard — ограничение, DB-часть в H-02/`0045`. |
| P3-02 | **PASS** | `eventNames == ["event-1","event-2"]`, `examples == ["***"]`; 0 canary hits на 11 целях (upload/confirm/propose/decision/GET responses, `structure_port_payload`, `uploaded_files.payload`, `audit_events.payload`, `field_suggestions.suggestion`, `chat_messages`, `chat_threads`); M7-B дефолты все `False`, HUNT-флаги все `True`. |
| P3-03 | **PASS** | Sigma/Splunk 500 вложений и 600 OR, AQL 500 NOT/`(`/600 OR → `FAIL` с `LIMIT` за ≤0.011 c; валидные depth 12/24 → `PASS`; HTTP по глубоким Sigma и Splunk → **422** (не 500), `spy.attempts == 0`, 0 карточек. |
| P3-04 | **PASS** | `LLM_MAPPING_ENABLED_IN_HTTP is False`; неоднозначный Sigma → 422, `spy.attempts == 0`, `spy.resolves == 0`, 0 карточек; позитивный HTTP — ровно 4 ключа `CLOUD_REQUEST_KEYS`, `detect_forbidden == {}`; pure-путь в `socket_guard()` — 0 сокетов, 1 облачный вызов, mapping только `DETERMINISTIC`. |
| P3-05 | **PASS** | Живой `uvicorn` + два параллельных HTTP POST (перекрывались в полёте) → статусы **201 + 200**, один `id`, `spy.attempts == 1`; в БД 1 карточка и 1 evidence; повторный POST → 200 тот же `id`, `spy.attempts` остался 1. |
| P3-06 | **PASS** | неизвестное/чужое определение → 404; unapproved/wrong-role/disabled → 403; счётчики чтения отчёта/профиля/gate/few-shot/save = 0, `spy.attempts == 0`; approved-без-toggle: UI `enabled=true`, генерация **201**; toggle off → **403**, `spy.attempts` без изменений, карточка одна. |

---

## 4. Инварианты на `06a0d7a` (повторно)

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| I1 | `git diff --exit-code 0c60003..06a0d7a -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py` | **0** | замороженные файлы без diff |
| I2 | `git diff --stat 0c60003..06a0d7a -- backend/app/modules/agents` | 0 | только `hypothesis_bridge.py` (+19 строк; guard цитат P3-01) |
| I3 | `git diff --exit-code 0c60003..06a0d7a -- contracts apps/analyst-web/src` | **0** | OpenAPI и `generated.ts` без изменений |
| I4 | `git diff --name-only 0c60003..06a0d7a -- backend/alembic backend/tests/sql` | 0 | пусто: миграции и SQL-пробы не менялись, `0045` в ветке отсутствует |
| I5 | `backend\.venv\Scripts\ruff.exe check .` | **0** | `All checks passed!` |
| I6 | `backend\.venv\Scripts\mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| I7 | `backend\.venv\Scripts\lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| I8 | `DENYLIST_TERMS=<3 синтетических placeholder-терма> node scripts/denylist-scan.mjs --require-all contracts backend/app apps/analyst-web/src scripts` | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 251 text file(s).` (приватный `.denylist-terms` в worktree отсутствует — проверены 3 синтетических терма) |
| I9 | `rg -n -i 'qradar.*(post|execute|fetch)' backend/app/modules/hunting` | **1** | 0 совпадений |
| I10 | `git diff --exit-code 2d75403..06a0d7a -- docs/evidence/M11-P3-verify.md` | **0** | прошлый receipt не изменён |

---

## 5. Границы и что остаётся вне этой проверки

- **Живой P-4 не проверялся:** реальные QRadar-логи, Threadlinqs MCP, облачная LLM, Vault и утверждённые PII-правила владельца не использовались; egress проверен in-memory spy-транспортом и `socket_guard` (0 сокетов на pure-пути).
- **SQL-часть P3-01 по плану в H-02/`0045`:** definer `hunting.insert_hunt_hypothesis_evidence` в `0044` всё ещё без substring-guard (подтверждено `pg_get_functiondef` в пробе P3-01); активна Python-защита в `SqlHuntCardStore.save`. До включения `0045` DB-триггер не активен — известное ограничение, не дефект P-3.
- **Remote CI не запускался** (push/merge не выполнялись); приватный denylist-скан не проверялся (в worktree нет приватного списка термов).
- **Общая `cyberjab_test` не использовалась:** там параллельно работает H-02 (`0045`); исторический первый прогон на ней с внешними deadlock/`UndefinedTable` описан в `M11-P3-verify.md §1.1` и к P-3 не относится. Чистые прогоны — на изолированной disposable-БД `cyberjab_m5b_test` @ `0044`.

**`main` не тронут:** `main = origin/main = b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; push/merge/deploy не выполнялись; коммит Verifier — только этот docs-файл в `m11-p3-m10-mediums`.
