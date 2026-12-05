"""Initial domain schemas and least-privilege grants.

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMAS = (
    "identity",
    "customers",
    "intelligence",
    "relevance",
    "analysis",
    "review",
    "products",
    "governance",
    "app",
)


def upgrade() -> None:
    for schema in SCHEMAS:
        op.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        op.execute(f'GRANT USAGE ON SCHEMA "{schema}" TO cyberjab_app')
        op.execute(
            f'ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA "{schema}" '
            "GRANT SELECT ON TABLES TO cyberjab_app"
        )
        op.execute(
            f'ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA "{schema}" '
            "GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app"
        )
        op.execute(
            f'ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA "{schema}" '
            "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
        )
    op.execute("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA app FROM PUBLIC")


def downgrade() -> None:
    for schema in reversed(SCHEMAS):
        op.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
