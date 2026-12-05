# CyberJab Intelligence Center

Internal AI-assisted CTI platform for MSSP analysts.

- `backend/` - FastAPI + SQLAlchemy + Alembic (Python 3.11, uv)
- `apps/analyst-web/` - React + TypeScript + Vite (pnpm)
- `contracts/analyst/` - frozen OpenAPI 3.1 snapshot and generated TypeScript types
- `db/` - development/test databases and unprivileged roles
- `scripts/` - PowerShell setup, provisioning, start/stop and test entry points

## Local development (Windows)

```powershell
.\scripts\setup-env.ps1          # read-only environment check
.\scripts\db-provision.ps1       # once, as PostgreSQL admin (interactive passwords)
uv sync --directory backend
pnpm install
.\scripts\dev-start.ps1
```

The application connects as `cyberjab_app` (no superuser, no `BYPASSRLS`); migrations run as `cyberjab_migrator`. See `db/README.md`.

## Required environment

| Variable | Values | Notes |
|---|---|---|
| `APP_ENV` | `development`, `test`, `production` | Required; no default |
| `AUTH_MODE` | `mock`, `oidc` | Required; `mock` is refused in production |
| `DATABASE_URL` | `postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_dev` | Required in production; runtime role |
| `DATABASE_URL_MIGRATOR` | `postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_dev` | Required for Alembic |
| `ENABLE_DEV_IDENTITY` | `0`/`1` | Only allowed with `APP_ENV=development` |
| `SESSION_SECRET` | ≥16 chars, non-default | Required in production |

Passwords are read from `%APPDATA%\postgresql\pgpass.conf` (see `scripts/register-pgpass.ps1`), never from the repository.

M1 is a demo-grade vertical slice on synthetic data. No real customer data, provider integrations or external AI calls.

## Database data order

After provisioning and migrations, synthetic data is prepared in this order (also used by CI and `scripts/test.ps1 -DbTests`):

```powershell
$env:DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_dev'
uv run --directory backend python scripts/seed.py              # identities and organizations
uv run --directory backend python scripts/import_fixtures.py   # profiles and reports as revisions
uv run --directory backend python scripts/recompute_relevance.py  # matches and prepared cards
```

All three are idempotent; re-running them creates no duplicates.
