"""Complete tenant ties for analyses and review decisions.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The profile revision must belong to the same customer as the analysis.
    op.execute("DROP POLICY IF EXISTS analyses_insert ON analysis.analyses")
    op.execute(
        """
        CREATE POLICY analyses_insert ON analysis.analyses
        FOR INSERT WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM relevance.match_revisions mr
            WHERE mr.id = match_revision_id
              AND mr.customer_id = analyses.customer_id
              AND mr.report_id = analyses.report_id
          )
          AND EXISTS (
            SELECT 1 FROM customers.profile_revisions pr
            WHERE pr.id = profile_revision_id
              AND pr.customer_id = analyses.customer_id
          )
        )
        """
    )
    # Qualify every outer column: unqualified names resolve inside the subquery.
    op.execute("DROP POLICY IF EXISTS review_decisions_insert ON review.review_decisions")
    op.execute(
        """
        CREATE POLICY review_decisions_insert ON review.review_decisions
        FOR INSERT WITH CHECK (
          EXISTS (
            SELECT 1 FROM analysis.hypotheses h
            JOIN analysis.hypothesis_revisions r ON r.hypothesis_id = h.id
            WHERE h.id = review_decisions.hypothesis_id
              AND r.id = review_decisions.hypothesis_revision_id
              AND r.customer_id = h.customer_id
              AND h.customer_id = ANY (app.current_customer_ids())
          )
        )
        """
    )


def downgrade() -> None:
    # Forward-only security tightening.
    pass
