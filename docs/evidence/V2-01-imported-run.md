# V2-01 - Imported report passes Run S0 -> S4 -> H1 -> S6(G5) -> H2 -> S7 -> H3

- **Ticket:** V2-01 (`V1-V3-tickets.md` §V2-01), spec `V1-V3-grill-spec.md` §5.
- **Branch:** `v2-01-imported-run` in isolated worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v2-01`, based on `origin/main` = `be7c7c9e18fcf86dbdfa4bc52d4cbb1628388f2e`.
- **CLEAN:** `refactor(V2-01): strip AC narration comments (CLEAN)` - removed AC-narration comments from the test; assertions, fixtures, SQL and `fixtures/reports/v2_canonical_import_report.json` are unchanged (the test AST was identical at that commit).
- **Rework (post-Review BLOCK):** fixes P1-1 (seeded-DB recompute count), P1-2 (cross-tenant relevance teardown), P3-2 (literal G3 reason and Admiralty `("B","5")`) and P3-3 (socket-guard wording) - see §2a and §3a. Still test/evidence-only: no production code changed.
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
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v201_rework'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v201_rework'
```

- **Empty database (`cyberjab_v201_rework_empty`):** no seed script, no baseline organizations or reports. The test seeds exactly one organization, so `recompute_all(report_id=...)` returns exactly `1` new match revision.
- **CI-seeded database (`cyberjab_v201_rework`):** same precondition as the CI backend job (`.github/workflows/ci.yml:303-306`): `scripts/seed.py` -> `scripts/import_fixtures.py` -> `scripts/recompute_relevance.py` -> `pytest`. That creates 6 baseline organizations, each with an APPROVED profile revision, plus 2 baseline reports (`recompute_relevance.py` prints `new match revisions: 12`). The test adds one organization (7 total).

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

Reviewer reproduced CI's seeded DB precondition on the pre-rework candidate `e96eb0b`. The same was reproduced here on `cyberjab_v201_rework` after `seed.py` -> `import_fixtures.py` -> `recompute_relevance.py` (all exit 0, `new match revisions: 12`):

| Step | Command | Exit | Result |
|---|---|---|---|
| REWORK-RED-1 | `pytest tests/test_v2_imported_report_run.py -q` (seeded) | **1** | `1 failed, 1 warning, 1 error in 2.21s`: `assert 7 == 1` at the `new_revisions == 1` assertion, plus teardown `ForeignKeyViolation` on `report_revisions` (still referenced from `match_revisions`). |
| REWORK-RED-2 | repeat immediately | **1** | `1 warning, 1 error in 0.98s`: setup `_cleanup` FK violation on the leftovers. Probe after RED: 7 tenants x (1 match, 1 match revision), 28 match reasons, 1 report, 1 source ref, 2 audit events; totals 19/19/76/3. |
| REWORK-GREEN-1 | `pytest tests/test_v2_imported_report_run.py -q` (seeded, cleans RED leftovers first) | **0** | `1 passed, 1 warning in 3.29s`. |
| REWORK-GREEN-2 | repeat immediately | **0** | `1 passed, 1 warning in 3.07s`. |
| REWORK-MUT-M1 | temp mutation `gates.py:645` `"FEASIBILITY_OK"` -> `"REVIEW_PROBE_G3"` | **1** | `AssertionError: assert 'REVIEW_PROBE_G3' == 'FEASIBILITY_OK'` - now killed (was exit 0 before P3-2 fix); file restored with `git checkout`. |
| REWORK-MUT-M2 | temp mutation `admiralty.py:187` `return 5` -> `return 4` | **1** | `AssertionError: assert ('B', '4') == ('B', '5')` - now killed (was exit 0 before P3-2 fix); file restored with `git checkout`. |

After the two killed-mutation runs the probe again showed 0 leftovers and intact baseline (failed tests still clean up).

## 3. Verification commands (exit codes and counts; rework candidate, unless noted)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q` (empty DB, run 1) | **0** | `1 passed, 1 warning in 2.98s` |
| 1a | repeat immediately (empty DB, run 2) | **0** | `1 passed, 1 warning in 2.94s` |
| 1b | seeded: `seed.py` -> `import_fixtures.py` -> `recompute_relevance.py` -> `pytest -q` (run 1) | 0/0/0/**0** | `new match revisions: 0` (already seeded), `1 passed, 1 warning in 3.06s` |
| 1c | seeded: repeat immediately (run 2) | **0** | `1 passed, 1 warning in 3.02s`; no setup/teardown errors |
| 2 | `uv run --directory backend pytest tests/test_m11_core.py tests/test_m11_s3_s4_h1.py tests/test_m11_outcome.py tests/test_m11_report_memory.py -q` (seeded DB) | **0** | `101 passed, 1 warning in 66.26s (0:01:06)` |
| 3 | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` (evidence run, empty DB) | **0** | `1 passed, 1 warning in 3.14s` + `V2-01 EVIDENCE {...}` line below |
| 4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 212 source files` |
| 6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| 7 | Denylist: `node scripts/denylist-scan.mjs --require-all --out ... contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist backend/tests/test_v2_imported_report_run.py docs/evidence/V2-01-imported-run.md fixtures/reports/v2_canonical_import_report.json` (after `pnpm --dir apps/analyst-web run build` exit 0, `built in 1.39s`) | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 13 text file(s)`, `missing_targets=[]` |
| 8 | `pytest tests/test_v2_imported_report_run.py -q` without `TEST_DATABASE_URL(_MIGRATOR)` | **0** | `1 skipped, 1 warning in 0.09s` |
| 9 | Leftover probe after seeded run 2 (all tenants) | **0** | `alembic_version=0048`; orgs=6; profile_revisions=6; test tenant rows `{}`; test users/access/audit=0; `v201_*` reports/revisions/source_refs/matches/match_revisions/match_reasons=0; totals: matches=12, match_revisions=12, match_reasons=48, reports=2, report_revisions=2, source_refs=2, audit=6 (baseline intact) |
| 10 | Leftover probe after empty-DB runs | **0** | `alembic_version=0048`; orgs=0; test org=0; all totals 0; all `v201_*` 0 |

### 3a. What the rework changed (only `backend/tests/test_v2_imported_report_run.py` + this evidence)

- **P1-1:** expected recompute count is derived from `count(*) FROM customers.organizations` instead of hardcoded `1`; additionally asserts one latest outcome per organization, `MATCH` for the test tenant, and no `MATCH` for other tenants. Evidence §1 now states the seeded-DB precondition and why the count is 7 (6 baseline + 1 test org, one revision each).
- **P1-2:** `_cleanup` deletes `match_reasons` / nulls `matches` refs / deletes `match_revisions` / `matches` by `report_id` of all `feed:v201-%` reports across all tenants before deleting the report rows. Verified twice on a seeded DB and after failed (mutation) runs: 0 leftovers, including other tenants.
- **P3-2:** literal assertions `s3["gateResult"]["reasonCode"] == "FEASIBILITY_OK"`, `accepted_codes == ("B", "5")`, `rating["sourceReliability"] == "B"`, and INTEL_BRIEF `admiraltyProposal` `("B", "5")`. Reviewer's mutations M1/M2 now fail the test (exit 1).
- **P3-3:** test docstring/comment now say `socket_guard` patches `socket.socket.connect`, `socket.create_connection` and `socket.getaddrinfo` (Python-level outbound connect/DNS) - not that it blocks any socket creation or UDP `sendto`.

What the single test covers (all 11 AC):

1. Seed: APPROVED profile (`windows_sysmon`/finance/Singapore) and APPROVED inventory (`log_sources` `windows_sysmon` verified, fields `CommandLine`/`Image`/`ParentImage`, `retentionDays: 90`), users A (ANALYST) and R (REVIEWER), R?A, plus `POST .../feed-sources` with `enabled=false`, `toolAllowlist=["search_threats"]`, `authSecretRef="vault://test/v2"`.
2. A `POST .../imports` -> 201 `LINKED`; migrator `recompute_all(session, report_id=...)` -> one new revision per organization (`1` on an empty DB; `7` on the CI-seeded DB); `GET /intelligence` contains the report with `outcome == "MATCH"` for the test tenant, and no other tenant is `MATCH`.
3. `GET .../harness/report-run-context?report_id=` -> `POST .../harness/runs` (`triggerKind REPORT_REVISION`, `triggerRef` from the import, budget `{maxTokens:2000,maxCost:1,maxToolCalls:60,maxStages:20}`) -> `advance` with `RUN_CONTEXT` -> `RUNNING/S1`, G0 `PASS/RELEVANCE_MATCH`.
4. S1 -> G1 `PASS/INTEL_QUALITY_OK` (2 judgments, all quotes verified); S2 -> G2 `PASS/HYPOTHESIS_QUALITY_OK` (2 proposals, all evidence verified, `logSourceType == "windows_sysmon"`, techniques `T1566.001`/`T1059.001`); S3 -> G3 `GO` (`FEASIBILITY_OK`, asserted literally); S4 -> G4 `PASS/QUERY_SAFETY_OK`, `WAITING_HUMAN/H1`, 2 `HUNT_HYPOTHESIS_CARD_VIEW` `PROPOSED` (all `QUERY_DRAFT` `staticCheck == "PASS"`).
5. Negative self-review: A `ACCEPT` on H1 -> 403 and `GET run` identical before/after; R accepts every card with `hypothesisId=card.id`, `expectedRevisionId` from `GET .../hunting/hypotheses/{id}`, `expectedArtifactDigest=artifact.digest`; after the last card -> `RUNNING/S6`.
6. Admiralty (OQ-12), executed after recompute and before S0 so the ACCEPTED rating is in force during G1/G2: A `POST .../feed-proposals {itemId}` -> 2 rows (`rule`, `ai`), DB has exactly 2 `PROPOSAL` rows; A `ACCEPT` -> 403; R `ACCEPT` on the `rule` proposal -> 201 `ACCEPTED` (`decidedBy == R`); `accepted_report_admiralty` in a migrator session returns `("B", "5")` (literal); INTEL_BRIEF `admiraltyProposal` carries `("B", "5")` and G1/G2 still pass.
7. A `POST .../outcome` (`hypothesisRef=plan.hypothesisRef`, `cardDigest` of first ACCEPTED card, `queriesRun=["story-1","story-2"]`, `window=plan.window.start/end`, `dataActuallyQueried=["qradar"]`, `coverageConfirmed=true`, `hits=[{"queryId":"story-1","disposition":"BENIGN"}]`, `exclusions=[]`, `notes=null`) -> 200, `verdict=="REFUTED"`, `escalate==false`, G5 `PASS/COVERAGE_CONFIRMED`, `WAITING_HUMAN/H2`.
8. R `h2/decisions` (`HUNT_OUTCOME`, expected digest, `ACCEPT`) -> `RUNNING/S7`; A `advance` -> `WAITING_HUMAN/H3`; `AdvanceOut.artifact.artifactType == "HUNT_REPORT_DRAFT"` with `body.status == "DRAFT"` and non-empty `body.disclaimer`; timeline has `HUNT_REPORT_DRAFT` and `MEMORY_CANDIDATE`.
9. R `h3/decisions` (`HUNT_REPORT_DRAFT`, expected digest, `ACCEPT`, no `memoryRevisionId`) -> 200, `memoryDeferred==true`, `memoryRecordIds==[]`, `productId`/`productRevisionId` non-null, `COMPLETED/DONE`, gate H3 `ACCEPT/MEMORY_CANDIDATE_DEFERRED`; `GET /api/analyst/v1/deliverables` returns the product with `product_type=="HUNT_REPORT"`, `current_revision.id == productRevisionId`, `revision_no == 1`, body containing `Status: DRAFT` and `Verdict: REFUTED`.
10. `socket_guard` (from `tests/m8_llm_spy`) patches `socket.socket.connect`, `socket.create_connection` and `socket.getaddrinfo` for the whole HTTP flow and the in-test migrator recompute/probe; no cloud model is configured (in-contour deterministic model); cleanup removes all tenant rows and all cross-tenant matches/revisions/reasons of its report, and repeated runs pass.
11. Production code diff is empty; only `fixtures/reports`, `backend/tests`, and this evidence file are added.

## 4. Evidence run IDs and digests (`pytest -s`)

Command: `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` -> exit 0, `1 passed, 1 warning in 3.14s` (empty disposable DB, `cyberjab_v201_rework_empty`).

**Snapshot caveat:** every ID and digest below belongs to **one** run and is not reproducible. `externalId` is a random `uuid4` per run (`test...:551`), `sourceId`/`feedItemId` are random UUIDs, and `feed_content_digest` hashes `external_id`/`source_id`, so `reportDigest`, `reportId`, `reportRevisionId`, `runId`, artifact IDs/digests and product IDs change on every run. The shape (gate sequence, reason codes, artifact types, `("B","5")`, 10 artifacts) is stable; only the values below are run-specific.

- `customerId`: `00000000-0000-4000-8000-0000000c2001`
- `sourceId` (`mcp_sources.id`): `095de92d-71cb-4606-aaed-7bdfcd9ae466`
- `feedItemId`: `d38d8f79-17b1-490d-abfd-02409ef73495`
- `reportId`: `535bdca9-06d1-58ed-b4d5-22495f49a520`
- `reportRevisionId`: `cc6ad819-20c0-466f-b942-208ba6a1eb0b`
- `reportDigest` (`contentDigest`): `af12866613fcf89b4f1431ffd1dc87e2f8ace88c451d0c26d9da6890e8170bf5`
- `admiraltyAcceptedCodes`: `["B", "5"]`
- `runId`: `457b5c49-d643-458d-9a6d-65c85268261a`
- `productId`: `229b4f7c-bf91-47ea-a170-a92d504f6e10`
- `productRevisionId`: `b14409c9-6b03-42c2-8a22-73a0016e3e11`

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

Artifacts (from the final timeline; IDs and digests are run-specific):

| artifactType | stage | id | digest | status |
|---|---|---|---|---|
| RUN_CONTEXT | S0 | `577bf1ce-e8c5-4bdc-8e47-0597d2590b38` | `cb5295f2f121ef2d8ad9a9a479da91a65c0dc938eeadd0b2177116ab68f7f5b8` | PROPOSED |
| INTEL_BRIEF | S1 | `2fa12257-a335-4de5-9947-fef80369b954` | `5729aaa734df17057688c735b101a7c8b9680bf0cd51c22cda4c9bd09c06712e` | PROPOSED |
| HYPOTHESIS_PROPOSAL | S2 | `33ef30ae-570e-4554-9711-8d4f8c20e6b0` | `af040ec4303ad313ac0eaa96a94674201fc8664f857e7c59b1ee3fbf5410b774` | PROPOSED |
| HUNT_PLAN | S3 | `549785cb-092b-4e1e-9276-c4d10c0be903` | `b2000e1626d2bf23f2d657a2d3f321ad9415d78b21bc394702f8adec6eb5f932` | PROPOSED |
| HUNT_HYPOTHESIS_CARD_VIEW | S4_VIEW | `0569474b-76c4-4163-8361-9138c0f5ec91` | `4d35e5f1e48a99569c17363367518e7f6380ff7a60c92b1c5ea8bfc972ae05eb` | ACCEPTED |
| QUERY_DRAFT | S4 | `ffef7fb4-369b-40b6-a158-1582330eb067` | `96d0190b9284626142ad9f3a2ce61bf71cd659e6eee5be96bda6e3d6715fa583` | PROPOSED |
| HUNT_HYPOTHESIS_CARD_VIEW | S4_VIEW | `8d24e7f5-f345-45a0-8737-2daffd5f1a4e` | `41da64d856b712cd4dd6b677ddca46a6ad7119f2bbb401c94cd35593f9bde057` | ACCEPTED |
| HUNT_OUTCOME | S6 | `ef8f476a-f7ca-4578-900b-9672db938f4d` | `f63aa6365c32bfc2bccdfe883942a746f831690ec098e56c829fd2af2fa22875` | ACCEPTED |
| HUNT_REPORT_DRAFT | S7 | `7e9899b9-8b11-4e69-8880-2ac1f89a9c20` | `f22e97acb79c41e8bfe65f71f6a60907b58306bc57b82b1f1da3f26805ba03b0` | ACCEPTED |
| MEMORY_CANDIDATE | S7 | `55fb63f7-b9ef-4f77-a9be-4951b6c6bf17` | `b7fa74142b52546256758ecba35ac6be5ef23a27cb46dc17ceb73242c812b9b1` | PROPOSED |

Raw `V2-01 EVIDENCE` JSON from the pytest log is the source of the values above.

## 5. Scope, constraints and unverified items

- **No production defect found; no production fix made.** `git diff --name-only origin/main` contains only the fixture, the new test and this evidence document.
- **Admiralty ordering:** OQ-12 proposals/decisions are performed before `POST /harness/runs` so the accepted codes `("B", "5")` are active while G1 and G2 evaluate; both gates pass with `admiraltyProposal` carrying those codes. The mock-AI proposal is never accepted.
- **Socket guard scope:** `tests/m8_llm_spy.socket_guard` patches only `socket.socket.connect`, `socket.create_connection` and `socket.getaddrinfo` (Python-level outbound connect/DNS). It does **not** block socket creation (`socket.socket()`) or UDP `sendto`; no code in this flow uses those for network I/O. The Starlette `TestClient` portal's in-process event-loop socket pair is created before the guard; local PostgreSQL traffic uses libpq (C) to `hostaddr=127.0.0.1` and is not Python-socket traffic. No outbound/cloud/SIEM call is made.
- **Cloud model:** not configured or required; the run uses the existing in-contour deterministic model (`InContourHypothesisModel`).
- **Repeatability:** verified on an empty DB (3 consecutive runs green) and on a CI-seeded DB (2 consecutive runs green, plus 2 green runs after RED leftovers and 2 killed-mutation runs) with 0 leftover rows in any tenant afterwards. Teardown deletes all rows for its tenant, all `match_reasons`/`match_revisions`/`matches` of its `feed:v201-%` report across every tenant, and the report/revision/source_ref rows; setup cleans first, so re-runs do not depend on prior state.
- **Known limitations (not changed; Reviewer P3-4/P3-5 advisory):**
  - The test is not safe for parallel execution (`pytest -n`): it disables user triggers on 32 shared tables during cleanup and deletes by the `feed:v201-%` `source_key` prefix. CI runs `pytest` serially, so this does not affect the pipeline.
  - `_hostaddr_url` maps `localhost` to `127.0.0.1` (and picks an IPv4 address for other hosts) so psycopg does not call Python DNS under the guard; IPv6-only `localhost` (`::1`), multi-host DSNs and failover are not supported. Dev/CI use IPv4 loopback.
- **Not verified (out of scope for V2-01):** UI/Playwright, real owner CTI report (V2-02), real SIEM execution (manual outcome used), external cloud model, merge/deploy.
- **Diffstat** (`git diff --stat origin/main`, evidence file included):

```text
 backend/tests/test_v2_imported_report_run.py     | 1079 ++++++++++++++++++++++
 docs/evidence/V2-01-imported-run.md              |  168 ++++
 fixtures/reports/v2_canonical_import_report.json |   18 +
 3 files changed, 1265 insertions(+)
```
