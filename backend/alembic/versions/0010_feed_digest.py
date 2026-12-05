"""Expose the report revision digest through the authorized feed.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP FUNCTION intelligence.authorized_report_feed()")
    op.execute(
        """
        CREATE FUNCTION intelligence.authorized_report_feed()
        RETURNS TABLE (
          customer_id uuid,
          report_id uuid,
          report_revision_id uuid,
          revision_no integer,
          title text,
          summary text,
          affected_platforms text[],
          applicability text,
          outcome text,
          content_digest text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, pg_catalog
        AS $$
          SELECT m.customer_id, rr.report_id, rr.id, rr.revision_no, rr.title,
                 rr.summary, rr.affected_platforms::text[], rr.applicability::text,
                 mr.outcome::text, rr.content_digest::text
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
    op.execute("DROP FUNCTION intelligence.authorized_report_feed()")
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
