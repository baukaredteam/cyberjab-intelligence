# M13 H-08 — CLEAN (`/unslop`)

- **Ветка:** `m13-08-gate`; база дельты `6c02f84c51e0f48d61ab065de34a8e077a6beb4b` (`m13-integration`, merge H-07); голова до чистки `d37d886a4ca22fbb601e05d81e5946bd72f9d04c` (test `1169c0d`, docs `d37d886`).
- **CLEAN-коммит кода:** нет — чистить нечего; код не изменялся. Поверх `d37d886` — только этот evidence-коммит.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-08`.
- `main` и `m13-integration` не тронуты; merge/push в них не выполнялся. `docs/evidence/M13-gate.md`, production-код, контракты, `generated.ts`, `scripts`, `ci`, чужие тесты не изменялись.

## Diffstat чистки

| Файл | +/- |
|---|---|
| `docs/evidence/M13-gate-clean.md` | новый (только evidence) |

## Что проверено в трёх новых файлах H-08 (`1169c0d`)

- **`apps/analyst-web/e2e/m13-cti-loop.spec.ts` (1339 строк) — комментариев 6 блоков, все why-инварианты, оставлены намеренно:**
  - L32–33 — фиксированная UUID-семья из фикстуры + роли (reviewer — автор обоих `HUNT_REPORT`, analyst — второй человек);
  - L64 — canary-префикс собирается в рантайме, чтобы в коммит не попал секретоподобный литерал;
  - L207–213 — JSDoc `cleanupSql`: почему immutable/guard-триггеры отключаются только внутри одной транзакции и baseline не затрагивается;
  - L369–370 — почему `SK_PREFIX` требует начало токена (имена классов вроде `copilot-ask-report` — не секреты);
  - L1009–1010 — почему в полном прогоне допускаются чужие `HUNT_REPORT`-карточки из соседних спеков (общая БД), свои обе обязаны присутствовать;
  - L1268 — почему строка `triage-status` (длинный UUID актора) тоже проверяется на 360px.
  - Пересказов кода, секционных баннеров, закомментированного кода нет. Неиспользуемых импортов/переменных/хелперов нет: eslint и `tsc --noEmit` (`noUnusedLocals`, `noUnusedParameters`, `include: e2e`) — 0 замечаний. Все типы (`Me`, `Customer`, `SourceRef`, `ProductRevision`, `IntelNotificationOut`, `ExportOut`, `FeedbackOut`, `DeliveryOut`, `DeliverableOut`, `ErrorBody`, `Counters`, `PageGuard`, `ArtifactRef`) и все хелперы (`sqlText`, `sqlJson`, `counterSnapshot`, `cleanupSql`, `attachGuard`, `pathnameOf`, `expectGuardClean`, `domSnapshot`, `assertDomHygiene`, `overflowMetrics`, `assertNoHorizontalOverflow`, `assertBoxInsideViewport`, `intelCard`, `huntCard`, `refLine`, `artifactLine`) используются. Дублирующая DOM-проверка в шаге «Repeat triage…» — часть ассертов, не тронута.
- **`apps/analyst-web/e2e/fixtures/m13-hunt-report.sql` (302 строки) — комментарии только в шапке (L1–19) и L111:**
  - шапка — provenance (synthetic H-08, запуск от `cyberjab_migrator` через `executeSql`), rationale фиксированной UUID-семьи (`00000000-0000-4000-8000-000000130*`: идемпотентность и точечный teardown), состав фикстуры (H3 ACCEPT с `expectedArtifactDigest`/`productId`/`productRevisionId`, обратный порядок refs, битый продукт без gate для 409 `PROVENANCE_MISMATCH`, чужой tenant для 404), граница отключения триггеров;
  - L111 — почему `SET CONSTRAINTS ALL IMMEDIATE` перед re-enable (сброс отложенных FK-событий revision-pointer).
  - Внутри SQL-запросов комментариев нет; SQL-семантика, запросы, данные, порядок и имена не изменялись.
- **`backend/tests/test_m13_contracts.py` (802 строки) — комментарии:**
  - docstring L1–19 — rationale независимости от git/CI (эталон `1d10236` вшит списками имён и SHA-256; backend CI без `node_modules` проверяет pinned SHA-256, frontend CI делает `generate:api` + `git diff --exit-code`);
  - L50–51 — почему путей 4, а операций 5 (у `intel-notifications` есть `get` и `post`);
  - L512 — инвариант «каждый существующий path item байт-идентичен базе `1d10236`»;
  - L579–580 — `ProductDraftForm` отсутствует в контракте, все 207 базовых схем покрыты общим хешем;
  - L673–674 — восстановление базовой `items`-схемы `ExportOut` даёт базовый хеш (единственное отличие — `source_refs.items`);
  - L718–719 — снятие трёх аддитивных полей `FeedbackOut` и возврат `const: "DRAFT"` дают базовый хеш;
  - L795–797 — почему в backend CI проверяется pinned digest, а не регенерация.
  - Пересказов кода нет. Неиспользуемых импортов (`copy`, `hashlib`, `json`, `shutil`, `subprocess`, `tempfile`, `Path`, `Any`, `cast`, `create_app`, `create_operator_app`, `build_settings`) и мёртвых хелперов нет: ruff и mypy — 0 замечаний. Списки путей/схем/хэшей, ассерты и имена тестов не изменялись.

## Проверки (фактические exit codes и счётчики; HEAD `d37d886`, код не менялся)

| # | Команда | Exit | Результат |
|---|---|---|---|
| G1 | `EXPECTED_HEAD=0048 node scripts\m3-e2e-prepare.mjs` | **0** | downgrade base → upgrade 0048 → seed → fixtures → recompute relevance; `0048 (head)`, `M3 test database prepared at head 0048.` |
| G2 | `uv run --directory backend pytest -q tests/test_m13_contracts.py` | **0** | `8 passed, 1 warning in 4.03s` (warning — сторонний `StarletteDeprecationWarning`) |
| G3 | `pnpm --dir apps/analyst-web lint` | **0** | `$ eslint .`, без замечаний |
| G4 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 25 passed (25)`, `Tests 201 passed (201)` |
| G5 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`: `✓ 207 modules transformed`, `✓ built in 389ms` (только warning о размере чанка >500 kB) |
| G6 | `pnpm --dir apps/analyst-web exec playwright test e2e/m13-cti-loop.spec.ts` (после fresh prepare G1) | **0** | `ok 1 … (5.6s)`, `ok 2 … (4.2s)`, `2 passed (19.0s)` |
| B1 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| B2 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| B3 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| D1 | `git diff --exit-code 6c02f84 -- contracts apps/analyst-web/src/api/generated.ts backend/app backend/alembic scripts .github/workflows/ci.yml` | **0** | пусто |
| D2 | `git diff --check` | **0** | пусто |
| D3 | `git push origin m13-08-gate` | **0** | после evidence-коммита; `HEAD == origin/m13-08-gate`, worktree чист |

## Примечания

- Код H-08 не изменялся; логика, порядок шагов, ассерты, `data-testid`, селекторы, имена/значения фикстур, SQL-семантика и helper-контракты идентичны `d37d886` по построению.
- Полный `scripts/test.ps1` в CLEAN не повторялся (по брифу — зона Verifier); evidence `docs/evidence/M13-gate.md` в силе.
- Дальше: VERIFY → REVIEW → merge в `m13-integration`.
