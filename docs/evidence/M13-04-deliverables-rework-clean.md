# M13 H-04 — CLEAN rework (`/unslop`)

- **Ветка:** `m13-04-deliverables`, CLEAN-коммит (только этот evidence-файл) поверх `62d411a3025f555885e2bf0535d6e8fdbe11fc2a`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-04`.
- **Проверяемая дельта:** `2b1ada1..62d411a` — rework-правка Engineer (`apps/analyst-web/e2e/m11-demo.spec.ts` `+71/-3`, `docs/evidence/M13-04-deliverables-rework.md`).
- **Вердикт:** чистить нечего — **изменений кода нет**, только этот evidence-файл. `main` и `m13-integration` не тронуты; merge/push в них не выполнялся. Продукт-код, контракты, `generated.ts` и предыдущий evidence не изменялись.

## Что проверено в `apps/analyst-web/e2e/m11-demo.spec.ts` (дельта `2b1ada1..62d411a`)

- **Комментарии:** в дельте добавлен ровно один комментарий — why-комментарий перед `isApprovedM13ExportSourceRefsDelta`:
  `M13 H-04 / OQ-05 (H-01 §2): the only owner-approved non-additive OpenAPI delta is ExportOut.source_refs.items changing from SourceRefOut $ref to the two-ref anyOf.`
  Он объясняет неочевидное бизнес-ограничение (единственная утверждённая неаддитивная дельта контракта), а не пересказывает код, — **сохранён намеренно**. Комментариев-пересказов, баннеров и «Added for X» в дельте нет.
- **Импорты:** новых импортов нет; используются существующие `fs`, `path`, `spawnSync`, `test`/`expect` и существующий хелпер `writeArtifact`.
- **Мёртвый код / unused:** отсутствует. Все новые символы используются: `M13_APPROVED_SOURCE_REFS_ITEMS_POINTER` (в `…_REMOVED_POINTER` и `valueAt`), `M13_APPROVED_SOURCE_REFS_REMOVED_POINTER` (в `acceptedDeltas`), `isApprovedM13ExportSourceRefsDelta` (в условии `acceptedDeltas`), локальные `valueAt`, `isExactRef`, `baseItems`, `currentItems`, `currentRecord`, `currentKeys`, `anyOf`.
- **Логика allowlist и ассерты не трогались:** `removedCount` не изменён; exact-shape проверка (`base` ровно `{"$ref":"#/components/schemas/SourceRefOut"}`; `current` ровно `{"anyOf":[{"$ref":"…#/SourceRefOut"},{"$ref":"…#/HarnessArtifactRefOut"}]}`) и `expect(unexpectedRemoved).toEqual([])` сохранены как есть. Вывод артефактов `contracts/openapi-removed.txt` (непринятые removed-пути) и `contracts/accepted-m13-deltas.txt` (принятая дельта) не изменялся.
- **Прочие части `m11-demo.spec.ts`:** вне дельты не изменялись; `git diff --exit-code 62d411a -- apps/analyst-web/e2e/m11-demo.spec.ts` → **exit 0**.

## Diffstat чистки (`62d411a..CLEAN`)

| Файл | +/- |
|---|---|
| `docs/evidence/M13-04-deliverables-rework-clean.md` | новый |

## Проверки (фактические exit codes и счётчики)

Все команды выполнялись из корня worktree. Для DB-проверок заданы `TEST_DATABASE_URL=postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test`.

| # | Команда | Exit | Фактический результат |
| --- | --- | --- | --- |
| C1 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без ошибок |
| C2 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` | **0** | `0048 (head)`; `M3 test database prepared at head 0048.` (свежая БД) |
| C3 | `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts` (после C2) | **0** | `2 passed (30.7s)`: timeline/gates тест (18.0s) и `M11-08: OpenAPI is additive and generated.ts is byte-stable` (2.4s) |
| C4 | `uv run --directory backend pytest -q tests/test_m13_deliverables.py tests/test_openapi_contract.py` | **0** | `20 passed, 1 warning in 10.37s` (11 H-04 + 9 contract; DB-тесты не скипались, т.к. URL'ы заданы) |
| C5 | `git diff --exit-code 62d411a -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | генераты не менялись (в т.ч. после Playwright-прогона, который вызывает `generate:api`) |
| C6 | `git diff --check` | **0** | whitespace-ошибок нет |

## Примечания

- Поведение, allowlist, ассерты и имена символов не менялись — код не редактировался.
- Полный `scripts/test.ps1` не запускался (по регламенту — targeted; полный гейт уже exit 0 у Engineer, VERIFY round 2 повторит).
- Дальше: `git push origin m13-04-deliverables` → VERIFY round 2 → REVIEW (Chief of Staff).
