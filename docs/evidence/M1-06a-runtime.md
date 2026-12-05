# M1-06a Runtime Evidence

- Date: 2026-12-05
- Environment: Windows Server 2022, PostgreSQL 18.4, roles `cyberjab_migrator` (owner) and `cyberjab_app` (runtime).

## Delivered

- Migration `0005`: `governance.audit_events`, `analysis.analyses/analysis_steps/hypotheses/hypothesis_revisions/hypothesis_evidence`, `review.review_decisions`; forced RLS with scope policies, insert/update policies only on the narrow runtime paths, immutable-history triggers, indexes.
- Analysis service: start from an exact match revision (customer, report and profile revision are derived server-side, never accepted from the client), CAS hypothesis editing with `SELECT ... FOR UPDATE` and `(hypothesis_id, revision_no)` uniqueness, submit to review, audit events.
- API: `POST /analyses`, `GET /analyses/{id}`, `PATCH /analyses/{id}/hypothesis`, `POST /analyses/{id}/submit`, `GET /analyses/{id}/history`.
- Minimal UI: the drawer's Analysis tab starts the analysis, edits statement/rationale/alternatives/criteria, saves a new revision, submits for review; the History tab lists audit events.

## Verified

| Check | Result |
|---|---|
| `alembic upgrade head` (0005) on dev and test DB | PASS |
| Migration downgrade 0005 → 0004 → upgrade | PASS |
| `ruff`, `mypy --strict` (40 files), `lint-imports` (2 kept) | PASS |
| `pytest` with real PostgreSQL | **88 passed** |
| Start is idempotent per match revision | PASS |
| Edit creates revision N+1 | PASS |
| Stale expected revision → 409 | PASS |
| 20 parallel edits → exactly one 200, 19 × 409 | PASS |
| Edit after submit → 409; second submit → 409 | PASS |
| Limited identity starting or reading an Organization B analysis | 404 |
| History: `analysis.started` with actor and correlation ID | PASS |
| Frontend eslint, vitest, tsc + vite build | PASS |
| OpenAPI snapshot and generated client regenerated | PASS, no drift |

## Live HTTP smoke: inconclusive

Starting the dev stack from the agent shell hung twice (the wrapper never returned), so no live HTTP transcript is claimed for this slice. The same endpoints were exercised through TestClient against the real PostgreSQL, which is the evidence above. The dev-start hang is tracked for M1-07 (likely a log-file handle held by an orphaned process); ports were cleaned afterwards.

## Known limitations

- Review decisions and product drafts are M1-06b; the `review_decisions` table exists but no decision endpoint is exposed yet.
- Playwright E2E remains M1-07.
