# M4-D P2 corrections — evidence

- **Worktree:** `..\cyberjab-m4-d`
- **Branch:** `m4-d-budget-reset`
- **Base:** `main @ 6525222`
- **Previous HEAD:** `7dc06d9`
- **New commit:** this commit (fixes P2-1, P2-2, P2-3, P3-delta)
- **DB gate:** NOT RUN. `TEST_DATABASE_URL` / `TEST_DATABASE_URL_MIGRATOR` are
  unset; the local DB is owned by M4-A. DB tests below are skipped, not passed.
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

## Checks (all run in `backend/` unless noted)

| Check | Command | Exit | Result |
|---|---|---|---|
| Ruff | `uv run ruff check .` | 0 | All checks passed |
| Mypy | `uv run mypy app` | 0 | no issues in 81 files |
| Import contracts | `uv run lint-imports` | 0 | 2 kept, 0 broken |
| Tests (non-DB) | `uv run pytest -q` | 0 | 80 passed, 244 skipped |
| Denylist | `node scripts/denylist-scan.mjs --require-all contracts backend/app backend/tests apps/analyst-web/src` | 0 | 0 hits / 5 terms / 174 files |
| Whitespace | `git diff --check` | 0 | clean |
| Frozen surfaces | `git diff HEAD -- backend/app/main.py backend/app/operator_main.py backend/app/interfaces/operator contracts backend/alembic/versions/0029_provider_budget_reset.py` | 0 | empty |

The 244 skips are the DB-gated suites (`TEST_DATABASE_URL*` unset). The new
DB tests and the rewritten SQL probe were **not executed** in this pass; they
run in the DB gate once the M4-A database is released.

### Frozen items confirmed

- `0029_provider_budget_reset.py` is unchanged (`git diff HEAD` empty);
  `revision = "0029"`, `down_revision = "0026"` unchanged.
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
