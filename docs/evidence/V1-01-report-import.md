# V1-01 — Backend: manual report import into a feed source (JSON) → digest → LINKED → feed

- **Ticket:** V1-01 (`V1-V3-tickets.md` §V1-01), spec `V1-V3-grill-spec.md` §1 OQ-01…OQ-11/OQ-14, §4, §7. Rework history: P1-1/P1-2 (`@1264bab`), Reviewer P2-1/P2-2/P3-1…P3-5 (`@28b235c`), Verifier P2 `publishedAt` lower bound + Reviewer P3-D1/D3 (`@9e239ff`), then upper bound under positive session timezones (`MAX_PUBLISHED_AT = 9999-12-31T09:59:59Z`, `@HEAD`).
- **Branch:** `v1-01-report-import` (isolated worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v1-01`), based on `origin/main` = `6e227f7eff4b37aee2c8d74ef4d7fe0e4e5ad553`.
- **Date:** 2026-12-27.
- **Migrations:** none. Alembic head stays `0048`; `backend/alembic/versions/` unchanged. `contracts/operator/openapi.json` unchanged.
- **Push/merge:** not performed (`main` untouched).
- **reportId formula:** `reportId = report_link.report_id_for(externalId) = uuid5(NAMESPACE, "report:feed:" + externalId)` (pre-existing M8-C convention; the `report:` prefix comes from `intelligence.importing.report_id`).

## 1. Environment (disposable database)

- Dedicated disposable DB for this worktree: `cyberjab_v101_test` (owner `cyberjab_migrator`; roles `cyberjab_migrator` / `cyberjab_app` as in `db/roles-and-databases.sql`). `cyberjab_dev`, `cyberjab_test` and staging were not written to.
- Rebuilt and seeded from migrations before the gate (`node scripts/m3-e2e-prepare.mjs`, `EXPECTED_HEAD=0048` → `0048 (head)`, exit 0):

```powershell
$env:DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v101_test'
$env:DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v101_test'
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v101_test'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v101_test'
```

## 2. TDD — RED → GREEN

| Step | Command | Exit | Result |
|---|---|---|---|
| RED (initial) | `pytest tests/test_v1_report_import.py` before `report_import.py` | **2** | `ImportError: cannot import name 'report_import'` |
| RED (initial) | `pytest tests/test_openapi_contract.py` before route | **1** | `1 failed, 9 passed` (`test_v1_import_path_is_registered_once`) |
| RED (rework 1) | Verifier probes on `62a9dcf` | **1** | >64 KiB valid DTO → 500 `CheckViolation`; report body in error log |
| RED (rework 2) | Reviewer `probe_review_edges.py` / `probe_nul_fields.py` on `1264bab` | **0** (probe) | overflow `publishedAt` → 500; NUL in text → 500; epoch string / zero-width-only → 201; no safe DB-failure log line; OpenAPI lacked `200` |
| RED (rework 3) | Verifier `probe_year1_repro.py` on `28b235c` | **0** (probe) | `publishedAt="0001-01-01T00:00:00Z"` → 201, then `GET /feed-items` → 500 `DataError` (session timezone `America/Los_Angeles` yields BC year); `U+0301/U+3164/U+115F/U+2800` rows accepted; no fallback log unit tests |
| RED (rework 4) | Verifier `probe_tz_http.py` / Reviewer `probe_rework3.py` on `9e239ff` | **0** (probe) | `publishedAt="9999-12-31T23:59:59Z"` → 201, then `GET /feed-items` → 500 `DataError` under positive session zones `Asia/Tokyo` (+09), `Asia/Kolkata` (+05:30), `Pacific/Kiritimati` (+14); `Europe/Moscow` likewise |
| GREEN | verification commands below | **0** | see §3 |

## 3. Verification commands (exit codes and counts, final HEAD)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest tests/test_v1_report_import.py -q` | **0** | `166 passed, 1 warning in 10.38s` |
| 2 | `uv run --directory backend pytest tests/test_m7a_feed.py tests/test_m8b_live_adapter.py tests/test_m8c_report_link.py -q` | **0** | `93 passed, 1 warning in 7.27s` |
| 3 | `uv run --directory backend python export_openapi.py` | **0** | `wrote contracts/analyst/openapi.json` (`ReportImportIn.description`: raw budget + `publishedAt` UTC range `1970-01-01T00:00:00Z..9999-12-31T09:59:59Z`; import POST has `200` + `201`) |
| 3 | `pnpm --dir apps/analyst-web run generate:api` | **0** | `openapi-typescript 7.13.0`; `generated.ts` regenerated (pin `b8aae3eb…fd59e2`) |
| 4 | `uv run --directory backend pytest tests/test_openapi_contract.py tests/test_m13_contracts.py tests/test_0048_intel_notification.py -q` | **0** | `29 passed, 1 warning in 19.20s` |
| 5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 211 source files` |
| 5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| 6 | `pnpm --dir apps/analyst-web run build` | **0** | `✓ built in 1.40s` (only the pre-existing chunk-size warning) |
| + | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist apps/analyst-web/src/api/generated.ts backend/app/modules/intel/report_import.py backend/app/core/errors.py backend/tests/test_v1_report_import.py docs/evidence/V1-01-report-import.md docs/evidence/V1-01-report-import-clean.md` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 16 text file(s).` (terms never echoed) |
| + | `git diff --check origin/main` | **0** | whitespace clean |

### Denylist notes (CI scope vs baseline)

- **CI scope = 0 hits (exit 0):** contracts (`analyst`, `operator`), `apps/analyst-web/dist`, `apps/analyst-web/src/api/generated.ts`, new files `report_import.py`, `test_v1_report_import.py`, evidence docs, and `core/errors.py` contain no denylisted term.
- Touched pre-existing files `feed_ingestion.py`, `feed_routes.py`, `report_link.py` carry the same 14 hits (3 files) on untouched `main` and on this HEAD — pre-existing occurrences, not introduced here. A raw added-line scan of `git diff -U0 origin/main` shows 2 hits, both on pre-existing lines relocated unchanged by the refactor (port type/default lines in `fetch_source`); no new logic/file adds an occurrence.
- To keep new files at 0 hits, `FeedItemRaw` is re-exported from `feed_ingestion.__all__` and referenced through `feed_ingestion.FeedItemRaw` in `report_import.py` / the test.

### Full-suite observation (earlier run, pre-rework)

- Full `uv run --directory backend pytest -q` on a DB already used by earlier targeted runs: `1989 passed, 4 failed` in 879s.
  - `test_m13_contracts.py` frozen-delta tests — fixed by allowing the V1-01 path + 3 schemas in `test_m13_contracts.py`; green (inside the 29).
  - `test_intelligence_api.py::test_needs_context_queue_holds_unknown` — passes in isolation on a freshly prepared DB (`8 passed`).
  - `test_m12_purge.py::test_dry_run_counts_candidates_without_deleting_or_calling_purge` — asserts the literal substring `cyberjab_test` in CLI output; fails only because the dedicated DB here is named `cyberjab_v101_test` (pre-existing test assumption, untouched).

## 4. P1-1 — raw budget (no migration; 422 before any INSERT/audit)

- Pre-existing DB check: `ck_intel_item_raw_size` → `pg_column_size(raw) <= 65536` (`intel.feed_items.raw` is `jsonb`). No migration; head `0048`.
- DTO validator on `ReportImportIn` (`model_validator(mode="after")`): builds the canonical payload with exactly the `FeedItemRaw` keys (`title, summary, affected_platforms, applicability, sectors, geography` + non-empty `sigma`/`splunk`) and serializes exactly like `feed_ingestion` (`json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`, UTF-8 bytes).
- Constants: `MAX_RAW_BYTES = 65536`, `RAW_JSONB_SAFETY_BYTES = 1024`, **`MAX_CANONICAL_RAW_BYTES = 64512`**. Exceeding → standard 422 `VALIDATION` before the service is called (no INSERT, no audit).
- WHY 1024 B headroom: `jsonb` container/JEntry/key overhead over canonical compact JSON measured on PostgreSQL 18 for this fixed schema: **worst case `+230 B`** (canonical 64 512 B → `pg_column_size(raw::text::jsonb)` = **64 742 B**; +230 B; measured range for accepted boundary payloads 64 716–64 742 B). 64 512 + 230 = 64 742 ≤ 65 536 (794 B margin left). Multibyte/escaped text is smaller in jsonb than its ASCII-escaped JSON.
- OpenAPI: `ReportImportIn.description` = “One manual report import request; unknown keys are refused, not ignored. The canonical JSON payload is limited to 64512 bytes (422 above it); publishedAt must normalize to UTC within 1970-01-01T00:00:00Z..9999-12-31T09:59:59Z.”
- Tests (DB-backed on real PostgreSQL):
  - canonical 64 512 B (title 300, summary 20 000, 50×100 arrays ×3, sigma 20 000 + splunk 8 632) → **201**, `contentDigest` matches independent digest, stored raw `pg_column_size(raw) <= 65536` (`pg_column_size(raw::text::jsonb)` ≤ 65 536, ~64.7 KB), 1 item / 1 revision / 1 source_ref / 1 event / 1 audit;
  - 64 513 B → **422** `VALIDATION`, zero new rows/events/audit, no `feed:v101-budget-over` report;
  - Cyrillic/emoji payload: over-budget (6 000 emoji, 6 000 chars ≤ 20 000 but 72 000 escaped bytes) → **422**, zero rows; under-budget emoji/Cyrillic → **201**, raw round-trips `title`/`summary`, jsonb size ≤ 65 536;
  - payload using all 8 root keys with 50× emoji / 50× Cyrillic short-list items → **201**, jsonb size ≤ 65 536.

## 5. Validation & error-hygiene hardening (P2-1, P2-2, P3-2…P3-5)

- **P2 `publishedAt` UTC range (overflow, year-1 read, positive-TZ upper read):** the DTO validator normalizes `value.astimezone(UTC)` inside `try/except (OverflowError, ValueError)` → `ValueError` → 422 before the service, then requires `MIN_PUBLISHED_AT = 1970-01-01T00:00:00Z <= utc <= 9999-12-31T09:59:59Z = MAX_PUBLISHED_AT`. Upper bound chosen for the maximum IANA offset `+14:00`: `09:59:59Z + 14:00 = 9999-12-31T23:59:59` (year 9999 in every session timezone); `10:00:00Z + 14:00` is year 10000 and makes psycopg raise `DataError` on `GET /feed-items`. Alternative of pinning UTC on DB sessions was rejected as broader (would change session-wide behavior/format). Rejections (all → 422 `VALIDATION`, 0 rows/audit, no ERROR traceback): `9999-12-31T23:59:59-05:00`, `0001-01-01T00:00:00+05:00`, `0001-01-01T00:00:00Z`, `1969-12-31T23:59:59Z`, `1969-12-31T18:59:59-05:00`, `1970-01-01T00:00:00+00:01`, `9999-12-31T10:00:00Z`, `9999-12-31T23:59:59Z`, `9999-12-31T09:59:59.999999Z`, `9999-12-31T09:59:59.000001Z`, `9999-12-31T09:59:59-00:01`. Acceptances: `1970-01-01T00:00:00Z` → 201, `1970-01-01T05:00:00+05:00` → 200 duplicate, `9999-12-31T09:59:59Z` → 201, `9999-12-31T23:59:59+14:00` (= UTC max) → 201. DB-backed tests run against separate FastAPI apps whose runtime DB sessions use `options=-c timezone=<tz>` for `Asia/Tokyo`, `Pacific/Kiritimati`, `Europe/Moscow` (each asserts `SHOW TimeZone == tz` on the app session factory): accepted items at max/offset/1970 → `GET /feed-items` → **200**, every `publishedAt` parses as tz-aware and normalizes to the expected UTC instant; above-bound values → 422 with unchanged counts. `America/Los_Angeles` session is also checked via `SET LOCAL TIME ZONE` + `feed_ingestion.list_items` (1970 instant → `1969-12-31T16:00:00-08:00`, upper control → year 9999). `list_items`/`_item_out` remain unchanged: converting the response to UTC there would change the serialized offset for existing rows (`-08:00` → `Z`) on non-UTC sessions.
- **P2-2 NUL `\u0000`:** every text field (`title`, `summary`, `affectedPlatforms`/`sectors`/`geography` elements, `sigma`/`splunk` items) must contain no NUL; `externalId` regex already rejects it. NUL in each of the 8 fields → 422 `VALIDATION`, 0 rows/audit (case-per-field in the parametrized DB test).
- **P3-3 strict `publishedAt`:** only `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$` is accepted. Numeric/epoch string `"1766221200"`, space separator, lowercase `z`, `+0000`, naive and non-ISO → 422. All DB-backed cases assert zero writes.
- **P3-4 + P3-D1 visible text:** each `title`/`summary`/list item/attachment needs at least one character that is not in the blank/filler set (`U+2800`, `U+3164`, `U+115F`, `U+1160`, `U+FFA0`, `U+00AD`, `U+034F`, `U+180E`, `U+FEFF`), `isprintable()`, not whitespace, and Unicode category not `C`/`Z`/`M`. Zero-width-only (`\u200b`, `\u200c`, `\ufeff`) and combining/filler-only (`\u0301`, `\u3164`, `\u115f`, `\u2800`) in each field → 422, 0 rows/audit. Normal text with adjacent zero-width (`"Отчёт\u200b"`, `"Summary\u200b text"`, `["finance\u200b"]`) and text with combining marks over a visible base (`"e\u0301"`, Devanagari/Arabic `"हिन्दी العربية क\u093f"`) → **201**, raw stored verbatim, digest matches.
- **P3-D2 accepted (no change):** per-character visibility scan is linear and bounded by the ~1.06 MiB body limit; measured worst case (220k invisible chars with one visible char at the end) ≈ 49 ms HTTP / 34 ms DTO-only, 422 with 0 writes. Recorded as accepted performance advisory.
- **P3-2 OpenAPI `200`:** import POST `responses` now includes `200` with `ReportImportOut` schema and description `Identical report already imported (created: false)`; `201` remains. `test_openapi_contract.py` asserts both responses/schema/description; `test_m13_contracts.py` pin updated to regenerated `generated.ts`; diff vs `origin/main` stays additive (new path/schemas only).
- **P3-5 safe DB-failure observability + commit guard:**
  - `core/errors.py`: `InternalError(AppError)` → 500 `INTERNAL`, `Internal server error`, no `detail` (AppError handler logs nothing).
  - `report_import._log_db_failure(exc)`: `logger.warning("report import db failure: %s %s %s", type(exc).__name__, sqlstate_or_"-", get_correlation_id() or "-")` — no exception message, no parameters, no SQL text, no report body.
  - `import_report`: `except SQLAlchemyError` → `session.rollback()` + `_log_db_failure(exc)` + `raise InternalError() from None`.
  - `commit_import(session)`: same guarded `session.commit()` used by the route (commit failures can no longer escape to the generic handler).
  - Regression tests: HTTP injects a real oversized raw into the real INSERT → real `CheckViolation` → 500 `INTERNAL`; `caplog` contains `report import db failure:` + `23514`, and neither `caplog` nor response contains title/summary sentinels, `zzzz…`, constraint name, or `INSERT INTO intel.feed_items`; DB counts unchanged. Direct service call with `model_construct` bypassing DTO → real `CheckViolation` → `InternalError`, session rolled back/usable, safe log line present, no sentinel/constraint. Commit failure (`Session.commit` patched to raise `IntegrityError` with body sentinels in bind params) → 500 `INTERNAL`, `report import db failure:` + `IntegrityError` logged, no sentinels/SQL params, DB counts unchanged.
  - **P3-D3 fallback unit tests:** parametrized `_log_db_failure` cases — `sqlstate=None, pgcode="23505"` → `IntegrityError 23505 -`; `sqlstate="", pgcode="40001"` → `OperationalError 40001 -`; empty codes → `IntegrityError - -`; `orig` without code attrs → `OperationalError - -`; `SQLAlchemyError` without `orig` → `SQLAlchemyError - -`. Exactly one WARNING record; SQL/body sentinels never logged.

## 6. Manual smoke (`curl`, uvicorn, disposable DB; run at `@1264bab`)

### 6.1 Boundary smoke (`127.0.0.1:8792`; `APP_ENV=development`, `AUTH_MODE=mock`, `ENABLE_DEV_IDENTITY=1`)

Tenant `00000000-0000-4000-8000-00000001d001`, analyst `v101-smoke2@test.local`, source `enabled=false`, `sourceId=878cf46b-876e-402a-b540-49c8f16dac88`.

```text
body budget-ok.json:   canonical JSON = 64512 bytes, externalId=v101-smoke2-budget-ok
POST .../feed-sources/878cf46b-…/imports  -> 201, created:true, status:LINKED, revisionNo:1
SQL: feed_items=1 report_revisions=1 source_refs=1 events=1 audit=1   (before: all 0)
pg_column_size(raw::text::jsonb) = 64720 <= 65536
same body repeated -> 200, created:false, same ids; SQL stays 1/1/1/1/1

body budget-over.json: canonical JSON = 64513 bytes, externalId=v101-smoke2-budget-over
POST .../imports -> 422 {"code":"VALIDATION","message":"Request validation failed",...}
SQL after over: 1/1/1/1/1 (unchanged)
uvicorn log scan for body sentinels / constraint name / INSERT INTO intel.feed_items -> 0 hits
```

Smoke servers stopped and smoke rows removed from the disposable DB after each run. Edge cases from §5 are covered by the DB-backed `TestClient` tests (real FastAPI stack + PostgreSQL); the earlier curl happy-path smoke (`@9e26835`, 201 / 200 duplicate / feed-items / report-link / events / audit keys) remains valid.

## 7. SQL head / scope invariants

- `SELECT version_num FROM public.alembic_version` → `0048`.
- `git diff --name-only origin/main -- backend/alembic/versions` → empty.
- `git diff --name-only origin/main -- contracts/operator/openapi.json` → empty.
- `openapi.json` / `generated.ts` diffs vs `origin/main`: only additive (new path with 201 + 200 responses, 3 new schemas, descriptions); 0 removed paths/schemas.

## 8. Deviations / notes for reviewer

1. **Extra files beyond original ticket list (documented in updated ticket):** `backend/app/core/errors.py` (`InternalError` safe 500), `backend/tests/test_m13_contracts.py` (allows exactly the V1-01 path + 3 schemas on top of the frozen M13 delta and updates the `generated.ts` pin; M13 baseline hashes untouched).
2. `FeedItemRaw` added to `feed_ingestion.__all__` (already imported there) so new files do not import the provider-named integration module directly.
3. Duplicate replay of an older revision after a newer revision exists re-reads the immutable revision for the exact digest via the idempotent `commit_feed_report_revision` path (no writes).
4. DTO field limits stay as specified (summary 20 000, attachments ≤200 000 chars, body middleware ~1.06 MiB), but the combined canonical raw budget 64 512 B is stricter and is what the 422 enforces; spec OQ-02/OQ-14 and ticket V1-01 are updated accordingly.
5. Strict `publishedAt` now rejects forms previously accepted by Pydantic leniency (space separator, lowercase `z`, `±HHMM`, numeric string); zero-width-only/combining/filler-only text and NUL are rejected. `publishedAt` UTC values outside `1970-01-01T00:00:00Z..9999-12-31T09:59:59Z` are rejected with 422 (no migration, no DB-session timezone change). Lower bound closes the year-1 `GET /feed-items` 500; upper bound `09:59:59Z` keeps local time within year 9999 for any IANA offset up to `+14:00` (so `9999-12-31T23:59:59Z` is now 422, previously accepted and 500 on `GET /feed-items` under positive session zones). `FeedItemOut` serialization for existing rows is unchanged. Spec/ticket updated.
6. P3-D2 (linear per-char visibility scan on max payloads) was reviewed and accepted without code changes; rationale and timings in §5.
7. OpenAPI description of `ReportImportIn` now includes the `publishedAt` UTC range `1970-01-01T00:00:00Z..9999-12-31T09:59:59Z`; `generated.ts` pin in `test_m13_contracts.py` updated to `b8aae3eb14e6bd81c0e5ff769b768bdb65396627143ab83d15f5746836fd59e2`.

## 9. Changed files (`git diff --stat origin/main`)

### 9.1 `git diff --stat origin/main`

```text
 apps/analyst-web/src/api/generated.ts             |  218 ++++
 backend/app/core/body_limit.py                    |    6 +
 backend/app/core/errors.py                        |    6 +
 backend/app/interfaces/analyst_api/feed_routes.py |   39 +-
 backend/app/modules/intel/feed_ingestion.py       |  215 ++-
 backend/app/modules/intel/report_import.py        |  423 +++++
 backend/app/modules/intel/report_link.py          |   10 +-
 backend/tests/test_m13_contracts.py               |   30 +-
 backend/tests/test_openapi_contract.py            |   21 +
 backend/tests/test_v1_report_import.py            | 1881 +++++++++++++++++++++
 contracts/analyst/openapi.json                    |  337 ++++
 docs/evidence/V1-01-report-import-clean.md        |   68 +
 docs/evidence/V1-01-report-import.md              |  151 +++
 13 files changed, 3345 insertions(+), 60 deletions(-)
```

Zero migration files (`backend/alembic/versions/` absent from the list); `contracts/operator/openapi.json` absent.
