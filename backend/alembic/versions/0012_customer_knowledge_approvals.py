"""Customer knowledge approvals and the CUSTOMER_STEWARD role.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-05

The table is append-only: one decision per exact immutable revision. The active
approval is derived by comparing the approval's revision with the current
revision of that entity; it is never stored as a mutable status column.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

ROLE = "CUSTOMER_STEWARD"
TABLE = "customers.revision_approvals"


def upgrade() -> None:
    op.create_table(
        "revision_approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_revision_approvals_customer"
            ),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(20), nullable=False),
        sa.Column("revision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column(
            "approver_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_revision_approvals_approver"),
            nullable=False,
        ),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column("correlation_id", sa.String(128), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "entity_type IN ('profile','pir','inventory')",
            name="ck_revision_approvals_entity_type",
        ),
        sa.CheckConstraint(
            "decision IN ('APPROVED','REJECTED')",
            name="ck_revision_approvals_decision",
        ),
        sa.UniqueConstraint(
            "customer_id",
            "entity_type",
            "revision_id",
            name="uq_revision_approvals_revision",
        ),
        schema="customers",
    )

    op.execute(
        f"INSERT INTO identity.roles (name) VALUES ('{ROLE}') ON CONFLICT (name) DO NOTHING"
    )

    # History is append-only for every role, including the schema owner.
    op.execute(
        f"CREATE TRIGGER trg_customers_revision_approvals_immutable "
        f"BEFORE UPDATE OR DELETE ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )

    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY revision_approvals_scope ON customers.revision_approvals "
        "FOR SELECT USING (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY revision_approvals_insert ON customers.revision_approvals "
        "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY revision_approvals_migrator ON customers.revision_approvals "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )

    op.execute(
        "GRANT SELECT, INSERT ON customers.revision_approvals TO cyberjab_app"
    )
    op.execute(
        "GRANT ALL ON customers.revision_approvals TO cyberjab_migrator"
    )
    op.execute(
        "CREATE INDEX ix_revision_approvals_entity "
        "ON customers.revision_approvals (customer_id, entity_type, revision_no)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS customers.ix_revision_approvals_entity")
    op.execute("REVOKE ALL ON customers.revision_approvals FROM cyberjab_app")
    op.drop_table("revision_approvals", schema="customers")
    op.execute(f"DELETE FROM identity.user_roles WHERE role_name = '{ROLE}'")
    op.execute(f"DELETE FROM identity.roles WHERE name = '{ROLE}'")
