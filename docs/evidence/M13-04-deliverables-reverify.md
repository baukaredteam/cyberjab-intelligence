# M13 H-04 — независимая верификация, раунд 2 (Verifier)

- **Вердикт: READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 3 advisory. Блокер раунда 1 (P1-1, strict-additive gate в `m11-demo.spec.ts`) закрыт точечной test-only правкой; полный гейт `scripts\test.ps1 -DbTests -E2E` → **exit 0** в одном прогоне.
- **Верифицированный кандидат:** ветка `m13-04-deliverables` @ `941ecc16e80be325ac3e0b6fa881dfa3007623e5` (`origin/m13-04-deliverables` совпадает), база `0f262f0ceb9e63f55fe24ee999b5f2ca0dd09b5e` (`m13-integration`, merge H-03, head `0048`). Этот verify-файл добавляется отдельным docs-коммитом поверх `941ecc1`; product-код, тесты и контракты не изменялись.
- **Состав кандидата:** `78887ac` (код/тесты/OpenAPI/`generated.ts` H-04) + `c0fd693`/`80e96eb` (evidence H-04/CLEAN) + `2b1ada1` (verify раунда 1) + `62d411a` (test-only rework: `m11-demo.spec.ts` + evidence) + `941ecc1` (CLEAN rework evidence).
- **Окружение:** Windows, локальный PostgreSQL 18, disposable `cyberjab_test`; рантайм-роль `cyberjab_app`, миграции/фикстуры/cleanup — `cyberjab_migrator`. Секреты и сырые логи не приводились.

## 1. Дельта 80e96eb..941ecc1 и замороженные зоны

| Команда | Exit | Ключевой результат |
| --- | --- | --- |
| `git status --porcelain=v1 -b` (до verify-коммита) | **0** | worktree чист, `HEAD = origin/m13-04-deliverables = 941ecc1` |
| `git diff --name-only 80e96eb..941ecc1` | **0** | ровно 4 файла: `apps/analyst-web/e2e/m11-demo.spec.ts` + `docs/evidence/M13-04-deliverables-{rework,rework-clean,verify}.md` |
| `git diff --exit-code 80e96eb..941ecc1 -- backend contracts apps/analyst-web/src` | **0** | 0 изменений: product-код, миграции, контракты, `generated.ts` побайтно равны ранее проверенному `80e96eb` |
| `git diff --exit-code 80e96eb..HEAD -- backend contracts apps/analyst-web/src` | **0** | то же для HEAD |
| `git diff --check 80e96eb..HEAD` | **0** | whitespace-ошибок нет |
| `git diff --exit-code 941ecc1 -- apps/analyst-web/e2e/m11-demo.spec.ts` | **0** | `941ecc1` — только docs, spec не менялся |

Следствие: независимые runtime-пробы раунда 1 (`PROBE_OK checks=119`, `CLEANUP_OK left=0`) и контрактная дельта (`checks=50`) остаются в силе, поскольку product-код и контракты побайтно те же. Дополнительно перезапущена сокращённая контрактная сверка `0f262f0` vs текущий `openapi.json`: **`CONTRACT_DELTA checks=34 failed=0`**, exit **0** (removed paths/schemas = 0; added path только `/api/analyst/v1/deliverables` GET; added schemas `DeliverableOut`, `DeliverableRevisionOut`, `HarnessArtifactRefOut`; изменён только `ExportOut`, и в нём только `source_refs.items` → `anyOf [SourceRefOut, HarnessArtifactRefOut]`; 9 frozen DTO идентичны; `additionalProperties=false` у новых схем; `product_type.enum` из трёх типов).

## 2. Аудит allowlist в `apps/analyst-web/e2e/m11-demo.spec.ts`

Правка `62d411a` (`+71/-3`) не меняет `removedCount` (строки 361–384) и добавляет:

- `M13_APPROVED_SOURCE_REFS_ITEMS_POINTER = "/components/schemas/ExportOut/properties/source_refs/items"`, `…_REMOVED_POINTER = "…/items/$ref"` (строки 386–388);
- `isApprovedM13ExportSourceRefsDelta(base, current)` (строки 392–438): `base` в этом pointer'е — ровно `{"$ref":"#/components/schemas/SourceRefOut"}` (один ключ `$ref`); `current` — объект ровно с одним ключом `anyOf`, массив ровно из двух элементов, каждый — ровно `{"$ref": …}`: сначала `#/components/schemas/SourceRefOut`, затем `#/components/schemas/HarnessArtifactRefOut`;
- в тесте M11-08 (строки 851–867): `acceptedDeltas` непуст только если pointer `…/items/$ref` реально есть в `removed` **и** `isApprovedM13ExportSourceRefsDelta(base, current) === true`; `unexpectedRemoved = removed.filter(p => !acceptedDeltas.includes(p))`; проверка осталась строгой — `expect(unexpectedRemoved).toEqual([])`; в артефакты пишутся `contracts/openapi-removed.txt` (непринятые) и `contracts/accepted-m13-deltas.txt` (принятые).

**Независимая негативная проба** (временный скрипт Verifier вне репозитория; извлекает точные функции из файла ветки, файлы ветки не менялись): **`PROBE checks=19 failed=0`**, exit **0**.

| Сценарий | Ожидание | Факт |
| --- | --- | --- |
| реальные base `786a689` vs current `941ecc1` | pass, accepted = 1 | pass, accepted = 1, unexpected = `[]` |
| утверждённая дельта + удалённое свойство `ExportOut.source_refs.title` | fail | fail, unexpected = `[…/source_refs/title]` |
| утверждённая дельта + удалённая схема `ProductOut` | fail | fail, unexpected = `[/components/schemas/ProductOut]` |
| `anyOf` из 3 refs / обратный порядок / неверный второй `$ref` | fail | fail, accepted = 0, pointer остаётся в unexpected |
| лишний ключ в элементе `anyOf` / в `current.items` / в `base.items` | fail | fail |
| `base.items` с другим `$ref` | fail | fail |
| та же замена по другому pointer'у (`Other/items/$ref`) | fail | fail, unexpected = `[/components/schemas/Other/items/$ref]` |
| `current.items` = `null` / массив / отсутствует | fail | fail |
| `anyOf` не массив | fail | fail |
| форма неверна, но pointer удалён | fail, accepted = 0 | fail, pointer в unexpected |
| без дельты (`$ref` на месте) / `base.items` отсутствует / `anyOf` + `$ref` одновременно | pass, accepted = 0 (ничего не удалено) | pass, accepted = 0 |

Артефакты реальных прогонов (standalone и полный гейт): `contracts/openapi-removed.txt` = `0\n` (3 байта), `contracts/accepted-m13-deltas.txt` = `1\n/components/schemas/ExportOut/properties/source_refs/items/$ref\n` (66 байт).

## 3. Standalone (свежая БД)

| # | Команда | Exit | Фактический результат |
| --- | --- | --- | --- |
| S1 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` | **0** | `new match revisions: 12`; `0048 (head)`; `M3 test database prepared at head 0048.` |
| S2 | `pnpm --dir apps/analyst-web exec playwright test e2e/m11-demo.spec.ts` | **0** | `2 passed (31.6s)`: timeline/gates (18.7s) и `M11-08: OpenAPI is additive and generated.ts is byte-stable` (2.4s) |

## 4. Полный гейт — PASS (exit 0)

Команда: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` (12:25:31–12:43:10 локального времени) → **exit 0**.

| Этап | Фактический результат |
| --- | --- |
| SQL probes | **PASS**: 21 строка `ALL … CHECKS PASSED` (0027 assessment, 0027 review policy, 0028–0037, 0040–0048, включая `ALL 0048 INTEL NOTIFICATION CHECKS PASSED`); `ERROR:`-строки в логе — ожидаемые негативные проверки самих probe-скриптов |
| Backend pytest | **PASS**: `1878 passed, 2 warnings in 812.88s (0:13:32)` |
| Vitest | **PASS**: `Test Files 22 passed (22)`, `Tests 139 passed (139)` |
| Playwright | **PASS**: `20 passed (3.1m)`; M11-08 оба теста зелёные, флейков/ретраев нет |
| Итог скрипта | `All requested test suites passed.` → `FULL_GATE_EXIT=0` |

## 5. Targeted, регресс, линтеры, генерация

| # | Команда | Exit | Фактический результат |
| --- | --- | --- | --- |
| T0 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` (после гейта) | **0** | `0048 (head)`; `M3 test database prepared at head 0048.` |
| T1 | `uv run --directory backend pytest -q tests/test_m13_deliverables.py tests/test_m13_intel_notifications.py tests/test_m12_api.py tests/test_0048_intel_notification.py tests/test_m5a_export.py tests/test_m5b_delivery_feedback.py tests/test_m5b_sla.py tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py` | **0** | `98 passed, 1 warning in 74.49s (0:01:14)` |
| T2 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| T3 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| T4 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| T5 | `uv run --directory backend python export_openapi.py` | **0** | SHA-256 `openapi.json` до/после: `de77bcb0ac3e37e3ba1c02a7a09d69e4e8866a4d03d34950b042b081d72df777` = `…df777` (byte-stable) |
| T6 | `pnpm --dir apps/analyst-web run generate:api` | **0** | SHA-256 `generated.ts` до/после: `f665da61499d718694ff7777da6d0cca5a42051d34da50abe9c5f0cc5a4e4ffa` = `…a4e4ffa` (byte-stable) |
| T7 | `git diff --exit-code -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | diff пуст после обеих регенераций |

## 6. Denylist

- В окружении `DENYLIST_TERMS` и `DENYLIST_FILE` **не заданы**, `.denylist-terms` отсутствует. Официальный скан `node scripts\denylist-scan.mjs --require-all docs/evidence` → **exit 2**, `No denylist configured...` — ограничение окружения, не дефект H-04.
- Ручной эвристический скан добавленных строк (11 шаблонов: ключи OpenAI/AWS/GitHub/Slack, private key, URL-креды, присвоения password/secret/api-key/token, Bearer, vault-URI, denylist-assignment):
  - `80e96eb..941ecc1` (rework + CLEAN rework): 260 добавленных строк → **0 совпадений**;
  - `2b1ada1..941ecc1`: 173 строки → **0 совпадений**;
  - `0f262f0..941ecc1` (полный diff базы): 2809 строк → **0 совпадений**.
- Ручной скан не заменяет приватный denylist в CI/H-08.

## 7. Замечания (P3, advisory) и что не проверялось

- **P3-1 (предусловие чистоты БД, не флейк):** повторный standalone на той же БД без `m3-e2e-prepare.mjs` детерминированно падает раньше на cancel-path (`Ожидалось RUNNING, получено CANCELLED` из-за оставшегося run'а). Полный гейт сам пересобирает БД перед Playwright; в этом прогоне standalone и гейт шли на свежей БД.
- **P3-2 (намеренная узость allowlist):** любая будущая не-additive дельта OpenAPI (например, H-06 `FeedbackOut.status`) снова уронит M11-08 до явного owner-approved расширения allowlist — это ожидаемое поведение strict-additive gate, не дефект.
- **P3-3:** официальный приватный denylist недоступен в окружении (см. §6).
- **Не проверялось:** живой CI/deploy/staging; внешние провайдеры/LLM/SIEM; scope H-05/H-06/H-07/H-08 (экспортные ветки HUNT/INTEL, MD `render_document`, триаж, UI, новые E2E); повтор полного набора 119 runtime-проб (product-код побайтно равен `80e96eb`, где они пройдены). Merge/push в `main` или `m13-integration` и deploy не выполнялись.
