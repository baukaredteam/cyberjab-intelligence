# M12 H-05 — независимая re-verify (round 2, rework round 1)

- **Вердикт:** **READY** — **P0 = 0, P1 = 0, P2 = 0 новых, P3 = 0 новых**; прежние P1-1, P2-1, P3-1 закрыты и подтверждены независимо; P2-2 остаётся задокументированным осознанным остатком (не новый дефект).
- **Проверенный HEAD:** `e2041c5297a84785a76570d16f1d295cf25f09a7` (`docs(M12-H-05): add CLEAN round 2 evidence (no comment changes)`); `m12-05-apply` = `origin/m12-05-apply`.
- **Код:** фикс `f793db83c9dd93581e751926b99e9fe46fcfd774` (`fix(M12-H-05): fix real HUNT_PLAN apply, create new revisions on unchanged body, align advanceKey`), до него `8cddb28` (evidence round 1 Verifier), evidence-коммиты `adc99d8` (rework) и `e2041c5` (CLEAN2); CLEAN2 код не менял (`git diff --exit-code adc99d8..e2041c5 -- '*.py'` → 0).
- **База:** `m12-integration @ fbd841b`; `main = f0d87f3`, `m12-integration = fbd841b` не тронуты, merge/push в `main` не выполнялись.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-05`.
- **БД:** disposable `cyberjab_test` (PostgreSQL 18, `localhost:5432`), head `0047`, пересобрана `scripts/m3-e2e-prepare.mjs` (exit 0).
- **Дата:** 2026-12-25.
- **Артефакты проб (вне repo):** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-verify\` (обновлённые/новые probe-скрипты и логи `r2-*`; SHA-256 в §10).

## 1. Дельта rework и границы

| Проверка | Exit | Факт |
| --- | ---: | --- |
| `git log --oneline -6` | 0 | `e2041c5` → `adc99d8` → `f793db8` → `8cddb28` → `db878cf`; история не переписана |
| `git diff --stat db878cf..HEAD` | 0 | `adapters.py` (+~150/−80), `service.py` (4 строки), `test_m12_suggestions.py` (+351), 3 evidence-файла; контракт/`generated.ts` не менялись |
| `git diff --exit-code 8cddb28..HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | OpenAPI и клиент в rework не менялись |
| `git diff --exit-code fbd841b..HEAD -- 0043/0044/0045/0046/0047 harness hunting field_onboarding.py memory products relevance` | **0** | замороженные модули и миграции не тронуты |
| `git diff 8cddb28..f793db8 -- backend/tests/test_m12_suggestions.py` | 0 | только +3 новых теста в конце файла (и удалена пустая первая строка); существующие тесты/ассерты не ослаблены |

## 2. Гейты (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
| --- | --- | ---: | --- |
| R0 | `EXPECTED_HEAD=0047 node scripts/m3-e2e-prepare.mjs` | **0** | `alembic current 0047 (head)`, `M3 test database prepared at head 0047.` |
| R1 | `uv run --directory backend pytest -q tests/test_m12_suggestions.py tests/test_m12_api.py tests/test_m12_core.py tests/test_0047_copilot_schema.py` | **0** | **`480 passed, 1 warning in 53.71s`** (477 + 3 новых; ожидалось ≥480) |
| R2 | `uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_m7d_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `23 passed, 1 warning in 6.54s` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| R6 | `export_openapi.py` (+LF) → `git diff --exit-code contracts/analyst/openapi.json`; `pnpm --dir apps/analyst-web generate:api` → `git diff --exit-code apps/analyst-web/src/api/generated.ts`; собственный `openapi_diff.py` vs `fbd841b` | **0 / 0; 0 / 0; 0** | экспорт/генерация exit 0, diff пусты (byte-stable); additive: `removed 0`, `changed 0`, +2 пути (`/apply`, `/discard`), +1 схема (`CopilotSuggestionDecisionIn`) |
| R7 | `pnpm --dir apps/analyst-web lint`; `pnpm --dir apps/analyst-web build` | **0; 0** | eslint без ошибок; `tsc --noEmit && vite build`, `✓ built in 374ms` (pre-existing warning chunk >500 kB) |
| R8 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot backend/app/interfaces/analyst_api/copilot_routes.py` | **1** (0 матчей) | сетевых токенов нет; `test_copilot_modules_have_zero_forbidden_egress_tokens` в R1 прошёл; egress-spy `socket_guard` в пробах — 0 сети |
| R9 | `pytest --collect-only -q tests/test_m12_suggestions.py`; `rg -n 'skip\|xfail\|pytest.mark' backend/tests/test_m12_suggestions.py` | **0** | `15 tests collected`; единственный `pytest.mark` — `skipif` на отсутствие `TEST_DATABASE_URL` (строка 144); новых skip/xfail нет |
| R10 | `probe_p24_boundary.py` | **0** | `P24_BOUNDARY_PASS: query 4000 accepted, 4001 rejected; suggestion free text 2001 rejected` |
| R11 | H-04-регресс: `verify_probes_r3.py` (447 checks) и `round4_probes.py` (517 checks) на новом коде | **0; 0** | `SUMMARY checks_passed=447 sections_failed=0`; `ROUND4_CHECKS=517` |

## 3. Независимые HTTP/DB-пробы (Verification Receipt)

Обновления проб (по требованию re-verify, зафиксировано): в `probe_real_flows.py` устаревшие ассерты round 1 заменены на post-fix ожидания (`HUNT_PLAN` Apply 200 → Discard после APPLIED 409; отдельная PROPOSED-карточка для Discard 200; `QUERY_DRAFT` — новая S4-ревизия + G4 PASS + 2 события); в `probe_harness_semantics.py` инвертирована устаревшая проверка «advanceKey должен отличаться от Orchestrator» → теперь проверяется совпадение. `probe_integration.py`, `probe_matrix.py`, `probe_p24_boundary.py` не менялись; добавлен `probe_r2_edges.py` (legacy/tampered refs + лимит 32 раунда).

| Проба | Exit | Результат |
| --- | ---: | --- |
| `probe_integration.py` | **0** | `FAILURES []`: реальная H-04 `HUNT_PLAN`-карточка → 200 (parent S3, G3 GO, новая ревизия); counterfactual → 200 (ещё одна ревизия); реальная `QUERY_DRAFT` из `simplify_aql` → 200 (новая S4-ревизия); `artifacts 5→8`, `events 0→6`, `gates 0→3` |
| `probe_real_flows.py` | **0** | **36/36 PASS**: все 7 видов через реальные turn'ы H-04; HUNT_PLAN 200 + новая S3-ревизия/G3/2 события/advanceKey; старая ревизия не изменена; replay/discard-after-applied 409; surface после Apply даёт 2 PROPOSED-карточки (принятый O-02), Discard отдельной PROPOSED → 200/409; QUERY_DRAFT 200 → новая S4-ревизия (`reworkRound=parent+1`), G4 PASS, +2 события, replay 409 без второй ревизии; HUNT_HYPOTHESIS/REPORT_DRAFT/MEMORY_CANDIDATE/NOTE×3/FIELD_MAPPING — 200, без записей в `hunting.*`/`memory.*`/`products.*`; egress 0 |
| `probe_matrix.py` | **0** | **42/42 PASS** без регресса: role 403+`COPILOT_APPLY_DENIED`, 404 не-владельцу/чужой тенант, 409 CAS/replay/not-ready/conflict, Not-ready `run_not_waiting_h1/h3`/`card_missing`, self-review H1/H3/FIELD_MAPPING 403+аудит, rollback после записи цели (HUNT_PLAN/QUERY_DRAFT/NOTE), Discard/roleless, NOTE `author=human`, AQL не исполняется |
| `probe_harness_semantics.py` | **0** | **10/10 PASS**: `validate_artifact_input` отвергает HUNT_PLAN; **`advanceKey == sha256("explicit|copilot:{id}")` == Orchestrator._advance_key** (и в событии); payload-ключи событий совпадают с Orchestrator; `TOOL_DECISION` нет, бюджет без изменений; run state не двигается; parent+child PROPOSED / surface=2 / latest=child; gate details без repairRound |
| `probe_r2_edges.py` (**new**) | **0** | **9/9 PASS**: legacy H-04-форма (`parent = hypothesisRef`) → 200, `parent_artifact_id = S3`; HUNT_PLAN одинаковое тело → детерминированные `reworkRound` 0→1→2; подделанный legacy `hypothesisRef` / неверный digest (legacy и canonical) → 409 `body_target_mismatch`; чужой по типу артефакт (S2 proposal) → 409 `parent_artifact_mismatch`; во всех 409 suggestion `PROPOSED`, `result_ref=null`, счётчики artifacts/gate/events без изменений; QUERY_DRAFT одинаковое тело 32 раза → rounds ровно `1..32`, +32 артефакта/+32 G4/+64 события; **33-й → 409 `revision_conflict`**, без записей, suggestion `PROPOSED`; старый артефакт не изменён |

## 4. P1-1 — закрыт (реальная карточка `HUNT_PLAN` применяется end-to-end)

- **Код:** `service.py:2224-2228` теперь кладёт в `CopilotHuntPlanBody` `parentArtifactId=artifact_id`, `parentArtifactDigest=artifact_digest` (S3 targetRef); `adapters.py:448-486` принимает каноническую форму и legacy-форму (`parent = targetRef.hypothesisRef`) с проверкой, что `parent_plan.hypothesisRef == targetRef.hypothesisRef`; `parent_artifact_id` новой ревизии всегда = S3 `target_artifact_id`.
- **Факт (`probe_real_flows.py`, `probe_integration.py`, `probe_r2_edges.py`):** свежий реальный turn `surface_run_artifact` создаёт карточку с `body.parentArtifactId == targetRef.artifactId` (S3) и совпадающим digest; Apply ANALYST → **200** `HARNESS_ARTIFACT`/S3/`GO`, новая `PROPOSED`-ревизия с `parent_artifact_id = S3`, `created_by=ANALYST_A`, digest = `resultRef.artifactDigest`; родительская строка (status/revision_id/digest/body) не изменена; ровно 1 G3 `GO FEASIBILITY_OK`; ровно 2 события (`ARTIFACT_APPENDED`, `GATE_RESULT`) с `advanceKey=sha256("explicit|copilot:{id}")`; `run.state` не изменён (осознанно); `hunting.hunt_hypotheses`, `memory.records`, `products.*` до=после; повтор → 409; legacy-форма (сохранённая старая карточка) → 200 с parent S3; подделанный `hypothesisRef`/неверный digest/чужой тип артефакта → 409 с `PROPOSED` и нулём частичных записей; Discard после APPLIED → 409, Discard отдельной PROPOSED-карточки → 200, повтор 409, цель не меняется.

## 5. P2-1 — закрыт (реальный `simplify_aql → Apply` создаёт новую S4-ревизию и G4)

- **Код:** `adapters.py:511-550` (HUNT_PLAN) и `:727-767` (QUERY_DRAFT): при совпадении digest с существующим артефактом run тело пересобирается с `reworkRound = base + bump`, `bump=1..32` (`_MAX_REVISION_ROUNDS=32`), до первого уникального digest; после `append` требуется `created=True`, иначе `409 COPILOT_APPLY_TARGET_CONFLICT` (`revision_conflict`) без записи gate/событий и с откатом suggestion.
- **Факт (`probe_real_flows.py`):** реальная карточка `QUERY_DRAFT` из `simplify_aql` (тот же запрос) → **200**, `resultRef.artifactId != sourceArtifactId`, `resultRef.artifactDigest != source`; новая строка `QUERY_DRAFT` `PROPOSED`, `parent_artifact_id = source`, `reworkRound = parent.reworkRound + 1`, query не изменён и не исполнялся; исходный артефакт не изменён; `+1` artifact, `+1` G4 `PASS QUERY_SAFETY_OK`, `+2` события с правильным `advanceKey`; повтор Apply → 409, вторая ревизия не создаётся.
- **Лимит/детерминизм (`probe_r2_edges.py`):** 32 последовательных одинаковых QUERY_DRAFT suggestion → `reworkRound 1..32` строго по порядку, `+32` артефакта / `+32` gate / `+64` события; 33-й → 409 `revision_conflict`, без записей и без аудита `APPLIED`, suggestion остаётся `PROPOSED`, родитель не изменён. Для `HUNT_PLAN` одинаковое тело даёт детерминированные раунды `0→1→2`.

## 6. P3-1 — закрыт (`advanceKey` совпадает с Orchestrator)

- `adapters.py:298-299`: `sha256("explicit|copilot:{suggestion_id}")`. `probe_harness_semantics.py` (10/10 PASS): оба ключа совпали с `Orchestrator._advance_key(idempotency_key=f"copilot:{id}")` и с `payload.advanceKey` событий `ARTIFACT_APPENDED`/`GATE_RESULT` (`explicit|copilot:...`).

## 7. P2-2 — принятый остаток (не новый дефект)

- Подтверждено пробами: Apply — human-endpoint, `PolicyGate`/бюджет не задействованы (`TOOL_DECISION`-событий нет, `budget_spent` без изменений); run state не переводится; родитель остаётся `PROPOSED` (surface после Apply отдаёт 2 PROPOSED-карточки — принято O-02; `latest_artifact` выбирает дочернюю); card views/S4_VIEW не пересоздаются; в `memory.*`/`products.*`/`hunting.*` записей нет. Engineer зафиксировал это в `docs/evidence/M12-apply-rework.md` как осознанное решение; `git diff` замороженных файлов = 0. Отклонение от `Orchestrator.advance` по-прежнему обосновано замороженной сигнатурой (`validate_artifact_input` отвергает HUNT_PLAN, `WAITING_HUMAN` блокируется) и не является обходом approval/self-review (H1/H3/FIELD_MAPPING self-review 403+аудит подтверждены).

## 8. Регресс и матрица

- `probe_matrix.py` 42/42: все 7 видов × happy/ошибка/повтор/роль; rollback после записи цели для HUNT_PLAN (forced `_finalize_apply` → 409, счётчики не меняются, suggestion PROPOSED, затем retry ровно один набор записей), QUERY_DRAFT, NOTE (исчезает `COPILOT_NOTE_APPLIED`), повтор → 409; self-review H1/H3 через существующие роуты → 403 + `HARNESS_SELF_REVIEW_DENIED`; FIELD_MAPPING self-review → 403 + `FIELD_SUGGESTION_REVIEW_DENIED`; 404/403/409 коды и аудит `COPILOT_APPLY_DENIED` без изменений.
- H-04-поведение: `test_m12_api.py`/`test_m12_core.py` в R1 зелёные; прежние независимые пробы 447 и 517 checks — exit 0; P2-4 границы 4000/4001 — exit 0; `test_long_valid_aql_2143_and_2100_chars_produce_suggestions` в R1 прошёл.

## 9. Что не проверялось / вне scope

- H-06 UI/Vitest/Playwright E2E — вне H-05 (UI не запускался).
- Полный `scripts/test.ps1 -DbTests -E2E` (все SQL probes/Playwright) не запускался; запускались целевые гейты §2 и перечисленные пробы.
- Живые QRadar/Threadlinqs/LLM/Vault/PII-правила — **P-4 BLOCKED** (как и ранее); все пробы с `socket_guard` (0 сети).
- Remote CI, merge в `main`/`m12-integration`, deploy — не выполнялись; после этого evidence-коммита в ветку добавлен только `docs/evidence/M12-apply-reverify.md`.

## 10. Артефакты проверки (вне repo, SHA-256)

`C:\Users\b.tole\AppData\Local\Temp\2\opencode\m12-05-verify\`:

- `probe_integration.py` — `EEEC87972DEB55606E785AB4A6F7483F9B9ADC430BEA518A3A22B444F1762553` (exit 0)
- `probe_real_flows.py` — `94DF8694992F7E71FC38C066B328DB923066C45B7E26F8574244B15E5273D28F` (exit 0; 36/36)
- `probe_matrix.py` — `30235586E3818B280D5BB2D59FA72281CB8FC3BA4B9F2C7F5D88F89DE8CC9156` (exit 0; 42/42)
- `probe_harness_semantics.py` — `D68C5A726384AA0B17A0A3F6325D97E1EF414AFE256C5D8333C3ADA4D158946E` (exit 0; 10/10)
- `probe_r2_edges.py` — `AC1AF6BB0815A62FDA2254B66039A100479369022000DB869B390996497021FC` (exit 0; 9/9)
- `probe_p24_boundary.py` — `B5DF609BDCD3EBCE173A22AF36F4201B98769B99CE39FA684D15F9007876CE49` (exit 0)
- логи: `r2-integration-probe.log` (`BC9636D0…`), `r2-real-flows-probe.log` (`05C8E576…`), `r2-matrix-probe.log` (`2DED1B56…`), `r2-harness-semantics-probe.log` (`041801F1…`), `r2-edges-probe.log` (`AF547577…`), `r2-h04-verify-probes.log` (`015D0CCF…`), `r2-h04-round4-probes.log` (`35697F28…`).

## 11. Итог

**READY.** P0 = 0, P1 = 0, P2 = 0 новых, P3 = 0 новых. P1-1 (реальная `HUNT_PLAN`-карточка → 409) и P2-1 (no-op QUERY_DRAFT) закрыты и подтверждены реальными turn→Apply пробами (HUNT_PLAN 200 с новой S3-ревизией/G3/событиями/advanceKey; QUERY_DRAFT 200 с новой S4-ревизией/G4/событиями; legacy-форма 200; подделанные/чужие ссылки 409 без записей; лимит 32 раунда → 409 `revision_conflict` без побочных записей). P3-1 закрыт (advanceKey == Orchestrator). Гейты: 480 pytest, 23 контрактных, ruff/mypy/lint-imports, OpenAPI additive/byte-stable, web lint/build, frozen/0043–0047 diff 0, сетевые токены 0, H-04-регресс 447+517 checks — все exit 0. P2-2 — задокументированный осознанный остаток, не блокер.
