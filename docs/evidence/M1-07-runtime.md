# M1-07 Runtime Verification & Release Gate

- Ticket: M1-07 (Runtime verification and release gate), rework after independent review
- Verified commit: `239241b95a77d2c28ff8d8119854c9291b38313d` (`m1`)
- Base commit: `19fa9945c2daade1656278a4d2443edf24d67886` (migrations at `0011`)
- Primary run: `release-239241b` — 2026-12-05 11:43:44–11:44:02 America/Los_Angeles (UTC-08:00)
- CI-auth simulation: `ci-simulation-239241b` — 2026-12-05 11:44:21–11:44:39 Pacific
- Negative gate run: `negative-sql-failure-239241b` — 2026-12-05 11:44:58–11:45:15 Pacific
- Environment: Windows Server 2022, PostgreSQL 18.4 native, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Python `3.11.9`
- Database: disposable `cyberjab_test`, roles `cyberjab_migrator` (schema owner) and `cyberjab_app` (runtime), rebuilt from `alembic downgrade base` → `upgrade head` → seed → fixtures → relevance recompute.
- Working tree at summary time: **clean** (`working_tree_dirty: false`) in all three runs.
- Verdict: **GO** — P1 and both P2 findings are fixed and proven; no P0/P1/P2 remains. Owner merge decision is still required separately.

## Rework disposition

| ID | Finding | Fix | Proof |
|---|---|---|---|
| P1-1 | `psqlEnv()` did not pass a URL password, so CI (`PGPASSWORD=postgres`, role password `ci-migrator`) failed SQL snapshots; SQL failure could not fail the gate | URL password → `PGPASSWORD=decodeURIComponent(url.password)`; no URL password → delete `PGPASSWORD` and use pgpass; `psql -w`; SQL/auth failure feeds the computed verdict and the test exits non-zero | Two full runs on the verified SHA: `release-239241b` exercises the no-password pgpass path and the pgpass-derived URL password path; `ci-simulation-239241b` runs with `PGPASSWORD=postgres` in the environment and URL passwords from pgpass (`password_source: url`). `negative-sql-failure-239241b` exits 1 with `verdict: FAIL` |
| P2-1 | Evidence cited a hypothesis revision that is absent from every artifact | Replaced with the revision actually present in `products.csv` / `hypothesis_revisions.csv` / `products-after-restart.json` for this run | Approved revision `535c58f6-e277-4649-b4e9-254abfc9cf75`; product `852a5447-2c21-4dc0-9a9c-430748cce33c` |
| P2-2 | `summary.json` could say PASS when a step failed or the SQL snapshot failed | Verdict is computed from all step statuses, `sqlOk`, psql-auth failures and unexpected console/network messages (`computeGateVerdict`); `afterAll` throws when the verdict is not PASS | 6 verdict unit tests; `negative-sql-failure-239241b` summary `verdict: FAIL`, `gate_failures: ["sql snapshot failed or wrote no files"]`, runner exit 1 |

## psql authentication proof (P1)

The gate exercises the exact `psqlEnvironment()` used by the SQL snapshots:

| Run | Environment | Case | Result |
|---|---|---|---|
| `release-239241b` | no password in DSN, normal env | URL without password → `PGPASSWORD` removed, pgpass used | status 0, `pgpassword_removed: true` |
| `release-239241b` | no password in DSN, poisoned `PGPASSWORD` | password placed in the URL from pgpass → URL wins | status 0, `pgpassword_from_url: true` |
| `ci-simulation-239241b` | `PGPASSWORD=postgres`, URL password from pgpass (CI-style DSN) | URL password wins over the environment | status 0, `password_source: "url"`, `pgpassword_from_url: true` |

Artifacts: [psql-env.json (normal)](../../../M1-07-artifacts/release-239241b/psql-env.json),
[psql-env.json (CI simulation)](../../../M1-07-artifacts/ci-simulation-239241b/psql-env.json),
[summary.json (CI simulation)](../../../M1-07-artifacts/ci-simulation-239241b/summary.json).

## Playwright result

`1 passed`, 13/13 recorded steps passed, 21.5 s.

| # | Step | Result | Duration |
|---|---|---|---|
| 1 | Clean start, `/health`, `/ready`, `/me`, seeded scope, matrix A/B | PASS | 951 ms |
| 2 | Library A: R1 visible, R2 absent | PASS | 268 ms |
| 3 | Switch to B: R2 in feed, R1 only in needs-context as UNKNOWN | PASS | 243 ms |
| 4 | Detail drawer: four tabs, cited platform/sector reasons, limitations, keyboard tab navigation; screenshot taken on Overview | PASS | 460 ms |
| 5 | Edit hypothesis → revision 2; stale CAS returns 409 | PASS | 572 ms |
| 6 | Submit exact revision → `UNDER_REVIEW` | PASS | 169 ms |
| 7 | Reviewer approves exact revision | PASS | 539 ms |
| 8 | Analyst sees `APPROVED`, revision 2, review + submit history | PASS | 709 ms |
| 9 | Product draft references the approved revision; no send control | PASS | 367 ms |
| 10 | Negative: author self-approval 403; stale decision 409 | PASS | 896 ms |
| 11 | Isolation: limited identity gets 404 for every B endpoint; UI scope has only A | PASS | 757 ms |
| 12 | Restart backend+frontend on the same DB; feed, match, revision, decision, product restored; localStorage cleared | PASS | 5619 ms |
| 13 | Console has 0 errors; page network has 0 unexpected 4xx/5xx | PASS | 193 ms |

Evidence:

- [summary.json](../../../M1-07-artifacts/release-239241b/summary.json) — `verdict: PASS`, `working_tree_dirty: false`
- [trace.zip](../../../M1-07-artifacts/release-239241b/trace.zip)
- [console.log](../../../M1-07-artifacts/release-239241b/console.log) — 9 messages, 0 errors
- [network.log](../../../M1-07-artifacts/release-239241b/network.log) — 40 entries; the single `ERR_ABORTED` is the deliberate restart transition, recorded in `expected_transition_events`
- [screenshots](../../../M1-07-artifacts/release-239241b/screenshots) — 12 checkpoints; `03-detail-overview.png` is the Overview tab
- [backend.out.log](../../../M1-07-artifacts/release-239241b/backend.out.log), [backend.err.log](../../../M1-07-artifacts/release-239241b/backend.err.log)
- [API JSON snapshots](../../../M1-07-artifacts/release-239241b/api-json) — 34 responses
- [SQL snapshots](../../../M1-07-artifacts/release-239241b/sql)
- [denylist report](../../../M1-07-artifacts/release-239241b/denylist-report.json)

## Persistence (AC-10 / AC-11)

The backend and frontend were stopped and restarted against the same PostgreSQL
database. The page was reloaded after `localStorage.clear()`.

| Item | Evidence | Result |
|---|---|---|
| Feed | A shows R1, not R2 after reload | PASS |
| Match explanation | platform `windows` reason rendered again | PASS |
| Hypothesis revision | `APPROVED`, revision 2, id `535c58f6-e277-4649-b4e9-254abfc9cf75`, edited statement | PASS |
| Review decision | History shows `hypothesis.review.approve`; SQL decision `ec52557d-dc34-4723-9a56-a69e0154261e` | PASS |
| Product draft | `/reports` shows the draft; `GET /products` returns product `852a5447-2c21-4dc0-9a9c-430748cce33c`, hypothesis source ref `535c58f6-e277-4649-b4e9-254abfc9cf75` | PASS |
| localStorage authority | `localStorage.length === 0` after reload; app fully usable | PASS |

SQL snapshot (`sql/counts.json`): 2 analyses, 4 hypothesis revisions, 2 review
decisions, 2 products, 10 audit events. The main product cites the exact
approved revision `535c58f6-e277-4649-b4e9-254abfc9cf75`; the Beta-scope product
`3f209c11-c9d2-4af6-9da1-d297b172e5fd` is used only for isolation checks.

## Isolation (AC-12 / AC-14)

`limited@cyberjab.local` has `customer_access` only for Northwind Aviation. All
requests below were live HTTP calls through the API on the running backend.

| Endpoint | Status |
|---|---|
| `GET /customers` | 200, only Northwind Aviation |
| `GET /intelligence?customer_id=B` | 404 |
| `GET /intelligence/needs-context?customer_id=B` | 404 |
| `GET /intelligence/{R2}?customer_id=B` | 404 |
| `GET /intelligence/{R2}/matches/{B}` | 404 |
| `GET /analyses/{B analysis}` | 404 |
| `GET /analyses/{B analysis}/history` | 404 |
| `GET /products/{B product}` | 404 |
| `GET /products` | 200, no B product |
| UI organization selector and `/organizations` | only Northwind Aviation |

Pool reuse was exercised sequentially: limited(A) → analyst(B) → limited(A);
the second limited response still contained no B data. `test_identity_scope.py`
also covers pool reuse with the real PostgreSQL role.

Negative decisions: `negative-self-approval.json` = 403 `FORBIDDEN`;
`negative-stale-approval.json` = 409 `CONFLICT`;
`cas-stale-revision.json` = 409 `CONFLICT`.

## Denylist scan (AC-15)

Terms were supplied through the gitignored `.denylist-terms` file (and can be
supplied via `DENYLIST_TERMS` / `DENYLIST_FILE`). The list is not committed.

| Target | Files | Hits |
|---|---|---|
| `contracts/analyst/openapi.json` | 1 | 0 |
| `apps/analyst-web/dist` (production bundle) | 4 | 0 |
| `artifacts/api-json` (all captured API responses) | 34 | 0 |
| `artifacts/backend.out.log` | 1 | 0 |
| `artifacts/backend.err.log` | 1 | 0 |
| **Total** | **41** | **0** |

Scanner: `scripts/denylist-scan.mjs` (case-insensitive, binary-safe, terms never
echoed). Result: `DENYLIST PASS: 0 hits; 5 term(s) across 41 text file(s).`

## Release gate (AC-23 / AC-24)

- `.github/workflows/ci.yml` has an `e2e` job: PostgreSQL service, clean
  database, production build, Playwright Chromium, Playwright E2E, denylist
  scan (`--require-all`), and artifact upload (`.github/workflows/ci.yml:74`).
- The E2E job fails closed if the `DENYLIST_TERMS` repository secret is absent.
- Workflow YAML was parsed locally (`jobs: backend, frontend, e2e`); GitHub
  Actions itself was **not** executed from this machine. That remains the only
  unverified gate.
- Existing CI steps (lint, mypy, import-linter, pytest, migration up/down,
  frontend build/test, dependency audit) were run locally on a clean database.

## Findings

| ID | Sev | Finding | Disposition |
|---|---|---|---|
| P0 | — | None | — |
| P1 | — | None | P1-1 fixed and proven above. |
| P2 | — | None | P2-1 and P2-2 fixed and proven above. |
| P3-1 | P3 | Backend integration tests assume a clean database. Re-running `pytest` after E2E against the same non-reset DB produced 2 failures because `_fresh_match_revision()` only refreshes R1, so a later B/R2 test reuses an analysis created by E2E. A clean-DB run is 108/108 passed; CI resets the DB first. | Tracked; not rewritten in this rework. `backend/tests/test_review_and_products.py:186` |
| P3-2 | P3 | The deliberate restart aborts one in-flight page request. The gate records it as `expected_transition_events`, requires every entry to be `ERR_ABORTED`, and asserts the post-restart phase clean. | `apps/analyst-web/e2e/m1-runtime.spec.ts:583`, `apps/analyst-web/e2e/support/evidence.ts:147` |
| P3-3 | P3 | The CI E2E job needs the private `DENYLIST_TERMS` secret; without it the job fails by design. | `.github/workflows/ci.yml:74` |
| P3-4 | P3 | The Feature Map lives outside the repository in the handoff packet; it was updated there with M1-07 evidence IDs and is not part of the repo commit. | `cyberjab-m0-handoff/m0-packet/feature-map.md` |
| P3-5 | P3 | E2E runs the Vite dev server because the identity switcher exists only in development builds. The production bundle is built and denylist-scanned, but not exercised end-to-end. | By design (ADR-003 dev-only identity). |

Resolved cheap P3 items from the review: `summary.json` now carries
`working_tree_dirty` (false in all three final runs); the denylist table counts
the 4 dist files correctly (1 + 4 + 34 + 1 + 1 = 41); `03-detail-overview.png`
is captured on the Overview tab; the earlier pre-rework run claim was removed
and replaced by the two exact-SHA runs above.

## Verdict failure proof (P2-2)

`negative-sql-failure-239241b` runs the same gate with a simulated SQL snapshot
failure:

- runner exit: **1**
- [summary.json](../../../M1-07-artifacts/negative-sql-failure-239241b/summary.json): `verdict: FAIL`,
  `gate_failures: ["sql snapshot failed or wrote no files"]`, `sql.ok: false`
- Playwright fails in `afterAll` with `Evidence gate FAIL`, so a missing SQL
  snapshot can never be published as PASS.

Verdict unit tests (`e2e/support/verdict.test.ts`): 6 cases, including failed
step, empty run, missing SQL, auth failure and unexpected console/network output.

## Not verified

- GitHub Actions execution (no remote workflow run from this machine; YAML and
  the same commands were validated locally).
- `pip-audit` locally (the CI backend job runs it).
- Firefox/WebKit and mobile layouts (Chromium desktop only).
- Real provider ingestion, delivery or production identity (explicitly out of M1).
- Concurrent pool stress beyond the sequential scope-reuse checks and the
  backend pool-reuse tests.

## Acceptance mapping

| AC | Result | Evidence |
|---|---|---|
| AC-01–AC-03 | PASS | E2E steps 2–3; `feed-a`, `feed-b`, `needs-context-b` JSON |
| AC-04–AC-05 | PASS | E2E step 4; `03-detail-overview.png` |
| AC-06–AC-07 | PASS | E2E steps 5–6; SQL revisions 1→2 |
| AC-08 | PASS | E2E steps 7, 10; 403/409 JSON responses |
| AC-09 | PASS | E2E step 9; product source refs and no send control |
| AC-10–AC-11 | PASS | E2E step 12; restart + `localStorage` cleared |
| AC-12, AC-14 | PASS | E2E step 11; 7 × 404 and scoped list/UI |
| AC-15 | PASS | 0 hits across 41 files |
| AC-16, AC-17 | PASS | `pytest` clean run: 108 passed (`test_config.py`, `test_parsing.py`) |
| AC-18–AC-22 | PASS | `pytest` clean run; SQL revisions/decisions/products/audit |
| AC-23 | PARTIAL | Local equivalent green; GitHub Actions not executed |
| AC-24 | PASS | This document + `summary.json` + trace + screenshots + logs + SQL |
| AC-25 | PASS | No P0/P1/P2 findings |
| AC-26 | PASS | Handoff Feature Map updated with M1-07 evidence IDs |
