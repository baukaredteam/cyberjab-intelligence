# V1-02 — Relevance for an imported report: `recompute_relevance.py --report-id`

- **Ticket:** V1-02 (`V1-V3-tickets.md` §V1-02), spec `V1-V3-grill-spec.md` §4.4, OQ-09.
- **Branch:** `v1-02-relevance-report` in isolated worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v1-02`, based on `origin/main` = `126393432973ad79ddec72465227e174b9a0ce25`.
- **Date:** 2026-12-27.
- **Touched files:** `backend/app/modules/relevance/service.py`, `backend/scripts/recompute_relevance.py`, `backend/tests/test_v1_relevance_recompute.py` (new), `docs/evidence/V1-02-relevance.md` (new).
- **Migrations:** none; Alembic head stays `0048`; `backend/alembic/versions/` unchanged.
- **Push/merge:** not performed (`main` untouched).

## 1. Environment (disposable database)

- Dedicated disposable database `cyberjab_v102_test` (owner `cyberjab_migrator`, roles `cyberjab_migrator` / `cyberjab_app`). `cyberjab_dev`, `cyberjab_test` and staging were not written to.
- Rebuilt and seeded from migrations: `node scripts/m3-e2e-prepare.mjs` with `EXPECTED_HEAD=0048` → `0048 (head)`, `M3 test database prepared at head 0048.`, exit 0; baseline recompute `new match revisions: 12`.
- Baseline observable state: 6 organizations, 2 reports, Alembic head `0048`. All data in the probes is synthetic.

```powershell
$env:DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v102_test'
$env:DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v102_test'
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v102_test'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v102_test'
```

## 2. TDD — RED → GREEN

| Step | Command | Exit | Result |
|---|---|---|---|
| RED | `uv run --directory backend pytest tests/test_v1_relevance_recompute.py -q` before implementation | **1** | `7 failed, 3 passed, 1 warning in 10.93s` — signature has no `report_id` (`KeyError`), CLI `--help` lacks `--report-id`, invalid UUID not rejected, DB/CLI tests fail with `TypeError: recompute_all() got an unexpected keyword argument 'report_id'`. The 3 passing tests are characterization pins: valid UUID requires `DATABASE_URL_MIGRATOR`, advisory lock/DSN unchanged, no-arg behaviour unchanged. |
| GREEN | `uv run --directory backend pytest tests/test_v1_relevance_recompute.py -q` after implementation | **0** | `10 passed, 1 warning in 16.02s` |

## 3. Verification commands (exit codes and counts, final HEAD)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest tests/test_v1_relevance_recompute.py tests/test_relevance_engine.py tests/test_intelligence_api.py -q` | **0** | `27 passed, 1 warning in 16.45s` |
| 1b | `uv run --directory backend pytest tests/test_analysis_workflow.py -q` (AC-4 regression) | **0** | `15 passed, 1 warning in 8.55s` |
| 2 | `uv run --directory backend python scripts/recompute_relevance.py --help` | **0** | `usage: recompute_relevance.py [-h] [--report-id UUID]`; option `--report-id UUID  Recompute only this report id instead of every report.` |
| 3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 3 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 212 source files` |
| 3 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| 4 | `node scripts/denylist-scan.mjs --require-all --out verify-denylist.json backend/tests/test_v1_relevance_recompute.py backend/app/modules/relevance/service.py backend/scripts/recompute_relevance.py contracts/analyst/openapi.json contracts/operator/openapi.json docs/evidence/V1-02-relevance.md` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s).` (terms never echoed) |
| + | `git diff --name-only origin/main -- backend/alembic/versions` | **0** | empty — 0 migration files changed |

### What the tests cover

- `test_recompute_all_report_id_is_optional_keyword_only`: signature is `recompute_all(session, *, report_id: uuid.UUID | None = None)`.
- `test_recompute_for_one_report_only_and_is_idempotent` (AC-1, AC-2): imports two reports; recompute with `report_id=A` creates `Match`/`MatchRevision` rows only for A (count equals organizations), leaves B with zero rows; returns the created count; repeat with A returns `0`; recompute with B creates only B; unknown UUID returns `0`.
- `test_imported_report_enters_intelligence_only_after_recompute` (AC-3): V1-01 import → `GET /intelligence` and `/intelligence/needs-context` do not contain the report; after `recompute_all(session, report_id=...)` the analyst feed contains `report_id` with `outcome == "MATCH"`; for a profile with `macos` only, the exhaustive disjoint report is absent from both lists and `/matches` reports `NO_MATCH`.
- `test_partial_disjoint_report_lands_in_needs_context` (AC-3): partial disjoint report is `UNKNOWN` for the `macos` profile and appears in `GET /intelligence/needs-context` with `outcome == "UNKNOWN"`, absent from `GET /intelligence`; `/matches` reports `UNKNOWN`.
- `test_recompute_without_report_id_keeps_full_behaviour` (AC-4): no-arg call recomputes all organization × report pairs (exact count asserted) and is idempotent (`0` on second call).
- `test_cli_report_id_recomputes_only_that_report` (AC-5): `--report-id A` outputs `new match revisions: <organizations>`, repeat outputs `new match revisions: 0`; no-arg CLI run recomputes the remaining pairs; rows for only the requested report exist after the filtered runs.
- `test_cli_help_lists_report_id`, `test_cli_rejects_invalid_report_id` (argparse exit != 0), `test_cli_valid_report_id_requires_migrator_dsn`, `test_cli_keeps_migrator_dsn_and_advisory_lock` (AC-5): `LOCK_KEY = 741_852_963`, `DATABASE_URL_MIGRATOR`, advisory lock/unlock SQL untouched.

## 4. CLI output (`new match revisions: N`)

Real run against `cyberjab_v102_test` after importing two synthetic reports (V1-01 `POST .../imports`, `201`, `status: LINKED`, `revisionNo: 1`):

```text
$ python scripts/recompute_relevance.py --report-id 20d14f25-2411-5728-9bc8-7e4f6995c1a9
new match revisions: 8
exit=0

$ python scripts/recompute_relevance.py --report-id 110c7f4b-abaa-5e98-b74b-1737924d7cd3
new match revisions: 8
exit=0

$ python scripts/recompute_relevance.py --report-id 20d14f25-2411-5728-9bc8-7e4f6995c1a9
new match revisions: 0
exit=0
```

## 5. `GET /api/analyst/v1/intelligence` JSON (imported report)

Before recompute — both lists empty for the imported report ids:

```json
{
  "GET /intelligence?customer_id=ORG_WIN": [],
  "GET /intelligence/needs-context?customer_id=ORG_MAC": []
}
```

After recompute (ANALYST, `X-Dev-User` of the synthetic analyst):

```json
{
  "GET /intelligence?customer_id=ORG_WIN": [
    {
      "customer_id": "00000000-0000-4000-8000-00000002a001",
      "report_id": "110c7f4b-abaa-5e98-b74b-1737924d7cd3",
      "title": "Synthetic V1-02 advisory",
      "summary": "Synthetic summary for the relevance recompute test.",
      "outcome": "MATCH"
    },
    {
      "customer_id": "00000000-0000-4000-8000-00000002a001",
      "report_id": "20d14f25-2411-5728-9bc8-7e4f6995c1a9",
      "title": "Synthetic V1-02 advisory",
      "summary": "Synthetic summary for the relevance recompute test.",
      "outcome": "MATCH"
    }
  ],
  "GET /intelligence?customer_id=ORG_MAC": [],
  "GET /intelligence/needs-context?customer_id=ORG_MAC": [
    {
      "customer_id": "00000000-0000-4000-8000-00000002b001",
      "report_id": "110c7f4b-abaa-5e98-b74b-1737924d7cd3",
      "title": "Synthetic V1-02 advisory",
      "summary": "Synthetic summary for the relevance recompute test.",
      "outcome": "UNKNOWN"
    }
  ]
}
```

- `ORG_WIN` profile: `platforms: ["windows_sysmon"]`, `sector: "finance"`, `geo: ["Singapore"]`.
- `ORG_MAC` profile: `platforms: ["macos"]`, `sector: "finance"`, `geo: ["Singapore"]`.
- Report `20d14f...` is exhaustive with `windows_sysmon` → `MATCH` for `ORG_WIN`, `NO_MATCH` for `ORG_MAC` (absent from both lists).
- Report `110c7f...` is partial with `windows_sysmon` → `MATCH` for `ORG_WIN`, `UNKNOWN` for `ORG_MAC` (shown only in `/intelligence/needs-context`).

## 6. Scope and constraints

- `recompute_all(session, *, report_id: uuid.UUID | None = None)`: when `report_id` is set, the report query is `select(Report).where(Report.id == report_id)`; when omitted, the previous `select(Report)` behaviour is unchanged.
- CLI adds only `argparse` with `--report-id` (type `uuid.UUID`, default `None`); `DATABASE_URL_MIGRATOR`, advisory lock key `741_852_963`, and the lock/unlock flow are unchanged.
- No changes to relevance engine/rules, HTTP routes, contracts, frontend, or migrations.
- Evidence contains synthetic data only; no credentials or secrets are recorded.
