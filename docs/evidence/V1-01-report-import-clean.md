# V1-01 — CLEAN (`/unslop`)

- **Ветка:** `v1-01-report-import`; база `9e2683502a108e2dc28158000e5c8b9e6ec80c62` (`feat(intel): V1-01 manual report import into feed source`).
- **CLEAN-коммит кода:** `1400286c5a7a8fded30bef8c266968e1fbfa449d` — `refactor(V1-01): strip narration docstrings, test banners and comments (CLEAN)`; поверх — docs-коммит с этим файлом.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v1-01`.
- `main` не тронут; push/merge не выполнялись. `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`, `contracts/operator/openapi.json` не изменялись и не перегенерировались. Миграций нет (head `0048`).
- Исходный `docs/evidence/V1-01-report-import.md` (версия на `62a9dcf`) датирован раньше; в rework-коммитах после `62a9dcf` (P1-1/P1-2, валидационная зачистка P2/P3, P2 `publishedAt` 1970/9999 и верхняя граница `09:59:59Z` под положительные TZ сессий) он обновлён — актуальные exit-коды, raw-бюджет, валидации, лог-регресс и §9.1 diffstat на финальный HEAD. Этот файл остаётся историческим CLEAN-рекордом диапазона `9e26835..1400286`.

## Diffstat чистки (`9e26835..1400286`)

| Файл | + | − |
|---|---|---|
| `backend/app/modules/intel/feed_ingestion.py` | 1 | 5 |
| `backend/app/modules/intel/report_import.py` | 2 | 8 |
| `backend/tests/test_v1_report_import.py` | 0 | 17 |
| **Итого** | **3** | **30** |

## Что удалено / сокращено

- **`backend/app/modules/intel/feed_ingestion.py`:**
  - пересказывающие докстринги dataclass-ов `IngestedItem` и `IngestOutcome` (поля и так описывают результат);
  - в `ingest_items` описание «Ingest normalized items into one feed channel» заменено на точный инвариант идемпотентности: `Idempotent per (source_id, external_id, content_digest).`
- **`backend/app/modules/intel/report_import.py`:**
  - модульный докстринг сокращён с пересказа сценария и `(V1-01)` до одной строки; оставлен неочевидный бизнес-инвариант: `enabled` источника не гейтит ручной импорт;
  - докстринг `import_report` сокращён до смысла `bool` в возвращаемой паре.
- **`backend/tests/test_v1_report_import.py`:**
  - 5 декоративных баннеров секций (`# --- pure: ...`, `# --- database harness ...`, `# --- database: acceptance criteria ...`, `# --- database: roles, tenancy ...`, `# --- database: validation refusals ...`);
  - комментарий-пересказ перед повтором ревизии 2 и `# Sanity: ...` перед проверкой собственного источника.

## Что осознанно оставлено

- **Докстринги Pydantic-моделей `ReportBodyIn`, `ReportImportIn`, `ReportImportOut`** — дословно. Pydantic выводит их в OpenAPI как `description`; удаление меняло контракт. Это поймал первый прогон `tests/test_openapi_contract.py` (3 failed), после возврата докстрингов — `18 passed`.
- **`canonical_utc`**: общий канонический UTC-формат для digest и хранимого item — инвариант стабильности digest.
- **`_existing_revision`**: идемпотентность `commit_feed_report_revision` по `(report_id, digest)` и повторное чтение без записи.
- **`_existing_item`**: почему используется definer-projection (роль runtime не читает таблицу).
- **`ingest_items`**: комментарии про отсутствие SELECT у runtime-роли (замена `ON CONFLICT` на definer-проверку + savepoint) и про `NO_MATCH` для некорректного payload — security/совместимость.
- **`fetch_source`**: «a disabled source makes zero port calls» — контракт аудита/портов.
- **`test_v1_report_import.py`**: модульный докстринг (DB-тесты пропускаются без URL); `# Repeating revision 1 after revision 2 still answers with revision 1.` — неочевидный регресс-инвариант replay старой ревизии; все ассерты, фикстуры, тестовые данные и сигнатуры не менялись.
- **`test_m13_contracts.py`**: комментарий про V1-01-добавления поверх замороженной M13-дельты оставлен — объясняет, почему V1-путь/схемы перечислены в M13-тесте; ассерты не ослаблялись.
- **`report_link.py`, `feed_routes.py`, `body_limit.py`, `test_openapi_contract.py`**: в дельте нет комментариев-пересказов; не изменялись.

## Эквивалентность поведения (AST)

Сравнение `HEAD~1` (9e26835) и рабочего дерева после чистки, с исключением докстрингов модулей/классов/функций; импорты, сигнатуры, константы, SQL, тела и ассерты совпадают:

- `feed_ingestion.py`: `AST_EQ=True`
- `report_import.py`: `AST_EQ=True`
- `test_v1_report_import.py`: `AST_EQ=True`

## Проверки (фактические exit codes и счётчики)

DB-переменные — выделенная disposable БД `cyberjab_v101_test` (как у Engineer): `cyberjab_app` / `cyberjab_migrator`, head `0048`.

| # | Команда | Exit | Результат |
|---|---|---|---|
| C1 | `uv run --directory backend pytest tests/test_v1_report_import.py -q` | **0** | `69 passed, 1 warning in 4.80s` |
| C2 | `uv run --directory backend pytest tests/test_openapi_contract.py tests/test_m13_contracts.py -q` | **0** | `18 passed, 1 warning in 7.51s` |
| C3 | `uv run --directory backend pytest tests/test_m7a_feed.py tests/test_m8b_live_adapter.py tests/test_m8c_report_link.py -q` | **0** | `93 passed, 1 warning in 7.34s` |
| C4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 211 source files` |
| C6 | `uv run --directory backend lint-imports` | **0** | `Analyzed 211 files, 851 dependencies.`; `Contracts: 2 kept, 0 broken.` |
| C7 | `git diff --exit-code HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts contracts/operator/openapi.json` | **0** | контракты/`generated.ts` не изменены |
| C8 | `git diff --check` | **0** | whitespace-ошибок нет |

## Примечания

- Менялись только 3 файла (докстринги/комментарии); логика, контракты, OpenAPI, миграции, тестовые ассерты и evidence-выводы не изменены.
- Дальше: VERIFY → REVIEW (Chief of Staff); push/merge — по отдельному указанию.
