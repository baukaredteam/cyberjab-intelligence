"""Identity, organizations, customer scope and RLS.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False, unique=True),
        sa.Column("sector", sa.String(100)),
        sa.Column("geo", postgresql.ARRAY(sa.String(100)), nullable=False),
        sa.Column("platforms", postgresql.ARRAY(sa.String(100)), nullable=False),
        sa.Column("siem", sa.String(100)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema="customers",
    )
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("is_synthetic", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema="identity",
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_users_email_lower ON identity.users (lower(email))"
    )
    op.create_table(
        "roles",
        sa.Column("name", sa.String(50), primary_key=True),
        schema="identity",
    )
    op.create_table(
        "user_roles",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "role_name",
            sa.String(50),
            sa.ForeignKey("identity.roles.name"),
            primary_key=True,
        ),
        schema="identity",
    )
    op.create_table(
        "customer_access",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("customers.organizations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("access_level", sa.String(20), nullable=False, server_default="read"),
        schema="identity",
    )
    op.execute(
        "INSERT INTO identity.roles (name) VALUES ('ANALYST'), ('REVIEWER'), ('SECURITY_ADMIN') "
        "ON CONFLICT (name) DO NOTHING"
    )

    # Scope helpers: transaction-local settings, NULL-safe, fixed search_path.
    op.execute(
        """
        CREATE FUNCTION app.current_user_id() RETURNS uuid
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app.current_customer_ids() RETURNS uuid[]
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$
          SELECT COALESCE(
            string_to_array(NULLIF(current_setting('app.customer_ids', true), ''), ',')::uuid[],
            '{}'::uuid[]
          )
        $$
        """
    )
    op.execute("GRANT EXECUTE ON FUNCTION app.current_user_id() TO cyberjab_app")
    op.execute("GRANT EXECUTE ON FUNCTION app.current_customer_ids() TO cyberjab_app")

    # RLS on customer-private data and the scope source.
    op.execute("ALTER TABLE customers.organizations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customers.organizations FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY organizations_scope ON customers.organizations "
        "FOR SELECT USING (id = ANY (app.current_customer_ids()))"
    )
    op.execute("ALTER TABLE identity.customer_access ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE identity.customer_access FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY customer_access_self ON identity.customer_access "
        "FOR SELECT USING (user_id = app.current_user_id())"
    )
    # The migrator is the trusted schema owner and the only role that seeds data.
    op.execute(
        "CREATE POLICY organizations_migrator ON customers.organizations "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY customer_access_migrator ON identity.customer_access "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )

    # Least privilege: read-only runtime access; no write grants in M1-02.
    op.execute(
        "GRANT SELECT ON customers.organizations, identity.users, identity.roles, "
        "identity.user_roles, identity.customer_access TO cyberjab_app"
    )


def downgrade() -> None:
    op.execute("REVOKE SELECT ON customers.organizations, identity.users, identity.roles, "
               "identity.user_roles, identity.customer_access FROM cyberjab_app")
    op.execute("DROP POLICY IF EXISTS customer_access_migrator ON identity.customer_access")
    op.execute("DROP POLICY IF EXISTS organizations_migrator ON customers.organizations")
    op.execute("DROP POLICY IF EXISTS customer_access_self ON identity.customer_access")
    op.execute("DROP POLICY IF EXISTS organizations_scope ON customers.organizations")
    op.execute("DROP FUNCTION IF EXISTS app.current_customer_ids()")
    op.execute("DROP FUNCTION IF EXISTS app.current_user_id()")
    op.drop_table("customer_access", schema="identity")
    op.drop_table("user_roles", schema="identity")
    op.drop_table("roles", schema="identity")
    op.execute("DROP INDEX IF EXISTS identity.ux_users_email_lower")
    op.drop_table("users", schema="identity")
    op.drop_table("organizations", schema="customers")
