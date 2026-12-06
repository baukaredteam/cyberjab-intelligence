"""Authorized match/report helper functions for relevance v2 (M2-05 fix).

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-06

0016 originally created these functions inline. Databases already stamped at
0016 therefore never received them after 0016 was edited. 0017 adds them with
an ordinary upgrade step so both a fresh base -> head run and a 0016 -> head
run converge on the same schema.
"""

from __future__ import annotations

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Denial audit needs the tenant of a row RLS hides from the caller. The
    # function exposes only the customer id, never match content.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION relevance.match_tenant(match_id uuid)
        RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = relevance, pg_catalog
        AS $$
          SELECT customer_id FROM relevance.matches WHERE id = match_id
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION relevance.match_tenant(uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION relevance.match_tenant(uuid) TO cyberjab_app"
    )

    # Latest report revision for a report the caller already has a match for.
    # This is what an explicit reassessment evaluates, not the revision pinned
    # to the previous match revision.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION intelligence.authorized_latest_report(
          report_id uuid
        )
        RETURNS TABLE (
          report_id uuid,
          report_revision_id uuid,
          revision_no integer,
          title text,
          summary text,
          affected_platforms text[],
          applicability text,
          sectors text[],
          geography text[],
          content_digest text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, pg_catalog
        AS $$
          SELECT rr.report_id, rr.id, rr.revision_no, rr.title, rr.summary,
                 rr.affected_platforms::text[], rr.applicability::text,
                 rr.sectors::text[], rr.geography::text[],
                 rr.content_digest::text
          FROM intelligence.report_revisions rr
          WHERE rr.report_id = $1
            AND EXISTS (
              SELECT 1 FROM relevance.matches m
              WHERE m.report_id = rr.report_id
                AND m.customer_id = ANY (app.current_customer_ids())
            )
          ORDER BY rr.revision_no DESC
          LIMIT 1
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION intelligence.authorized_latest_report(uuid) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION intelligence.authorized_latest_report(uuid) "
        "TO cyberjab_app"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS intelligence.authorized_latest_report(uuid)")
    op.execute("DROP FUNCTION IF EXISTS relevance.match_tenant(uuid)")
