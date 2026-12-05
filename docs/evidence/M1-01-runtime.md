# M1-01 Runtime Evidence

- Date: 2026-12-05 (revision 3)
- Code SHA: `3ec3702e55d127cafc9f0532afe3281c15f6a8ce` (branch `m1`); this evidence file is the docs-only commit that follows it.
- Environment: Windows Server 2022, PostgreSQL 18.4 native service, psql 18.4, pnpm 12.26.0, Node 22.23.1, Python 3.11.9, uv 0.11.26
- Credentials: owner-provisioned pgpass entries; password values were never read, printed or stored by the agent.

## Provisioning result

| Check | Result |
|---|---|
| `cyberjab_app` connects to `cyberjab_dev` / `cyberjab_test` | PASS (`current_user = cyberjab_app`) |
| `cyberjab_migrator` connects to `cyberjab_dev` / `cyberjab_test` | PASS |
| Databases | `cyberjab_dev`, `cyberjab_test`, owned by `cyberjab_migrator` |
| Runtime role flags | `rolsuper = f`, `rolbypassrls = f`, `rolcreatedb = f`, `rolcreaterole = f` |
| Runtime role owns tables | 0 |
| Schema ownership | `cyberjab_migrator` owns all 9 schemas |
| Runtime role on 9 schemas | `USAGE = t`, `CREATE = f` |
| `alembic_version` readable/writable by app role | `f` / `f` |

## Migration gate

| Database | Step | Exit code / result |
|---|---|---|
| `cyberjab_dev` | `alembic upgrade head` → `downgrade base` → `upgrade head` | 0 / 0 / 0, `current` = `0001 (head)` |
| `cyberjab_test` | `downgrade base` → `upgrade head` | 0 / 0, `public.alembic_version` = `0001` |

## Test suites at `4d527d46`

| Suite | Result |
|---|---|
| `ruff check .` | PASS |
| `mypy app` (strict) | PASS, 10 files |
| `lint-imports` (layers + forbidden contracts) | 2 kept, 0 broken |
| `pytest` without DB | 24 passed, 5 skipped (DB tests need DSNs) |
| `pytest` in the CI-like environment (ambient `DATABASE_URL` set) | **31 passed** |
| `eslint .` | PASS |
| `vitest run` | 1 passed |
| `tsc --noEmit && vite build` | PASS |
| `pnpm generate:api` | regenerated and committed |
| `uv pip check` | all installed packages compatible |

## Defects found by runtime checks and fixed

1. **Schema grants lost after downgrade.** `DROP SCHEMA` removes grants and the migration did not re-issue them, leaving `cyberjab_app` with no `USAGE`. Migration `0001` now re-grants `USAGE`, default `SELECT` on tables and `USAGE, SELECT` on sequences. Re-verified on both databases.
2. **Alembic migration silently rolled back.** The migration-role check ran on the same connection as the migration, starting an implicit transaction; Alembic then treated the transaction as externally managed and never committed, so `alembic_version` disappeared on connection close (the schemas had come from provisioning). The role check now uses a separate short-lived connection and rolls it back. Re-verified: `alembic_version = 0001` exists and the DB privilege test exercises it.

## Independent review fixes (Reviewer FAIL, 2 × P1)

| ID | Fix |
|---|---|
| SEC-1 (CI) | CI provisions `cyberjab_migrator`/`cyberjab_app` through the shared `db/ci-bootstrap.sql`, migrates under the migrator DSN, removes the duplicated `--directory` path, adds contract drift check, import-linter, `uv pip check`, pip-audit and pnpm audit |
| SEC-2 (`register-pgpass.ps1`) | Keeps every non-CyberJab line (including `127.0.0.1` entries), writes UTF-8 without BOM and restricts the file ACL to the current user. Verified with a synthetic file: 2 foreign lines kept, CyberJab line replaced, first bytes `35,32,99` (no BOM) |
| CR-1/CR-2 | Correlation ID stored on the ASGI scope, returned on 500 with its header, and injected into logs by a logging filter |
| CR-3 | 404/405/422/500 all use the `ErrorEnvelope`; the envelope is in the frozen contract |
| CR-4 | `alembic/env.py` refuses to run unless `session_user = cyberjab_migrator`, not superuser, no BYPASSRLS |
| CR-5 | Production requires `DATABASE_URL`; `/health` is liveness, `/ready` checks the database; startup verifies the runtime role |
| CR-6 | Removed the unused call to a not-yet-existing `/api/analyst/v1` base; endpoints arrive in M1-02 |
| CR-7 | CI regenerates the TS client and fails on drift |
| CR-8 | `import-linter` layers and a forbidden contract, enforced in CI |
| CR-9 | DB privilege tests: role flags, ownership, schema privileges, `alembic_version`, default ACL write bits, forced RLS on private tables |
| CR-10 | `session_scope` is a `@contextmanager` |
| SEC-4 | Function default privileges revoked from PUBLIC in the `app` schema |
| SEC-5 | CI test asserts `relrowsecurity` and `relforcerowsecurity` on every private table |
| SEC-6/7/8/9 | No env in `/health`, OpenAPI disabled in production, `X-Request-ID` validated and never duplicated, `log_level` typed, `AppError.detail` logged only |

## Third review pass (Reviewer FAIL v2)

| ID | Fix |
|---|---|
| P1 tests in CI env | `build_settings()` explicitly passes `database_url=None`/`database_url_migrator=None`; `_settings()` deletes `DATABASE_URL`. Reproduced the exact CI env: **31 passed** |
| P2-1 | `/ready` 200/503 both return the `ReadyStatus` model declared in the contract |
| P2-2 | Middleware replaces `X-Request-ID` instead of appending; test asserts a single value |
| P2-3 | The 500 log carries the correlation ID; test asserts `record.correlation_id` |
| P2-4 | `exc.headers` are forwarded (405 keeps `Allow`, future 401 keeps `WWW-Authenticate`) |
| P2-5 | Shared `db/ci-bootstrap.sql` used by CI instead of inline role SQL |

## Not verified

- GitHub Actions was not executed: the bot has no GitHub access and the repository does not exist yet. The workflow was reviewed statically and the commands were reproduced locally.
- Playwright E2E: planned for M1-07.
- Real uvicorn behind a reverse proxy (h11 already rejects CR/LF in headers).
