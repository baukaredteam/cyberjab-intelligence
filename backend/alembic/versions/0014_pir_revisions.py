"""PIR revisions: immutable append-only customer context (M2-03).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-06

The runtime role may append revisions and read them through tenant RLS; UPDATE
and DELETE are denied by grants and by the shared immutable trigger. The
content digest is unique per customer, so re-committing the same canonical
payload is a no-op rather than a duplicate revision.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

TABLE = "customers.pir_revisions"


def upgrade() -> None:
    op.create_table(
        "pir_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_pir_revisions_customer"
            ),
            nullable=False,
        ),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("content", postgresql.JSONB, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("schema_marker", sa.String(64), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_pir_revisions_creator"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("customer_id", "revision_no", name="uq_pir_revisions_no"),
        sa.UniqueConstraint(
            "customer_id", "content_digest", name="uq_pir_revisions_digest"
        ),
        schema="customers",
    )

    op.execute(
        f"CREATE TRIGGER trg_customers_pir_revisions_immutable "
        f"BEFORE UPDATE OR DELETE ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )

    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY pir_revisions_scope ON customers.pir_revisions "
        "FOR SELECT USING (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY pir_revisions_insert ON customers.pir_revisions "
        "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY pir_revisions_migrator ON customers.pir_revisions "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )

    op.execute("GRANT SELECT, INSERT ON customers.pir_revisions TO cyberjab_app")
    op.execute("GRANT ALL ON customers.pir_revisions TO cyberjab_migrator")


def downgrade() -> None:
    op.execute("REVOKE ALL ON customers.pir_revisions FROM cyberjab_app")
    op.drop_table("pir_revisions", schema="customers")
