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

## Notes

- Every (organization, report) pair has a match row; the feed filters `MATCH`, the secondary queue `UNKNOWN`, and archived `NO_MATCH` stays retrievable.
- Residual risk (accepted for M1-02, still valid): the scope GUC can be set by any SQL-capable role; RLS stays defense in depth, and every route also enforces service-level scope.
