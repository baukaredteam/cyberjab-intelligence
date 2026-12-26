# M13 H-05 — CLEAN (`/unslop`)

- **Ветка:** `m13-05-release-export`; база дельты `713c5c9820ba4b3e91dc860e01b25320c3dc5895` (`m13-integration`, merge H-04); голова до чистки `2b124bfe1a3d398286239a33f8f9f9eebefee9916e` (feat `89d0de6`, docs `cb65c0b`, test-only rework `2b124bf`).
- **CLEAN-коммит кода:** `10b4cbddcfae0f0e42dcf0002e448d7840478772` — `refactor(M13-H-05): strip narration docstrings, test banners and dead constants (CLEAN)`; поверх — docs-коммит с этим файлом.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-05`.
- `main` и `m13-integration` не тронуты; merge/push в них не выполнялся. `docs/evidence/M13-05-release-export.md` и `-rework.md` не переписывались. Generated-файлы (`contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`) не изменялись и не пересобирались.

## Diffstat чистки (`2b124bf..10b4cbd`)

| Файл | +/- |
|---|---|
| `backend/app/modules/products/release.py` | +0 / −2 |
| `backend/tests/test_m13_release_export.py` | +0 / −27 |
| `docs/evidence/M13-05-release-export-clean.md` | новый |

## Что удалено

- **`backend/app/modules/products/release.py`** — только 2 описательных докстринга, дословно пересказывающих имя и тело валидаторов (не `why`-комментарии):
  - `_intel_source_refs`: `"""Exactly one report ref and one match ref, with strict keys and values."""`
  - `_hunt_source_refs`: `"""Non-empty artifact refs with exact keys, unique ids and valid digests."""`
  - Код, условия проверок, порядок ветвления `create_export` (404 → STALE → 409 → 403), SQL/параметры `_H3_ACCEPT_SQL`, digest-проверки, форма `render_document`, payload/идемпотентность/аудит не изменялись.
- **`backend/tests/test_m13_release_export.py`:**
  - 7 баннеров секций `# ---- pure tests`, `# ---- db fixtures`, `# ---- db seed helpers`, `# ---- db query helpers`, `# ---- INTEL tests`, `# ---- HUNT tests`, `# ---- ANALYSIS_BRIEF tests` (как в прецеденте M12-H-07 `0a777ac`);
  - докстринг `_new_match_revision`: `"""Insert one fresh match revision for tenant A on an existing match."""` (пересказ имени/тела);
  - комментарий-пересказ перед assert: `# Tenant B has its own ACCEPT and exports fine; tenant A sees 404 instead.`;
  - 4 мёртвые константы модуля без единого использования: `USERS`, `BRIEF_DIGEST`, `ARTIFACT_DIGEST_B`, `HEADERS_AUTHOR_A`.
  - Ассерты, тестовые данные, SQL-фикстуры, сигнатуры хелперов и имена тестов не изменялись; `ruff` до чистки не находил неиспользуемых импортов, неиспользуемых импортов нет и после.

## Что сохранено намеренно

- **`release.py`:**
  - `# The exporter is a second human: the draft author cannot release it.` — инвариант two-person экспорта (author ≠ exporter);
  - существующие (вне дельты) модульный докстринг и докстринги `_exact_source_refs`, `create_export`, `render_document` не трогались;
  - `_DIGEST`, `_INTEL_REF_KEYS`, `_HUNT_REF_KEYS`, `_H3_ACCEPT_SQL` и все хелперы используются; мёртвых веток/обёрток не найдено.
- **`test_m13_release_export.py`:**
  - модульный докстринг (область покрытия pure/DB тестов);
  - `# Same digest on distinct artifacts is allowed; order is preserved.` — бизнес-инвариант уникальности `artifactId`, а не digest;
  - `# SQL fixture for a missing report_revision_meta row: ...` и `# The report revision exists, but only tenant B's matches point at it.` — зачем нужны синтетические fixture-строки;
  - `# Stored order is deliberately [match, report]; the export normalizes it.` — почему входной порядок обратный;
  - `# No analysis/hypothesis gate is required: ...` — отсутствие hypothesis-гейта у INTEL;
  - `# STALE_REVISION wins over malformed provenance on a non-head revision.` — приоритет кодов ошибок;
  - `# A valid ACCEPT in tenant B cannot satisfy a tenant A product, and is not visible to tenant A at all.` — tenant-isolation инвариант H3-гейта;
  - `# Existing strict 4-entity refs check is unchanged.` — регресс-контракт ANALYSIS_BRIEF.
- **M11-тесты (`test_m11_report_memory.py`, `test_m11_runtime_probes.py`):** в CLEAN не изменялись (`git diff --exit-code HEAD` = 0); изменения только из rework-коммита `2b124bf` (обновлённые ожидания 403 `FORBIDDEN` для автора ревизии), их комментарии поясняют H-05/OQ-05 H3 ACCEPT-гейт и two-person отказ — why-комментарии, оставлены.

## Эквивалентность поведения (AST)

- `release.py`: `AST_EQ` = **True** при сравнении `2b124bf` и рабочего дерева с исключением удалённых докстрингов функций (тела функций, сигнатуры, импорты, константы, SQL совпадают дословно; `ast.dump` без атрибутов).
- `test_m13_release_export.py`: `AST_EQ` = **True** после исключения 4 удалённых неиспользуемых констант-присваиваний и удалённого докстринга `_new_match_revision`; остальное дерево (все 19 тестов, хелперы, фикстуры) идентично.
- Сырой `ast.dump` отличается только перечисленными удалениями; функциональные тесты ниже подтверждают отсутствие поведенческого дрейфа.

## Проверки (фактические exit codes и счётчики)

| # | Команда | Exit | Результат |
|---|---|---|---|
| C1 | `$env:EXPECTED_HEAD='0048'; node scripts\m3-e2e-prepare.mjs` | **0** | `new match revisions: 12`; `alembic current` → `0048 (head)`; `M3 test database prepared at head 0048.` |
| C2 | `uv run --directory backend pytest -q tests/test_m13_release_export.py tests/test_m5a_export.py tests/test_m13_deliverables.py` | **0** | `37 passed, 1 warning in 21.48s` |
| C3 | `uv run --directory backend pytest -q tests/test_m11_report_memory.py tests/test_m11_runtime_probes.py` | **0** | `38 passed, 1 warning in 59.84s`; `git diff --exit-code HEAD -- backend/tests/test_m11_report_memory.py backend/tests/test_m11_runtime_probes.py` → **0** |
| C4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 210 source files` |
| C6 | `uv run --directory backend lint-imports` | **0** | `Analyzed 210 files, 839 dependencies.`; `Contracts: 2 kept, 0 broken.` |
| C7 | `git diff --exit-code 713c5c9 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | контракты/`generated.ts` не изменены |
| C8 | `git diff --check` | **0** | whitespace-ошибок нет |
| C9 | `git show --numstat --format='' 10b4cbd` | **0** | `0 2 backend/app/modules/products/release.py`, `0 27 backend/tests/test_m13_release_export.py`; других файлов нет |
| C10 | `git push origin m13-05-release-export` | **0** | `origin/m13-05-release-export == HEAD` |

## Примечания

- Менялись только `release.py` (2 докстринга) и `test_m13_release_export.py` (баннеры, 1 докстринг, 1 комментарий, 4 мёртвые константы); логика/ассерты/контракты не изменены.
- Для DB-тестов использовались локальные `cyberjab_test` URL'ы (`cyberjab_app` / `cyberjab_migrator`), head `0048`; `scripts/test.ps1` и полный pytest не запускались (по регламенту — targeted, полный гейт повторит Verifier).
- Дальше: VERIFY → REVIEW (Chief of Staff).
