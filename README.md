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

M1 is a demo-grade vertical slice on synthetic data. No real customer data, provider integrations or external AI calls.
