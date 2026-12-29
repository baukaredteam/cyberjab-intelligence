# V2-01 — Imported report passes Run S0 → S4 → H1 → S6(G5) → H2 → S7 → H3

- **Ticket:** V2-01 (`V1-V3-tickets.md` §V2-01), spec `V1-V3-grill-spec.md` §5.
- **Branch:** `v2-01-imported-run` in isolated worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-v2-01`, based on `origin/main` = `be7c7c9e18fcf86dbdfa4bc52d4cbb1628388f2e`.
- **CLEAN:** `refactor(V2-01): strip AC narration comments (CLEAN)` — removed AC-narration comments from the test; assertions, fixtures, SQL and `fixtures/reports/v2_canonical_import_report.json` are unchanged (the test AST is identical). Post-CLEAN verification is in §3.
- **Date:** 2026-12-29.
- **Touched files:**
  - `fixtures/reports/v2_canonical_import_report.json` (new) — synthetic canonical V1-01 request body (`report` + `publishedAt` + `tlp`; `externalId` added by the test).
  - `backend/tests/test_v2_imported_report_run.py` (new) — DB/HTTP integration test over the existing API.
  - `docs/evidence/V2-01-imported-run.md` (new).
- **Production code changes:** none. `backend/app/**`, `backend/alembic/**`, contracts and frontend are unchanged; Alembic head stays `0048`.
- **Migrations:** none.
- **Push/merge:** not performed; `main` untouched.

## 1. Environment (disposable database)

- Dedicated disposable database `cyberjab_v201_test` (owner `cyberjab_migrator`; roles `cyberjab_migrator` / `cyberjab_app`, same grants as `db/roles-and-databases.sql`). Existing shared databases (`cyberjab_dev`, `cyberjab_test`, `cyberjab_v101_test`, `cyberjab_v102_test`) were not written to.
- Fresh database upgraded from empty to Alembic head `0048` with `uv run alembic upgrade head` (exit 0). No seed script, no baseline organizations/reports: the test seeds exactly one organization, so `recompute_all(report_id=...)` returns exactly `1` new match revision.
- Test environment variables (no passwords in DSNs):

```powershell
$env:TEST_DATABASE_URL          = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_v201_test'
$env:TEST_DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_v201_test'
```

- All data is synthetic. The test removes its rows in fixture setup and teardown; re-running it leaves 0 rows for its tenant and keeps the DB at head `0048`.

## 2. TDD — RED → GREEN

This is a test-only ticket: the V1-01 → V1-02 → M11 production path already exists on `be7c7c9`. The new acceptance test was written first; no production defect was found, and every RED below was a test/fixture setup gap (0 edits outside `fixtures/`, `backend/tests/`, `docs/evidence/`).

| Step | Command | Exit | Result / cause |
|---|---|---|---|
| RED-1 | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` | **1** | `socket_guard` also blocked the Windows `TestClient` portal's own in-process event-loop `socketpair()`; portal is now created before the guard, every request/DB step runs inside it. |
| RED-2 | same | **1** | Direct probe `accepted_report_admiralty(...)` on a migrator session returned `None` because RLS scope was not set; added `apply_identity_scope(session, reviewer_identity)` in the probe. |
| RED-3 | same | **1** | S2 returned 422 `the inventory has no accepted log source type`: the seed lacked `customers.field_catalog_entries` rows (metadata registry reads them, not just inventory JSON). Added 3 `verified` field-catalog rows for `windows_sysmon`. Fixture/seed gap, not a production defect. |
| RED-4 | same | **1** | Self-review denial audit uses a null-pool engine, so a new psycopg connection called Python `socket.getaddrinfo` under the guard; the test now pre-resolves the DB host once and pins `hostaddr` (keeping `host` for pgpass). |
| RED-5 | same | **1** | Asserted the external report title in the DRAFT product body, but the existing S7 renderer titles it `Threat hunt report — REFUTED (<runId>)`; assertion corrected to the actual contract (`Status: DRAFT`, `Verdict: REFUTED`, `Threat hunt report`). |
| GREEN | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` | **0** | `1 passed, 1 warning in 3.22s`; subsequent repeat runs also exit 0. |

## 3. Verification commands (exit codes and counts; candidate `afaf51b`, plus post-CLEAN re-run)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q` | **0** | `1 passed, 1 warning in 3.04s` (post-regression repeat) |
| 1a | repeat #1 immediately after | **0** | `1 passed, 1 warning in 3.09s` |
| 1b | repeat #2 immediately after | **0** | `1 passed, 1 warning in 2.95s` |
| 2 | `uv run --directory backend pytest tests/test_m11_core.py tests/test_m11_s3_s4_h1.py tests/test_m11_outcome.py tests/test_m11_report_memory.py -q` | **0** | `101 passed, 1 warning in 66.55s (0:01:06)` |
| 3 | `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` (evidence run) | **0** | `1 passed, 1 warning in 3.01s` + `V2-01 EVIDENCE {...}` line below |
| 4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 212 source files` |
| 6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| 7 | SQL check after teardown | **0** | 0 rows for `customer_id = 00000000-0000-4000-8000-0000000c2001` across all tables; Alembic version `0048` |

CLEAN re-run after the comment-only cleanup: `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q` → exit **0**, `1 passed, 1 warning in 2.98s`; immediate repeat → exit **0**, `1 passed, 1 warning in 2.94s`. `ruff check .` → exit **0**, `All checks passed!`; `mypy app` → exit **0**, `Success: no issues found in 212 source files`; `lint-imports` → exit **0**, `Contracts: 2 kept, 0 broken.` Database after teardown: 0 organizations/reports/runs, Alembic version `0048`.

What the single test covers (all 11 AC):

1. Seed: APPROVED profile (`windows_sysmon`/finance/Singapore) and APPROVED inventory (`log_sources` `windows_sysmon` verified, fields `CommandLine`/`Image`/`ParentImage`, `retentionDays: 90`), users A (ANALYST) and R (REVIEWER), R≠A, plus `POST .../feed-sources` with `enabled=false`, `toolAllowlist=["search_threats"]`, `authSecretRef="vault://test/v2"`.
2. A `POST .../imports` → 201 `LINKED`; migrator `recompute_all(session, report_id=...)` → `1` new revision; `GET /intelligence` contains the report with `outcome == "MATCH"`.
3. `GET .../harness/report-run-context?report_id=` → `POST .../harness/runs` (`triggerKind REPORT_REVISION`, `triggerRef` from the import, budget `{maxTokens:2000,maxCost:1,maxToolCalls:60,maxStages:20}`) → `advance` with `RUN_CONTEXT` → `RUNNING/S1`, G0 `PASS/RELEVANCE_MATCH`.
4. S1 → G1 `PASS/INTEL_QUALITY_OK` (2 judgments, all quotes verified); S2 → G2 `PASS/HYPOTHESIS_QUALITY_OK` (2 proposals, all evidence verified, `logSourceType == "windows_sysmon"`, techniques `T1566.001`/`T1059.001`); S3 → G3 `GO` (`FEASIBILITY_OK`); S4 → G4 `PASS/QUERY_SAFETY_OK`, `WAITING_HUMAN/H1`, 2 `HUNT_HYPOTHESIS_CARD_VIEW` `PROPOSED` (all `QUERY_DRAFT` `staticCheck == "PASS"`).
5. Negative self-review: A `ACCEPT` on H1 → 403 and `GET run` identical before/after; R accepts every card with `hypothesisId=card.id`, `expectedRevisionId` from `GET .../hunting/hypotheses/{id}`, `expectedArtifactDigest=artifact.digest`; after the last card → `RUNNING/S6`.
6. Admiralty (OQ-12), executed after recompute and before S0 so the ACCEPTED rating is in force during G1/G2: A `POST .../feed-proposals {itemId}` → 2 rows (`rule`, `ai`), DB has exactly 2 `PROPOSAL` rows; A `ACCEPT` → 403; R `ACCEPT` on the `rule` proposal → 201 `ACCEPTED` (`decidedBy == R`); `accepted_report_admiralty` in a migrator session returns `("B", "5")`; INTEL_BRIEF `admiraltyProposal` carries those codes and G1/G2 still pass.
7. A `POST .../outcome` (`hypothesisRef=plan.hypothesisRef`, `cardDigest` of first ACCEPTED card, `queriesRun=["story-1","story-2"]`, `window=plan.window.start/end`, `dataActuallyQueried=["qradar"]`, `coverageConfirmed=true`, `hits=[{"queryId":"story-1","disposition":"BENIGN"}]`, `exclusions=[]`, `notes=null`) → 200, `verdict=="REFUTED"`, `escalate==false`, G5 `PASS/COVERAGE_CONFIRMED`, `WAITING_HUMAN/H2`.
8. R `h2/decisions` (`HUNT_OUTCOME`, expected digest, `ACCEPT`) → `RUNNING/S7`; A `advance` → `WAITING_HUMAN/H3`; `AdvanceOut.artifact.artifactType == "HUNT_REPORT_DRAFT"` with `body.status == "DRAFT"` and non-empty `body.disclaimer`; timeline has `HUNT_REPORT_DRAFT` and `MEMORY_CANDIDATE`.
9. R `h3/decisions` (`HUNT_REPORT_DRAFT`, expected digest, `ACCEPT`, no `memoryRevisionId`) → 200, `memoryDeferred==true`, `memoryRecordIds==[]`, `productId`/`productRevisionId` non-null, `COMPLETED/DONE`, gate H3 `ACCEPT/MEMORY_CANDIDATE_DEFERRED`; `GET /api/analyst/v1/deliverables` returns the product with `product_type=="HUNT_REPORT"`, `current_revision.id == productRevisionId`, `revision_no == 1`, body containing `Status: DRAFT` and `Verdict: REFUTED`.
10. `socket_guard` (from `tests/m8_llm_spy`) is active for the whole HTTP flow and the in-test migrator recompute/probe; no cloud model is configured (in-contour deterministic model); cleanup removes all tenant rows and repeated runs pass.
11. Production code diff is empty; only `fixtures/reports`, `backend/tests`, and this evidence file are added.

## 4. Evidence run IDs and digests (`pytest -s`)

Command: `uv run --directory backend pytest tests/test_v2_imported_report_run.py -q -s` → exit 0, `1 passed, 1 warning in 3.01s`.

- `customerId`: `00000000-0000-4000-8000-0000000c2001`
- `sourceId` (`mcp_sources.id`): `51e0fac9-efda-4740-ac80-1e0fb5390174`
- `feedItemId`: `9eeab512-3fde-4816-9434-748b054f1f9a`
- `reportId`: `b0ff95ad-9a11-56a7-b7c8-75acdf1e066d`
- `reportRevisionId`: `70c76fd3-f46e-470e-baa7-520903135e64`
- `reportDigest` (`contentDigest`): `7a270151d538d21dcf108af2243f6ffa19d6f3680a227b556bcc0b41d8e516a9`
- `admiraltyAcceptedCodes`: `["B", "5"]`
- `runId`: `f582b886-3284-4303-a6a2-6662f33bfb9a`
- `productId`: `150534a2-e3b3-47d2-8fde-e54b188deb34`
- `productRevisionId`: `bf5fca0c-2847-4819-ae4a-8eb490b7efba`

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

Artifacts (from the final timeline; IDs and digests):

| artifactType | stage | id | digest | status |
|---|---|---|---|---|
| RUN_CONTEXT | S0 | `c062d29f-4002-47f4-bd1c-146449d32cd4` | `5dc33fb62685f3248c569827342ba93c9ae722e2ab6a8262ccd92254cd9ea698` | PROPOSED |
| INTEL_BRIEF | S1 | `a42dd79d-110c-40c0-824c-744d4dd73807` | `8710be1ea55ac84a291efe8143b9289a9f1f14bc7fa373a9996ac8311c64df93` | PROPOSED |
| HYPOTHESIS_PROPOSAL | S2 | `560eeea5-f7a3-47c0-8583-86202ec3adb0` | `660322dbb8f785748f56dec6e80c71f6af9b0190aa13e071e1f00007c03f1c76` | PROPOSED |
| HUNT_PLAN | S3 | `749855b8-aa00-417e-a3c6-731004d6eeb9` | `bb130481e9317760ae7831f5969431754c566a9e702d2446c1f28114851c27b0` | PROPOSED |
| HUNT_HYPOTHESIS_CARD_VIEW | S4_VIEW | `0fd97c19-570a-4764-b02e-2bae16798a58` | `0ada9e7682044909142c808cd78a482b2c2aca7ffc2adc1e7aedbf8b4ea8e768` | ACCEPTED |
| QUERY_DRAFT | S4 | `6c5bb691-e4f3-4452-b3e3-2541adff6d7c` | `3d3f0ef1027efe2cfc0d9bd25a5bc0081d8b80fdc54f191e6c9abbbf6d6efe0d` | PROPOSED |
| HUNT_HYPOTHESIS_CARD_VIEW | S4_VIEW | `e57efaf6-36bd-4f6f-9d56-9c58d0a24ab8` | `d8d47a8c4c7891d69e5b74db3d45d2be55574e6d7cbeaec1eae8d093d616074a` | ACCEPTED |
| HUNT_OUTCOME | S6 | `14d7cd35-c087-4256-8f3e-43033e17c567` | `2b0138768b88826ae057a496cfe666c4628b88bd7b1c5136a4620e2f9e32ebd0` | ACCEPTED |
| HUNT_REPORT_DRAFT | S7 | `af7b259c-0b7f-480b-8ec4-1bc850f9a0d0` | `a0b0735ce43510eb20eb7da96ac82bb8a49429d4d3901766dfebfae18d03b135` | ACCEPTED |
| MEMORY_CANDIDATE | S7 | `dddeb54b-d7db-4652-935e-b2e1cd42411f` | `f1ec25103aa3517c2fc21eecb46e1b66b207dbf69d823a28cc2e2b70245d5824` | PROPOSED |

Raw `V2-01 EVIDENCE` JSON from the pytest log is the source of the values above.

## 5. Scope, constraints and unverified items

- **No production defect found; no production fix made.** `git diff --name-only origin/main` contains only the fixture, the new test and this evidence document.
- **Admiralty ordering:** OQ-12 proposals/decisions are performed before `POST /harness/runs` so the accepted codes `("B", "5")` are active while G1 and G2 evaluate; both gates pass with `admiraltyProposal` carrying those codes. The mock-AI proposal is never accepted.
- **Socket guard scope:** `tests/m8_llm_spy.socket_guard` patches `socket.socket.connect`, `socket.create_connection` and `socket.getaddrinfo` for every HTTP request and in-test DB step. The Starlette `TestClient` portal's in-process event-loop socket pair is created before the guard; local PostgreSQL traffic uses libpq (C) to `hostaddr=127.0.0.1` and is not Python-socket traffic. No outbound/cloud/SIEM call is made.
- **Cloud model:** not configured or required; the run uses the existing in-contour deterministic model (`InContourHypothesisModel`).
- **Repeatability:** test ran 6 times green (2 consecutive repeats, after the 101-test regression, the evidence run, and 2 post-CLEAN repeats); teardown deletes all rows for its tenant (verified by SQL count) and setup cleans first, so re-runs do not depend on prior state.
- **Not verified (out of scope for V2-01):** UI/Playwright, real owner CTI report (V2-02), real SIEM execution (manual outcome used), external cloud model, merge/deploy.
- **Diffstat** (`git diff --stat origin/main`, evidence file included):

```text
 backend/tests/test_v2_imported_report_run.py     | 1040 ++++++++++++++++++++++
 docs/evidence/V2-01-imported-run.md              |  133 +++
 fixtures/reports/v2_canonical_import_report.json |   18 +
 3 files changed, 1191 insertions(+)
```
