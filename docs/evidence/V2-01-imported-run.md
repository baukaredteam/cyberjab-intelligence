# V2-01 - Imported report passes Run S0 -> S4 -> H1 -> S6(G5) -> H2 -> S7 -> H3

- **Ticket:** V2-01 (`V1-V3-tickets.md` §V2-01), spec `V1-V3-grill-spec.md` §5.
- **Branch:** `v2-01-imported-run` in isolated worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v2-01`, based on `origin/main` = `be7c7c9e18fcf86dbdfa4bc52d4cbb1628388f2e`.
- **CLEAN:** `refactor(V2-01): strip AC narration comments (CLEAN)` - removed AC-narration comments from the test; assertions, fixtures, SQL and `fixtures/reports/v2_canonical_import_report.json` are unchanged (the test AST was identical at that commit).
- **Rework (post-Review BLOCK):** fixes P1-1 (seeded-DB recompute count), P1-2 (cross-tenant relevance teardown), P3-2 (literal G3 reason and Admiralty `("B","5")`) and P3-3 (socket-guard wording) - see §2a and §3a. Still test/evidence-only: no production code changed.
- **Rework 2 (post-delta-review P2-1/P3):** restored the `rating["credibility"]` assertion (literal + cross-check against `accepted_codes`); fixed evidence accuracy (stale line reference, run-specific artifact order in §4, `R ≠ A`, baseline profile wording). See §2b and §3b. Still test/evidence-only: no production code changed.
- **Date:** 2026-12-29.
- **Touched files:**
  - `fixtures/reports/v2_canonical_import_report.json` (new) - synthetic canonical V1-01 request body (`report` + `publishedAt` + `tlp`; `externalId` added by the test).
  - `backend/tests/test_v2_imported_report_run.py` (new) - DB/HTTP integration test over the existing API.
  - `docs/evidence/V2-01-imported-run.md` (new).
- **Production code changes:** none. `backend/app/**`, `backend/alembic/**`, contracts and frontend are unchanged; Alembic head stays `0048`.
- **Migrations:** none.
- **Push/merge:** not performed; `main` untouched.

## 1. Environment (two disposable databases)

Both databases are dedicated and disposable (owner `cyberjab_migrator`; roles `cyberjab_migrator` / `cyberjab_app`, same grants as `db/roles-and-databases.sql`), upgraded from empty to Alembic head `0048` with `uv run alembic upgrade head` (exit 0). Existing shared databases were not written to. Test environment variables (no passwords in DSNs):

```powershell
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v201_rw3'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v201_rw3'
```

- **Empty database (`cyberjab_v201_rw3_empty`):** no seed script, no baseline organizations or reports. The test seeds exactly one organization, so `recompute_all(report_id=...)` returns exactly `1` new match revision.
- **CI-seeded database (`cyberjab_v201_rw3`):** same precondition as the CI backend job (`.github/workflows/ci.yml:303-306`): `scripts/seed.py` -> `scripts/import_fixtures.py` -> `scripts/recompute_relevance.py` -> `pytest`. That creates 6 baseline organizations, each with one imported profile revision (6 `customers.profile_revisions` rows, audited as 6 `PROFILE_IMPORT_COMMIT` events; `customers.revision_approvals` has 0 rows - imported by `import_fixtures.py`, not human-approved), plus 2 baseline reports (`recompute_relevance.py` prints `new match revisions: 12`). The test adds one organization (7 total).

**Recompute semantics (`backend/app/modules/relevance/service.py:226-322`):** `recompute_all(session, report_id=...)` iterates every organization and creates/updates one `Match` + one `MatchRevision` per `(organization, report)`. On the CI-seeded database the single-report recompute therefore creates **7** `Match` rows and **7** `MatchRevision` rows for the imported report - one per organization (the test tenant's outcome is `MATCH`, the other 6 are `NO_MATCH`; 4 factors/reasons each -> `28` `match_reasons`). The test no longer hardcodes `1`: it reads `count(*) FROM customers.organizations` (the exact set `recompute_all` loops over) and asserts `new_revisions == organization_count`, then reads back the latest outcome per tenant and asserts the test tenant is `MATCH` while no other tenant is `MATCH`. On the empty database this reduces to `1` with only `MATCH`.

**Cleanup (`_cleanup`):** because `recompute_all` writes matches for other tenants too, teardown first deletes `relevance.match_reasons`, nulls `current_revision_id`/`effective_revision_id` on `relevance.matches`, then deletes `relevance.match_revisions` and `relevance.matches` for every tenant where `report_id IN (SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:v201-%')`, then deletes the current tenant's rows and the `feed:v201-%` report/revision/source_ref rows. Baseline rows of other tenants are never touched (verified: seeded totals return to 6 orgs, 12 matches, 12 match revisions, 48 match reasons, 2 reports, 2 report revisions, 2 source refs, 6 audit events).

- All data is synthetic. The test removes its rows in fixture setup and teardown, including cross-tenant matches for its report; re-running it leaves 0 rows for its tenant, 0 v201 rows in any tenant, and keeps the DB at head `0048`.

## 2. TDD - RED -> GREEN

This is a test-only ticket: the V1-01 -> V1-02 -> M11 production path already exists on `be7c7c9`. The new acceptance test was written first; no production defect was found, and every RED below was a test/fixture setup gap (0 edits outside `fixtures/`, `backend/tests/`, `docs/evidence/`).

| Step | Command | Exit | Result / cause |
|---|---|---|---|
| RED-1 | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` | **1** | `socket_guard` also blocked the Windows `TestClient` portal's own in-process event-loop `socketpair()`; portal is now created before the guard, every request/DB step runs inside it. |
| RED-2 | same | **1** | Direct probe `accepted_report_admiralty(...)` on a migrator session returned `None` because RLS scope was not set; added `apply_identity_scope(session, reviewer_identity)` in the probe. |
| RED-3 | same | **1** | S2 returned 422 `the inventory has no accepted log source type`: the seed lacked `customers.field_catalog_entries` rows (metadata registry reads them, not just inventory JSON). Added 3 `verified` field-catalog rows for `windows_sysmon`. Fixture/seed gap, not a production defect. |
| RED-4 | same | **1** | Self-review denial audit uses a null-pool engine, so a new psycopg connection called Python `socket.getaddrinfo` under the guard; the test now pre-resolves the DB host once and pins `hostaddr` (keeping `host` for pgpass). |
| RED-5 | same | **1** | Asserted the external report title in the DRAFT product body, but the existing S7 renderer titles it `Threat hunt report - REFUTED (<runId>)`; assertion corrected to the actual contract (`Status: DRAFT`, `Verdict: REFUTED`, `Threat hunt report`). |
| GREEN | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` | **0** | `1 passed, 1 warning in 3.22s`; subsequent repeat runs also exit 0 (on an empty database). |

### 2a. Rework RED -> GREEN (post-Review BLOCK, supersedes the empty-DB-only assumption)

Reviewer reproduced CI's seeded DB precondition on the pre-rework candidate `e96eb0b`. The same was reproduced here on the rework-1 database (`cyberjab_v201_rework`) after `seed.py` -> `import_fixtures.py` -> `recompute_relevance.py` (all exit 0, `new match revisions: 12`):

| Step | Command | Exit | Result |
|---|---|---|---|
| REWORK-RED-1 | `pytest tests/test_v2_imported_report_run.py -q` (seeded) | **1** | `1 failed, 1 warning, 1 error in 2.21s`: `assert 7 == 1` at the `new_revisions == 1` assertion, plus teardown `ForeignKeyViolation` on `report_revisions` (still referenced from `match_revisions`). |
| REWORK-RED-2 | repeat immediately | **1** | `1 warning, 1 error in 0.98s`: setup `_cleanup` FK violation on the leftovers. Probe after RED: 7 tenants x (1 match, 1 match revision), 28 match reasons, 1 report, 1 source ref, 2 audit events; totals 19/19/76/3. |
| REWORK-GREEN-1 | `pytest tests/test_v2_imported_report_run.py -q` (seeded, cleans RED leftovers first) | **0** | `1 passed, 1 warning in 3.29s`. |
| REWORK-GREEN-2 | repeat immediately | **0** | `1 passed, 1 warning in 3.07s`. |
| REWORK-MUT-M1 | temp mutation `gates.py:645` `"FEASIBILITY_OK"` -> `"REVIEW_PROBE_G3"` | **1** | `AssertionError: assert 'REVIEW_PROBE_G3' == 'FEASIBILITY_OK'` - now killed (was exit 0 before P3-2 fix); file restored with `git checkout`. |
| REWORK-MUT-M2 | temp mutation `admiralty.py:187` `return 5` -> `return 4` | **1** | `AssertionError: assert ('B', '4') == ('B', '5')` - now killed (was exit 0 before P3-2 fix); file restored with `git checkout`. |

After the two killed-mutation runs the probe again showed 0 leftovers and intact baseline (failed tests still clean up).

### 2b. Rework 2 RED -> GREEN (post-delta-review P2-1, test/evidence-only)

Reviewer's P2-1 showed that the decision API response's `rating["credibility"]` was no longer asserted: mutating only the HTTP response (`admiralty.py:532`, credibility `- 1`) still passed. Restored both the literal check (`rating["credibility"] == 5`, alongside `rating["sourceReliability"] == "B"`) and the consistency check `accepted_codes == (rating["sourceReliability"], str(rating["credibility"]))` next to `accepted_codes == ("B", "5")` (`backend/tests/test_v2_imported_report_run.py:709-712`).

| Step | Command | Exit | Result |
|---|---|---|---|
| REWORK2-RED | temp mutation `admiralty.py:532` credibility `- 1` (HTTP response only; DB keeps `5`) on the pre-fix test, seeded DB | **0** | `1 passed, 1 warning in 3.21s` - reproduces P2-1 (the test did not notice the response drift); file restored byte-identical, git clean |
| REWORK2-GREEN-1 | seeded: `seed.py` -> `import_fixtures.py` -> `recompute_relevance.py` -> `pytest -q` (run 1) | 0/0/0/**0** | `new match revisions: 0` (already seeded), `1 passed, 1 warning in 3.08s` |
| REWORK2-GREEN-2 | seeded: repeat immediately (run 2) | **0** | `1 passed, 1 warning in 3.17s` |
| REWORK2-EMPTY-1 | `pytest -q` (empty DB, run 1) | **0** | `1 passed, 1 warning in 2.99s` |
| REWORK2-EMPTY-2 | repeat immediately (empty DB, run 2) | **0** | `1 passed, 1 warning in 2.96s` |
| REWORK2-MUT-M3 | temp mutation `admiralty.py:532` credibility `- 1` (HTTP response only), seeded DB, fixed test | **1** | `assert 4 == 5` at `test_v2_imported_report_run.py:710` (`rating["credibility"] == 5`), `1 failed, 1 warning in 2.35s`; file restored byte-identical, git clean |
| REWORK2-MUT-M2 | temp mutation `admiralty.py:187` `return 5` -> `return 4`, seeded DB, fixed test | **1** | `assert 4 == 5` at `test_v2_imported_report_run.py:710`, `1 failed, 1 warning in 2.22s`; file restored byte-identical, git clean |

After both failed mutation runs the seeded probe again showed 0 leftovers and intact baseline: 6 orgs, 6 profile revisions, 0 `revision_approvals`, 6 `PROFILE_IMPORT_COMMIT` audit events, 12 matches, 12 match revisions, 48 match reasons, 2 reports, 2 report revisions, 2 source refs; all `v201_*` = 0 and the test tenant has no rows.

## 3. Verification commands (exit codes and counts; rework-2 candidate)

All runs below are on the reworked candidate (`fix(V2-01): restore credibility assert, evidence accuracy`), seeded DB `cyberjab_v201_rw3` and empty DB `cyberjab_v201_rw3_empty`.

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q` (empty DB, run 1) | **0** | `1 passed, 1 warning in 2.99s` |
| 1a | repeat immediately (empty DB, run 2) | **0** | `1 passed, 1 warning in 2.96s` |
| 1b | seeded: `seed.py` -> `import_fixtures.py` -> `recompute_relevance.py` -> `pytest -q` (run 1) | 0/0/0/**0** | `new match revisions: 0` (already seeded), `1 passed, 1 warning in 3.08s` |
| 1c | seeded: repeat immediately (run 2) | **0** | `1 passed, 1 warning in 3.17s`; no setup/teardown errors |
| 2 | `uv run --directory backend pytest tests/test_m11_core.py tests/test_m11_s3_s4_h1.py tests/test_m11_outcome.py tests/test_m11_report_memory.py -q` (seeded DB) | **0** | `101 passed, 1 warning in 64.64s (0:01:04)` |
| 3 | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` (evidence run, empty DB) | **0** | `1 passed, 1 warning in 2.98s` + `V2-01 EVIDENCE {...}` line; values and order in §4 |
| 4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 212 source files` |
| 6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| 7 | Denylist: `node scripts/denylist-scan.mjs --require-all --out ... contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist backend/tests/test_v2_imported_report_run.py docs/evidence/V2-01-imported-run.md fixtures/reports/v2_canonical_import_report.json` (after `pnpm --dir apps/analyst-web run build` exit 0, `built in 1.49s`) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 13 text file(s)`, `missing_targets=[]`, `total_hits=0` |
| 8 | `pytest tests/test_v2_imported_report_run.py -q` without `TEST_DATABASE_URL(_MIGRATOR)` | **0** | `1 skipped, 1 warning in 0.09s` |
| 9 | Leftover probe after seeded runs (all tenants) | **0** | `alembic_version=0048`; orgs=6; profile_revisions=6; revision_approvals=0; audit: 6 `PROFILE_IMPORT_COMMIT`; test tenant rows `{}`; test users/access/audit=0; all `v201_*`=0; totals: matches=12, match_revisions=12, match_reasons=48, reports=2, report_revisions=2, source_refs=2, audit=6 (baseline intact) |
| 10 | Leftover probe after empty-DB runs | **0** | `alembic_version=0048`; orgs=0; test org=0; all totals 0; all `v201_*` 0 |
| 11 | Leftover probe after seeded m11 regression | **0** | baseline identical to row 9 (6/6/12/12/48/2/2/2/6; `v201_*`=0; test rows `{}`) |

### 3a. What the rework changed (only `backend/tests/test_v2_imported_report_run.py` + this evidence)

- **P1-1:** expected recompute count is derived from `count(*) FROM customers.organizations` instead of hardcoded `1`; additionally asserts one latest outcome per organization, `MATCH` for the test tenant, and no `MATCH` for other tenants. Evidence §1 now states the seeded-DB precondition and why the count is 7 (6 baseline + 1 test org, one revision each).
- **P1-2:** `_cleanup` deletes `match_reasons` / nulls `matches` refs / deletes `match_revisions` / `matches` by `report_id` of all `feed:v201-%` reports across all tenants before deleting the report rows. Verified twice on a seeded DB and after failed (mutation) runs: 0 leftovers, including other tenants.
- **P3-2:** literal assertions `s3["gateResult"]["reasonCode"] == "FEASIBILITY_OK"`, `accepted_codes == ("B", "5")`, `rating["sourceReliability"] == "B"`, and INTEL_BRIEF `admiraltyProposal` `("B", "5")`. Reviewer's mutations M1/M2 now fail the test (exit 1).
- **P3-3:** test docstring/comment now say `socket_guard` patches `socket.socket.connect`, `socket.create_connection` and `socket.getaddrinfo` (Python-level outbound connect/DNS) - not that it blocks any socket creation or UDP `sendto`.

### 3b. What rework 2 changed (only `backend/tests/test_v2_imported_report_run.py` + this evidence)

- **P2-1:** restored `assert rating["credibility"] == 5` and the cross-check `assert accepted_codes == (rating["sourceReliability"], str(rating["credibility"]))` next to `assert accepted_codes == ("B", "5")` and `assert rating["sourceReliability"] == "B"` (`backend/tests/test_v2_imported_report_run.py:709-712`). A response-only credibility drift (`admiralty.py:532` `- 1`) passed the pre-fix test (exit 0) and now fails (exit 1, `assert 4 == 5` at `:710`); `return 5 -> 4` (`admiralty.py:187`) still fails (exit 1).
- **Evidence accuracy (P3):** §4 caveat now says artifact order is run-specific too; §4 values and the artifact table come from the latest `pytest -q -s` evidence run and match its raw `V2-01 EVIDENCE` JSON, including order; stale externalId line reference corrected to the current `:570`; the reviewer/analyst role typo in §3a corrected to `R ≠ A`; §1 baseline profiles described as imported profile revisions (6 `PROFILE_IMPORT_COMMIT` audit events, 0 `revision_approvals` rows), not human-approved.

What the single test covers (all 11 AC):

1. Seed: APPROVED profile (`windows_sysmon`/finance/Singapore) and APPROVED inventory (`log_sources` `windows_sysmon` verified, fields `CommandLine`/`Image`/`ParentImage`, `retentionDays: 90`), users A (ANALYST) and R (REVIEWER), R ≠ A, plus `POST .../feed-sources` with `enabled=false`, `toolAllowlist=["search_threats"]`, `authSecretRef="vault://test/v2"`.
2. A `POST .../imports` -> 201 `LINKED`; migrator `recompute_all(session, report_id=...)` -> one new revision per organization (`1` on an empty DB; `7` on the CI-seeded DB); `GET /intelligence` contains the report with `outcome == "MATCH"` for the test tenant, and no other tenant is `MATCH`.
3. `GET .../harness/report-run-context?report_id=` -> `POST .../harness/runs` (`triggerKind REPORT_REVISION`, `triggerRef` from the import, budget `{maxTokens:2000,maxCost:1,maxToolCalls:60,maxStages:20}`) -> `advance` with `RUN_CONTEXT` -> `RUNNING/S1`, G0 `PASS/RELEVANCE_MATCH`.
4. S1 -> G1 `PASS/INTEL_QUALITY_OK` (2 judgments, all quotes verified); S2 -> G2 `PASS/HYPOTHESIS_QUALITY_OK` (2 proposals, all evidence verified, `logSourceType == "windows_sysmon"`, techniques `T1566.001`/`T1059.001`); S3 -> G3 `GO` (`FEASIBILITY_OK`, asserted literally); S4 -> G4 `PASS/QUERY_SAFETY_OK`, `WAITING_HUMAN/H1`, 2 `HUNT_HYPOTHESIS_CARD_VIEW` `PROPOSED` (all `QUERY_DRAFT` `staticCheck == "PASS"`).
5. Negative self-review: A `ACCEPT` on H1 -> 403 and `GET run` identical before/after; R accepts every card with `hypothesisId=card.id`, `expectedRevisionId` from `GET .../hunting/hypotheses/{id}`, `expectedArtifactDigest=artifact.digest`; after the last card -> `RUNNING/S6`.
6. Admiralty (OQ-12), executed after recompute and before S0 so the ACCEPTED rating is in force during G1/G2: A `POST .../feed-proposals {itemId}` -> 2 rows (`rule`, `ai`), DB has exactly 2 `PROPOSAL` rows; A `ACCEPT` -> 403; R `ACCEPT` on the `rule` proposal -> 201 `ACCEPTED` (`decidedBy == R`, response `sourceReliability == "B"` and `credibility == 5`); `accepted_report_admiralty` in a migrator session returns `("B", "5")` (literal), equal to `(rating["sourceReliability"], str(rating["credibility"]))`; INTEL_BRIEF `admiraltyProposal` carries `("B", "5")` and G1/G2 still pass.
7. A `POST .../outcome` (`hypothesisRef=plan.hypothesisRef`, `cardDigest` of first ACCEPTED card, `queriesRun=["story-1","story-2"]`, `window=plan.window.start/end`, `dataActuallyQueried=["qradar"]`, `coverageConfirmed=true`, `hits=[{"queryId":"story-1","disposition":"BENIGN"}]`, `exclusions=[]`, `notes=null`) -> 200, `verdict=="REFUTED"`, `escalate==false`, G5 `PASS/COVERAGE_CONFIRMED`, `WAITING_HUMAN/H2`.
8. R `h2/decisions` (`HUNT_OUTCOME`, expected digest, `ACCEPT`) -> `RUNNING/S7`; A `advance` -> `WAITING_HUMAN/H3`; `AdvanceOut.artifact.artifactType == "HUNT_REPORT_DRAFT"` with `body.status == "DRAFT"` and non-empty `body.disclaimer`; timeline has `HUNT_REPORT_DRAFT` and `MEMORY_CANDIDATE`.
9. R `h3/decisions` (`HUNT_REPORT_DRAFT`, expected digest, `ACCEPT`, no `memoryRevisionId`) -> 200, `memoryDeferred==true`, `memoryRecordIds==[]`, `productId`/`productRevisionId` non-null, `COMPLETED/DONE`, gate H3 `ACCEPT/MEMORY_CANDIDATE_DEFERRED`; `GET /api/analyst/v1/deliverables` returns the product with `product_type=="HUNT_REPORT"`, `current_revision.id == productRevisionId`, `revision_no == 1`, body containing `Status: DRAFT` and `Verdict: REFUTED`.
10. `socket_guard` (from `tests/m8_llm_spy`) patches `socket.socket.connect`, `socket.create_connection` and `socket.getaddrinfo` for the whole HTTP flow and the in-test migrator recompute/probe; no cloud model is configured (in-contour deterministic model); cleanup removes all tenant rows and all cross-tenant matches/revisions/reasons of its report, and repeated runs pass.
11. Production code diff is empty; only `fixtures/reports`, `backend/tests`, and this evidence file are added.

## 4. Evidence run IDs and digests (`pytest -s`)

Command: `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` -> exit 0, `1 passed, 1 warning in 2.98s` (empty disposable DB, `cyberjab_v201_rw3_empty`, rework-2 candidate).

**Snapshot caveat:** every ID and digest below belongs to **one** run and is not reproducible. `externalId` is a random `uuid4` per run (`test...:570`), `sourceId`/`feedItemId` are random UUIDs, and `feed_content_digest` hashes `external_id`/`source_id`, so `reportDigest`, `reportId`, `reportRevisionId`, `runId`, artifact IDs/digests and product IDs change on every run. **Artifact order in the timeline is run-specific too** (orders observed in different runs differ: the two cards adjacent in one run and interleaved with `QUERY_DRAFT` in another; `MEMORY_CANDIDATE` before or after `HUNT_REPORT_DRAFT`). The shape (gate sequence, reason codes, artifact types, `("B","5")`, 10 artifacts) is stable; the values and row order below are exactly those of this run's raw `V2-01 EVIDENCE` JSON.

- `customerId`: `00000000-0000-4000-8000-0000000c2001`
- `sourceId` (`mcp_sources.id`): `8d5b09c2-142e-4715-b81d-0ce0af07811f`
- `feedItemId`: `b09fc5ea-f4cd-459c-b623-1afdf8db86d8`
- `reportId`: `35a85ac2-f322-5eeb-93c2-e6fcacb2fff9`
- `reportRevisionId`: `b77d1ca0-5f77-4ebe-b26e-ddb97d30fd2c`
- `reportDigest` (`contentDigest`): `fa727aef057acdc36a062e47e880562ea0285cf91a24d6bd130fc6189147b85c`
- `admiraltyAcceptedCodes`: `["B", "5"]`
- `runId`: `d66e576b-ffb9-4923-9040-43c84733dae0`
- `productId`: `cb3bd4fa-a252-43f3-9f3a-2115d3940e84`
- `productRevisionId`: `23eac9d6-10da-4b69-acbb-d4de7ab86d7a`

Gate sequence (from the final `GET .../timeline`):

| # | gate | outcome | reasonCode |
|---|---|---|---|
| 1 | G0 | PASS | RELEVANCE_MATCH |
| 2 | G1 | PASS | INTEL_QUALITY_OK |
| 3 | G2 | PASS | HYPOTHESIS_QUALITY_OK |
| 4 | G3 | GO | FEASIBILITY_OK |
| 5 | G4 | PASS | QUERY_SAFETY_OK |
| 6 | H1 | ACCEPT | HUMAN_ACCEPTED |
| 7 | H1 | ACCEPT | HUMAN_ACCEPTED |
| 8 | G5 | PASS | COVERAGE_CONFIRMED |
| 9 | H2 | ACCEPT | HUMAN_ACCEPTED |
| 10 | H3 | ACCEPT | MEMORY_CANDIDATE_DEFERRED |

Artifacts (from the final timeline, in raw-log order; IDs and digests are run-specific):

| artifactType | stage | id | digest | status |
|---|---|---|---|---|
| RUN_CONTEXT | S0 | `67a9550d-d847-44ee-8ff3-99278c6c4aa0` | `d129b56a3fc55a6922c6d133f078ddcf886f0995667bfd3454e0add5dd3b53ef` | PROPOSED |
| INTEL_BRIEF | S1 | `f72bed4d-347b-4ef3-b89d-1a98455f7b27` | `7b250d800ec52dd505c5e0f04eeeb2ccf8e76aa9efede050d2a6b59a56d885a5` | PROPOSED |
| HYPOTHESIS_PROPOSAL | S2 | `633230a8-d396-4db9-bb5e-44220fd1af9e` | `f80ce0fdfe0c3ba9a85bf907fd020260a657fbacc21afe31bf4a1e3ead58824f` | PROPOSED |
| HUNT_PLAN | S3 | `e758a28e-f66b-413b-8e44-663db8521c9d` | `5f9789766963f0a0679a81de4ffb8ca66e92789605b8f28149911f6b3f1d67e3` | PROPOSED |
| HUNT_HYPOTHESIS_CARD_VIEW | S4_VIEW | `409f9f47-ad53-472b-9cd7-16255dd485cb` | `c52f42311ee95cd4aa284836f3d3dcaf07ce019e885dda725c4d1b9c3a2e5ea8` | ACCEPTED |
| QUERY_DRAFT | S4 | `c0ab8bc6-438c-4022-be06-a2bf7cb7cd10` | `d19946f254bd1fbe1d75d616f1a47fb0b08b5ee0f1ff1893337c1138ecdb115f` | PROPOSED |
| HUNT_HYPOTHESIS_CARD_VIEW | S4_VIEW | `e7d6d721-2df7-4183-a58b-bebc7da11ea6` | `63fa0e0be74e805ab4f9e5a4fef76453c1bb0db1474caaf06e6daffe8f2d107a` | ACCEPTED |
| HUNT_OUTCOME | S6 | `3db1fded-534f-465a-8869-22646959322d` | `f80291d15debd2e1b72ff236b57aef28af10186da2c344b15f4fa9ee9303471d` | ACCEPTED |
| MEMORY_CANDIDATE | S7 | `3e0d4ce8-b50d-4a4f-a933-ca952ba3272d` | `d1f45a5fc41909deeceb68794518fc760fda27d6c8c50c47503478b4c47b88fb` | PROPOSED |
| HUNT_REPORT_DRAFT | S7 | `6fc395fe-5dd1-41b9-8d0c-df1201096634` | `591fb156cd15e2f0a3ab22d5f7896711665f762b93683d0655cbb9c80d6b63b0` | ACCEPTED |

Raw `V2-01 EVIDENCE` JSON from the pytest log is the source of the values above.

## 5. Scope, constraints and unverified items

- **No production defect found; no production fix made.** `git diff --name-only origin/main` contains only the fixture, the new test and this evidence document.
- **Admiralty ordering:** OQ-12 proposals/decisions are performed before `POST /harness/runs` so the accepted codes `("B", "5")` are active while G1 and G2 evaluate; both gates pass with `admiraltyProposal` carrying those codes. The mock-AI proposal is never accepted.
- **Socket guard scope:** `tests/m8_llm_spy.socket_guard` patches only `socket.socket.connect`, `socket.create_connection` and `socket.getaddrinfo` (Python-level outbound connect/DNS). It does **not** block socket creation (`socket.socket()`) or UDP `sendto`; no code in this flow uses those for network I/O. The Starlette `TestClient` portal's in-process event-loop socket pair is created before the guard; local PostgreSQL traffic uses libpq (C) to `hostaddr=127.0.0.1` and is not Python-socket traffic. No outbound/cloud/SIEM call is made.
- **Cloud model:** not configured or required; the run uses the existing in-contour deterministic model (`InContourHypothesisModel`).
- **Repeatability:** verified on an empty DB (3 consecutive runs green: 2 plain runs + the `-s` evidence run) and on a CI-seeded DB (2 consecutive runs green, plus 2 failed mutation runs after the fix and 1 pre-fix mutation run that passed; probes after every phase showed the baseline intact at 6/6/12/12/48/2/2/2/6, 0 `revision_approvals`, 6 `PROFILE_IMPORT_COMMIT` audit events, 0 test-tenant rows, all `v201_*`=0). Teardown deletes all rows for its tenant, all `match_reasons`/`match_revisions`/`matches` of its `feed:v201-%` report across every tenant, and the report/revision/source_ref rows; setup cleans first, so re-runs do not depend on prior state.
- **Known limitations (not changed; Reviewer P3-4/P3-5 advisory):**
  - The test is not safe for parallel execution (`pytest -n`): it disables user triggers on 32 shared tables during cleanup and deletes by the `feed:v201-%` `source_key` prefix. CI runs `pytest` serially, so this does not affect the pipeline.
  - `_hostaddr_url` maps `localhost` to `127.0.0.1` (and picks an IPv4 address for other hosts) so psycopg does not call Python DNS under the guard; IPv6-only `localhost` (`::1`), multi-host DSNs and failover are not supported. Dev/CI use IPv4 loopback.
- **Not verified (out of scope for V2-01):** UI/Playwright, real owner CTI report (V2-02), real SIEM execution (manual outcome used), external cloud model, merge/deploy.
- **Diffstat** (`git diff --stat origin/main`, evidence file included):

```text
 backend/tests/test_v2_imported_report_run.py     | 1081 ++++++++++++++++++++++
 docs/evidence/V2-01-imported-run.md              |  193 ++++
 fixtures/reports/v2_canonical_import_report.json |   18 +
 3 files changed, 1292 insertions(+)
```
