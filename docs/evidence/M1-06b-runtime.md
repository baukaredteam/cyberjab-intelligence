# M1-06b Runtime Evidence

- Date: 2026-12-05
- Environment: Windows Server 2022, PostgreSQL 18.4, roles `cyberjab_migrator` (owner) and `cyberjab_app` (runtime).

## Delivered

- Migration `0009`: `products.products` and `products.product_revisions` with RLS, tenant-tied insert policies, immutable-revision trigger, read/write grants limited to drafts.
- Migration `0010`: the authorized report feed also exposes the report revision number and content digest (no direct grant on shared report tables).
- Review service: `GET /reviews/queue`, `POST /analyses/{id}/review-decisions` with FOR UPDATE, exact-revision binding, author ≠ reviewer, reviewer role required, one decision per revision, transitions `APPROVE → APPROVED`, `REJECT → REJECTED`, `REQUEST_CHANGES → DRAFT`.
- Product service: `POST /products` only from an `APPROVED` hypothesis, `GET /products`, `GET /products/{id}`; `source_refs` are built server-side from the exact report, profile, match and hypothesis revisions with their digests. Drafts only: no approval, send or delivery.
- UI: working review queue with approve/request-changes/reject and mandatory rationale; reports page listing product drafts; product draft form in the Analysis tab after approval.

## Verified

| Check | Result |
|---|---|
| `alembic upgrade head` on dev and test DB | PASS |
| `ruff`, `mypy --strict` (45 files), `lint-imports` | PASS |
| `pytest` with real PostgreSQL | **104 passed** |
| Queue lists the submitted revision | PASS |
| Analyst (no REVIEWER role) cannot decide | 403 |
| Reviewer approves the exact revision | 200, status APPROVED |
| Second decision on the same revision | 409 |
| REQUEST_CHANGES | status back to DRAFT |
| REJECT | status REJECTED |
| Author reviewing own hypothesis | 403 |
| Stale revision id | 409 |
| Product draft from a DRAFT hypothesis | 409 |
| Product draft from APPROVED | 200 with 4 source refs (report, profile, match, hypothesis), all with digests |
| Product get/list and cross-tenant access | 200 for owner scope, 404 for limited on Organization B |
| Frontend eslint, vitest, tsc + vite build | PASS |

## Notes

- The decision binds the exact `revision_id` (and stores the revision digest on the revision row); a newer revision cannot be approved by an old decision.
- Review decisions and product revisions are append-only at the database level.
