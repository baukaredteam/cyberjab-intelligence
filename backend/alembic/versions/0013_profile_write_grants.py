"""Profile revision write grant and history indexes (M2-02).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-06

The runtime role may append profile revisions (never update or delete them;
the immutable trigger and the absent UPDATE/DELETE grants still hold). The new
audit action codes (`PROFILE_IMPORT_COMMIT`, `PROFILE_FORM_COMMIT`) need no DDL:
`governance.audit_events.action` is free text and the existing SELECT/INSERT
grants already cover the write.
"""

from __future__ import annotations

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE POLICY profile_revisions_insert ON customers.profile_revisions "
        "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute("GRANT INSERT ON customers.profile_revisions TO cyberjab_app")

    # /history reads one tenant newest-first; author lookup reads by revision.
    op.execute(
        "CREATE INDEX ix_audit_events_customer_time "
        "ON governance.audit_events (customer_id, occurred_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_audit_events_revision_action "
        "ON governance.audit_events (revision_id, action, occurred_at DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS governance.ix_audit_events_revision_action")
    op.execute("DROP INDEX IF EXISTS governance.ix_audit_events_customer_time")
    op.execute("REVOKE INSERT ON customers.profile_revisions FROM cyberjab_app")
    op.execute(
        "DROP POLICY IF EXISTS profile_revisions_insert ON customers.profile_revisions"
    )
