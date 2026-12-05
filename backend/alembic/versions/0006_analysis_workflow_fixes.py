"""Review fixes for the analysis workflow: mutable digest, audit hardening.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A hypothesis can return to an earlier content (A -> B -> A); revision_no
    # remains the CAS guard, so the digest is not unique. IF EXISTS keeps the
    # upgrade idempotent after a downgrade that intentionally does not restore it.
    op.execute(
        "ALTER TABLE analysis.hypothesis_revisions "
        "DROP CONSTRAINT IF EXISTS uq_hypothesis_revisions_digest"
    )
    op.execute(
        "CREATE INDEX ix_audit_events_analysis "
        "ON governance.audit_events ((payload ->> 'analysis_id'))"
    )
    op.execute(
        "CREATE TRIGGER trg_governance_audit_events_immutable "
        "BEFORE UPDATE OR DELETE ON governance.audit_events "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )
    # A revision may only be inserted for a hypothesis of the same tenant.
    op.execute("DROP POLICY IF EXISTS hypothesis_revisions_insert ON analysis.hypothesis_revisions")
    op.execute(
        """
        CREATE POLICY hypothesis_revisions_insert ON analysis.hypothesis_revisions
        FOR INSERT WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM analysis.hypotheses h
            WHERE h.id = hypothesis_id AND h.customer_id = customer_id
          )
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS hypothesis_revisions_insert ON analysis.hypothesis_revisions")
    op.execute(
        "CREATE POLICY hypothesis_revisions_insert ON analysis.hypothesis_revisions "
        "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_governance_audit_events_immutable "
        "ON governance.audit_events"
    )
    op.execute("DROP INDEX IF EXISTS governance.ix_audit_events_analysis")
    # Forward-only for the digest uniqueness: A -> B -> A is legitimate history,
    # so the old constraint cannot be recreated without destroying revisions.
