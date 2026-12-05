# M1-02 Runtime Evidence

- Date: 2026-12-05
- Code SHA: see `git log` on branch `m1` (this file is committed with the slice and names the parent SHA in the slice report).
- Environment: Windows Server 2022, PostgreSQL 18.4, roles `cyberjab_migrator` (owner) and `cyberjab_app` (runtime).

## Delivered

- Migration `0002`: `customers.organizations`, `identity.users/roles/user_roles/customer_access`, scope helpers `app.current_user_id()` / `app.current_customer_ids()`, forced RLS with policies, read-only grants for the runtime role.
- Dev identity adapter (`X-Dev-User`, only when `ENABLE_DEV_IDENTITY=1` and `APP_ENV=development`); production has no adapter and returns 401.
- Per-request transaction that sets `app.user_id` then `app.customer_ids` with `set_config(..., true)`.
- `GET /api/analyst/v1/me` and `GET /api/analyst/v1/customers`.
- Idempotent synthetic seed (2 organizations, 3 identities) as the migrator role.

## Verified

| Check | Result |
|---|---|
| `alembic upgrade head` on `cyberjab_dev` and `cyberjab_test` | PASS |
| Seed twice (idempotent, including stale-row cleanup) | PASS, same rows |
| `ruff`, `mypy --strict`, `lint-imports` (2 kept, 0 broken) | PASS |
| `pytest` with real PostgreSQL | **47 passed** |
| `/me` analyst: 2 customers, role ANALYST | PASS |
| `/me` limited: 1 customer (Organization A only) | PASS |
| `/customers` analyst: 2 orgs; limited: 1 org | PASS |
| Unknown or missing identity | 401 |
| Dev header without dev identity enabled | 401, header ignored |
| Direct app-role query without scope: `organizations` | 0 rows (RLS deny) |
| Direct app-role query without scope: `customer_access` | 0 rows (RLS deny) |
| `customer_access` under `app.user_id`: limited 1 row, analyst 2 rows, 0 foreign rows | PASS |
| 100 alternating parallel requests | No scope crossover |
| Scope set then rollback | Next query sees 0 rows |
| App role writes to `customer_access` | Denied (no grant), insert raises |
| Forced RLS on `organizations` and `customer_access` | PASS |
| Frontend lint, vitest, tsc + vite build | PASS |

## Review findings (Reviewer FAIL on 819fd4e) and disposition

| ID | Sev | Finding | Disposition |
|---|---|---|---|
| P1-1 | P1 | `app.core.auth` imported `app.modules.identity.models`, breaking the layers contract; the earlier evidence wrongly claimed `lint-imports` PASS | **Fixed**: identity resolution moved to `app/modules/identity/scope.py`; `core.auth` keeps only `Identity`/`UnauthorizedError`. `lint-imports`: 2 kept, 0 broken |
| P2-1 | P2 | RLS reads scope from a GUC any SQL-capable role can set | **Residual risk, documented**: RLS is defense in depth, not the only boundary; service-layer checks and DTO allowlists remain mandatory. A `SECURITY DEFINER` scope resolver is the follow-up when more tables exist |
| P2-2 | P2 | No behavioral RLS test for `identity.customer_access` | **Fixed**: tests for 0 rows without GUC and exactly own rows (limited 1, analyst 2, 0 foreign) |
| P3 | P3 | `require_role` returned 400; duplicate not-found error; dev adapter relied on the config validator; seed left stale rows; no 401/500 in the contract | **Fixed**: 403 `ForbiddenError`, single `NotFoundError`, explicit `APP_ENV`/`AUTH_MODE` check, stale-row cleanup, declared error responses |
| P3 | P3 | Startup role check fails on network error; single-client "parallel" test; predictable seed UUIDs | Tracked: crash-loop policy, true concurrency test with multiple clients, synthetic-only UUIDs documented |

## Notes

- `identity.users`, `identity.roles`, `identity.user_roles` are workforce directory data, not customer data; the RLS test documents them as explicit exceptions. `customer_access` and `organizations` are RLS-protected.
- The OpenAPI snapshot was regenerated with the two new endpoints and their 401/500 error responses.
