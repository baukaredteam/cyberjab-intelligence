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

## Review findings (Reviewer FAIL) and disposition

| ID | Sev | Finding | Disposition |
|---|---|---|---|
| P1-1 | P1 | A reviewer could edit an analyst's hypothesis and approve that revision, because only the hypothesis creator was checked | **Fixed**: edit and submit require the hypothesis author; a decision also rejects the revision's own author. Tests cover the reviewer-edit chain |
| P1-2 | P1 | `source_refs` cited the current match report revision instead of the analysis' exact report revision | **Fixed**: migration `0011` adds `intelligence.report_revision_meta(revision_id)` authorized through historical match revisions; the product cites `match.report_revision_id`. A reimport test asserts revision 2 cites the same report revision as revision 1 |
| P2-1 | P2 | After `REQUEST_CHANGES`, the same revision could be resubmitted, then deadlocked | **Fixed**: submit rejects a revision that already has a decision (409); test added |
| P2-2 | P2 | Product INSERT policies were not tenant-tied to their parent | **Fixed** in `0011`; cross-tenant inserts for products and product revisions are denied by test |
| P2-3 | P2 | `downgrade 0009` dropped the child table before its FK | **Fixed**: the FK is dropped first |
| P3 | P3 | Two E501 lines, missing products model import, queue without role gate, weak source assertions | **Fixed**: ruff clean, `products.models` imported in `app.main`, queue requires REVIEWER (403 for analyst), the product test compares exact revision ids and digests |

## Updated verification

`pytest` with real PostgreSQL: **108 passed**; `ruff`, `mypy --strict`, `lint-imports`, frontend eslint/vitest/build all pass.

## Notes

- The decision binds the exact `revision_id` (and stores the revision digest on the revision row); a newer revision cannot be approved by an old decision.
- Review decisions and product revisions are append-only at the database level.
