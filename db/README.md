# Database setup (M1, native Windows PostgreSQL 18)

- Two new databases: `cyberjab_dev`, `cyberjab_test`.
- Two new roles: `cyberjab_migrator` (schema owner, migrations only), `cyberjab_app` (runtime; no superuser, no `BYPASSRLS`, owns nothing).
- Schemas: `identity`, `customers`, `intelligence`, `relevance`, `analysis`, `review`, `products`, `governance`, `app` (helper functions), `operations` (operator intake; created by migration 0023).
- The PostgreSQL administrator account is used **once** for provisioning. The application never connects as a superuser.
- Existing databases are not modified: the script only creates new roles/databases/schemas and grants privileges on them.

## Provision

Open a PowerShell terminal and run (interactive; psql will ask for the admin password, then for the two new role passwords):

```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -U postgres -v ON_ERROR_STOP=1 -f .\roles-and-databases.sql
```

Or use the wrapper: `..\scripts\db-provision.ps1`.

## Connection strings

Passwords are stored in `%APPDATA%\postgresql\pgpass.conf` (recommended) or supplied through `PGPASSWORD` for the session. They are never committed.

| Purpose | Environment variable | Value |
|---|---|---|
| Dev migrations | `DATABASE_URL_MIGRATOR` | `postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_dev` |
| Dev runtime | `DATABASE_URL` | `postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_dev` |
| Test migrations | `TEST_DATABASE_URL_MIGRATOR` | `postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test` |
| Test runtime | `TEST_DATABASE_URL` | `postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test` |

## Grant matrix (least privilege)

Provisioning grants the runtime role **SELECT only** on tables and `USAGE, SELECT` on sequences. Alembic migrations add write grants per table and are verified by AC-22/AC-23:

| Object | `cyberjab_app` |
|---|---|
| `identity.customer_access` | SELECT |
| `governance.audit_events` | SELECT, INSERT (no UPDATE/DELETE) |
| `review.review_decisions` | SELECT, INSERT |
| all `*_revisions`, `match_reasons`, `hypothesis_evidence` | SELECT, INSERT |
| mutable workflow tables (`analyses`, `hypotheses`, `products`, current `matches`) | SELECT, INSERT, UPDATE as required by the state machine |
| `operations.ingestion_jobs`, `operations.adapter_calls`, `operations.outbox_events` | SELECT, INSERT, UPDATE (no DELETE; RLS requires `app.operator()`) |
| `operations.budget_accounts` | SELECT, INSERT, UPDATE (counter only; no DELETE; RLS requires `app.operator()`) |
| `operations.budget_ledger_entries` | SELECT, INSERT (append-only; no UPDATE/DELETE; RLS requires `app.operator()`) |
| `operations.commit_report_revision(...)` | EXECUTE (SECURITY DEFINER; the only runtime write path into `intelligence.*`) |
| `alembic_version` | none |
| sequences | USAGE, SELECT |

`has_table_privilege('cyberjab_app', 'governance.audit_events', 'UPDATE')` must be false; a tamper attempt must be denied.

## Verification (after provisioning and migrations)

```powershell
$env:PGPASSWORD = '<cyberjab_app password from pgpass>'
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -U cyberjab_app -d cyberjab_dev -c "select current_user, current_database(), version();"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -U cyberjab_app -d cyberjab_dev -c "select count(*) from intelligence.reports;"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -U cyberjab_app -d cyberjab_dev -c "select has_table_privilege(current_user,'governance.audit_events','UPDATE');"
```

Expected: `current_user = cyberjab_app`, PostgreSQL 18.x, a real query succeeds, and the privilege check returns `f`. The same role check (`rolsuper = false`, `rolbypassrls = false`, no table ownership) runs automatically at backend startup when `DATABASE_URL` is set (`assert_unprivileged_runtime_role`), and `/ready` reports database reachability.

## Network exposure

The server currently listens on all interfaces (`0.0.0.0`/`::`). Recommendation: set `listen_addresses = 'localhost'` in `postgresql.conf` (owner-approved change, restart required) or restrict port 5432 by firewall. This packet does not change the running server configuration.

## pgvector

Not installed on this host and **not needed for M1**. At M6 an administrator installs the extension binaries and runs `CREATE EXTENSION vector;` in the target database after approval.
