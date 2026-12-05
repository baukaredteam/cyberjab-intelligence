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
| `pytest` with real PostgreSQL | **93 passed** (count at the current SHA; earlier rows describe the first pass) |
| Start is idempotent per match revision | PASS |
| Edit creates revision N+1 | PASS |
| Stale expected revision → 409 | PASS |
| 20 parallel edits → exactly one 200, 19 × 409 | PASS |
| Edit after submit → 409; second submit → 409 | PASS |
| Limited identity starting or reading an Organization B analysis | 404 |
| History: `analysis.started` with actor and correlation ID | PASS |
| Frontend eslint, vitest, tsc + vite build | PASS |
| OpenAPI snapshot and generated client regenerated | PASS, no drift |

## Review findings (Reviewer FAIL) and disposition

| ID | Sev | Finding | Disposition |
|---|---|---|---|
| P0 | P0 | `app.main` did not import all ORM models, so `POST /analyses` failed in the real process with `NoReferencedTableError`; pytest masked it because tests imported the missing modules | **Fixed**: `app.main` imports every model module; a subprocess test imports only `app.main` and asserts the full metadata |
| P1 | P1 | Returning a hypothesis to earlier content (A→B→A) hit `uq_hypothesis_revisions_digest` and returned 500 | **Fixed**: migration `0006` drops the digest uniqueness (revision_no remains the CAS guard); A→B→A test passes |
| P2 | P2 | History showed only `analysis.started` | **Fixed**: hypothesis events carry `analysis_id`; the test asserts all three actions |
| P2 | P2 | Concurrent start returned one 500 from `uq_analyses_match` | **Fixed**: the insert runs in a savepoint; on `IntegrityError` the existing analysis is returned. 8 parallel starts → 8 × 200, one id |
| P2 | P2 | The submit button could send an old revision and lose edits | **Fixed**: submit saves the dirty form first, then submits the new revision number |
| P2 | P2 | RLS insert policy did not tie a revision to its parent tenant's customer | **Fixed**: the insert policy requires `h.id = hypothesis_id AND h.customer_id = customer_id`; a cross-tenant insert is denied by test |
| P3 | P3 | No immutable trigger on audit events; no analysis index; UI could start outside START_ANALYSIS; no UI tests | **Partly fixed**: audit trigger, expression index, UI start guard. UI tests remain tracked for M1-07 |

## Updated verification

`pytest` with real PostgreSQL: **93 passed**; `ruff`, `mypy --strict`, `lint-imports`, frontend eslint/vitest/build all pass.

## Second review pass (PASS WITH FINDINGS, 2 P2) and disposition

| ID | Sev | Finding | Disposition |
|---|---|---|---|
| P2-1 | P2 | The RLS parent tie was a tautology (`h.customer_id = customer_id` resolved to the inner column), and `analyses`/`hypotheses`/`review_decisions` insert policies were not parent-tied | **Fixed** in migration `0007`: every outer reference is qualified and each child row must match its parent's tenant; the cross-tenant test now runs with **both** tenants in scope and covers revisions and analyses |
| P2-2 | P2 | `0006` downgrade failed after an A→B→A history because it recreated the digest uniqueness | **Fixed**: `0006` is forward-only for that constraint (documented in the migration); the rest of the downgrade still works |
| P3 | P3 | UI kept the old revision after a save succeeded but submit failed; no server-side route gate; stale counts in evidence | **Fixed**: state is updated after the save, and `start_analysis` refuses a non-`MATCH` route; counts updated |

## Third review pass (PASS WITH FINDINGS, 2 P2) and disposition

| ID | Sev | Finding | Disposition |
|---|---|---|---|
| P2-1 | P2 | `analyses_insert` did not tie `profile_revision_id` to the tenant; `review_decisions_insert` used an unqualified `h.id = hypothesis_id` that resolved inside the subquery | **Fixed** in migration `0008`: the profile revision must belong to the analysis customer, and the decision must bind `review_decisions.hypothesis_id` to `review_decisions.hypothesis_revision_id` with `r.customer_id = h.customer_id`. Tests cover both with two tenants in scope |
| P2-2 | P2 | `downgrade 0005` followed by `upgrade head` failed because `0006` dropped the digest constraint unconditionally | **Fixed**: `DROP CONSTRAINT IF EXISTS`; verified with a real round-trip `downgrade 0005 → upgrade head → 0008 (head)` |

## Live HTTP smoke: inconclusive

Starting the dev stack from the agent shell hung twice (the wrapper never returned), so no live HTTP transcript is claimed for this slice. The same endpoints were exercised through TestClient against the real PostgreSQL, which is the evidence above. The dev-start hang is tracked for M1-07 (likely a log-file handle held by an orphaned process); ports were cleaned afterwards.

## Known limitations

- Review decisions and product drafts are M1-06b; the `review_decisions` table exists but no decision endpoint is exposed yet.
- Playwright E2E remains M1-07.
