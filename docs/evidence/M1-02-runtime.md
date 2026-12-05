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
| Seed twice (idempotent) | PASS, same rows |
| `ruff`, `mypy --strict`, `lint-imports` | PASS |
| `pytest` with real PostgreSQL | **44 passed** |
| `/me` analyst: 2 customers, role ANALYST | PASS |
| `/me` limited: 1 customer (Organization A only) | PASS |
| `/customers` analyst: 2 orgs; limited: 1 org | PASS |
| Unknown or missing identity | 401 |
| Dev header without dev identity enabled | 401, header ignored |
| Direct app-role query without scope | 0 rows (RLS deny) |
| 100 alternating parallel requests | No scope crossover |
| Scope set then rollback | Next query sees 0 rows |
| App role writes to `customer_access` | Denied (no grant), insert raises |
| Forced RLS on `organizations` and `customer_access` | PASS |
| Frontend lint, vitest, tsc + vite build | PASS |

## Notes

- `identity.users`, `identity.roles`, `identity.user_roles` are workforce directory data, not customer data; the RLS test documents them as explicit exceptions. `customer_access` and `organizations` are RLS-protected.
- The OpenAPI snapshot was regenerated with the two new endpoints.
