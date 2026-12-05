"""Tenant-tied insert policies for the analysis workflow.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # In 0006 the unqualified `customer_id` inside the subquery resolved to the
    # hypothesis column, making the check a tautology. Qualify every outer
    # reference and tie each child row to its parent's tenant.
    op.execute(
        "DROP POLICY IF EXISTS hypothesis_revisions_insert ON analysis.hypothesis_revisions"
    )
    op.execute(
        """
        CREATE POLICY hypothesis_revisions_insert ON analysis.hypothesis_revisions
        FOR INSERT WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM analysis.hypotheses h
            WHERE h.id = hypothesis_id
              AND h.customer_id = hypothesis_revisions.customer_id
          )
        )
        """
    )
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
        )
        """
    )
    op.execute("DROP POLICY IF EXISTS hypotheses_insert ON analysis.hypotheses")
    op.execute(
        """
        CREATE POLICY hypotheses_insert ON analysis.hypotheses
        FOR INSERT WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM analysis.analyses a
            WHERE a.id = analysis_id AND a.customer_id = hypotheses.customer_id
          )
        )
        """
    )
    op.execute("DROP POLICY IF EXISTS review_decisions_insert ON review.review_decisions")
    op.execute(
        """
        CREATE POLICY review_decisions_insert ON review.review_decisions
        FOR INSERT WITH CHECK (
          EXISTS (
            SELECT 1 FROM analysis.hypotheses h
            JOIN analysis.hypothesis_revisions r ON r.hypothesis_id = h.id
            WHERE h.id = hypothesis_id
              AND r.id = hypothesis_revision_id
              AND h.customer_id = ANY (app.current_customer_ids())
          )
        )
        """
    )


def downgrade() -> None:
    # Forward-only: the tenant tie is a security fix and is not reverted.
    pass
