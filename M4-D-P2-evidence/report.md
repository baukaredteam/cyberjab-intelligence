# M4-D P2 corrections — evidence

- **Worktree:** `..\cyberjab-m4-d` originally; joined into
  `m4-e-contract-evidence` at merge commit `48020f9`.
- **Branch:** `m4-d-budget-reset` → `m4-e-contract-evidence`.
- **Base:** `main @ 6525222`; corrections were made on top of `7dc06d9`.
- **Updated:** 2026-12-08 (America/Los_Angeles) after the M4-E join.
- **DB gate:** **RUN** in the M4-E gate — 368 pytest, SQL probes 0018–0029 all
  exit 0, `alembic current = 0029 (head)`. Full commands and exit codes:
  [`../docs/evidence/M4-runtime.md`](../docs/evidence/M4-runtime.md)
  §3–§5. The earlier "NOT RUN" note in this file was stale.
- **Push / merge / deploy:** none. `main` untouched.

## What changed

### P2-1 — the RLS-read probe is no longer vacuous

`backend/tests/sql/0029_budget_reset_probe.sql`, check 5a. One transaction:

1. `SET LOCAL app.operator = 'true'`, INSERT one window (`...2905a1`).
2. Exact assert `SELECT (count(*) = 1) AS seeded ... WHERE id = '...2905a1'`.
3. `SET LOCAL app.operator = 'false'`.
4. Exact assert `SELECT (count(*) = 0) AS ok ... WHERE id = '...2905a1'`.
5. `ROLLBACK`. The failure messages distinguish "seed invisible with the GUC"
   from "row visible without the GUC".

The INSERT-side check 5b (WITH CHECK → SQLSTATE 42501) is unchanged.

### P2-2 — retry after the window opens is covered

`backend/tests/test_m4d_budget_deferral.py::test_retry_after_the_window_opens_takes_one_new_reservation`
(DB-gated):

- reserve + `defer_terminal(API_CAP_REACHED)`;
- retry before the window → `ConflictError`;
- migrator: `UPDATE ... SET deferred_until = now() - interval '1 minute'`;
- `intake.retry(...)` runs. The port observes the reopened job *during* the
  paid call and asserts `status == "QUEUED"` and `deferred_until is None`;
- exact asserts afterwards: job `SUCCEEDED`, `deferred_until IS NULL`, ledger
  `[RESERVATION, REVERSAL, RESERVATION]` with `[1, -1, 1]`, count of
  RESERVATION rows `== 2` (exactly +1), and `sum(delta_units) == used_units == 1`.

### P2-3 — a lost deferral race returns the reservation

- `budget.defer_terminal` now returns `DeferralOutcome | None`; `None` means the
  job is no longer `QUEUED` (another attempt won). It no longer raises.
- `intake._defer` handles both `None` and `(SQLAlchemyError, RuntimeError)` by
  running the FAIL path: `_fail_job` (job stays with the winner, the adapter
  call becomes `FAILED`, the reservation is reversed with the precise terminal
  code) and then `ServiceUnavailableError` (503, not 500).
- `_fail_job` accepts `terminal_error` and also catches `RuntimeError`, so a
  cleanup that races a drift/unknown-reservation error still logs instead of
  masking the response.
- `test_a_lost_deferral_race_returns_the_reservation` simulates the race (the
  port finishes the job before returning `TerminalProviderError`) and asserts:
  job `SUCCEEDED` with no `deferred_until`; calls `["FAILED", "RESERVED"]`;
  ledger `[("RESERVATION", 1), ("REVERSAL", -1)]`; reversal
  `terminal_error == "CREDITS_REQUIRED"`; `ledger_sum == used_units == 0`
  (0 lost reservations).

### P3 — reversal uses the reservation's `delta_units`

- `_RESERVATION` now selects `delta_units`.
- `budget.release(units=None)` defaults to that value and returns the number of
  units returned (`int`; 0 when already reversed).
- `defer_terminal` reports `cancelled_units` from `release`, not a flat
  `UNITS_PER_REQUEST`.
- Tests: `test_release_returns_the_reserved_delta_units` (reserve 3 → release
  returns 3, ledger `[3, -3]`, `used_units == 0`) and
  `test_defer_terminal_cancels_the_reserved_delta_units` (reserve 2 →
  `cancelled_units == 2`, ledger sum == used == 0).

## Checks (M4-E gate, `backend/` unless noted)

| Check | Command | Exit | Result |
|---|---|---|---|
| Ruff | `uv run ruff check .` | 0 | All checks passed |
| Mypy | `uv run mypy app` | 0 | 86 source files, no issues |
| Import contracts | `uv run lint-imports` | 0 | 2 kept, 0 broken |
| Tests | `uv run pytest -q` (DB-gated suites included) | 0 | 368 passed |
| SQL probes | 0018–0029 via `scripts/test.ps1 -DbTests -E2E` | 0 | 55 psql calls, all exit 0 |
| Denylist | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json` | 0 | 0 hits / 5 terms |
| Whitespace | `git diff --check` | 0 | clean |

Full log: [`../docs/evidence/M4-runtime.md`](../docs/evidence/M4-runtime.md).

### Frozen items confirmed

- `0029_provider_budget_reset.py`: `revision = "0029"`;
  `down_revision = "0028"` after the M4-E join (it was `0026` on this branch —
  that is the documented join change, no DDL moved).
- `main.py`, `operator_main.py`, `contracts/`, `app/interfaces/operator` and the
  analyst DTO are unchanged.
- Migration SQL, operator/analyst OpenAPI and the frozen job status/category
  enums are untouched.

## Deferred debt (not touched in this pass)

- **P2-4:** reset-window edge coverage (DST/rollover beyond the existing unit
  and DB cases).
- **P2-6:** DEFERRED observability in the operator surface.
- **P3 (windows / WAL):** window/WAL review items from the same review.

These remain open for a later slice; this commit only closes P2-1, P2-2, P2-3
and the `delta_units` P3.
