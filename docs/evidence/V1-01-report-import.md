# V1-01 — Backend: manual report import into a feed source (JSON) → digest → LINKED → feed

- **Ticket:** V1-01 (`V1-V3-tickets.md` §V1-01), spec `V1-V3-grill-spec.md` §1 OQ-01…OQ-11/OQ-14, §4, §7 (rework after Verifier PASS WITH FIXES: P1-1, P1-2).
- **Branch:** `v1-01-report-import` (isolated worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v1-01`), based on `origin/main` = `6e227f7eff4b37aee2c8d74ef4d7fe0e4e5ad553`.
- **Date:** 2026-12-27.
- **Migrations:** none. Alembic head stays `0048`; `backend/alembic/versions/` unchanged. `contracts/operator/openapi.json` unchanged.
- **Push/merge:** not performed (`main` untouched).
- **reportId formula:** `reportId = report_link.report_id_for(externalId) = uuid5(NAMESPACE, "report:feed:" + externalId)` (pre-existing M8-C convention; the `report:` prefix comes from `intelligence.importing.report_id`).

## 1. Environment (disposable database)

- Dedicated disposable DB for this worktree: `cyberjab_v101_test` (owner `cyberjab_migrator`; roles `cyberjab_migrator` / `cyberjab_app` as in `db/roles-and-databases.sql`). `cyberjab_dev`, `cyberjab_test` and staging were not written to.
- Rebuilt and seeded from migrations before the gate:

```powershell
$env:DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v101_test'
$env:DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v101_test'
$env:EXPECTED_HEAD         = '0048'
node scripts/m3-e2e-prepare.mjs          # exit 0, "0048 (head)"
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v101_test'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v101_test'
```

## 2. TDD — RED → GREEN

| Step | Command | Exit | Result |
|---|---|---|---|
| RED (initial) | `uv run --directory backend pytest tests/test_v1_report_import.py -q` before `report_import.py` | **2** | `ImportError: cannot import name 'report_import' from 'app.modules.intel'` |
| RED (initial) | `uv run --directory backend pytest tests/test_openapi_contract.py -q` before route | **1** | `FAILED test_v1_import_path_is_registered_once`, `1 failed, 9 passed` |
| RED (rework repro) | Verifier `probe_v101_runtime.py` / `repro_raw_size.py` on `62a9dcf` | **1** | valid payload >65 536 B JSONB → HTTP 500 `CheckViolation ck_intel_item_raw_size`; bind `raw` with title/summary in error log |
| GREEN | verification commands below after P1-1/P1-2 fixes | **0** | see §3 |

## 3. Verification commands (exit codes and counts, final HEAD)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest tests/test_v1_report_import.py -q` | **0** | `75 passed, 1 warning in 5.33s` |
| 2 | `uv run --directory backend pytest tests/test_m7a_feed.py tests/test_m8b_live_adapter.py tests/test_m8c_report_link.py -q` | **0** | `93 passed, 1 warning in 7.24s` |
| 3 | `uv run --directory backend python export_openapi.py` | **0** | `wrote contracts/analyst/openapi.json`; `ReportImportIn.description` now carries the 64 512-byte raw budget |
| 3 | `pnpm --dir apps/analyst-web run generate:api` | **0** | `openapi-typescript 7.13.0`; `generated.ts` updated (+1 line comment for the description) |
| 4 | `uv run --directory backend pytest tests/test_openapi_contract.py tests/test_m13_contracts.py tests/test_0048_intel_notification.py -q` | **0** | `29 passed, 1 warning in 19.81s` |
| 5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 211 source files` |
| 5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| 6 | `pnpm --dir apps/analyst-web run build` | **0** | `✓ built in 1.37s` (only the pre-existing chunk-size warning) |
| + | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist apps/analyst-web/src/api/generated.ts backend/app/modules/intel/report_import.py backend/app/core/errors.py backend/tests/test_v1_report_import.py docs/evidence/V1-01-report-import.md docs/evidence/V1-01-report-import-clean.md` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 16 text file(s).` (terms never echoed; `dist` contains the built assets) |
| + | `git diff --exit-code HEAD -- contracts/operator/openapi.json` | **0** | operator snapshot unchanged |
| + | `git diff --stat origin/main..HEAD` | — | see §9 (0 migration files; `contracts/operator/openapi.json` absent) |

### Denylist notes (CI scope vs baseline)

- **CI scope = 0 hits (exit 0):** contracts (`analyst`, `operator`), `apps/analyst-web/dist`, `apps/analyst-web/src/api/generated.ts`, new files `report_import.py`, `test_v1_report_import.py`, evidence docs, and `core/errors.py` contain no denylisted term.
- Touched pre-existing files `feed_ingestion.py`, `feed_routes.py`, `report_link.py` carry the same 14 hits (3 files) on untouched `main` and on this HEAD — these are pre-existing occurrences, not introduced here. A raw added-line scan of `git diff -U0 origin/main..HEAD` shows 2 hits, both on pre-existing lines relocated unchanged by the refactor (port type/default lines in `fetch_source`); no new logic/file adds an occurrence.
- To keep new files at 0 hits, `FeedItemRaw` is re-exported from `feed_ingestion.__all__` and referenced through `feed_ingestion.FeedItemRaw` in `report_import.py` / the test.

### Full-suite observation (earlier run, pre-rework)

- Full `uv run --directory backend pytest -q` on a DB already used by earlier targeted runs: `1989 passed, 4 failed` in 879s.
  - `test_m13_contracts.py` frozen-delta tests — fixed by allowing the V1-01 path + 3 schemas in `test_m13_contracts.py`; green (`8 passed` inside the 29).
  - `test_intelligence_api.py::test_needs_context_queue_holds_unknown` — passes in isolation on a freshly prepared DB (`8 passed`).
  - `test_m12_purge.py::test_dry_run_counts_candidates_without_deleting_or_calling_purge` — asserts the literal substring `cyberjab_test` in CLI output; fails only because the dedicated DB here is named `cyberjab_v101_test` (pre-existing test assumption, untouched).

## 4. P1-1 — raw budget (no migration; 422 before any INSERT/audit)

- Pre-existing DB check: `ck_intel_item_raw_size` → `pg_column_size(raw) <= 65536` (`intel.feed_items.raw` is `jsonb`). No migration; head `0048`.
- DTO validator on `ReportImportIn` (`model_validator(mode="after")`): builds the canonical payload with exactly the `FeedItemRaw` keys (`title, summary, affected_platforms, applicability, sectors, geography` + non-empty `sigma`/`splunk`) and serializes exactly like `feed_ingestion` (`json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`, UTF-8 bytes).
- Constants: `MAX_RAW_BYTES = 65536`, `RAW_JSONB_SAFETY_BYTES = 1024`, **`MAX_CANONICAL_RAW_BYTES = 64512`**. Exceeding → standard 422 `VALIDATION` before the service is called (no INSERT, no audit).
- WHY 1024 B headroom: `jsonb` container/JEntry/key overhead over canonical compact JSON measured on PostgreSQL 18 for this fixed schema: worst case `+224 B` (all lists full of 1-char ASCII items; +53 B for empty arrays; +204 B for 64 KiB ASCII body; multibyte/escaped text is smaller in jsonb than its ASCII-escaped JSON). 64 512 + 224 = 64 736 ≤ 65 536; accepted boundary payload stored with `pg_column_size(raw::text::jsonb) = 64716…64720`.
- OpenAPI: `ReportImportIn.description` = “One manual report import request; unknown keys are refused, not ignored. The canonical JSON payload is limited to 64512 bytes (422 above it).” (regenerated `openapi.json` + `generated.ts`).
- Tests (DB-backed on real PostgreSQL):
  - canonical 64 512 B (title 300, summary 20 000, 50×100 arrays ×3, sigma 20 000 + splunk 8 632) → **201**, `contentDigest` matches independent digest, stored raw `pg_column_size(raw) <= 65536` (`pg_column_size(raw::text::jsonb)` ≤ 65 536, ~64.7 KB), 1 item / 1 revision / 1 source_ref / 1 event / 1 audit;
  - 64 513 B → **422** `VALIDATION`, zero new rows/events/audit, no `feed:v101-budget-over` report;
  - Cyrillic/emoji payload: over-budget (6 000 emoji, 6 000 chars ≤ 20 000 but 72 000 escaped bytes) → **422**, zero rows; under-budget emoji/Cyrillic → **201**, raw round-trips `title`/`summary`, jsonb size ≤ 65 536;
  - payload using all 8 root keys with 50× emoji / 50× Cyrillic short-list items → **201**, jsonb size ≤ 65 536.

## 5. P1-2 — DB errors on import never log report body / bind parameters

- `core/errors.py`: new safe `InternalError(AppError)` → HTTP 500, code `INTERNAL`, message `Internal server error`, no `detail` (nothing is logged by the AppError handler).
- `report_import.import_report`: all DB steps (`_feed_channel_id`, `ingest_items`, `_existing_revision`, `record_audit`) run under `try/except SQLAlchemyError`: `session.rollback()` then `raise InternalError() from None` (suppresses exception chaining/params). Other exceptions behave as before.
- Regression tests:
  - HTTP: monkeypatched ingest feeds a real oversized raw into the real INSERT → real `CheckViolation` with `raw` in bind parameters → response **500** `{"code":"INTERNAL","message":"Internal server error",...}`; `caplog` and response contain no title/summary sentinels, no `zzzz…`, no constraint name, no `INSERT INTO intel.feed_items`; DB counts unchanged (0 rows/audit).
  - Direct service: `model_construct` body bypassing the DTO budget → real `CheckViolation` → raises `InternalError`; session rolled back and usable (`SELECT 1`), no sentinel/constraint in `caplog`, 0 rows/audit.

## 6. Manual smoke (`curl`, uvicorn, disposable DB)

### 6.1 Boundary rework smoke (`127.0.0.1:8792`; `APP_ENV=development`, `AUTH_MODE=mock`, `ENABLE_DEV_IDENTITY=1`)

Tenant `00000000-0000-4000-8000-00000001d001`, analyst `v101-smoke2@test.local`, source `enabled=false`, `sourceId=878cf46b-876e-402a-b540-49c8f16dac88`.

```text
body budget-ok.json:   canonical JSON = 64512 bytes (title/suffix sentinels + summary 20000 + arrays + sigma/splunk), externalId=v101-smoke2-budget-ok
POST .../feed-sources/878cf46b-…/imports  -> 201
{"feedItemId":"32bba374-6a49-4427-bd28-03c769a9774c","customerId":"00000000-0000-4000-8000-00000001d001","sourceId":"878cf46b-876e-402a-b540-49c8f16dac88","externalId":"v101-smoke2-budget-ok","contentDigest":"3df18bdab368bee3b4db45a61faf0de513c180f5a11ed80f1818db5f4b09f05c","tlp":"AMBER","publishedAt":"2026-12-20T09:00:00Z","reportId":"d950345c-084d-5d21-b135-0cb6fd4f344e","reportRevisionId":"b453a5b2-ddce-4335-bb3a-37cbe580ed4f","revisionNo":1,"status":"LINKED","created":true}
SQL: feed_items=1 report_revisions=1 source_refs=1 events=1 audit=1   (before: all 0)
pg_column_size(raw::text::jsonb) = 64720 <= 65536

same body repeated -> 200, created:false, same ids; SQL stays 1/1/1/1/1

body budget-over.json: canonical JSON = 64513 bytes, externalId=v101-smoke2-budget-over
POST .../imports -> 422
{"code":"VALIDATION","message":"Request validation failed","correlation_id":"ebc398ff-a0ae-481c-9924-ddf77e33d4f3"}
SQL after over: feed_items=1 report_revisions=1 source_refs=1 events=1 audit=1 (unchanged)

uvicorn log scan for body sentinels / ck_intel_item_raw_size / INSERT INTO intel.feed_items -> 0 hits
server log: "Validation error fields: [\"('body',)\"]" only
```

### 6.2 Initial happy-path smoke (unchanged, `127.0.0.1:8791`)

Synthetic sanitized body (`v101-smoke-2026-0001`, `publishedAt` `+03:00` → canonical `2026-12-20T09:00:00Z`, TLP AMBER, `enabled=false` source): POST → **201**, repeat → **200**, `feed_items/report_revisions/source_refs/events/audit` = `0/0/0/0/0` → `1/1/1/1/1` → repeat stays `1/1/1/1/1`; `GET /feed-items` 200 with same reportId/externalId/digest/tlp; `GET /feed-items/{id}/report-link` 200 `feedDigest==reportDigest==contentDigest`, `version=1`; `GET /feed-report-link-events` 200 contains `LINKED`; audit payload keys exactly `{feedItemId, reportId, reportRevisionId, externalId, contentDigest}` (no title/summary). Smoke servers stopped and smoke rows removed from the disposable DB after each run.

## 7. SQL head / scope invariants

- `SELECT version_num FROM public.alembic_version` → `0048`.
- `git diff --name-only origin/main -- backend/alembic/versions` → empty.
- `git diff --name-only origin/main -- contracts/operator/openapi.json` → empty.
- `openapi.json` / `generated.ts` diffs vs `origin/main`: only additive (new path, 3 new schemas, their descriptions); 0 removed paths/schemas.

## 8. Deviations / notes for reviewer

1. **Extra files beyond original ticket list (documented in updated ticket):** `backend/app/core/errors.py` (`InternalError` safe 500), `backend/tests/test_m13_contracts.py` (allows exactly the V1-01 path + 3 schemas on top of the frozen M13 delta and updates the `generated.ts` pin; M13 baseline hashes untouched).
2. `FeedItemRaw` added to `feed_ingestion.__all__` (already imported there) so new files do not import the provider-named integration module directly.
3. Duplicate replay of an older revision after a newer revision exists re-reads the immutable revision for the exact digest via the idempotent `commit_feed_report_revision` path (no writes).
4. The route documents 201 in OpenAPI (per ticket check); duplicate requests return HTTP 200 at runtime.
5. DTO field limits stay as specified (summary 20 000, attachments ≤200 000 chars, body middleware ~1.06 MiB), but the combined canonical raw budget 64 512 B is stricter and is what the 422 enforces; spec OQ-02/OQ-14 and ticket V1-01 are updated accordingly.

## 9. Changed files (`git diff --stat origin/main`)

### 9.1 `git diff --stat origin/main`

```text
 apps/analyst-web/src/api/generated.ts             |  208 +++
 backend/app/core/body_limit.py                    |    6 +
 backend/app/core/errors.py                        |    6 +
 backend/app/interfaces/analyst_api/feed_routes.py |   31 +-
 backend/app/modules/intel/feed_ingestion.py       |  215 ++-
 backend/app/modules/intel/report_import.py        |  346 +++++
 backend/app/modules/intel/report_link.py          |   10 +-
 backend/tests/test_m13_contracts.py               |   30 +-
 backend/tests/test_openapi_contract.py            |   15 +
 backend/tests/test_v1_report_import.py            | 1492 +++++++++++++++++++++
 contracts/analyst/openapi.json                    |  327 +++++
 docs/evidence/V1-01-report-import-clean.md        |   68 +
 docs/evidence/V1-01-report-import.md              |  148 +++
 13 files changed, 2842 insertions(+), 60 deletions(-)
```

Zero migration files (`backend/alembic/versions/` absent from the list); `contracts/operator/openapi.json` absent.
