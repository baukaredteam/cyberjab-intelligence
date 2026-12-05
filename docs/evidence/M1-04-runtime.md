# M1-04 Runtime Evidence

- Date: 2026-12-05
- Environment: Windows Server 2022, PostgreSQL 18.4, roles `cyberjab_migrator` (owner) and `cyberjab_app` (runtime).

## Delivered

- Migration `0004`: `relevance.matches`, `match_revisions`, `match_reasons` with named FKs, unique constraints, immutable-revision triggers, forced RLS, read-only grants, and `intelligence.authorized_report_feed()` (SECURITY DEFINER, fixed search_path, filters by the transaction scope).
- Deterministic rule engine (`relevance-v1`) with three-valued factors; unknown inventory is never `NO_MATCH`.
- Prepared analysis card (`analysis-brief-v1`) from code templates only.
- Recompute service and CLI (`scripts/recompute_relevance.py`): new revision only when inputs/outcome change; existing revisions are never mutated.
- Analyst endpoints: `GET /intelligence`, `/intelligence/needs-context`, `/intelligence/{report_id}`, `/intelligence/{report_id}/matches/{customer_id}` with bounded search (≤200 chars, ≤50 rows) and pagination.

## Verified

| Check | Result |
|---|---|
| Relevance matrix R1/R2 × A/B (unit) | R1xA MATCH, R1xB UNKNOWN, R2xA NO_MATCH, R2xB MATCH |
| Unknown inventory (exhaustive) | UNKNOWN, never NO_MATCH |
| Sector agreement alone | Never MATCH |
| Recompute twice | First run 4 revisions, second run 0 |
| Main feed: A shows R1 only; B shows R2 only | PASS |
| Needs-context: B contains R1 | PASS |
| R2 absent from A's main feed | PASS |
| Limited identity on Organization B (feed, needs-context, detail) | 404 |
| Match detail | Reasons for all 4 factors, prepared card route START_ANALYSIS |
| NO_MATCH match detail | Retrievable with outcome NO_MATCH |
| Unknown report match | 404 |
| Bounded search | "hardening" hits 1, no match 0, 201 chars → 422 |
| Shared report tables readable by app role | Denied (entries go through the authorized feed) |
| `ruff`, `mypy --strict`, `lint-imports` | PASS |
| `pytest` with real PostgreSQL | **76 passed** |
| Frontend lint, vitest, tsc + vite build | PASS |

## Review findings (Reviewer FAIL on a9f2180) and disposition

| ID | Sev | Finding | Disposition |
|---|---|---|---|
| P1-1 | P1 | CI and `test.ps1` never ran `import_fixtures.py`/`recompute_relevance.py`, so M1-04 tests failed on a clean CI database | **Fixed**: both scripts added to CI and `test.ps1` after `seed.py`; README documents the order; `test_intelligence_api` has an autouse session fixture that imports fixtures and recomputes, so the suite is order-independent |
| P2-1 | P2 | YAML depth was checked after parsing; extreme nesting raised `RecursionError`, unhashable keys raised `TypeError` | **Fixed**: both are converted to `BoundedParseError`; tests for `[` × 1500 and `? [a, b]: 1` |
| P2-2 | P2 | Recompute read the mutable `organizations` row while writing the immutable `profile.content` provenance | **Fixed**: `RelevanceInput` is built from `profile.content`; the organizations row is a derived cache |
| P2-3 | P2 | Recompute was not concurrency-safe | **Fixed (single-writer)**: the CLI takes a PostgreSQL advisory lock; duplicate unique-key races are documented as single-writer only |
| P3 | P3 | TRUNCATE bypasses row triggers; match integrity not enforced; test pollution; unvalidated importer fields; no index on `match_reasons` | Tracked in the risk register for the next slice; test pollution was fixed (changed-body test now rolls back) |

## Verified (after fixes)

| Check | Result |
|---|---|
| `pytest` with real PostgreSQL | **78 passed** |
| Recompute immediately after the suite | 0 new revisions (no test pollution) |
| `ruff`, `mypy --strict`, `lint-imports`, frontend build | PASS |

## Notes

- Every (organization, report) pair has a match row; the feed filters `MATCH`, the secondary queue `UNKNOWN`, and archived `NO_MATCH` stays retrievable.
- Residual risk (accepted for M1-02, still valid): the scope GUC can be set by any SQL-capable role; RLS stays defense in depth, and every route also enforces service-level scope.
