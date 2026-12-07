# M2-07 Runtime Verification & Release Gate

- Ticket: M2-07 (E2E and release gate), final M2 ticket
- Verified code commit: `4aa3269ff6a08e17bd5530146cddf72c3e32c520` (`m2-07-e2e`)
- Release-gate tooling commit: `69eb5055748b68e75608f01f8c20ae4d4f9ddea7` (test infra only: `scripts/test.ps1`, `apps/analyst-web/e2e/support/evidence.ts`)
- Base commit: `b9ca817eb0798877ab3f5f62a7c4e33afc67980a` (`m2`, migrations at `0021`)
- Primary run: `release-4aa3269` — 2026-12-06 17:15:36–17:16:15 America/Los_Angeles (UTC-08:00)
- Release-gate run: `test-results/2026-12-07T02-17-24-588Z` — 2026-12-07 02:17 UTC (2026-12-06 18:17 America/Los_Angeles), tree clean at `69eb505`
- Environment: Windows Server 2022, PostgreSQL 18.4 native, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Python `3.11.9`, Chromium (Chrome channel)
- Database: disposable `cyberjab_test`, roles `cyberjab_migrator` (schema owner) and `cyberjab_app` (runtime), rebuilt from a data reset → `alembic downgrade base` → `alembic upgrade head` → seed → fixtures → relevance recompute. The release gate now rebuilds it twice: before the backend suite and again before Playwright.
- Working tree at summary time: **clean** (`working_tree_dirty: false` at `69eb505`)
- Verdict: **GO** — M2 scenario green on a clean database; no P0/P1/P2 findings. Owner merge decision remains separate. The literal ticket gate `.\scripts\test.ps1 -DbTests -E2E` now exits 0.

## What the scenario proves

One Playwright spec (`apps/analyst-web/e2e/m2-customer-knowledge.spec.ts`) drives the public analyst routes through:

import → preview/diff → approve → PIR/inventory commit → reassess → override → restart → scope negative.

The browser uses the real UI; the API contexts use the seeded identities. Every request still passes the real API role and tenant checks. The dev-only identity switcher predates M2 and has no `CUSTOMER_STEWARD` key, so the harness maps only the browser's analyst header to `steward@cyberjab.local`; the reviewer opens a fresh tab and uses the real `reviewer@cyberjab.local` identity. This adapter is test-only and documented under P3-2.

## Commands and exit codes

| # | Command | Exit | Result |
|---|---|---|---|
| 1 | `node scripts/m2-e2e-prepare.mjs` | 0 | data reset; `downgrade base` → `upgrade head`; `alembic current` = `0021 (head)`; seed, 3 profile fixtures, 2 reports, 6 match revisions |
| 2 | `pnpm --dir apps/analyst-web exec playwright test` | 0 | `2 passed` — M1-07 (12.2 s) and M2-07 (16.5 s), 25/25 recorded steps passed |
| 3 | `uv run --directory backend ruff check .` | 0 | All checks passed |
| 4 | `uv run --directory backend mypy app` | 0 | Success: no issues in 61 source files |
| 5 | `uv run --directory backend lint-imports` | 0 | 2 contracts kept, 0 broken |
| 6 | clean DB → `uv run --directory backend pytest` | 0 | `220 passed, 1 warning` in 184.83 s |
| 7 | `pnpm --dir apps/analyst-web lint` | 0 | eslint clean |
| 8 | `pnpm --dir apps/analyst-web test` | 0 | 8 files, 43 tests passed |
| 9 | `pnpm --dir apps/analyst-web build` | 0 | TypeScript 5.9.3 + Vite build, 158 modules |
| 10 | `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | 0 | OpenAPI snapshot and `generated.ts` are in sync |
| 11 | `node scripts/denylist-scan.mjs --require-all --out …` | 0 | `DENYLIST PASS: 0 hits; 5 term(s) across 70 file(s)` |
| 12 | `.\scripts\test.ps1 -DbTests -E2E` | 0 | `220 passed` → `43 passed` → `2 passed`; database rebuilt before the backend suite and again before Playwright; see the rework section |

Artifacts: [prepare log](../../../M2-07-artifacts/release-4aa3269/m2-e2e-prepare.log),
[denylist report](../../../M2-07-artifacts/release-4aa3269/denylist-report.json).

## Release-gate rework (`69eb505`)

At `22d0d51` the literal ticket gate was red (exit 1) even though both Playwright specs pass on a clean database. Two test-infra defects caused it; neither is in the M2-07 spec, product code or migrations.

1. pytest leaves an approved R2/B analysis in the shared test database. `POST /analyses` returns that existing analysis (`backend/app/modules/analysis/service.py:77-88`), so M1's negative step edits a hypothesis authored by pytest's analyst and receives 403 from the author-only guard (`m1-runtime.spec.ts:407-420`).
2. `runPsqlProcess` called `spawnSync` with Node's 1 MiB default `maxBuffer`. Once the database accumulated matches, the `matches.csv` snapshot passed that limit and psql output stopped with `ENOBUFS` (`e2e/support/evidence.ts:230-245`).

A third problem appeared while re-running: `import_fixtures.py` rejects a database left behind by a previous E2E run with `ConflictError: content already exists as revision 1`, because the spec edited the profile (current revision 2) while the fixture digest still exists as revision 1. Seeding alone therefore cannot make the gate repeatable.

Fix, two files:

- `scripts/test.ps1`: with `-DbTests`, run `node scripts/m2-e2e-prepare.mjs` before pytest; with `-E2E`, run it again between vitest and Playwright. Both phases start from reset → `downgrade base` → `upgrade head` → seed → fixtures → relevance, at head `0021`.
- `e2e/support/evidence.ts`: `maxBuffer: 64 MiB` for the psql spawn.

| Case | Command | Result |
|---|---|---|
| Red, before fix | `.\scripts\test.ps1 -DbTests -E2E` at `22d0d51` | **exit 1** — M1 step 10: `expect(edit.status).toBe(200)` received 403; M2 `1 passed` |
| Green, after fix | same command at `69eb505` | **exit 0** — pytest `220 passed` (186.82 s), vitest `43 passed`, Playwright `2 passed` (M1 12.2 s, M2 17.1 s) |
| Repeatability | same command again | **exit 0** — identical counts, no manual cleanup between runs |
| Evidence run, clean tree | same command at `69eb505`, `git status` clean | **exit 0** — `summary.json`: `commit_sha 69eb5055748b…`, `working_tree_dirty false`, `verdict PASS`, 25/25 steps |
| Buffer mechanism | psql emitting 2.55 MB, default vs 64 MiB | default `status null / ENOBUFS` at 1,058,957 bytes; 64 MiB `status 0`, 2,550,000 bytes |

Gate artifacts: `test-results/2026-12-07T02-17-24-588Z/` (`summary.json`, `m2-summary.json`, SQL and API snapshots, screenshots, backend/frontend logs). The gate intentionally leaves the disposable database mutated; the next run rebuilds it, as the repeatability row shows.

## Playwright result (M2-07)

`1 passed`, 12/12 M2 steps passed, 16.5 s. In the combined run both specs pass: `2 passed (42.5 s)`.

| # | Step | Result | Duration |
|---|---|---|---|
| 1 | Clean start, steward role, two-organization scope, baseline profile proposed, PIR/inventory absent | PASS | 245 ms |
| 2 | YAML preview shows `updated` diff and all three unknown keys; no revision written | PASS | 1402 ms |
| 3 | Steward commits the import as revision 2; actor steward; unknown keys visible in the panel | PASS | 253 ms |
| 4 | Reviewer approves the exact imported revision in a fresh reviewer tab | PASS | 1429 ms |
| 5 | Steward commits PIR revision 1 and inventory revision 1 with a verified field | PASS | 1252 ms |
| 6 | Reviewer approves PIR and inventory revisions | PASS | 1495 ms |
| 7 | Explicit reassess binds match revision 2 to the exact approved profile/PIR/inventory ids; `relevance-v2`, `MATCH`, badge cleared | PASS | 1144 ms |
| 8 | Human override creates revision 3, `actor=human`, `NO_MATCH`, effective = head, not stale | PASS | 480 ms |
| 9 | Same-context reassess is a no-op and keeps the human revision | PASS | 61 ms |
| 10 | Restart + cleared `localStorage`: match decision, profile/PIR/inventory approvals, unknown keys and audit actions persist | PASS | 6758 ms |
| 11 | Scope/role negatives: limited gets 404 for B; analyst/reviewer cannot write knowledge; steward cannot approve; stale approval is 409 | PASS | 1014 ms |
| 12 | Console 0 errors; page network 0 unexpected 4xx/5xx | PASS | 176 ms |

Evidence:

- [summary.json](../../../M2-07-artifacts/release-4aa3269/summary.json) — `verdict: PASS`, `commit_sha: 4aa3269…`, `working_tree_dirty: false`, 25 passed steps
- [m2-summary.json](../../../M2-07-artifacts/release-4aa3269/m2-summary.json) — exact revision ids, digests, reassessed/overridden match payloads
- [trace.zip (M2)](../../../M2-07-artifacts/release-4aa3269/playwright/m2-customer-knowledge-M2-0-34eb2-wledge-runtime-release-gate-chromium/trace.zip)
- [screenshots](../../../M2-07-artifacts/release-4aa3269/screenshots) — `01-import-preview-diff.png` … `10-final.png`
- [API JSON snapshots](../../../M2-07-artifacts/release-4aa3269/api-json) — 63 responses
- [SQL snapshots](../../../M2-07-artifacts/release-4aa3269/sql) — revisions, decisions, products, audit, matches
- [console.log](../../../M2-07-artifacts/release-4aa3269/console.log), [network.log](../../../M2-07-artifacts/release-4aa3269/network.log)
- [backend.out.log](../../../M2-07-artifacts/release-4aa3269/backend.out.log), [backend.err.log](../../../M2-07-artifacts/release-4aa3269/backend.err.log)

## Exact ids from `release-4aa3269`

| Item | Id / value |
|---|---|
| Organization A (Northwind Aviation) | `0c74040a-7420-54db-81a6-ae82da757b64` |
| Organization B (Meridian Fintech) | `185fbc6c-e185-5672-a63d-87776eb518dd` |
| Report R1 | `5e9bb900-7bc7-5fd3-9efb-46e61f459f93` |
| Baseline profile revision | `08363ef7-72bd-499f-bc7a-03e3ca3bfc96` |
| Imported/approved profile revision 2 | `5983429d-14a0-439e-b3a0-e41c7a0a1ba7` |
| PIR revision 1 | `6f359f3d-781f-442f-a455-5b9e6669ec82` |
| Inventory revision 1 | `ef3a19d1-63cf-4462-981c-af5790659c8a` |
| Reassessed match revision 2 (system) | `38a5eb46-a8b0-4a64-8396-b5db63653dd6` |
| Override match revision 3 (human) | `9a7ee20d-bbd8-4120-985b-77672918e9ca` |

## Persistence after restart (AC-34 / AC-35)

Backend and frontend were stopped and restarted against the same PostgreSQL database; the page was reloaded after `localStorage.clear()`.

| Item | Evidence | Result |
|---|---|---|
| Human override | `m2-match-after-restart.json`: `actor: human`, `outcome: NO_MATCH`, revision `9a7ee20d…`, `reassessment_required: false` | PASS |
| Profile | `m2-profile-after-restart.json`: current = approved = `5983429d…`, unknown keys present | PASS |
| PIR | `m2-pir-after-restart.json`: approved revision `6f359f3d…` | PASS |
| Inventory | `m2-inventory-after-restart.json`: approved revision `ef3a19d1…`, field `process.command_line` | PASS |
| Audit history | `m2-history-after-restart.json` contains `PROFILE_IMPORT_COMMIT`, `PIR_COMMIT`, `INVENTORY_COMMIT`, `REVISION_APPROVE`, `MATCH_REASSESS`, `MATCH_OVERRIDE` | PASS |
| Client state | `localStorage.length === 0` after reload | PASS |

## Negative checks (AC-35 / AC-37 / AC-41)

| Case | Identity | Status |
|---|---|---|
| B feed / detail / match / profile | limited | 404 |
| B profile import preview | analyst (no steward) | 403 `FORBIDDEN` |
| PIR commit | analyst (no steward) | 403 `FORBIDDEN` |
| Profile preview | reviewer (no steward) | 403 |
| Approve own imported revision | steward (no reviewer) | 403 `FORBIDDEN` |
| Approve the superseded baseline revision | reviewer | 409 `CONFLICT` |
| Same-context reassess after override | steward | 200, human revision kept |
| Limited UI | limited | one organization; B absent |

`/openapi.json` remains served; `test_openapi_matches_frozen_snapshot` passed inside the 220-test run. Grants/RLS/append-only/trigger checks are covered by `test_db_privileges.py`, `test_identity_scope.py`, `test_customer_approvals.py`, `test_pir_revisions.py`, `test_inventory_revisions.py`, `test_reassessment.py`, `test_match_override.py`.

## AC mapping

| AC | Result | Evidence |
|---|---|---|
| AC-44 | PASS | `m2-e2e-prepare.log`: full `downgrade base` → `upgrade head` to `0021`; `test_db_privileges.py` + RLS/append-only tests; `test_openapi_matches_frozen_snapshot`; `generate:api` + `git diff --exit-code` clean |
| AC-45 | PARTIAL | Local: ruff, mypy, import-linter, pytest, lint, build, vitest, Playwright, denylist all green with exact SHA. GitHub Actions was not executed from this machine |
| AC-46 | PASS | parser caps (`test_parsing.py`, `test_profile_import.py`); digest stability and diff determinism (profile/PIR/inventory tests); 20 parallel CAS (`test_twenty_parallel_cas_writers_produce_one_revision`, `test_twenty_parallel_overrides_produce_one_revision`); cross-customer negatives (`test_identity_scope.py`, E2E step 11); stale/self approval (`test_customer_approvals.py`, E2E step 11); reassess no-op (`test_reassessment.py`, E2E step 9); override persistence (`test_match_override.py`, E2E step 10); audit correlation id (`test_approve_current_revision_writes_audit_with_request_id`, `test_commit_records_author_audit…`) |
| AC-47 | PASS | No P0/P1; no P2 waiver required. Feature Map updated with the M2-07 evidence IDs |
| AC-48 | PASS | Synthetic organizations/reports only; no real data, no deploy, no AI, no pilot-readiness claim |

## Findings

| ID | Sev | Finding | Disposition |
|---|---|---|---|
| P0 | — | None | — |
| P1 | — | None | — |
| P2 | — | None | — |
| P3-1 | P3 | `.\scripts\test.ps1 -DbTests -E2E` ran pytest and Playwright against the same non-reset database. The M2-01/06 tests leave an approved R2/B analysis; M1's negative self-approval step then receives it from `POST /analyses` and the reviewer edit returns 403 (`m1-runtime.spec.ts:376-420`). This is the same isolation class as M1-07 P3-1 and is not caused by the M2-07 files. | **Resolved in `69eb505`**: the gate now rebuilds the disposable database before pytest (`import_fixtures` also needs the baseline) and again before Playwright. Both specs are unchanged. |
| P3-2 | P3 | The DEV identity switcher has no `CUSTOMER_STEWARD` key. The E2E maps only the browser analyst header to the seeded steward and uses a fresh reviewer tab; API role checks are unchanged. | Test adapter; no production code change in M2-07. |
| P3-3 | P3 | The Feature Map lives outside the repository in the handoff packet and is updated there, not in the commit. | `cyberjab-m0-handoff/m0-packet/feature-map.md` |
| P3-4 | P3 | `scripts/test.ps1` now depends on `scripts/m2-e2e-prepare.mjs`, which asserts that `alembic current` starts with `0021`. The next migration makes the gate red until that assertion is updated. | Acceptable on this branch (base `m2` is at `0021`); update the expected head in the same change that adds the next migration. |

## Not verified

- ruff, mypy and import-linter were not rerun for `69eb505`: that commit touches only `scripts/test.ps1` and `e2e/support/evidence.ts`, no Python or product code. The `4aa3269` run above covers them.
- GitHub Actions execution (YAML and the same commands were validated locally; no remote workflow run from this machine).
- `pip-audit` / `pnpm audit` (CI jobs; not run here).
- Firefox/WebKit and mobile layouts (Chromium desktop only).
- Real customer data, provider ingestion, delivery, AI and pilot readiness (explicitly out of M2).
- Concurrent load beyond the 20-writer tests in pytest.
