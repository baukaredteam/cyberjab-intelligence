"""Matches, immutable match revisions, reasons and the authorized report feed.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "matches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_matches_customer_organization"
            ),
            nullable=False,
        ),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("intelligence.reports.id", name="fk_matches_report"),
            nullable=False,
        ),
        sa.Column("current_revision_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.UniqueConstraint("customer_id", "report_id", name="uq_matches_customer_report"),
        schema="relevance",
    )
    op.create_table(
        "match_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "match_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("relevance.matches.id", name="fk_match_revisions_match"),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_match_revisions_customer"
            ),
            nullable=False,
        ),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("intelligence.reports.id", name="fk_match_revisions_report"),
            nullable=False,
        ),
        sa.Column(
            "report_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "intelligence.report_revisions.id",
                name="fk_match_revisions_report_revision",
            ),
            nullable=False,
        ),
        sa.Column(
            "profile_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.profile_revisions.id",
                name="fk_match_revisions_profile_revision",
            ),
            nullable=False,
        ),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("rule_version", sa.String(50), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column("factors", postgresql.JSONB, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(20), nullable=False, server_default="system"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "outcome IN ('MATCH','NO_MATCH','UNKNOWN')",
            name="ck_match_revisions_outcome",
        ),
        sa.UniqueConstraint("match_id", "revision_no", name="uq_match_revisions_no"),
        sa.UniqueConstraint(
            "match_id", "content_digest", name="uq_match_revisions_digest"
        ),
        schema="relevance",
    )
    op.execute(
        "ALTER TABLE relevance.matches ADD CONSTRAINT fk_matches_current_revision "
        "FOREIGN KEY (current_revision_id) REFERENCES relevance.match_revisions(id) "
        "DEFERRABLE INITIALLY DEFERRED"
    )
    op.create_table(
        "match_reasons",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "match_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "relevance.match_revisions.id", name="fk_match_reasons_revision"
            ),
            nullable=False,
        ),
        sa.Column("factor", sa.String(50), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("evidence_field", sa.String(100), nullable=False),
        sa.Column("evidence_value", sa.String(300), nullable=False),
        sa.Column("explanation", sa.Text, nullable=False),
        schema="relevance",
    )

    for table in ("relevance.match_revisions", "relevance.match_reasons"):
        op.execute(
            f"CREATE TRIGGER trg_{table.replace('.', '_')}_immutable "
            f"BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
        )

    for table in ("relevance.matches", "relevance.match_revisions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[1]}_scope ON {table} "
            "FOR SELECT USING (customer_id = ANY (app.current_customer_ids()))"
        )
        op.execute(
            f"CREATE POLICY {table.split('.')[1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(f"GRANT SELECT ON {table} TO cyberjab_app")

    op.execute("ALTER TABLE relevance.match_reasons ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE relevance.match_reasons FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY match_reasons_scope ON relevance.match_reasons FOR SELECT "
        "USING (EXISTS (SELECT 1 FROM relevance.match_revisions mr "
        "WHERE mr.id = match_revision_id "
        "AND mr.customer_id = ANY (app.current_customer_ids())))"
    )
    op.execute(
        "CREATE POLICY match_reasons_migrator ON relevance.match_reasons "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    op.execute("GRANT SELECT ON relevance.match_reasons TO cyberjab_app")

    # The only path to shared report content: a definer function that filters by
    # the caller's transaction-local scope. PUBLIC cannot execute it.
    op.execute(
        """
        CREATE FUNCTION intelligence.authorized_report_feed()
        RETURNS TABLE (
          customer_id uuid,
          report_id uuid,
          report_revision_id uuid,
          title text,
          summary text,
          affected_platforms text[],
          applicability text,
          outcome text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, pg_catalog
        AS $$
          SELECT m.customer_id, rr.report_id, rr.id, rr.title, rr.summary,
                 rr.affected_platforms::text[], rr.applicability::text, mr.outcome::text
          FROM relevance.matches m
          JOIN relevance.match_revisions mr ON mr.id = m.current_revision_id
          JOIN intelligence.report_revisions rr ON rr.id = mr.report_revision_id
          WHERE m.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION intelligence.authorized_report_feed() FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION intelligence.authorized_report_feed() TO cyberjab_app"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS intelligence.authorized_report_feed()")
    op.execute("DROP TABLE relevance.match_reasons")
    op.execute(
        "ALTER TABLE relevance.matches "
        "DROP CONSTRAINT IF EXISTS fk_matches_current_revision"
    )
    op.execute("DROP TABLE relevance.match_revisions")
    op.execute("DROP TABLE relevance.matches")
