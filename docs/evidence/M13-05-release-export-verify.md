# M13 H-05 — независимая верификация (Verifier)

- **Вердикт: READY** — P0 = 0, P1 = 0, P2 = 0, P3 = 5 advisory (все вне блокировки).
- **Проверенный HEAD:** `5713e44b94ad9c2b72d2a61e3352e4a9ba187ee7` (`origin/m13-05-release-export` = HEAD), ветка `m13-05-release-export`, worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-05`; worktree чист.
- **База:** `713c5c9820ba4b3e91dc860e01b25320c3dc5895` (`m13-integration`, merge H-04, head `0048`).
- **Коммиты кандидата:** `89d0de6` (feat: `release.py` + `test_m13_release_export.py`), `cb65c0b` (evidence), `2b124bf` (test-only rework M11 + evidence), `10b4cbd` (CLEAN), `5713e44` (CLEAN evidence). Мой docs-коммит поверх `5713e44` добавляет только этот файл; product-код, тесты, контракты не менялись.
- **Окружение:** Windows, локальный disposable PostgreSQL 18 `cyberjab_test` (head `0048`); HTTP-пробы — `cyberjab_app` (RLS активна, `rolbypassrls = false`), seed/cleanup/аудит — `cyberjab_migrator`.

## 1. Дифф и замороженные файлы

| # | Команда | Exit | Факт |
| --- | --- | --- | --- |
| D1 | `git status --porcelain=v1 -b` | **0** | чисто; `## m13-05-release-export...origin/m13-05-release-export`, `HEAD = origin = 5713e44` |
| D2 | `git diff --stat 713c5c9..HEAD` | **0** | 7 файлов, `+2804 / −23`: `backend/app/modules/products/release.py` (+200/−13), `backend/tests/test_m13_release_export.py` (+2419, новый), `backend/tests/test_m11_report_memory.py`, `backend/tests/test_m11_runtime_probes.py`, `docs/evidence/M13-05-release-export{,-rework,-clean}.md` |
| D3 | `git diff --exit-code 713c5c9..HEAD -- contracts apps/analyst-web/src/api/generated.ts backend/alembic backend/app/modules/harness backend/app/modules/hunting backend/app/modules/copilot backend/app/modules/memory backend/app/modules/relevance backend/app/modules/customers backend/app/modules/products/service.py backend/app/modules/products/delivery.py backend/app/modules/products/feedback.py backend/app/modules/products/models.py backend/app/modules/products/intel_notifications.py` | **0** | 0 изменений; `contracts/analyst/openapi.json` и `generated.ts` не тронуты; миграции/замороженные модули не тронуты |
| D4 | `git diff --check` | **0** | whitespace-ошибок нет |
| D5 | `git diff --exit-code 2b124bf..HEAD -- backend/tests/test_m11_report_memory.py backend/tests/test_m11_runtime_probes.py` | **0** | M11-тесты после rework не менялись (CLEAN их не касался) |

## 2. CLEAN `10b4cbd` — AST-проверка

Сравнение `git show 2b124bf:<path>` и `git show 10b4cbd:<path>`: `ast.parse` → удаление докстрингов модуля/классов/функций → `ast.dump` equality.

| Файл | Результат | Что удалено |
| --- | --- | --- |
| `backend/app/modules/products/release.py` | **AST_EQ = True** | только 2 докстринга (`_intel_source_refs`, `_hunt_source_refs`) |
| `backend/tests/test_m13_release_export.py` | **AST_EQ = True** после удаления 4 мёртвых module-assign | `USERS`, `BRIEF_DIGEST`, `ARTIFACT_DIGEST_B`, `HEADERS_AUTHOR_A` (в `2b124bf` у каждого `loads = 0`, `stores = 1`); докстринг `_new_match_revision`, 7 comment-баннеров, 2 комментария; 117 top-level statements до и после; логика/ассерты не изменены |

`git diff --numstat 2b124bf..10b4cbd`: `release.py 0/2`, `test_m13_release_export.py 0/27` — только удаления.

## 3. Rework `2b124bf` — аудит test-only правок

| Файл | Что изменено | Что сохранено/подтверждено |
| --- | --- | --- |
| `backend/tests/test_m11_report_memory.py` (`test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500`) | добавлена проверка `created_by == REVIEWER_A`; export-запрос теперь от `reviewer` (автор H3-ревизии) и ожидает `403 FORBIDDEN` вместо старого `409 NOT_APPROVED` | legacy `GET /products` → 200 и `[legacy_product_id]`, `HUNT_REPORT` не в списке; `GET /products/{hunt}` → 404; `GET /exports` → 200 `[]`; нет `SAWarning` |
| `backend/tests/test_m11_runtime_probes.py` (`test_probe_memory_only_after_h3_and_hunt_report_zero_deliveries`) | те же правки ожидания: `created_by == REVIEWER_A`, экспорт от `reviewer` → `403 FORBIDDEN` | legacy list 200 `[]`, by-id 404, `/exports` 200 `[]`, `/deliveries` 200 `[]`, `refused_delivery` 404 |

- Успешный HUNT-экспорт (H3 `ACCEPT` → 200 md/json, идемпотентность, provenance-негативы) покрыт `test_m13_release_export.py` (`test_hunt_export_happy_md_json_idempotent_and_exact_payload` и др.) — прогон ниже зелёный.
- В `2b124bf` и `test_m13_release_export.py` нет `pytest.mark.skip/xfail`; единственный `pytest.mark.skipif` — стандартный env-гейт `TEST_DATABASE_URL(_MIGRATOR)` (`test_m13_release_export.py:133`), с заданным окружением skipped = 0.

## 4. Независимые HTTP/DB-пробы (собственный harness, вне репозитория)

Скрипт: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\verify-m13-05\probe_m13_05.py` (в репозиторий не добавлялся). Своё пространство UUID `…16xxxx`, собственный seed/cleanup (в `finally`; после прогона остаток в БД по namespace = 0). Драйв через `TestClient(create_app(development, mock, dev identity))` → реальный app-role `cyberjab_app` + RLS; проверки строк — под `cyberjab_migrator`.

**Результат:** `PROBE_OK checks=556 failed=0`, **exit 0**, 134 HTTP-запроса в логе.

### 4.1 `INTEL_NOTIFICATION`

| Ветка / негатив | Ожидание | Факт |
| --- | --- | --- |
| Не-автор экспортирует head: `[report, match]`, md | 200; `content_digest = canonical_digest(payload)`; payload = `{schema: product-export/v1, customer_id, product_id, revision_id, revision_no: 1, title, body, format, source_refs}`; `source_refs = [report, match]` | PASS; md-тело побайтно = `# title\n\nbody\n\n## Source refs\n\n- report: <rev> (<digest>)\n- match: <mr> (<digest>)\n`; `Content-Disposition product-<id>-rev-1.md`; 1 строка `products.export_artifacts` (`payload` == ожидаемому, `actor_id` = экспортёр, `content_digest`, `customer_id`), 1 событие `product.export.created` (`export_id`, `format=md`, `content_digest`) |
| Повтор md | тот же `id`, без нового артефакта/аудита | PASS (1 артефакт, 1 аудит) |
| `format=json` | новый `id`, `content_digest = canonical_digest(json-payload)`; скачивание `application/json`, тело побайтно = `json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False)` | PASS; 2 артефакта, 2 аудита (по одному на созданный артефакт); повтор json → тот же `id`, без прироста; `GET /exports` = оба `id` |
| Хранение `[match, report]` (обратный порядок) | payload/ответ нормализованы в `[report, match]`, md: `- report:` раньше `- match:` | PASS |
| Альтернативная report-ревизия (`RA_REV_ALT`, видимая meta) | 200, digest/refs/md точны | PASS |
| Автор (`revision.created_by == identity.user_id`) при валидном provenance | 403 `FORBIDDEN` | PASS; 0 артефактов, 0 аудита |
| Автор + испорченный digest | 409 `PROVENANCE_MISMATCH` (provenance-гейт раньше 403) | PASS |
| Подменён digest report / match | 409 `PROVENANCE_MISMATCH`, 0 артефактов/аудита | PASS |
| digest: uppercase 64-hex (report), 63 chars (match), non-hex `g×64` (report) | 409 | PASS |
| `revision_id`: не-UUID (match), не-UUID (report) | 409 | PASS |
| Лишний ключ в report-ref / в match-ref / отсутствует `digest` | 409 | PASS |
| Дубль entity (`report` дважды); набор `profile+match`; `report+report_rev`; 3 refs; 1 ref; `refs` не список | 409 | PASS |
| `product.match_revision_id ≠` UUID из match-ref (два разных свежих MR) | 409 | PASS |
| `mr.report_revision_id ≠` report-ref UUID (`RA_REV` vs `RA_REV_ALT`) | 409 | PASS |
| `meta.content_digest ≠` digest report-ref (MR смотрит на `RA_REV_ALT`, digest взят от `RA_REV`) | 409 | PASS |
| `report_revision_meta` отсутствует (`MR_NOMETA`, report-rev без видимой meta) | 409 | PASS |
| Чужая meta (MR указывает на report-ревизию тенанта B, meta для A скрыта) | 409 | PASS |
| `STALE_REVISION`: не-head ревизия (v1 при head v2); `expected_revision_id ≠ head`; **stale раньше** malformed provenance | 409 `STALE_REVISION`, 0 артефактов/аудита | PASS; экспорт головной v2 после отказов → 200 |
| 404: неизвестная ревизия; неизвестный продукт; ревизия чужого продукта; tenant B на продукте A (и валидном, и malformed → именно 404, не 409); tenant B download/list; tenant A на продукте B | 404 | PASS |
| Неизвестный dev-identity | 401 | PASS |
| `format=xml` через HTTP | 422 (Pydantic `Literal`) | PASS; артефакты не выросли |
| `release.create_export(..., export_format="xml")` напрямую | `ConflictError` 409 `CONFLICT`/`Conflict` | PASS |

### 4.2 `HUNT_REPORT`

| Ветка / негатив | Ожидание | Факт |
| --- | --- | --- |
| Не-автор экспортирует head при реальном H3 `ACCEPT` (`gate_results gate='H3' outcome='ACCEPT'`, `artifact HUNT_REPORT_DRAFT/ACCEPTED`, `details.expectedArtifactDigest/productId/productRevisionId`, read-only SQL через `harness.authorized_gate_results/authorized_artifacts`), 2 refs в порядке хранения `[A2, A1]` | 200 md/json; `source_refs = [A2, A1]` в исходном порядке; md `- artifact: <A2> (<d2>)` затем `- artifact: <A1> (<d1>)`; `content_digest = canonical_digest(payload)`; повтор идемпотентен; 1 аудит на артефакт | PASS (2 артефакта md+json → 2 аудита; повтор каждого формата → тот же `id`, без прироста) |
| 1 artifact-ref | 200; md/json/digest точны | PASS |
| Автор (`created_by == REVIEWER_A`/H3-ревьюер) при валидном `ACCEPT` | 403 `FORBIDDEN` | PASS; 0 артефактов/аудита |
| Нет gate; H3 `REJECT`; H3 `REQUEST_CHANGES`; H2 `ACCEPT`; `ACCEPT` на другом run; `artifact_type ≠ HUNT_REPORT_DRAFT`; `status ≠ ACCEPTED` (`PROPOSED`) | 409 `PROVENANCE_MISMATCH`, 0 артефактов/аудита | PASS (7 кейсов) |
| `details.expectedArtifactDigest ≠ a.digest`; `details.productId ≠ product.id`; `details.productRevisionId ≠ revision.id`; пустые `details {}`; отсутствует digest в details | 409 | PASS (5 кейсов) |
| refs: `[]`; не список; лишний ключ; `artifactId` не UUID / не строка; digest uppercase / 63 chars / non-hex; дубль `artifactId` (в т.ч. UUID в другом регистре); без digest; ref не dict | 409 | PASS (12 кейсов) |
| `STALE_REVISION`: v1 non-head с валидным ACCEPT; `expected ≠ head`; head v2 с malformed refs и без ACCEPT для v2 → `PROVENANCE_MISMATCH` | 409 `STALE_REVISION` / 409 `PROVENANCE_MISMATCH`; 0 артефактов/аудита | PASS |
| Tenant B: свой HUNT с ACCEPT → 200 md/json; tenant A на продукте B → 404; tenant B на продукте A → 404; неизвестная ревизия → 404; неизвестная identity → 401 | как указано | PASS |

### 4.3 `ANALYSIS_BRIEF` — регресс (payload/md/json побайтно)

| Кейс | Ожидание | Факт |
| --- | --- | --- |
| Happy md/json (4 refs `report/profile/match/hypothesis`) | 200; payload ровно 9 ключей `schema..source_refs`; md побайтно `# title\n\nbody\n\n## Source refs\n\n- report: …\n- profile: …\n- match: …\n- hypothesis: …\n`; json побайтно `json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False)`; digest = canonical; идемпотентность; аудит на артефакт | PASS |
| Stored refs в перемешанном порядке | payload `source_refs` и md канонизированы в `[report, profile, match, hypothesis]` | PASS |
| Автор | 403 `FORBIDDEN`, 0 артефактов/аудита | PASS |
| Гипотеза `DRAFT` | 409 `NOT_APPROVED`, 0 артефактов/аудита | PASS |
| `hypothesis.current_revision_id ≠` hypothesis-ref | 409 `NOT_APPROVED`, 0 артефактов/аудита | PASS |
| 3 refs / дубль entity | 409 `CONFLICT`/`Conflict` (общий текст, не `PROVENANCE_MISMATCH`), 0 артефактов/аудита | PASS |
| Stale (v1 при head v2) | 409 `STALE_REVISION`, 0 артефактов/аудита | PASS |
| Tenant B на brief тенанта A | 404 | PASS |

### 4.4 DB-констрейнты и статика

| Проверка | Факт |
| --- | --- |
| `alembic_version = 0048`; runtime-роль `cyberjab_app`, `rolbypassrls = false` | PASS |
| `ck_products_type_shape` (0048): INSERT `INTEL` с `hypothesis_id`; `HUNT_REPORT` с `match_revision_id`; `ANALYSIS_BRIEF` без `hypothesis_id` | все три отклонены `IntegrityError` (CheckViolation) |
| Composite FK `fk_products_match_revision (customer_id, match_revision_id)`: тенант A не может сослаться на match-revision тенанта B | отклонено `IntegrityError` (ForeignKeyViolation) |
| Pure-пробы `_require_intel_shape` / `_require_hunt_shape`: валидная форма проходит, 6 невалидных вариантов → `ConflictError` 409 `PROVENANCE_MISMATCH` (ветки defense-in-depth; через штатную запись недостижимы из-за констрейнтов выше) | PASS |
| Pure-пробы `_intel_source_refs` (10) и `_hunt_source_refs` (7): strict keys/values, порядок, дубли, digest-формат; «одинаковый digest на разных artifactId разрешён» | PASS |
| `render_document`: смешанные entity+artifact refs в md (`- report: …` и `- artifact: …`), json = sorted indent dump, media types/filename | PASS |
| Импорты `release.py`: `json, re, uuid, typing, sqlalchemy, app.core.auth/errors, analysis.models.Hypothesis, audit.service.record, customers.importing.canonical_digest, products.models, relevance.models.MatchRevision`; нет сетевых/LLM-модулей, нет `harness/hunting/copilot/memory` | PASS (AST) |
| `harness` в `release.py`: только SQL-строки строк 34/37 и `product.harness_run_id` (строки 72, 81, 183, 184, 188) | PASS |
| SQL: все значения — bind-параметры (`:run_id`, `:customer_id`, `:product_id`, `:revision_id`, `:digest`, `:format`, `:payload`, …); f-string/конкатенация только для статического списка колонок `_FEED_COLUMNS` и статических фрагментов `WHERE`/`ORDER`/`LIMIT` | PASS (ручной аудит + прогон под RLS) |

## 5. Prepare, targeted, линтеры

| # | Команда | Exit | Фактические счётчики |
| --- | --- | --- | --- |
| P1 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` | **0** | `new match revisions: 12`; `0048 (head)`; `M3 test database prepared at head 0048.` |
| T1 | `uv run --directory backend pytest -q tests/test_m13_release_export.py tests/test_m13_deliverables.py tests/test_m5a_export.py tests/test_m5b_delivery_feedback.py tests/test_m13_intel_notifications.py tests/test_m11_report_memory.py tests/test_m11_runtime_probes.py` (env `TEST_DATABASE_URL(_MIGRATOR)` задан) | **0** | `92 passed, 1 warning in 100.21s (0:01:40)`; skipped = 0 |
| L1 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| L2 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| L3 | `uv run --directory backend lint-imports` | **0** | `Analyzed 210 files, 839 dependencies.`; `Contracts: 2 kept, 0 broken.` |

## 6. Полный гейт `scripts\test.ps1 -DbTests -E2E` — PASS

`powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -DbTests -E2E` (env `TEST_DATABASE_URL`/`TEST_DATABASE_URL_MIGRATOR` задан; 17.6 мин) → **exit 0**, `All requested test suites passed.`

| Подсистема | Фактический результат |
| --- | --- |
| SQL probes | **21** семейство `ALL … CHECKS PASSED`: 0027 assessment, 0027 review policy, 0028–0037, 0040–0048 (включая `ALL 0048 INTEL NOTIFICATION CHECKS PASSED`); `ERROR:`-строки — ожидаемые negative-проверки самих probe-скриптов |
| Backend pytest | `1897 passed, 2 warnings in 811.13s (0:13:31)`; skipped = 0 |
| Vitest | `Test Files 22 passed (22)`, `Tests 139 passed (139)` |
| Playwright | `20 passed (3.1m)` |
| Warnings (2) | `StarletteDeprecationWarning` (httpx/TestClient) и `UnsupportedFieldAttributeWarning` (`alias='export_id'` в pydantic) — pre-existing, к логике H-05 не относятся |

## 7. Denylist

- `DENYLIST_TERMS` и `DENYLIST_FILE` не заданы; `.denylist-terms` в корне отсутствует. Официальный `node scripts\denylist-scan.mjs --require-all docs/evidence/M13-05-release-export.md` → **exit 2**, `No denylist configured. Set DENYLIST_TERMS, DENYLIST_FILE or create a gitignored .denylist-terms file.` (честно зафиксировано; приватные термины локально не конфигурируются).
- Ручной скан добавленных строк (`git diff -U0`, 10 паттернов: OpenAI/AWS/GitHub/Slack-токены, private-key-паттерн, схемы vault/Authorization, присваивания secret/password/token, conn-string с паролем, реальные e-mail вне `example.test`): `713c5c9..HEAD` — **2804** добавленные строки (кандидат `713c5c9..5713e44`; docs-коммиты сверх него — только этот файл), **0 совпадений**; `2b124bf..10b4cbd` (CLEAN) — 0 добавленных строк.

## 8. P3 — advisory (не блокируют)

- **P3-1 (defense-in-depth, недостижимо через штатную запись):** `_require_intel_shape` / `_require_hunt_shape` и ветки «чужой `mr.customer_id` / чужой `match_revision_id`» не воспроизводимы HTTP-путём при head `0048`: `ck_products_type_shape` и composite FK `fk_products_match_revision` отклоняют такие строки (`IntegrityError`). Pure-пробы подтверждают корректный 409 `PROVENANCE_MISMATCH`; покрытие — `tests/test_m13_release_export.py` pure-тестами.
- **P3-2 (UUID-форма):** `revision_id`/`artifactId` валидируются через `uuid.UUID(...)`: неканоническая запись (uppercase / без дефисов) принимается и сохраняется в payload в исходном строковом виде; digest — строго lowercase `^[0-9a-f]{64}$`. Соответствует «refs = stored»; практического влияния нет (идентичность по UUID).
- **P3-3 (HUNT refs):** `source_refs` `HUNT_REPORT` проверяются только на форму/уникальность/64-hex и не сверяются с `harness.artifacts`; гейт проверяет H3 `ACCEPT` и `expectedArtifactDigest = a.digest` для артефакта из `gate.artifact_id` в том же run/tenant. Это заявленная семантика H-01 §3.4/OQ-05 (stored refs как есть), не дефект.
- **P3-4 (warnings):** 2 pydantic/httpx warning в pytest — pre-existing, не из H-05.
- **P3-5 (denylist):** официальный denylist локально не сконфигурирован (exit 2); прогон с реальными приватными терминами остаётся на CI/H-08.

## 9. Что не проверялось / остаётся

- Внешние системы (живые QRadar/Threadlinqs/LLM/Vault/PII) — вне scope H-05 и не проверялись (как и в H-04, не блокер).
- Merge в `main`/`m13-integration`, push в `main`, deploy — не выполнялись (запрещено брифом). Ветка `m13-05-release-export` запушена Verifier-ом с этим docs-коммитом; `origin/m13-05-release-export` = новый HEAD.
- Дальше: REVIEW (Reviewer / Chief of Staff), затем отдельный GO владельца.
