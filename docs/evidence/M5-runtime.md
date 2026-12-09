# M5-E — Contract & evidence join (0033, additive analyst surface)

- Ticket: M5-E (join of M5-A/B/C/D; contract, head pins, RATING-review, evidence).
- Integration base: `m5-integration` = `0e17eb4d3b30aec97c056785a531cb436ca21426`.
- Code head: `5535e905128faee937035c100cffa0548dfffec8` (`m5-e-contract-evidence`).
- Parent chain: `main` = `origin/main` = `6aee11be28819f5a03b75885cd0144c229b3d446` (not modified).
- Branch: `m5-e-contract-evidence`; no merge to `main`, no PR, no push to `main`.
- Migration head: **0033** (`0030 -> 0031 -> 0032 -> 0033`, one head).
- Date: 2026-12-08, America/Los_Angeles (UTC-08:00).
- Environment: Windows Server 2022, PostgreSQL 18.4, Python 3.11.9, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Playwright Chromium.
- Database: disposable `cyberjab_test` (roles `cyberjab_migrator` / `cyberjab_app`), rebuilt from reset → `downgrade base` → `upgrade 0033` → seed → fixtures → relevance.
- **Verdict: M5 complete — GO executed, merge pushed, AC-00 closed on the base SHA.** `main` = `origin/main` = `8fcc8bf2007f692a078ce1472647cd5430de46d9`; push-run https://github.com/baukaredteam/cyberjab-intelligence/actions/runs/48242688322 — `conclusion=success`, `backend` / `frontend` / `e2e` all `success` on the base SHA. Pre-merge verification run: https://github.com/baukaredteam/cyberjab-intelligence/actions/runs/48237639612 on `f7d34cd` (see §6).

## 1. What M5-E joined

- `backend/app/interfaces/analyst_api/router.py` now registers `export_routes`, `delivery_routes`, `search_routes` and `memory_routes` once under `/api/analyst/v1`.
- Export and delivery modules already carry the absolute prefix (their slice tests mount them on the app directly), so the shared router extends its route table for those two instead of applying the prefix twice.
- `review_routes.py` adds the additive `POST /api/analyst/v1/assessment/admiralty-ratings/{rating_id}:review`:
  - `AssessmentReviewRequest` is reused (`extra="forbid"`), so `confirmed_by_other_sources`, `score` and similar fields are 422.
  - exact-revision CAS: `revision_id` must equal the rating id (409 otherwise);
  - unknown rating → 404; self-review → 403 with a denial audit row; second decision → 409;
  - 20 parallel decisions → 1×201 / 19×409 / 0×500;
  - `active` is derived from the decision, never stored; M7 constants stay `false` / single origin.
- `apps/analyst-web/src/App.tsx` registers `/work` and removes its `not in M1` marker; the existing memory page is the `/work` target. `App.test.tsx` now expects two disabled items (`/ops`, `/ai`).

## 2. Analyst contract (additive only)

`contracts/analyst/openapi.json` was regenerated with `uv run --directory backend python export_openapi.py`; `generated.ts` with `pnpm --dir apps/analyst-web generate:api`.

| Change class | Count | Detail |
| --- | --- | --- |
| Removed operations | **0** | — |
| Changed operations | **0** | byte-equal operation objects |
| Added operations | **9** | export create/list/download, delivery create/list, search, memory record/history, RATING-review |
| Removed component schemas | **0** | — |
| Changed component schemas | **0** | the previous `SourceRefOut` stays intact |
| Added component schemas | **16** | export/delivery/feedback/search/memory DTOs + `MemorySourceRefOut` / `SearchSourceRefOut` |

The first regeneration exposed a name collision: three different `SourceRefOut` classes (analysis, memory, search) made FastAPI drop the existing `SourceRefOut` and emit module-qualified names. That is not additive. M5-E renamed only the two new classes (`MemorySourceRefOut`, `SearchSourceRefOut`), so the frozen `SourceRefOut` is preserved and the diff is purely additive.

`pnpm --dir apps/analyst-web generate:api` is byte-stable: `generated.ts` SHA-256 before and after the second run = `9C92BEE36B02690486179ACF20C92CDC29BCCC8D061E0F3D6BF043B189760150`.

Operator surface: `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json` = **0**. No `/api/operator` path and no operator-only property (`dedupe_key`, `adapter_key`, `invoke_count`, `budget`, `usage`, `spend`, `raw_error`) appears in the analyst snapshot.

## 3. Gate and static checks (exit codes are the commands' own)

| # | Command | Exit | Result |
| --- | --- | --- | --- |
| 1 | `.\scripts\test.ps1 -DbTests -E2E` (Windows PowerShell 5.1, no redirection, explicit `$LASTEXITCODE`) | **0** | **432 pytest**, **47 vitest**, **2 Playwright**; SQL probes 0027–0033; DB rebuilt before pytest and again before Playwright; `alembic current = 0033 (head)` |
| 2 | `uv run --directory backend pytest -q -k "m5e or rating_review or openapi"` | **0** | 14 passed |
| 3 | `uv run --directory backend ruff check .` | **0** | All checks passed |
| 4 | `uv run --directory backend mypy app` | **0** | 99 source files, no issues |
| 5 | `uv run --directory backend lint-imports` | **0** | 2 contracts kept, 0 broken |
| 6 | `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** / **0** | byte-stable |
| 7 | `$env:EXPECTED_HEAD="0033"; node scripts\m3-e2e-prepare.mjs` | **0** | `0033 (head)` |
| 8 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)` |
| 9 | `pnpm --dir apps/analyst-web build` | **0** | tsc + vite production build |
| 10 | live analyst API probe for a synthetic operator object | **404** | operator object `00000000-0000-4000-8000-0000000e0001` (`operations.ingestion_jobs`, `QUEUED`) → `GET /api/analyst/v1/intelligence/<id>?customer_id=...` = **404**; random id also **404** |
| 11 | `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json` | **0** | untouched |
| 12 | `git diff --name-only m5-integration...HEAD` | — | 26 files (see the report to the Chief; evidence commit adds this file) |

The SQL probes now include 0032 (scoped FTS) and 0033 (relational memory) in `scripts/test.ps1`, alongside 0030/0031 from the A/B slices.

## 4. AC evidence

| AC | Status | Evidence |
| --- | --- | --- |
| **AC-00** (INV-M5-00) | **PASS** | Green CI run on the **base SHA** `8fcc8bf`: https://github.com/baukaredteam/cyberjab-intelligence/actions/runs/48242688322 — `conclusion=success`, jobs `backend` / `frontend` / `e2e` = `success`, workflow `CI` active on `.github/workflows/ci.yml`. Pre-merge verification on `f7d34cd`: https://github.com/baukaredteam/cyberjab-intelligence/actions/runs/48237639612 (`success`). |
| **AC-01** (INV-M5-01) | **PASS** | denylist 0; live operator-object detail → 404; no operator property in the analyst contract; `test_analyst_contract_has_no_operator_surface.py` green. |
| **AC-02** (INV-M5-02) | **PASS** | SQL probes 0030–0033: own scope visible, foreign scope 0 rows, direct SELECT 42501; pytest M5-A/B/C/D cover foreign id → 404/0 rows. |
| **AC-03** (INV-M5-03) | **PASS** | `test_m4b_assessment_review.py` and `test_m5e_rating_review.py`: 422 missing/stale/extra, 403 self-review with audit, 409 second decision, 0 model calls. |
| **AC-04** (INV-M5-04) | **PASS** | `test_m5d_memory.py`: exact revision + digest, `UNKNOWN` / needs-context, stale head excluded without UPDATE. |
| **AC-05** (INV-M5-05) | **PASS** | `test_m5a_export.py`: draft 409, stale 409, idempotent digest, immutable artifact, approved-only export. |
| **AC-06** (INV-M5-06) | **PASS** | `test_m5b_delivery_feedback.py`: human actor check, no outbox row, no external call, INSERT-only grants, downgrade refused without `app.allow_m5_delivery_drop`. |
| **AC-07** (INV-M5-07, M4 AC-15 carry-over) | **PASS (code) / process open** | 0031 creates one `DRAFT` feedback task per delivery, 0 external calls; `test_m5b_sla.py` covers the 2-business-hour arithmetic. The real 2-hour P1 triage remains a process rule, not an automation. |
| **AC-08** (INV-M5-08) | **PARTIAL** | `test_m5c_search.py` proves limit ≤ 50, scope before/after resolution, revocation in the same transaction, 0×500 under the tested concurrency; a 1000-request p95 measurement on the frozen synthetic dataset was not run here. |
| **AC-09** (INV-M5-09) | **PASS** | 0033 SQL probe + `test_m5d_memory.py`: five epistemic classes, sixth → 422, cross-tenant/revision link rejected, DELETE 42501. |
| **AC-10** (INV-M5-10) | **PASS** | 0033 history probe: A sees own + explicitly shared, B sees its own + the same shared set, deterministic order, stale/revoked excluded. |
| **AC-11** (INV-M5-11) | **PASS** | Probes 0030–0033 exit 0; downgrade guards refuse without the corresponding `app.allow_m5_*_drop` and succeed with the waiver; `has_table_privilege` INSERT-only. |
| **AC-12** (INV-M5-12) | **PASS** | SQL probes 0018–0033 exit 0; 0026 self-approval guard green; no M5 path approves a customer revision; ADR-007/008/009 and CAS are not bypassed; no new ADR-005 reference. |
| **AC-13** (INV-M5-13) | **PASS** | Additive contract (0 removed/changed ops, 0 removed/changed schemas, 9 added ops, 16 added schemas); generated stable; protected diff 0; live 404; no STIX/TAXII. |
| **AC-14** (INV-M5-14) | **PASS** | RATING-review: 201, 403 self, 404 unknown, 409 stale/second, 422 extra; 20 parallel → 1×201 / 19×409 / 0×500; PS 5.1 run with explicit `$LASTEXITCODE`; M7 constants false/≤1, 0 live calls. |
| **AC-15** (INV-M5-15) | **= AC-OWN** | No separate test; covered by the owner-gate row below. |
| **AC-16** (INV-M5-16) | **PASS** | This document carries the exact base SHA `8fcc8bf`, exit codes, AC statuses and both real CI run URLs: https://github.com/baukaredteam/cyberjab-intelligence/actions/runs/48242688322 (base, `success`) and https://github.com/baukaredteam/cyberjab-intelligence/actions/runs/48237639612 (pre-merge, `success`). |
| **AC-OWN** (INV-M5-15, M5 owner gate — not M4 AC-15) | **PASS** | Owner wrote GO in chat; implementation ran on isolated branches, `main` stayed `6aee11b` until the merge; no PR; merge to `main` executed only after green CI; the carry-over M4 AC-15 is tracked separately in §5. |

## 5. M4 carry-over (§5.6) — explicit status

| M4 tail | Status in M5 | Where |
| --- | --- | --- |
| M4 AC-15 release/feedback + 2-business-hour SLA | **PASS (code)** / process rule open | M5-B `feedback.py`, 0031; `test_m5b_sla.py` |
| Live operator-object → 404 | **PASS** | M5-E live probe (§3 row 10) |
| HTTP `RATING-review` route | **PASS** | M5-E `review_routes.py` + `test_m5e_rating_review.py` |
| M4-D P2-4 reset-window edge (DST/rollover) | **OPEN / PARTIAL** | Tracked; `test_m4d_budget_reset.py` passes, but the DST/rollover edge is not exhaustively proven. |
| M4-D P2-6 DEFERRED observability (operator) | **OPEN, operator-only** | No analyst field added; stays operator surface. |
| M4-D P3-1…P3-4 (windows/WAL) | **OPEN tracking** | Not changed by M5-E. |
| M4-C P3-1, P3-3…P3-6 | **OPEN tracking** | P3-2 C is treated as closed per `M4-runtime.md`; the rest remain. |
| PS 5.1 risk | **PARTIAL** | Verified locally with explicit `$LASTEXITCODE`; not every host was exercised. |
| M7 waiver (second source, credibility `'1'`, live provider, STIX/TAXII) | **OUTSIDE M5, remains open** | No M7 code, no real model/egress/STIX/SIEM in this branch. |

## 6. P0–P3 and open items

- **P0: 0.**
- **P1: 0 blockers.** Green CI run and owner merge GO both obtained; merge executed. Remaining items below are P2/P3 tracking, not merge blockers.
- **P2:**
  - carried M4-D P2-4 (reset-window DST/rollover) and P2-6 (DEFERRED observability, operator-only);
  - PS 5.1 host coverage.
  - Closed in M5-E: the 0031/0032 downgrade guards now target `0030`/`0031` explicitly after the head moved to 0033; M5-D/E source-ref fixtures exclude `mock-intake:%` so operator cleanup cannot hit assessment claims.
- **P3 / open items (not decided by this ticket):**
  - SLA window UTC 09:00–17:00 (variant B) — owner decision;
  - separate `GET /deliveries/{id}` was not created;
  - M4-D P3 windows/WAL tracking;
  - M4-C P3 range (P3-1, P3-3…P3-6);
  - CI runs recorded: base SHA `8fcc8bf` https://github.com/baukaredteam/cyberjab-intelligence/actions/runs/48242688322 — `conclusion=success`; `backend` / `frontend` / `e2e` = `success`. Pre-merge SHA `f7d34cd`: https://github.com/baukaredteam/cyberjab-intelligence/actions/runs/48237639612 — `success` (AC-00 / AC-16 PASS).

## 7. Research baseline for M6-R1/R2/R3 (M5 stays SQL/FTS + typed links)

**All numbers below are the article authors' metrics, not ours. M5 did not run a real model, embeddings, egress, STIX/TAXII or SIEM.** M5 fixes the baseline: SQL/FTS (`0032`) plus typed links (`0033`), to be measured on a frozen synthetic holdout per `AI_MEMORY.md:19-20`.

| Follow-up | Authors' published baseline (not our KPI) | M5 precondition |
| --- | --- | --- |
| **M6-R1** — 2604.11419v1 (Hamzić et al.) | HRAG judge delta **+11.68** (Cohen's d=0.52) vs GRAG **+1.34** (d=0.05), §4.1.1/Table 9–10; unanswerable: HRAG **76%** correct refusals vs RAG/AGRAG **0%**, GRAG **56%** overconfident, mean **520 s**, worst **2 348 s**, §4.1.2/Table 14; hallucination HRAG **12.4%** vs RAG **45.8%**; guided GRAG **−17.67**, HRAG **+4.32**; **26.7%** GRAG near-zero answers. | `0032` SQL/FTS + `0033` typed links; graph is an optional M6 overlay, not a replacement. Measure our own abstention, p95 and bimodality. |
| **M6-R2** — 2605.25836v2 (Cheng et al.) | Macro-F1 **87.39%** vs CoT **58.02%**, §4.2/Table 1; ablations: no behavior extraction recall **−19.2**, no verification precision **−26.6**, no span localization recall **−18.3**; traceability **99.87%** span, **99.6%** behavior, **0** fabricated artifacts; τ=**0.7**. | Exact `source_ref_id` + `content_digest` and human review already exist; M6 adds span/candidate/score/τ audit and human Apply/Edit/Reject. |
| **M6-R3** — 2610.35624v1 (Evron) | The author explicitly did **not** measure detection rate/FPR on real telemetry; no accuracy number is claimed. Practices: coverage map, suspend ≠ no-match, evidence flows upward, no attribution field, cheap "recurs AND rare" wager. | `0033` typed links + derived active + `UNKNOWN`; M6 adds `SUSPENDED`, coverage inventory, wager test and human-only drift/naming. |

## 8. Reproduce

```powershell
# Database
$env:TEST_DATABASE_URL="postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
$env:TEST_DATABASE_URL_MIGRATOR="postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
$env:EXPECTED_HEAD="0033"
node scripts\m3-e2e-prepare.mjs

# Full gate
.\scripts\test.ps1 -DbTests -E2E
$LASTEXITCODE

# Static checks
uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports

# Contract
uv run --directory backend python export_openapi.py
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts

# Denylist
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist
```

M5-E did **not** merge, open a PR, or push `main`. `main` / `origin/main` stayed at `6aee11be28819f5a03b75885cd0144c229b3d446`.
