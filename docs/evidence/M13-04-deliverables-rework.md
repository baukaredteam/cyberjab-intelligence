# M13 H-04 — REWORK round 1 (P1-1 VERIFY): M11-08 additive gate принимает утверждённый `ExportOut.source_refs` union

- **Ветка / worktree:** `m13-04-deliverables` (`origin/m13-04-deliverables`) / `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-04`.
- **Кандидат до правки:** `2b1ada1d9315a56ef959ae0bb9ba55ac108a8403` (docs-коммит Verifier поверх `80e96eb`; код H-04 = `78887ac`), база `0f262f0ceb9e63f55fe24ee999b5f2ca0dd09b5e` (`m13-integration`).
- **Статус:** P1-1 закрыт точечной test-only правкой; полный гейт `scripts\test.ps1 -DbTests -E2E` → **exit 0**. `main` и `m13-integration` не изменялись; merge/push в них не выполнялся.

## Причина (VERIFY §5–§6)

`scripts\test.ps1 -DbTests -E2E` падал на `apps/analyst-web/e2e/m11-demo.spec.ts:783-799` (`M11-08: OpenAPI is additive and generated.ts is byte-stable`): `removedCount` рекурсивно считает удалением любой исчезнувший JSON-pointer, а осознанная замена H-04

- было (base `786a689`): `ExportOut.properties.source_refs.items = {"$ref":"#/components/schemas/SourceRefOut"}`
- стало (current): `ExportOut.properties.source_refs.items = {"anyOf":[{"$ref":"#/components/schemas/SourceRefOut"},{"$ref":"#/components/schemas/HarnessArtifactRefOut"}]}`

удаляет старый pointer `/components/schemas/ExportOut/properties/source_refs/items/$ref`. Это owner-approved расширение H-04 / OQ-05 (H-01 §2), а не регресс: `removed` был ровно `["/components/schemas/ExportOut/properties/source_refs/items/$ref"]`.

## Изменение (test-only, 1 файл)

`apps/analyst-web/e2e/m11-demo.spec.ts` — `+71 / -3`; других изменений кода/контрактов/тестов нет.

- `removedCount` **не изменён**; глобальная строгость сохранена.
- Рядом добавлены константы pointer'а и pure-функция `isApprovedM13ExportSourceRefsDelta(base, current)` (why-комментарий: M13 H-04 / OQ-05 / H-01 §2). Она возвращает `true` **только** при одновременном выполнении всех условий:
  - pointer ровно `/components/schemas/ExportOut/properties/source_refs/items`;
  - в `base` там ровно `{"$ref":"#/components/schemas/SourceRefOut"}` (один ключ `$ref`);
  - в `current` там объект ровно с одним ключом `anyOf` — массив из ровно двух `$ref`: `#/components/schemas/SourceRefOut`, затем `#/components/schemas/HarnessArtifactRefOut`.
- В тесте M11-08: `acceptedDeltas` непуст только если pointer `…/items/$ref` реально присутствует в `removed` **и** `isApprovedM13ExportSourceRefsDelta(base, current) === true`; `unexpectedRemoved = removed.filter(p => !acceptedDeltas.includes(p))`; проверка осталась строгой: `expect(unexpectedRemoved).toEqual([])`. Любой другой removed-путь или любая иная форма base/current → pointer не принимается → тест падает как прежде.
- Артефакты (в `M1_ARTIFACTS_DIR/contracts/`, секретов нет):
  - `contracts/openapi-removed.txt` → `0\n` (непринятые removed-пути; после правки — 0);
  - `contracts/accepted-m13-deltas.txt` → `1\n/components/schemas/ExportOut/properties/source_refs/items/$ref\n` (единственная принятая дельта).
- Не изменялись: продуктовый код, миграции, `contracts/`, `generated.ts`, другие e2e-спеки, прочие проверки в `m11-demo.spec.ts`, evidence H-01…H-03.

## TDD RED → GREEN

- **RED** (до правки, свежая БД `0048`): `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts` → **exit 1**, `1 failed, 1 passed (28.7s)`; упал только `m11-demo.spec.ts:799` с `received: ["/components/schemas/ExportOut/properties/source_refs/items/$ref"]`.
- **GREEN** (после правки): те же команды на свежей БД → **exit 0**, `2 passed` (два прогона подряд, см. таблицу).

## Проверки (фактические exit codes и счётчики)

Все команды выполнялись из корня worktree; для DB-проверок заданы `TEST_DATABASE_URL=postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test`.

| # | Команда | Exit | Фактический результат |
| --- | --- | --- | --- |
| R1 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` (перед standalone #1) | **0** | `0048 (head)`; `M3 test database prepared at head 0048.` |
| R2 | `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts` (standalone #1) | **0** | `2 passed (31.4s)`: оба теста M11-08, включая `OpenAPI is additive and generated.ts is byte-stable` |
| R3 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` (перед standalone #2) | **0** | `0048 (head)`; `M3 test database prepared at head 0048.` |
| R4 | `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts` (standalone #2, стабильность) | **0** | `2 passed (31.6s)` |
| R5 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` (полный гейт) | **0** | 17:53; SQL probes **PASS** (21 строка `ALL … CHECKS PASSED`, 0027–0048, включая оба probe 0027); pytest **`1878 passed, 1 warning in 824.76s (0:13:44)`**; vitest **`Test Files 22 passed (22)`, `Tests 139 passed (139)`**; Playwright **`20 passed (3.1m)`**; `All requested test suites passed.` |
| F1 | `pnpm --dir apps/analyst-web lint` | **0** | без ошибок |
| F2 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 22 passed (22)`, `Tests 139 passed (139)` |
| F3 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`; `✓ built in 400ms` |
| B1 | `uv run --directory backend pytest -q tests/test_m13_deliverables.py tests/test_openapi_contract.py` | **0** | `20 passed, 1 warning in 10.63s` (11 H-04 + 9 contract; с заданными URL — 6 DB-тестов H-04 не скипаются) |
| B2 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| B3 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| B4 | `uv run --directory backend lint-imports` | **0** | `Analyzed 210 files, 838 dependencies.`; `Contracts: 2 kept, 0 broken.` |
| G1 | `pnpm --dir apps/analyst-web run generate:api`; `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0 / 0** | SHA-256 `generated.ts` до/после: `f665da61499d718694ff7777da6d0cca5a42051d34da50abe9c5f0cc5a4e4ffa` = `…a4e4ffa`; diff пуст |
| G2 | `git diff --check` | **0** | whitespace-ошибок нет |

## Примечания

- Standalone #2 выполнялся на свежепересобранной БД (`R3`): повторный запуск на той же БД без `m3-e2e-prepare.mjs` детерминированно падает раньше на шаге cancel-path (`Ожидалось RUNNING, получено CANCELLED` из-за оставшегося с прошлого прогона run'а) — это предусловие чистоты БД, а не флейк и не связано с правкой. Полный гейт сам пересобирает БД перед Playwright (`scripts/test.ps1`).
- Первый targeted pytest запуск без `TEST_DATABASE_URL(_MIGRATOR)` дал `14 passed, 6 skipped`; после задания URL'ов — `20 passed` (см. B1).
- Не выполнялось: merge и push в `main`/`m13-integration`, deploy, живой CI/staging, внешние провайдеры; официальный denylist не настраивался (в окружении не задан). Дальше: commit + `git push origin m13-04-deliverables` → CLEAN → VERIFY round 2 → REVIEW.
