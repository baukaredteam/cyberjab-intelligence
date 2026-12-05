# M1-07 Runtime Verification & Release Gate

- Ticket: M1-07 (Runtime verification and release gate)
- Verified commit: `12123b7450100a4bf14305b63004383c7b8d0795` (`m1`)
- Base commit: `19fa9945c2daade1656278a4d2443edf24d67886` (migrations at `0011`)
- Run id: `release-12123b7`
- Started / finished: 2026-12-05 11:16:40–11:16:59 America/Los_Angeles (UTC-08:00)
- Environment: Windows Server 2022, PostgreSQL 18.4 native, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Python `3.11.9`
- Database: disposable `cyberjab_test`, roles `cyberjab_migrator` (schema owner) and `cyberjab_app` (runtime), rebuilt from `alembic downgrade base` → `upgrade head` → seed → fixtures → relevance recompute.
- Verdict: **GO** — no P0/P1/P2 findings. Owner merge decision is still required separately.

## Scope of this run

The Playwright harness did not exist in the repository. This run adds it under
`apps/analyst-web/e2e`, adds the missing stable selectors with a minimal diff,
and runs the runbook scenario steps 1–12 plus console/network assertions and the
AC-15 denylist scan.

## Reproduction

```powershell
# from the repository root on m1
node scripts/m1-e2e-prepare.mjs
pnpm --dir apps/analyst-web build
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run-m1-e2e.ps1 `
  -RunId release-12123b7 -SkipBuild
```

The runner rebuilds the database, runs Playwright, copies `trace.zip`, and runs
the denylist scan against API JSON, OpenAPI, the production bundle and backend
logs. It starts/stops `uvicorn` and Vite with `Start-Process`-style detached
processes and kills the process tree, so no `.run` PID files are involved.

Supporting gates:

```powershell
uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
uv run --directory backend pytest          # clean database: 108 passed
pnpm --dir apps/analyst-web lint
pnpm --dir apps/analyst-web test           # 2 passed
pnpm --dir apps/analyst-web build
pnpm --dir apps/analyst-web generate:api   # no diff against contracts/analyst/openapi.json
pnpm audit --prod --audit-level high       # no known vulnerabilities
```

## Playwright result

`1 passed (22.3s)`, 13/13 recorded steps passed. Two consecutive clean passes
on the same final source tree were produced before the evidence commit
(`local-10`, `local-11`), then the exact commit run `release-12123b7`.

| # | Step | Result | Duration |
|---|---|---|---|
| 1 | Clean start, `/health`, `/ready`, `/me`, seeded scope, matrix A/B | PASS | 1095 ms |
| 2 | Library A: R1 visible, R2 absent | PASS | 330 ms |
| 3 | Switch to B: R2 in feed, R1 only in needs-context as UNKNOWN | PASS | 263 ms |
| 4 | Detail drawer: four tabs, cited platform/sector reasons, limitations, keyboard tab navigation | PASS | 471 ms |
| 5 | Edit hypothesis → revision 2; stale CAS returns 409 | PASS | 665 ms |
| 6 | Submit exact revision → `UNDER_REVIEW` | PASS | 181 ms |
| 7 | Reviewer approves exact revision | PASS | 585 ms |
| 8 | Analyst sees `APPROVED`, revision 2, review + submit history | PASS | 759 ms |
| 9 | Product draft references the approved revision; no send control | PASS | 353 ms |
| 10 | Negative: author self-approval 403; stale decision 409 | PASS | 753 ms |
| 11 | Isolation: limited identity gets 404 for every B endpoint; UI scope has only A | PASS | 871 ms |
| 12 | Restart backend+frontend on the same DB; feed, match, revision, decision, product restored; localStorage cleared | PASS | 6077 ms |
| 13 | Console has 0 errors; page network has 0 unexpected 4xx/5xx | PASS | 208 ms |

Evidence:

- [summary.json](../../../M1-07-artifacts/release-12123b7/summary.json)
- [trace.zip](../../../M1-07-artifacts/release-12123b7/trace.zip)
- [console.log](../../../M1-07-artifacts/release-12123b7/console.log) — 9 messages, 0 errors
- [network.log](../../../M1-07-artifacts/release-12123b7/network.log) — 40 API/document entries; the single `ERR_ABORTED` is the deliberate restart transition, recorded separately in `expected_transition_events`
- [screenshots](../../../M1-07-artifacts/release-12123b7/screenshots) — 12 checkpoints (`01-library-a` … `12-final`)
- [backend.out.log](../../../M1-07-artifacts/release-12123b7/backend.out.log), [backend.err.log](../../../M1-07-artifacts/release-12123b7/backend.err.log)
- [API JSON snapshots](../../../M1-07-artifacts/release-12123b7/api-json)
- [SQL snapshots](../../../M1-07-artifacts/release-12123b7/sql)
- [denylist report](../../../M1-07-artifacts/release-12123b7/denylist-report.json)

## Persistence (AC-10 / AC-11)

The process was stopped and restarted against the same PostgreSQL database. The
page was reloaded after `localStorage.clear()`.

| Item | Evidence | Result |
|---|---|---|
| Feed | A shows R1, not R2 after reload | PASS |
| Match explanation | platform `windows` reason rendered again | PASS |
| Hypothesis revision | `APPROVED`, revision 2, same revision id and edited statement | PASS |
| Review decision | History shows `hypothesis.review.approve`; SQL has the reviewer decision | PASS |
| Product draft | `/reports` shows the draft; `GET /products` returns the same revision id, title, body and hypothesis source ref | PASS |
| localStorage authority | `localStorage.length === 0` after reload; app fully usable | PASS |

SQL snapshot (`sql/counts.json`): 2 analyses, 4 hypothesis revisions, 2 review
decisions, 2 products, 10 audit events. The approved product cites the exact
hypothesis revision `aaa15f81-3ef6-4e74-bad1-b1068a9a4858` (revision 2).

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
| `apps/analyst-web/dist` (production bundle) | 3 | 0 |
| `artifacts/api-json` (all captured API responses) | 34 | 0 |
| `artifacts/backend.out.log` | 1 | 0 |
| `artifacts/backend.err.log` | 1 | 0 |
| **Total** | **41** | **0** |

Scanner: `scripts/denylist-scan.mjs` (case-insensitive, binary-safe, terms never
echoed). Result: `DENYLIST PASS: 0 hits; 5 term(s) across 41 text file(s).`

## Release gate (AC-23 / AC-24)

- `.github/workflows/ci.yml` now has an `e2e` job: PostgreSQL service, clean
  database, production build, Playwright Chromium, Playwright E2E, denylist
  scan (`--require-all`), and artifact upload (`.github/workflows/ci.yml:74`).
- The E2E job fails closed if the `DENYLIST_TERMS` repository secret is absent.
- Workflow YAML was parsed locally (`jobs: backend, frontend, e2e`); GitHub
  Actions itself was **not** executed from this machine. That remains the only
  unverified gate.
- Existing CI steps (lint, mypy, import-linter, pytest, migration up/down,
  frontend build/test, dependency audit) were run locally on a clean database.

## Findings

| ID | Sev | Finding | Evidence / disposition |
|---|---|---|---|
| P0 | — | None | — |
| P1 | — | None | — |
| P2 | — | None | — |
| P3-1 | P3 | Backend integration tests assume a clean database. Re-running `pytest` after E2E against the same non-reset DB produced 2 failures because `_fresh_match_revision()` only refreshes R1, so the second B/R2 test reuses an analysis created by E2E. A clean-DB run is 108/108 passed; CI resets the DB first. | `backend/tests/test_review_and_products.py:186`; tracked for test hygiene, not a product defect. |
| P3-2 | P3 | The deliberate restart aborts one in-flight page request. The gate records it as `expected_transition_events` and requires every entry to be `ERR_ABORTED`; the post-restart phase is asserted clean. | `apps/analyst-web/e2e/m1-runtime.spec.ts:571`, `apps/analyst-web/e2e/support/evidence.ts:146` |
| P3-3 | P3 | The CI E2E job needs the private `DENYLIST_TERMS` secret; without it the job fails by design. | `.github/workflows/ci.yml:74` |
| P3-4 | P3 | The Feature Map lives outside the repository in the handoff packet; it was updated there with M1-07 evidence IDs and is not part of the repo commit. | `cyberjab-m0-handoff/m0-packet/feature-map.md` |
| P3-5 | P3 | E2E runs the Vite dev server because the identity switcher exists only in development builds. The production bundle is built and denylist-scanned, but not exercised end-to-end. | By design (ADR-003 dev-only identity). |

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
| AC-04–AC-05 | PASS | E2E step 4; screenshot `03-detail-overview.png` |
| AC-06–AC-07 | PASS | E2E steps 5–6; SQL revisions 1→2 |
| AC-08 | PASS | E2E steps 7, 10; 403/409 JSON responses |
| AC-09 | PASS | E2E step 9; product source refs and no send control |
| AC-10–AC-11 | PASS | E2E step 12; restart + `localStorage` cleared |
| AC-12, AC-14 | PASS | E2E step 11; 8 × 404 and scoped list/UI |
| AC-15 | PASS | 0 hits across 41 files |
| AC-16, AC-17 | PASS | `pytest` clean run: 108 passed (`test_config.py`, `test_parsing.py`) |
| AC-18–AC-22 | PASS | `pytest` clean run; SQL revisions/decisions/products/audit |
| AC-23 | PARTIAL | Local equivalent green; GitHub Actions not executed |
| AC-24 | PASS | This document + `summary.json` + trace + screenshots + logs + SQL |
| AC-25 | PASS | No P0/P1/P2 findings |
| AC-26 | PASS | Handoff Feature Map updated with M1-07 evidence IDs |
