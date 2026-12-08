"""Self-approval guard on revision approvals (M3-02 T1).

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-07

A reviewer must not decide their own revision. Revisions are immutable and carry
no author column; the author is the latest `AUTHOR_ACTIONS` audit event for the
revision. This revision replaces only `revision_approvals_insert` and keeps all
0020 tenant/entity/revision checks verbatim.

The policy is fail closed: a missing author row, a NULL actor, an author equal to
the approver, or a forged `approver_id` all evaluate to false (42501). It covers
APPROVED and REJECTED because the check is on the row, not on the decision.

The downgrade is guarded before any DDL; with the owner waiver it restores the
exact 0020 policy text. No revision, approval or audit row is updated, deleted or
backfilled by either direction.
"""

from __future__ import annotations

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS revision_approvals_insert "
        "ON customers.revision_approvals"
    )
    op.execute(
        """
        CREATE POLICY revision_approvals_insert ON customers.revision_approvals
        FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND (
            (entity_type = 'profile' AND EXISTS (
              SELECT 1 FROM customers.profile_revisions r
              WHERE r.id = revision_approvals.revision_id
                AND r.customer_id = revision_approvals.customer_id
                AND r.revision_no = revision_approvals.revision_no
                AND r.content_digest = revision_approvals.content_digest))
            OR (entity_type = 'pir' AND EXISTS (
              SELECT 1 FROM customers.pir_revisions r
              WHERE r.id = revision_approvals.revision_id
                AND r.customer_id = revision_approvals.customer_id
                AND r.revision_no = revision_approvals.revision_no
                AND r.content_digest = revision_approvals.content_digest))
            OR (entity_type = 'inventory' AND EXISTS (
              SELECT 1 FROM customers.inventory_revisions r
              WHERE r.id = revision_approvals.revision_id
                AND r.customer_id = revision_approvals.customer_id
                AND r.revision_no = revision_approvals.revision_no
                AND r.content_digest = revision_approvals.content_digest))
          )
          AND approver_id = app.current_user_id()
          AND (
            SELECT e.actor_id IS NOT NULL
                   AND e.actor_id <> revision_approvals.approver_id
            FROM governance.audit_events e
            WHERE e.revision_id = revision_approvals.revision_id
              AND e.action = ANY (
                (CASE revision_approvals.entity_type
                   WHEN 'profile' THEN
                     ARRAY['PROFILE_IMPORT_COMMIT','PROFILE_FORM_COMMIT']
                   WHEN 'pir' THEN ARRAY['PIR_COMMIT']
                   WHEN 'inventory' THEN ARRAY['INVENTORY_COMMIT']
                 END)::varchar[]
              )
            ORDER BY e.occurred_at DESC, e.id DESC
            LIMIT 1
          ) IS TRUE
        )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_security_regression', true), ''
             ) <> 'true' THEN
            RAISE EXCEPTION
              '0026 downgrade reopens self-approval; set '
              'app.allow_security_regression=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # Exact 0020 policy text. Only pg_policy metadata changes; immutable history
    # is untouched.
    op.execute(
        "DROP POLICY IF EXISTS revision_approvals_insert "
        "ON customers.revision_approvals"
    )
    op.execute(
        """
        CREATE POLICY revision_approvals_insert ON customers.revision_approvals
        FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND (
            (entity_type = 'profile' AND EXISTS (
              SELECT 1 FROM customers.profile_revisions r
              WHERE r.id = revision_approvals.revision_id
                AND r.customer_id = revision_approvals.customer_id
                AND r.revision_no = revision_approvals.revision_no
                AND r.content_digest = revision_approvals.content_digest))
            OR (entity_type = 'pir' AND EXISTS (
              SELECT 1 FROM customers.pir_revisions r
              WHERE r.id = revision_approvals.revision_id
                AND r.customer_id = revision_approvals.customer_id
                AND r.revision_no = revision_approvals.revision_no
                AND r.content_digest = revision_approvals.content_digest))
            OR (entity_type = 'inventory' AND EXISTS (
              SELECT 1 FROM customers.inventory_revisions r
              WHERE r.id = revision_approvals.revision_id
                AND r.customer_id = revision_approvals.customer_id
                AND r.revision_no = revision_approvals.revision_no
                AND r.content_digest = revision_approvals.content_digest))
          )
        )
        """
    )
