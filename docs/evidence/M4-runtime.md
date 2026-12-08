# M4-E — Analyst contract, head pins and runtime evidence

- Ticket: M4-E (join of M4-C and M4-D; contract, head pins, evidence, GO/NO-GO)
- Base: `m4` = `8a46de0` (`refactor(M4-C): unslop validation diff`); `main` = `origin/main` = `6525222`
- Joined slice: `m4-d-budget-reset` = `e4014d2`/`7dc06d9`/`520249f`; merge commit `48020f9`
- Release candidate: `73b52eb777d435157e69fc44071c054c9d573890` (`m4-e-contract-evidence`)
- Lineage: `6525222` → A `3099c69` → B `642736c` → C `8a46de0` → M4-D merge `48020f9` → E `73b52eb`
- Date: 2026-12-08, America/Los_Angeles (UTC-08:00)
- Environment: Windows Server 2022, PostgreSQL 18.4 native, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Python `3.11.9`, Playwright Chromium
- Database: disposable `cyberjab_test`; roles `cyberjab_migrator` (owner, `pgpass`) and `cyberjab_app` (runtime); rebuilt from reset → `downgrade base` → `upgrade 0029` → seed → fixtures → relevance
- Worktree: `cyberjab-m4-e`; `main` and `m4` were not modified. No merge, push or deploy was performed.
- Post-review correction (P1-1 + P2-2/P3, this commit): `scripts/seed.py` restored in the CI backend job immediately before `import_fixtures.py`; §3 probe count is 55; AC-13 marked Partial; the forward-recovery order moved into ADR-009.
- **Verdict: GO for merge after the owner's written sign-off.** P0 = 0, P1 = 0, no new P2 merge blockers; carried P2/P3 items are listed in §9.

## 1. The join and the single head

M4-D was developed from 0026 on its own branch, so its migration revised 0026. The M4-E merge moved it onto the M4-C chain:

| Item | Value |
|---|---|
| `0027.down_revision` | `0026` (unchanged, M4-A) |
| `0028.down_revision` | `0027` (unchanged, M4-C) |
| `0029.down_revision` | **`0028`** (was `0026`) |
| `alembic heads` | `0029 (head)` — exactly one |
| Upgrade path observed | `0026 -> 0027 -> 0028 -> 0029` |

The 0029 docstring records that it was re-based at the join; no DDL changed in the move. `git merge --no-ff m4-d-budget-reset` completed without conflicts (14 files, +2534/−24).

## 2. Analyst contract (additive only)

The shared router now mounts `assessment_routes` once (`/api/analyst/v1/assessment/...`). The two 0028 paths are no longer hidden from the schema, the documented hypothesis enum is the real six-state `HypothesisStatus`, and `validation_outcome` is the `OBSERVED|NOT_OBSERVED|INCONCLUSIVE` literal.

Semantic comparison of `contracts/analyst/openapi.json` against `m4`:

| Change class | Count | Detail |
|---|---|---|
| Removed operations | **0** | — |
| Changed operations | **0** | existing request/response schemas keep their `$ref` names |
| Added operations | **7** | claims POST + GET, claim review, evidence, admiralty ratings, observations, validation outcomes |
| Removed component schemas | **0** | — |
| Added component schemas | **12** | `AssessmentReviewOut`, `AssessmentReviewRequest`, `ClaimDetail`, `ClaimOut`, `ClaimRequest`, `EvidenceOut`, `EvidenceRequest`, `ObservationOut`, `ObservationRequest`, `RatingOut`, `RatingRequest`, `ValidationOutcomeRequest` |
| Changed component schemas | **1** | `HypothesisOut`: six-state enum + literal `validation_outcome` (the intended §5.2 widening) |

`apps/analyst-web/src/api/generated.ts` was regenerated with `pnpm --dir apps/analyst-web generate:api` and is byte-stable on a second run (SHA-256 before = after = `794372a4e1bfbcaac64f2d1ba934a632d24d80c938e8496579897ac3ea674ce6`), so CI's `git diff --exit-code` holds once the commit is in.

Two implementation notes:

- Claim, evidence, Admiralty and review semantics, grants and rollback live in
  [`docs/adr/ADR-009-claims-and-evidence.md`](../adr/ADR-009-claims-and-evidence.md).
- `ReviewDecisionRequest` already names the legacy hypothesis-decision DTO. The assessment one is `AssessmentReviewRequest` so FastAPI cannot rename the frozen schema and change the existing `review-decisions` operation.
- `analysis_routes` is already mounted by `main.py`; it is not mounted a second time in `router.py` (that would duplicate routes for no contract gain). Only the assessment router joins the shared router.

## 3. Gate and static checks (exit codes are the commands' own)

| # | Command | Exit | Result |
|---|---|---|---|
| 1 | `.\scripts\test.ps1 -DbTests -E2E` (Windows PowerShell 5.1, no redirection) | 0 | **368 pytest**, **43 vitest**, **2 Playwright**; DB rebuilt before pytest and again before Playwright; `alembic current = 0029 (head)` |
| 2 | `uv run --directory backend ruff check .` | 0 | All checks passed |
| 3 | `uv run --directory backend mypy app` | 0 | 86 source files, no issues |
| 4 | `uv run --directory backend lint-imports` | 0 | 2 contracts kept, 0 broken |
| 5 | SQL probes 0018–0029 (CI role split) | 0 × 55 | every seed/probe/cleanup step exited 0; see §4 |
| 6 | `EXPECTED_HEAD=0029 node scripts/m3-e2e-prepare.mjs` | 0 | full `downgrade base` → `upgrade 0029` → seed/fixtures → relevance; `alembic current = 0029 (head)` |
| 7 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json` | 0 | `DENYLIST PASS: 0 hits; 5 term(s) across 2 text file(s)` |
| 8 | `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json` | 0 | untouched |

Baseline for comparison: M3-01 = **281 pytest / 43 vitest / 2 Playwright** at 0025; M3-02 = **300 / 43 / 2** at 0026. M4 adds 68 backend tests and one migration step.

## 4. SQL probes 0018–0029

Run as the CI split: seeds/cleanup as `cyberjab_migrator`, probes as `cyberjab_app`; the 0027 review-policy probe reconnects as the migrator through `pgpass` for the default-ACL check.

| Probe family | Files (seed → probe → cleanup) | Result |
|---|---|---|
| 0018/0019 relevance ties | `0018_pointer_ties_seed`; `0018_pointer_ties`, `0019_insert_ties`; cleanup | 0 |
| 0020 residual ties | `0020_residual_ties_seed` + `0026_self_approval_seed`; `0020_residual_ties`; cleanup | 0 |
| 0021 INSERT/parent ties | `0021_insert_parent_ties_seed`; `0021_insert_parent_ties`; cleanup | 0 |
| 0022 tenant-move guard | `0022_tenant_move_guard_seed`; `0022_tenant_move_guard`; cleanup | 0 |
| 0023 operator scope | `0023_operator_scope_seed`; `0023_operator_scope`; cleanup | 0 |
| 0024 budget ledger/RLS | `0024_budget_probe_seed`; `0024_budget_probe`; cleanup | 0 |
| 0025 budget grant | `0025_budget_grant_probe` | 0 |
| 0026 self-approval guard | `0026_self_approval_seed`; `0026_self_approval_probe`; cleanup | 0 — `ALL 0026 SELF-APPROVAL CHECKS PASSED` |
| 0027 assessment schema | `0027_assessment_schema_seed`; `0027_assessment_schema_probe`; cleanup | 0 — `ALL 0027 ASSESSMENT CHECKS PASSED` |
| 0027 review policy | seed; `0027_review_policy_probe`; cleanup | 0 — `ALL 0027 REVIEW POLICY CHECKS PASSED` |
| 0028 hypothesis lifecycle | `0028_hypothesis_validation_seed`; `0028_hypothesis_validation_probe`; cleanup | 0 — `ALL 0028 HYPOTHESIS VALIDATION CHECKS PASSED` |
| 0029 provider budget | `0029_budget_reset_seed`; `0029_budget_reset_probe`; cleanup | 0 — `ALL 0029 PROVIDER BUDGET CHECKS PASSED` |

`scripts/test.ps1 -DbTests` now runs the 0027/0028/0029 probes on every gate, so the storage boundary is checked before pytest touches the service layer.

## 5. Full round-trip, downgrade red/green and the 0029 guard

`EXPECTED_HEAD=0029 node scripts/m3-e2e-prepare.mjs` (exit 0) performs, on the disposable DB:

1. reset application data (keep `alembic_version`);
2. `alembic downgrade base` — `0029 → 0028 → 0027 → … → 0001` with the explicit owner waivers `app.allow_security_regression`, `app.allow_pending_job_drop`, `app.allow_budget_history_drop`, `app.allow_m4_assessment_drop`, `app.allow_m4_status_drop`;
3. `alembic upgrade 0029` — `0001 → … → 0026 → 0027 → 0028 → 0029`;
4. seed, fixture import, relevance recompute;
5. `alembic current` = `0029 (head)`.

Guard behaviour (pytest, `tests/test_0027_downgrade_guard.py`, `test_0028_downgrade_guard.py`, `test_0029_downgrade_guard.py`, all passed):

| Step | Result |
|---|---|
| 0029 downgrade with a reset window / terminal ledger row | exit ≠ 0, `…set app.allow_budget_history_drop=true…`, version 0029, table intact |
| same with the budget waiver | exit 0, 0028, window table gone |
| 0028 downgrade without the status waiver | exit ≠ 0, `…set app.allow_m4_status_drop=true…`, version 0028 |
| 0028 downgrade with the status waiver | exit 0, 0027 |
| 0027 downgrade with a claim row and no assessment waiver | exit ≠ 0, `app.allow_m4_assessment_drop`, claim intact |
| 0027 downgrade with the assessment waiver | exit 0, 0026, `assessment` gone, claim count 0 after re-upgrade |
| 0026 downgrade without the security waiver | exit ≠ 0, `reopens self-approval`, policy and data fingerprint intact |

The 0029→0028→0029 round-trip was also run directly with `alembic` (exit 0 both ways) to capture the fingerprint in §6.

## 6. Immutable-data fingerprint

Fingerprint of `intelligence.report_revisions`, `intelligence.source_refs`, `review.review_decisions`, `customers.revision_approvals`, `relevance.match_revisions`, `governance.audit_events` (row count + md5 of sorted ids per table, then one md5):

`97fffa2d89002b16ea23a92491d1c6a6` at 0029 → **same** at 0028 → **same** after re-upgrade to 0029.

The value is **run-scoped** (fixture/audit ids are generated by the run); the invariant is equality across 0029→0028→0029 in one run, i.e. the 0029 downgrade/upgrade touched no immutable row. Raw per-table values at 0029:

```
report_revisions   2  8b245ff7f81e8367978add795e3def33
source_refs        2  5b83ee7d84dfa03eb86864fd0eda234d
review_decisions   2  ad16fdee16bbb37141686f5ba772d0cb
revision_approvals 3  144ae4ef85761db5a5956bc3d2ad057d
match_revisions    8  951d4d566cf2f9f1a3d33cdc78b4a7f2
audit_events      22  e7d43bed1e773830bc97e668c73e3adc
```

## 7. AC status

| AC | Status | Evidence |
|---|---|---|
| **AC-01** (INV-M4-01) | PASS | `tests/test_m4b_assessment_review.py`: missing `source_ref_id` → 422, unknown UUID → 404; denylist 0 hits in both contracts |
| **AC-13** (INV-M4-13) | **Partial — open: live 404 probe** | semantic OpenAPI diff is additive only (§2); `main.py`/`operator_main.py`/operator contract diff exit 0; no operator property in the analyst snapshot (`test_analyst_contract_has_no_operator_surface`); denylist 0. The live seeded "operator object → 404" request was not executed, so this AC is not a PASS (see §9) |
| **AC-14** (INV-M4-14) | PASS | probes 0018–0029 all exit 0; 0026 guard probe green; 0026/0027/0028/0029 downgrade tests refuse without a waiver and succeed with it; no M4 path can approve a customer revision (`test_m4b`/`test_m4c`) |
| **AC-15** (INV-M4-15) | **Partial — reserved for M5** | M4 ships no release/feedback hook, no notification path, no outbox row and no external call; the 2-business-hour P1 SLA remains a documented process rule, not code. No M4-E code claims to implement it (see §9) |

Downstream ACs verified by the same green suite: AC-02/03/07/09/10/11 in `test_m4b`; AC-06/08/10/11 in `test_m4c`; AC-12 in `test_m4d_budget_deferral`/`test_m4d_budget_reset`.

## 8. Scope discipline

- `backend/app/main.py`, `backend/app/operator_main.py`, `contracts/operator/openapi.json`: `git diff --exit-code` = 0.
- `backend/app/modules/customers/approval_service.py`, `customers.revision_approvals`, `0026_self_approval_guard.py`: untouched.
- `docs/adr/ADR-009-claims-and-evidence.md`: one wording fix only ("two functions" → "seven functions", matching the seven `DROP FUNCTION` calls in the 0027 downgrade); its content is otherwise M4-B's.
- `docs/evidence/M4-runtime.md`: this file.

## 9. Open items carried into M4-E (not fixed here)

| ID | Source | Status / owner decision |
|---|---|---|
| P2-1 C | M4-C review | **Closed** — `app.allow_m4_assessment_drop` + `app.allow_m4_status_drop` + `app.allow_budget_history_drop` are set in `m3-e2e-prepare.mjs` and the CI downgrade step |
| P3-1 B | M4-B review | **Closed** — `\set ok false` before the migrator block in `0027_review_policy_probe.sql` |
| P2-2 B | M4-B review | **Closed** — CI writes a `PGPASSFILE` for both `cyberjab_app` and `cyberjab_migrator`; the review-policy probe can `\connect` as the migrator |
| P3-2 C | M4-C review | **Closed** — 0028 probe `p1`/`p2` now require `:ROW_COUNT = '1'`, so an UPDATE that matches nothing cannot pass |
| P2-2 C | M4-C review | **Closed in documentation** — [`ADR-009`](../adr/ADR-009-claims-and-evidence.md) §Rollback and forward recovery now records the real order: 0028 refuses before any DDL while a hypothesis still carries `OBSERVATION_SUPPORTED`/`INSUFFICIENT_DATA`, even with `app.allow_m4_status_drop=true`; the move to `APPROVED`/`DRAFT` through a new human revision happens **before** the downgrade, not after. Not automated in M4 |
| P2-4, P2-6 M4-D | M4-D review | Open, carried from the M4-D report (report is its own artifact; no code change in M4-E) |
| P3-1…P3-4 M4-D | M4-D review | Open, carried |
| P3-1…P3-6 M4-C | M4-C review | Open, carried |
| P3-1 `test.ps1` PS 5.1 | M3-02 / M4-C review | Open. The gate passed under Windows PowerShell 5.1 in this run with no redirection, but native-command stderr can still abort a script under PS 5.1; the probe loop keeps explicit `$LASTEXITCODE` checks. Not proven safe for every PS 5.1 host |
| Live-probe 404 | M4 §5.2 / AC-13 | Open. No live server was started with a seeded operator object; the 404 is covered at the routing level (`test_m4c` STIX/TAXII 404) but not end-to-end for an operator object id |
| RATING-review HTTP route | M4-B review | Open. Claim review has an HTTP route; a rating review is only reachable through the service/SQL boundary in M4 |
| M7 waiver | Locked spec §1.2 | Open by design: second independent source, `confirmed_by_other_sources=true`, live provider calls, tariff/purchase, STIX/TAXII. M4 stores only constants/waivers and makes no live call |
| AC-15 SLA/feedback | Ticket §6 | Reserved for M5 (see §7) |

## 10. GO / NO-GO

- **GO** for merging `m4-e-contract-evidence` into `m4` once the owner signs off: one head 0029, additive-only analyst contract, `generated.ts` reproducible, 368 pytest / 43 vitest / 2 Playwright, probes 0018–0029 green, immutable fingerprint stable, denylist 0, operator surface byte-identical.
- **NO-GO** triggers still in force: any P0/P1, a second head, a non-additive contract diff, or an immutable fingerprint change. None were observed.
- Merge, push and deploy were **not** performed. `main` stayed at `6525222`; `m4` stayed at `8a46de0`.

## 11. Reproduction

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
$env:TEST_DATABASE_URL_MIGRATOR='postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
.\scripts\test.ps1 -DbTests -E2E

$env:EXPECTED_HEAD='0029'
node scripts/m3-e2e-prepare.mjs

uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts
git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json
```
