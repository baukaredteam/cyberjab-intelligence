"""Profile and report revisions with immutability triggers and RLS.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

IMMUTABLE_TABLES = (
    "customers.profile_revisions",
    "intelligence.report_revisions",
    "intelligence.source_refs",
)


def upgrade() -> None:
    op.create_table(
        "profile_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_profile_revisions_customer"
            ),
            nullable=False,
        ),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("content", postgresql.JSONB, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("customer_id", "revision_no", name="uq_profile_revisions_no"),
        sa.UniqueConstraint(
            "customer_id", "content_digest", name="uq_profile_revisions_digest"
        ),
        schema="customers",
    )
    op.create_table(
        "reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_key", sa.String(300), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema="intelligence",
    )
    op.create_table(
        "report_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "intelligence.reports.id", name="fk_report_revisions_report"
            ),
            nullable=False,
        ),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column(
            "affected_platforms", postgresql.ARRAY(sa.String(100)), nullable=False
        ),
        sa.Column("applicability", sa.String(20), nullable=False),
        sa.Column("sectors", postgresql.ARRAY(sa.String(100)), nullable=False),
        sa.Column("geography", postgresql.ARRAY(sa.String(100)), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("report_id", "revision_no", name="uq_report_revisions_no"),
        sa.UniqueConstraint(
            "report_id", "content_digest", name="uq_report_revisions_digest"
        ),
        sa.CheckConstraint(
            "applicability IN ('partial','exhaustive')",
            name="ck_report_revisions_applicability",
        ),
        schema="intelligence",
    )
    op.create_table(
        "source_refs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "report_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "intelligence.report_revisions.id", name="fk_source_refs_revision"
            ),
            nullable=False,
        ),
        sa.Column("source_kind", sa.String(50), nullable=False),
        sa.Column("source_key", sa.String(300), nullable=False),
        sa.UniqueConstraint(
            "report_revision_id", "source_key", name="uq_source_refs_key"
        ),
        schema="intelligence",
    )

    # Immutability is enforced in the database for every role, including the owner.
    op.execute(
        """
        CREATE FUNCTION app.forbid_mutation() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
          RAISE EXCEPTION 'table % is append-only (% rejected)', TG_TABLE_NAME, TG_OP
            USING ERRCODE = 'insufficient_privilege';
        END
        $$
        """
    )
    for table in IMMUTABLE_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{table.replace('.', '_')}_immutable "
            f"BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
        )

    # Profile revisions are customer-private.
    op.execute("ALTER TABLE customers.profile_revisions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customers.profile_revisions FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY profile_revisions_scope ON customers.profile_revisions "
        "FOR SELECT USING (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY profile_revisions_migrator ON customers.profile_revisions "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    op.execute("GRANT SELECT ON customers.profile_revisions TO cyberjab_app")

    # Shared reports are not directly readable by the runtime role: access is
    # only through an authorized match context (added with M1-04).
    op.execute(
        "REVOKE ALL ON intelligence.reports, intelligence.report_revisions, "
        "intelligence.source_refs FROM cyberjab_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE intelligence.source_refs")
    op.execute("DROP TABLE intelligence.report_revisions")
    op.execute("DROP TABLE intelligence.reports")
    op.execute("DROP TABLE customers.profile_revisions")
    op.execute("DROP FUNCTION IF EXISTS app.forbid_mutation()")
