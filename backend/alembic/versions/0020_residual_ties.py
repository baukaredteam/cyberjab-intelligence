"""Tie approvals, reasons and current-revision pointers to their owners (M2-07).

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-06

0018 and 0019 closed the relevance pointer holes. Four tenant-only checks stayed
open: an approval could name a revision of another entity or tenant, a reason
could hang off a broken revision -> match chain, and the `current_revision_id`
pointers of hypotheses and products could name a revision of another entity or
tenant (the deferrable FK only checks that the id exists, never RLS).

Each slice replaces the existing PERMISSIVE policy by name with a direct EXISTS
over parent tables the app role can already read. No helper, column, index,
grant or backfill is added. A downgrade only rewrites pg_policy; immutable
revision rows are never updated or deleted. Reopening the holes is a security
regression, so the downgrade requires an explicit
`app.allow_security_regression=true` session setting (CI sets it for the full
base round-trip).
"""

from __future__ import annotations

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # S1: the 0012 policy checked only the tenant of the approval row. The
    # revision_id is a polymorphic UUID without an FK, so an approval could
    # claim a revision of the other entity type or of another tenant, and an
    # immutable APPROVED/REJECTED row would poison the derivation.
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

    # S2: 0016 trusted the tenant of the match revision alone. `match_reasons`
    # has no match_id, so the strongest expressible invariant is the chain
    # reason -> revision -> match -> tenant: the revision must belong to the
    # match it names, and that match must be in the caller's scope. This also
    # refuses a legacy row whose mr.customer_id and match.customer_id disagree.
    op.execute(
        "DROP POLICY IF EXISTS match_reasons_insert ON relevance.match_reasons"
    )
    op.execute(
        """
        CREATE POLICY match_reasons_insert ON relevance.match_reasons FOR INSERT
        WITH CHECK (
          EXISTS (
            SELECT 1 FROM relevance.match_revisions mr
            JOIN relevance.matches m ON m.id = mr.match_id
            WHERE mr.id = match_reasons.match_revision_id
              AND m.customer_id = ANY (app.current_customer_ids())
              AND mr.customer_id = m.customer_id)
        )
        """
    )

    # S3: the 0005 policy checked tenant only. `current_revision_id` is a
    # deferrable FK that bypasses RLS, so it could name another hypothesis's
    # revision (or another tenant's) and still be accepted. The pointer must be
    # NULL or a revision of this hypothesis and this tenant.
    op.execute("DROP POLICY IF EXISTS hypotheses_update ON analysis.hypotheses")
    op.execute(
        """
        CREATE POLICY hypotheses_update ON analysis.hypotheses FOR UPDATE
        USING (customer_id = ANY (app.current_customer_ids()))
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND (current_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM analysis.hypothesis_revisions r
            WHERE r.id = hypotheses.current_revision_id
              AND r.hypothesis_id = hypotheses.id
              AND r.customer_id = hypotheses.customer_id))
        )
        """
    )

    # S4: same class on the product pointer. 0009 also checked tenant only.
    op.execute("DROP POLICY IF EXISTS products_update ON products.products")
    op.execute(
        """
        CREATE POLICY products_update ON products.products FOR UPDATE
        USING (customer_id = ANY (app.current_customer_ids()))
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND (current_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM products.product_revisions r
            WHERE r.id = products.current_revision_id
              AND r.product_id = products.id
              AND r.customer_id = products.customer_id))
        )
        """
    )


def downgrade() -> None:
    # Restoring the weaker checks reopens the approval-tie hole, so it must be
    # an explicit owner decision, not a routine rollback. The guard runs before
    # any DDL; Alembic's transaction leaves the schema intact when it raises.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_security_regression', true), ''
             ) <> 'true' THEN
            RAISE EXCEPTION
              '0020 downgrade reopens approval/reason/pointer tie holes; set '
              'app.allow_security_regression=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # Exact 0012 text. This only replaces pg_policy metadata: no revision row is
    # updated or deleted, so immutable history is intact.
    op.execute(
        "DROP POLICY IF EXISTS revision_approvals_insert "
        "ON customers.revision_approvals"
    )
    op.execute(
        "CREATE POLICY revision_approvals_insert ON customers.revision_approvals "
        "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )

    op.execute(
        "DROP POLICY IF EXISTS match_reasons_insert ON relevance.match_reasons"
    )
    op.execute(
        "CREATE POLICY match_reasons_insert ON relevance.match_reasons FOR INSERT "
        "WITH CHECK (EXISTS (SELECT 1 FROM relevance.match_revisions mr "
        "WHERE mr.id = match_revision_id "
        "AND mr.customer_id = ANY (app.current_customer_ids())))"
    )

    op.execute("DROP POLICY IF EXISTS hypotheses_update ON analysis.hypotheses")
    op.execute(
        "CREATE POLICY hypotheses_update ON analysis.hypotheses FOR UPDATE "
        "USING (customer_id = ANY (app.current_customer_ids())) "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )

    op.execute("DROP POLICY IF EXISTS products_update ON products.products")
    op.execute(
        "CREATE POLICY products_update ON products.products FOR UPDATE "
        "USING (customer_id = ANY (app.current_customer_ids())) "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
