# M3-01 T4 — documented limitations and T5 waivers

Originally written for `m3-01-004-budget` (`m3` = `be7a7c9`). The follow-up P2
package (`m3-01-005-p2`, base `m3` = `ec97019`) changes the status recorded at
the bottom of this file; the remaining items stay explicit owner waivers rather
than being lost.

## P2-1 — paid call ordering and `invoke_count`

T4 moves the durable job, the `RESERVED` adapter ledger row and the budget
reservation into TX0 **before** the paid fetch. A parallel cold start therefore
admits one reservation and one provider call rather than N. `invoke_count`
still counts committed invocations (it increments in TX2, not TX0), and a
provider call that succeeds while TX2 fails is recovered by reconciliation
without incrementing the count. The paid call is never automatically repeated;
`RESERVED` requires the explicit drain/reconciliation path.

Residual limitation: a provider call that succeeds but whose TX2 fails is paid
once and recovered later, not refunded or retried. This is the intended
"ambiguous result requires reconciliation" rule documented in the operator
intake docstring (`backend/app/operations/intake.py`).

## P2-2 (T3) — duplicate-request polling

A duplicate POST that arrives while the winner is between TX0 and TX2 waits on
durable state for up to ~5 s (`WAIT_ATTEMPTS = 200`, 25 ms). It never calls the
provider. The bounded polling window is unchanged in T4 and is waived to T5
(async/poll-only API is the planned replacement).

## P2-7 — shared runtime role

`cyberjab_app` still owns both the analyst and operator runtime grants; the
`app.operator()` GUC remains the only barrier. A separate `cyberjab_operator`
role and DSN is an owner-level T5 decision; T4 does not change roles, grants or
the bootstrap scripts.

## 0024 downgrade and ledger history

`alembic downgrade -1` drops `budget_ledger_entries` and `budget_accounts`. It
now refuses while `used_units > 0` or any ledger row exists; a disposable/dev
owner sets `app.allow_budget_history_drop=true` explicitly (the same pattern as
0023's pending-job waiver). Production is excluded from the operator API
entirely. 0023 and the 0018-0022 objects are not touched.

## Reconciliation semantics

`adapter_calls.invoke_count` counts normal TX2 commits. Reconciliation from the
stored outbox payload writes the report revision through the same SECURITY
DEFINER helper and marks the call `SUCCEEDED` without incrementing the count: it
recovers a commit, it is not a second paid invocation. A recovered job that has
no reservation (for example a synthetic/legacy row) records one `COMMIT +1`
entry so `sum(delta_units) = used_units` still holds; a reserved job keeps its
`RESERVATION +1` and never gets a second charge.

## Status after the T5 P2 package (`m3-01-005-p2`, base `ec97019`)

| Item | Status |
| --- | --- |
| P1-1 REVERSAL skipped on retries | **closed**: `release()` guards per `adapter_call_id`, fallback to `job_id` only for legacy rows; two failed retries → `used=0`, `reservations=3`, `reversals=3` |
| P2-1 FAILED locks the document key | **closed**: explicit `POST /ingestions/{job_id}/retry` for the four safe categories; new reservation, new call, retry audit; `NEEDS_RECONCILIATION` stays on drain |
| P2-2 reconciliation has no audit | **closed**: reconciliation writes `MOCK_INGESTION_COMMIT` with actor, revision and drain correlation; post-race recovery does not duplicate it |
| P2-3 unguarded 0024 downgrade | **closed**: blocked by `used_units > 0` or any ledger row; `app.allow_budget_history_drop=true` waiver |
| P2-4 post-race stuck job | **closed**: a SUCCEEDED call / existing revision is finalized idempotently without a second helper call or audit |
| P3-1 self-raisable limit | **closed**: idempotent 0025 revokes table `INSERT/UPDATE` and grants only `UPDATE (used_units)`; `limit_units` is migrator-only even on a database already at 0024 |
| P3-2 drain starvation | **closed**: candidates require an outbox payload and skip `INVALID_PAYLOAD` rows |
| P3-3 post-race job digest | **closed**: `_finish_recovered_commit` writes the payload digest to `job.dedupe_key` |
| P3-4 old-FAILED rename | **closed**: the rename was removed; the retry provisional digest already carries a nonce, so history is not rewritten |
| Dead-end: `NEEDS_RECONCILIATION` without payload | **documented limitation**: such a job cannot be reconciled or retried (409); a human/owner must decide, because the paid call may already have happened. Drain intentionally does not guess. |
| Dead-end: `NEEDS_RECONCILIATION` + `INVALID_PAYLOAD` | **documented limitation**: excluded from candidates and not retryable; payload schema changes need an owner decision, not an automatic second paid call. |
| P3-3 machine-specific evidence | **sanitized**: no username/hostname/absolute worktree paths remain in committed logs/scripts |
| P3-4 broken waiver link | **closed**: the bogus `ARCHITECTURE.md:124` reference is removed |
| P3-5 operator denylist in CI | **closed**: `contracts/operator/openapi.json` is in the CI denylist target with `--require-all` |
| P3-6 `processed` up to 3x `limit` | **documented** in `drain_once`; dev-drain semantics intentionally unchanged |
| P3-7 lifetime (not monthly) budget | **documented**: abstract units and a non-resetting account are the T4 design; no reset job in this package |
| P2-2 (T3) duplicate-request polling | **still waived**: ~5 s bounded polling, async replacement later |
| P2-7 shared `cyberjab_app` role | **still waived**: owner-level role split |
