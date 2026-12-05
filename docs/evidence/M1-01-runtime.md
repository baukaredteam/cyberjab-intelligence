# M1-01 Runtime Evidence (R-12 / ARCH-18 closure)

- Date: 2026-12-05
- Commit: `4fa822fd10bdd0bf181ce4ffe26ffc1bf523ceaa` (branch `m1`)
- Environment: Windows Server 2022, PostgreSQL 18.4 native service, psql 18.4
- Credential: owner-provisioned pgpass entries (values never shown or stored by the agent)

## Provisioning result

| Check | Result |
|---|---|
| `cyberjab_app` connects to `cyberjab_dev` | PASS (`current_user = cyberjab_app`) |
| `cyberjab_migrator` connects to `cyberjab_dev` | PASS (`current_user = cyberjab_migrator`) |
| Databases | `cyberjab_dev`, `cyberjab_test` owned by `cyberjab_migrator` |
| Runtime role flags | `rolsuper = f`, `rolbypassrls = f` |
| Schema ownership | `cyberjab_migrator` owns all 9 schemas |

## Migration gate (run as `cyberjab_migrator`)

| Step | Exit code |
|---|---|
| `alembic upgrade head` | 0 |
| `alembic downgrade base` | 0 |
| `alembic upgrade head` (again) | 0 |
| `alembic current` | `0001 (head)` |

## Defect found and fixed

After the first `downgrade base`/`upgrade head` cycle, `cyberjab_app` had `USAGE = f` on all schemas: `DROP SCHEMA` removed the grants and the migration did not re-issue them. Migration `0001` now re-grants `USAGE`, default `SELECT` on tables and `USAGE, SELECT` on sequences after creating each schema. Re-verified: `USAGE = t` on all 9 schemas for `cyberjab_app`, and `CREATE = f` everywhere.

## Acceptance status

| Criterion | Result |
|---|---|
| AC-14 role checks (runtime role not superuser, no BYPASSRLS) | PASS |
| Migration up/down on a clean DB | PASS |
| Real query as `cyberjab_app` | PASS (schema/privilege queries); domain-table query arrives with M1-02 |
| R-12 | **CLOSED** with this evidence |
| ARCH-18 | **Partially closed**: default privileges are read-only; per-table write grants and `has_table_privilege` assertions are enforced from M1-02 migrations (AC-22/AC-23) |
