# M3-01 T5 — Final Runtime Verification & Release Gate

- Ticket: M3-01 (T5 — final release gate and evidence)
- Verified commit (head): `6af76456bd0df854687df99a3acd5e00b2ec2ad6` (`m3`)
- Base commit: `dcc826a8424eee9a536e3a90a419dc55ad8e5021` (`main`)
- Range: `dcc826a..6af7645` — 14 commits, 75 files, +11094 / −14
- Date: 2026-12-07, America/Los_Angeles (UTC-08:00)
- Environment: Windows Server 2022, PostgreSQL 18.4 native, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Python `3.11.9`, Chromium (Chrome channel)
- Database: disposable `cyberjab_test`; roles `cyberjab_migrator` (owner) and `cyberjab_app` (runtime); rebuilt from reset → `downgrade base` → `upgrade 0025` → seed → fixtures → relevance
- Working tree at verification time: **clean** at `6af7645`; `main` = `dcc826a` was not moved
- **Verdict: GO for the M3-01 release gate.** P0/P1/P2 = 0. One documented conditional waiver (P3-1) applies only if a target database may contain legacy/synthetic FAILED rows; see Waivers. Merge to `main` is a separate owner decision.

## What was verified

The full backend suite, frontend unit suite, Playwright E2E, static checks, the frozen analyst/operator contracts, the 0018–0025 SQL probes, the outbox/budget/retry/drain operator paths, and the absence of operator leakage into the analyst surface. No new feature code was added; only this evidence file and the pre-existing verification tooling are in scope.

## Commands and exit codes

| # | Command | Exit | Result |
|---|---|---|---|
| 1 | `.\scripts\test.ps1 -DbTests -E2E` (Windows PowerShell 5.1, no redirection) | 0 | **281 pytest passed**, **43 vitest passed**, **2 Playwright passed**; DB rebuilt before pytest and again before Playwright; `alembic current = 0025 (head)` |
| 2 | `uv run ruff check .` | 0 | All checks passed |
| 3 | `uv run mypy app` | 0 | Success: no issues in 80 source files |
| 4 | `uv run lint-imports` | 0 | 2 contracts kept, 0 broken |
| 5 | SQL probes 0018–0025 (CI role split: seeds/cleanup migrator, probes `cyberjab_app`) | 0 × 8 | `0018=0, 0019=0, 0020=0, 0021=0, 0022=0, 0023=0, 0024=0, 0025=0`; 0025 `ALL 0025 BUDGET-GRANT CHECKS PASSED` |
| 6 | `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | 0 / 0 | Analyst contract and `generated.ts` in sync |
| 7 | `uv run --directory backend python export_operator_openapi.py` + `git diff --exit-code -- contracts/operator/openapi.json` | 0 / 0 | Operator snapshot in sync |
| 8 | `node scripts/denylist-scan.mjs --require-all …` | 0 | **0 hits**, 5 terms, 233 text files; targets include both `contracts/analyst/openapi.json` and `contracts/operator/openapi.json` |
| 9 | `node scripts/m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0025`) | 0 | reset → `downgrade base` → `upgrade 0025` → seed → fixtures → relevance; `alembic current = 0025 (head)` |
| 10 | `git diff dcc826a..6af7645 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend/app/main.py` | — | **empty** |
| 11 | Absence-of-leak live probe (operator ingest + analyst API) | 0 | See below; no operator surface or data in the analyst API/UI |

The literal ticket gate `.\scripts\test.ps1 -DbTests -E2E` exits 0 on the merged `m3`.

## Full database round-trip

`node scripts/m3-e2e-prepare.mjs` with `EXPECTED_HEAD=0025` (exit 0) performs, on the disposable database:

1. reset application data (keep `alembic_version`);
2. `alembic downgrade base` — `0025 → 0024 → 0023 → 0022 → … → 0001` with the explicit owner waivers (`app.allow_security_regression`, `app.allow_pending_job_drop`, `app.allow_budget_history_drop`);
3. `alembic upgrade 0025` — `0001 → … → 0024 → 0025`;
4. seed, fixture import, relevance recompute;
5. `alembic current` = `0025 (head)`.

The same round-trip ran twice inside the gate (before pytest and before Playwright) with exit 0. The round-trip transcript is in the verification artifact `roundtrip.log`; the gate result itself is recorded in the summary `M3-01-P2-evidence/full-gate.log` (there is no single full gate transcript).

## Absence-of-leak

### Contracts and analyst surface

- `git diff dcc826a..6af7645 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend/app/main.py` → **empty**.
- The whole analyst surface is unchanged from `dcc826a`: `git diff --name-only dcc826a..6af7645 -- contracts/analyst apps/analyst-web backend/app/main.py` → **empty**.
- The analyst OpenAPI contains only `/api/analyst/v1/...` paths plus `/health` and `/ready`; no `retry`, `budget`, `adapter-calls`, `adapter_calls`, `ingestions`, `invoke_count`, `used_units`, `limit_units`, or `mock-intake` terms.
- No operator-only term appears in the analyst UI source or built `dist`.
- Operator surface is isolated: `POST /api/operator/v1/ingestions`, `GET /{job_id}`, `POST /{job_id}/retry`, `POST /ingestions/drain`, `GET /jobs`, `GET /budget`, `GET /adapter-calls` exist only in `contracts/operator/openapi.json` and the separate `create_operator_app()` factory, never mounted by `create_app()`.

### Live probe after one operator ingestion

One real operator ingestion (`POST /api/operator/v1/ingestions` with `R1` → 202 `SUCCEEDED`) was performed against the clean test database.

| Counter | Before | After operator ingest |
|---|---|---|
| `operations.adapter_calls` (rows) | 0 | 1 |
| `adapter_calls.invoke_count` (sum) | 0 | 1 |
| `intelligence.report_revisions` (count) | 2 | 3 |
| `intelligence.reports` (count) | 2 | 3 |

With the operator revision present:

| Analyst check | Result |
|---|---|
| `GET /api/analyst/v1/intelligence?customer_id=<Meridian>` as `analyst@cyberjab.local` | 200; 1 MATCH item; response contains **no** `mock-intake`, **no** operator term |
| Same feed as `limited@cyberjab.local` (Northwind) | 200; 1 synthetic MATCH item on `synthetic-advisory-corpus/R1` (baseline fixture); no operator data, 0 matches on `mock-intake` |
| `GET /api/analyst/v1/intelligence/<operator report id>?customer_id=<Meridian>` as analyst | **404 NOT_FOUND** |
| Same detail as limited | **404 NOT_FOUND** |

The operator report exists in `intelligence.reports`/`report_revisions` (it is the budget/commit ledger’s source of truth), but it has no customer match and is not visible through the analyst authorized feed or detail route. The analyst feed is non-empty (1 MATCH item), so the negative check is not vacuous. After the round-trip reset the counters return to `adapter_calls=0`, `invoke_count=0`, `report_revisions=2`.

## Operator paths on the merged tree

The M3-01 operator API remains a separate application:

- `create_operator_app()` refuses `APP_ENV=production` (validator and factory) and is fail-closed when `ENABLE_OPERATOR_API` is false.
- `POST /ingestions` returns 202; `GET /ingestions/{job_id}` returns 200/404; `POST /ingestions/{job_id}/retry` returns 202 or 409/403/404; `POST /ingestions/drain` is dev/test-only and forbidden in production; `GET /jobs`, `/budget`, `/adapter-calls` are bounded read surfaces.
- `operations` schema: RLS with `app.operator()`, append-only ledger (no UPDATE/DELETE for the runtime role), budget reservation before the paid fetch, per-attempt REVERSAL, explicit retry, synchronous drain/reconciliation without a provider call, and idempotent post-race recovery.

## Waivers (exact formulations)

These are the documented limitations carried into M3-01. They are not new feature work in T5.

1. **T3 P2-2 — duplicate-request polling.** A duplicate POST that arrives while the winner is between TX0 and TX2 waits on durable state for up to ~5 s (`WAIT_ATTEMPTS = 200`, 25 ms). It never calls the provider. The bounded polling window is unchanged and is waived for M3-01; an async/poll-only API is the planned replacement.
2. **T3 P2-7 — shared runtime role.** `cyberjab_app` still owns both the analyst and operator runtime grants; the `app.operator()` GUC remains the only barrier. A separate `cyberjab_operator` role and DSN is an owner-level decision and is waived for M3-01.
3. **P3-1 — legacy FAILED call with the real digest.** A retry of a synthetic/legacy `FAILED` job whose old `FAILED` adapter call already holds the real digest collides on the unique `(adapter_key, dedupe_key)` constraint: the retry returns 202 `NEEDS_RECONCILIATION/AMBIGUOUS_RESULT`, leaves a new `RESERVED` call and two reservations, and creates no revision. Normal API flows cannot produce this state: FAILED calls are created before TX1 with provisional digests, while a call with the real digest belongs to `NEEDS_RECONCILIATION` and is not retryable. **Reviewer condition:** if the target database may contain legacy/synthetic rows, this is a blocker until the targeted fix (restore the old-call `failed:<id>` namespacing or make the TX1 digest update conflict-safe) or until a data audit proves none exist. With the production operator API forbidden by design and a disposable test database, it does not block the M3-01 release gate.
4. **Budget lifetime.** The budget is abstract units on a non-resetting account; `period_start`/`period_end` are display metadata. There is no monthly reset job in M3-01.
5. **`processed` up to 3× `limit`.** `drain_once` can process up to three pages of `limit` (PENDING events, stale jobs, reconciliation candidates). This is documented dev-drain semantics, not a batch budget.
6. **Dead-ends.** A `NEEDS_RECONCILIATION` job with no outbox payload is not guessed at and stays for a human; a job with `INVALID_PAYLOAD` is excluded from drain candidates and is not retryable (retry accepts only `FAILED`), so it requires manual resolution.
7. **Production operator API.** It is forbidden by design: `ENABLE_OPERATOR_API` is rejected in `APP_ENV=production` by both the settings validator and `create_operator_app()`. The real provider, its price/429/5xx behaviour, and a production preflight are outside M3-01 and were not verified here.
8. **Remote CI.** GitHub Actions was not executed from this host; the YAML and the same local commands were validated. `pip-audit` / `pnpm audit` were not run.
9. **Retry audit timing.** The `OPERATOR_INGESTION_RETRY` audit row is written with `outcome=QUEUED` before the adapter fetch and finalized afterwards; a mid-flight read can therefore show the attempt as queued rather than its terminal outcome. The durable job state remains authoritative.

## Verdict

**GO for the M3-01 release gate** on `6af7645`: 281 pytest / 43 vitest / 2 Playwright, all static checks, SQL probes 0018–0025, contract snapshots, denylist, and the downgrade/upgrade round-trip are green; the analyst surface is byte-identical from `dcc826a` and no operator detail leaks.

**Conditional note:** if the target database for a later production rollout may contain legacy/synthetic FAILED adapter calls with the real digest, P3-1 is a blocker until the targeted fix or a data audit. Merge to `main` is the owner’s decision, not part of this gate.

## Evidence artifacts

- Full gate and prepare logs (verification folder): `roundtrip.log`.
- Denylist report: 0 hits / 5 terms / 233 files, with both `contracts/analyst/openapi.json` and `contracts/operator/openapi.json` in the `--require-all` targets.
- Absence-of-leak probe: `leak_check.py` and its JSON output (operator 202 SUCCEEDED; counters 0/0/2 → 1/1/3; analyst feed non-empty, no operator term; operator detail 404).
