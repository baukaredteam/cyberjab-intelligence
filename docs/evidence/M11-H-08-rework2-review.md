# M11 H-08 — независимое ре-ревью round 2 (двухосевое + `/interrogate`)

- **ВЕРДИКТ: PASS** — **P0 = 0, P1 = 0, P2 = 0, P3 = 9 advisory** (3 новых P3-8…P3-10 + 6 перенесённых P3-2…P3-7; прежний P3-1 закрыт). Все четыре P2 закрыты по существу: P2-1, P2-2, P2-3, P2-4.
- **Ветка / tip:** `m11-08-ui` @ `459197a3b897dc5692599aa0275513de85073e59` (`docs(M11-H-08): add rework 2 re-verify evidence (READY)`).
- **Дельта re-review:** `ce0ccd8..459197a` — 13 файлов, +993/−62 (11 кодовых/тестовых + 2 evidence); rework2-код `090ce3b` = RED `6aac411` + fix `6a0cbfa`, поверх прошлого review-коммита `ce0ccd8` и READY `459197a`.
- **База:** `main = b52a1cc`, `m11-integration = 786a689` — не тронуты; push/merge/deploy не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m11-08`.
- **Дата:** 2026-12-24 UTC.
- **Собственные артефакты:** `C:\Users\b.tole\.openmausbot\task-workspaces\cc73495e-9113-4de7-b28c-1939634b00cc\ec62bef4-1037-440d-80cf-66e9ceccf245\review-h08-r2\` (`probe-p22.log`, `probe-reject.log` + `probe-reject\`, `probe-p24.log` + `probe-p24\`, `g2rev-1..3.log` + `g2rev-1..3\`, `pytest-targeted.log`, `lint.log`, `vitest.log`, `build.log`, `ruff.log`, `mypy.log`, `lint-imports.log`, `openapi-export.log`, `generate-api.log`, `api-diff.log`, `diff-check.log`, `frozen-diff.log`, `final-prepare.log`, `db-clean.log`).
- **Код не правился.** В ветку добавлен только этот evidence-файл docs-коммитом поверх `459197a`. Временные пробники (`tests/test_zz_review_h08r2_probe.py`, `e2e/zz-review-h08r2-reject.spec.ts`, `e2e/zz-review-h08r2-p24.spec.ts`) удалены; дерево чистое.

---

## 1. Закрытие P2 (проверено своими пробами)

| P2 | Что проверено | Результат |
| --- | --- | --- |
| P2-1 — флейк O-1 / веер инвалидаций | `hooks.ts:60-83` — `harnessInvalidationKeys` добавляет timeline только при переданном `runId`; все 6 мутаций H1/H2/H3/advance/cancel/outcome передают `variables.runId` (`hooks.ts:196,219,237,259,277,295`), `create` без `runId` не инвалидирует чужие timeline; дубль `hunt-hypothesis` в H1 удалён. `m11-demo.spec.ts` — ровно 5 `waitForLoadState("networkidle")`; `support/evidence.ts` diff 0; сценарий §5.1 — 13 `runStep`. Собственная G2-связка (`m10-demo + m10-hunt-ui + m11-demo`) ×3 с чистым `m3-e2e-prepare` перед каждой | **ЗАКРЫТО**: 3/3 × `10 passed`, `summary` PASS, `steps=40`, `gate_failures=0`, `unexpected=0`, network `272/268/272`, `failed=0`, `4xx=0`, `5xx=0`. В `g2rev-1\network.log` после H1/H2/H3-решений перезапрашивается только timeline решённого run `672f9f42…`; второй run `992430d5…` не перезапрашивается. Флейк не воспроизведён, веер убран |
| P2-2 — denial-аудит `report-run-context` | `harness_routes.py:137-146` — `enforce_harness_read_scope` (`require_tenant` + `require_role` → `_record_denial`); `router.py:286-287` вызывает только его. Свой временный pytest-пробник (удалён) через `TestClient` на `cyberjab_test @ 0046` с отдельным пользователем без роли: 200 ANALYST/REVIEWER, 404 чужой tenant, 403 roleless; 1 аудит-строка на каждый отказ; 200 — дельта всех счётчиков 0; RLS roleless A видит 1, B — 0, ANALYST_B — 0 | **ЗАКРЫТО**: `probe-p22.log` exit 0, `1 passed`; payload `TENANT_SCOPE` (`object_type=harness_runs`, `object_id=CUSTOMER_A`, `customer_id=NULL`, `attempted_customer_id=CUSTOMER_A`) и `ROLE_DENIED` (`customer_id=CUSTOMER_A`, `attempted_customer_id=NULL`), `correlation_id` заполнен; повторный 200 новых записей не даёт |
| P2-3 — тексты H3 REJECT | `HarnessH3Result.tsx:4,14-21` — ветка `decision === "REJECT"`; `HarnessReportDraftPanel.tsx:57,91-117` — rejected-панель; `h3Notices.ts` и `HarnessReviewPanels.tsx:137` — фактические notice. Своя временная Playwright-проба (копия сценария `m11-demo` с заменой H3-шага на REJECT, удалена): `/run?run=…`, REVIEWER жмёт H3 REJECT | **ЗАКРЫТО**: `probe-reject.log` exit 0, `1 passed`, `summary` PASS, `steps=10`, `gate_failures=0`, `unexpected=0`, network `95`, failed/4xx/5xx 0. UI: «H3 REJECT · HUMAN_REJECTED», «Продукт HUNT_REPORT не создан (не публиковался) · 0 доставок», memory-строка «память не записывалась»; rejected-панель `REJECTED · 0 доставок` + «H3 REJECT: продукт не публиковался, память не записывалась, 0 доставок. Run: COMPLETED / DONE · гейт H3 REJECT / HUMAN_REJECTED»; нет `memory.accept`, «остаётся DRAFT», «Черновик · 0 доставок», «HUNT_REPORT DRAFT создан»; SQL `[products, memory, deliveries, H3_REJECT, H3_ACCEPT, rejected_artifact] = [0,0,0,1,0,1]` |
| P2-4 — ошибка timeline не блокирует M10 | `hooks.ts:117-148` — `pendingRunIds/failedRunIds/retry`; `HuntReviewQueuePage.tsx:75-96` — `harnessSettled`/`huntReviewControls`; `HarnessReviewPanels.tsx:75-89,104-107` — error+retry в harness-блоке. Своя временная Playwright-проба (удалена) на baseline после reject-run: перехват `**/harness/runs/*/timeline` → 500, затем снятие перехвата и retry | **ЗАКРЫТО**: `probe-p24.log` exit 0, `1 passed`; `h08r2-p24-result.json`: `injected500=2`, `recovered200=1`, `acceptEnabledBeforeDecision=true`, `acceptEnabledAfterRetry=true`, `pageErrors=[]`. Показаны `harness-timeline-error` + кнопка retry, обе M10-карточки видны, ACCEPT доступен и прошёл (карточек 2→1) при ошибке timeline; после снятия 500 и retry timeline GET 200, ошибка исчезла, оставшаяся карточка открывается и ACCEPT enabled |

---

## 2. Регресс, статика, контракты

| Проверка | Exit | Результат |
| --- | --- | --- |
| `pnpm --dir apps/analyst-web lint` | **0** | eslint clean |
| `pnpm --dir apps/analyst-web test` | **0** | Test Files 20 passed, Tests 97 passed |
| `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; JS 511.66 kB (gzip 142.18), CSS 30.34 kB; предсуществующее предупреждение >500 kB |
| `uv run --directory backend ruff check .` / `mypy app` / `lint-imports` | **0 / 0 / 0** | `All checks passed!` / `Success: no issues found in 193 source files` / `Contracts: 2 kept, 0 broken.` |
| `export_openapi.py` + `generate:api` + `git diff --exit-code -- openapi.json generated.ts` | **0 / 0 / 0** | SHA-256 до/после совпали: openapi `2D360B0D…1085BC12`, generated `6591E0CB…72ED310A`; diff пуст; дельта контрактов `ce0ccd8..459197a` — 0 |
| Целевой pytest (`test_m11_s3_s4_h1` новые/соседние report-run-context тесты, `test_m11_report_memory`, `test_m11_outcome`, `test_m11_s0_s2`, `test_m11_core`, `test_0046_hunt_report_product`, `test_openapi_contract`, `test_m10_*`) | **0** | `239 passed, 1 warning in 67.85s` (предсуществующий Starlette deprecation) |
| `git diff --check ce0ccd8..459197a`; замороженные файлы (`0043`–`0046`, `cloud_model_adapter.py`, `vault_writer.py`, `modules/agents`, `hunting/contracts.py`, `memory/contracts.py`, `harness/contracts.py`) | **0 / 0** | diff пуст |
| `rg` по новому UI на `dangerouslySetInnerHTML|innerHTML|eval(|new Function|WebSocket|XMLHttpRequest|fetch(|axios|execute_query|run_query|siem.|qradar|Run in QRadar` | — | совпадений 0; два найденных `refetch` — легитимные вызовы React Query, не сетевой доступ |
| `node scripts/denylist-scan.mjs --require-all …` | **2** | Не выполнен по существу: «No denylist configured» (приватные термины не заданы в окружении). Замена — `rg` по известным маркерам выше, 0 hits; полный denylist остаётся на CI/Verifier |

---

## 3. Новые advisory (не блокируют)

- **P3-8 — неверный текст баннера при падении `/harness/runs`.** `apps/analyst-web/src/pages/HuntReviewQueuePage.tsx:75,254` объединяет `harnessRunsQuery.status === "error"` и `failedRunIds.length > 0` в `harnessFailed`, но передаёт `HarnessTimelineError` без `message`, поэтому при ошибке списка run'ов показывается «Не удалось загрузить harness timeline…». Ретрай при этом корректно вызывает `harnessRunsQuery.refetch()`. Фикс: отдельное сообщение для ошибки runs или раздельные флаги. Advisory (текст, не логика доступа).
- **P3-9 — notice REJECT не рендерится в rejected-ветке `/run`.** `apps/analyst-web/src/features/harness/HarnessReportDraftPanel.tsx:80` устанавливает `notice = h3PanelNotice(out)`, но ветка `if (rejected)` (`:91-117`) возвращает панель без блока `notice` (`:347`). Фактические состояние и результат видны (`HarnessH3Result` + rejected-панель), ложных DRAFT/`memory.accept` нет; пропадает только локальное подтверждение. Фикс: рендерить notice и в rejected-ветке либо не устанавливать его там. Advisory UX.
- **P3-10 — юнит-тесты не покрывают проводку P2-1/P2-4.** `apps/analyst-web/src/features/harness/harness-p2.test.tsx:145-163` проверяет только чистую `harnessInvalidationKeys`, но не то, что все мутации передают `variables.runId`; `useHarnessTimelines` (`hooks.ts:117-148`) с failed/retry состоянием не покрыт Vitest (покрыт только `HarnessReviewPanels`/`huntReviewControls` статически). Регресс проводки поймают только E2E/ручные пробы. Фикс: тест `QueryClient`/hook на инвалидацию и retry. Advisory по покрытию.

Прежние P3-2…P3-7 (stale S0-пины, generic-ошибки, role-гейтинг мутаций HuntRunPage, неполный OpenAPI по 403/409, дублирование S0-логики, гигиена) не входили в rework2-дельту и остаются перенесёнными advisory; прежний **P3-1 закрыт** (точечная инвалидация, дубль удалён).

---

## 4. `/interrogate` — проверка предположений дельты

1. **Инвалидация по `runId` не оставляет чужие timelines устаревшими?** Решение мутирует только выбранный run; `harness-runs`, `hunt-queue`, `hunt-hypothesis` инвалидируются целиком, timeline — текущего run. В `network.log` после H1/H2/H3 решений обновляется только решённый run; G2 ×3 (10 тестов каждый) зелёные, включая H1 очередь, H2/H3 и повторный запуск.
2. **400/500 на timeline не блокирует M10 и не ломает retry?** Живая проба: 2 инъецированных 500, ACCEPT M10 прошёл, ошибка оставалась видимой; после снятия инъекции retry вернул 200, ошибка исчезла, оставшаяся карточка активна. Серверный M10-роут не зависит от harness UI.
3. **Может ли roleless/чужой tenant пройти `report-run-context` без аудита?** Нет: исключение ловится до `raise`, `_record_denial` пишет отдельной сессией; проба подтвердила 404/403 + по 1 строке с ожидаемыми payload и RLS-видимостью; 200 не пишет ни одной строки.
4. **REJECT-копия не врёт после перезагрузки?** После перезагрузки `result` отсутствует, но `reportArtifact.status === "REJECTED"` и `lastH3Gate` берутся из timeline: панель остаётся «REJECTED · 0 доставок» + «H3 REJECT / HUMAN_REJECTED», без DRAFT/`memory.accept`.
5. **Что если timeline вернёт ошибку при уже закэшированных данных?** `useHarnessTimelines` отдаёт приоритет `data`; UI сохраняет последний известный timeline. Это не ломает P2-4 (M10-решения разблокированы после settle), но ошибка обновления такого run'а не показывается как `harness-timeline-error` — остаётся известное ограничение обработки stale-данных, не блокирует.
6. **Backwards compatibility/контракты?** Дельта не меняет OpenAPI/generated, замороженные файлы diff 0; новые поля/хуки внутренние; миграций нет; БД после проб пересобрана `m3-e2e-prepare` → head `0046`, `harness.runs=0`, artifacts=0, hypotheses=0, products=0, deliveries=0, memory=0, audit=6.

---

## 5. Чистота и ограничения

- Перед docs-коммитом: `HEAD=459197a` (`m11-08-ui`), `main=b52a1cc`, `m11-integration=786a689`; `git status --porcelain` пуст; временные пробники и артефакты вне worktree; БД `cyberjab_test @ 0046` чистая (`db-clean.log`).
- **Не перезапускалось Reviewer'ом:** полный гейт `scripts/test.ps1 -DbTests -E2E` (READY Verifier на `459197a`: exit 0, 799.7s, pytest 1309, vitest 97, Playwright 17), полный pytest 1309, SQL-пробы 0027–0046, remote CI, denylist с приватными терминами, живые SIEM/LLM/Vault/реальные данные.
- **Проверено Reviewer'ом независимо:** целевой pytest 239, все 4 P2 живыми пробами (P2-2 HTTP/audit/RLS, P2-3 UI reject, P2-4 UI 500+retry, P2-1 G2 ×3), статика/контракты/заморозка.
- **Итог: PASS.** P0/P1/P2 отсутствуют; P2-1…P2-4 закрыты; остаются только advisory P3 (3 новых + 6 перенесённых).
