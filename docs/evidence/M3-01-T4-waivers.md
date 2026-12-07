# M3-01 T4 — documented limitations and T5 waivers

Branch `m3-01-004-budget`, based on `m3` = `be7a7c9`. This file records the
reviewer items that T4 deliberately does not close, so the T5 release gate can
carry them as explicit owner waivers rather than losing them.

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
"ambiguous result requires reconciliation" rule (ARCHITECTURE.md:124).

## P2-2 — duplicate-request polling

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

`alembic downgrade -1` drops `budget_ledger_entries` and `budget_accounts`. The
ledger is audit history, so a downgrade deletes it by design. Production is
excluded from the operator API entirely; a development owner who needs the
history restores it from a backup before downgrading. 0023 and the 0018-0022
objects are not touched.

## Reconciliation semantics

`adapter_calls.invoke_count` counts normal TX2 commits. Reconciliation from the
stored outbox payload writes the report revision through the same SECURITY
DEFINER helper and marks the call `SUCCEEDED` without incrementing the count: it
recovers a commit, it is not a second paid invocation. A recovered job that has
no reservation (for example a synthetic/legacy row) records one `COMMIT +1`
entry so `sum(delta_units) = used_units` still holds; a reserved job keeps its
`RESERVATION +1` and never gets a second charge.
