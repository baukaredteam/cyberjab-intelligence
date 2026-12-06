"""Tie hypothesis/product INSERT pointers and mutable parent FKs (M2-07).

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-06

0020 bound the mutable `current_revision_id` pointers to their own entity and
tenant on UPDATE, but two neighbour paths of the same class stayed open:

* `hypotheses_insert` (0007) and `products_insert` (0011) checked only the
  tenant and the parent row, never `current_revision_id`. A new row could be
  inserted already pointing at another product's / hypothesis's revision, or at
  a revision of another tenant, and the deferrable FK accepted the id because
  it never applies RLS. The application creates both entities with a NULL
  pointer and sets it with the 0020-checked UPDATE afterwards, so INSERT now
  requires NULL exactly like `matches_insert` in 0019.
* `hypotheses_update` and `products_update` (0020) bound the revision pointer
  but left the mutable parent FK (`analysis_id` / `hypothesis_id`) trusted on
  UPDATE. The INSERT policies already require a parent of the row's own tenant;
  UPDATE now enforces the same tie, so a row cannot be re-parented across
  tenants. Moving to another parent of the same tenant stays legal.

Each slice replaces the existing PERMISSIVE policy by name; the migrator's
FOR ALL policy is untouched, so seed/fixtures/recompute keep working. No
helper, column, index, grant or backfill is added. A downgrade only rewrites
pg_policy; immutable revision rows are never updated or deleted. Reopening the
holes is a security regression, so the downgrade requires an explicit
`app.allow_security_regression=true` session setting (CI sets it for the full
base round-trip).
"""

from __future__ import annotations

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # S1a: 0007 tied the hypothesis to an analysis of its tenant but ignored
    # the pointer. INSERT must start NULL; analysis.start() sets it afterwards
    # through the 0020-checked UPDATE.
    op.execute("DROP POLICY IF EXISTS hypotheses_insert ON analysis.hypotheses")
    op.execute(
        """
        CREATE POLICY hypotheses_insert ON analysis.hypotheses FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND current_revision_id IS NULL
          AND EXISTS (
            SELECT 1 FROM analysis.analyses a
            WHERE a.id = hypotheses.analysis_id
              AND a.customer_id = hypotheses.customer_id)
        )
        """
    )

    # S1b: same hole on products.draft(), which also inserts NULL and then
    # updates the pointer through the 0020-checked products_update.
    op.execute("DROP POLICY IF EXISTS products_insert ON products.products")
    op.execute(
        """
        CREATE POLICY products_insert ON products.products FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND current_revision_id IS NULL
          AND EXISTS (
            SELECT 1 FROM analysis.hypotheses h
            WHERE h.id = products.hypothesis_id
              AND h.customer_id = products.customer_id)
        )
        """
    )

    # S2a: 0020 checked only the revision pointer. `analysis_id` is mutable on
    # UPDATE and was still trusted, so a hypothesis could be re-parented to
    # another tenant's analysis. Require a parent of the row's own tenant while
    # keeping the 0020 pointer condition intact.
    op.execute("DROP POLICY IF EXISTS hypotheses_update ON analysis.hypotheses")
    op.execute(
        """
        CREATE POLICY hypotheses_update ON analysis.hypotheses FOR UPDATE
        USING (customer_id = ANY (app.current_customer_ids()))
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM analysis.analyses a
            WHERE a.id = hypotheses.analysis_id
              AND a.customer_id = hypotheses.customer_id)
          AND (current_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM analysis.hypothesis_revisions r
            WHERE r.id = hypotheses.current_revision_id
              AND r.hypothesis_id = hypotheses.id
              AND r.customer_id = hypotheses.customer_id))
        )
        """
    )

    # S2b: same mutable-parent class on products.hypothesis_id.
    op.execute("DROP POLICY IF EXISTS products_update ON products.products")
    op.execute(
        """
        CREATE POLICY products_update ON products.products FOR UPDATE
        USING (customer_id = ANY (app.current_customer_ids()))
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM analysis.hypotheses h
            WHERE h.id = products.hypothesis_id
              AND h.customer_id = products.customer_id)
          AND (current_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM products.product_revisions r
            WHERE r.id = products.current_revision_id
              AND r.product_id = products.id
              AND r.customer_id = products.customer_id))
        )
        """
    )


def downgrade() -> None:
    # Restoring the weaker checks reopens the INSERT pointer and mutable-parent
    # holes, so it must be an explicit owner decision, not a routine rollback.
    # The guard runs before any DDL; Alembic's transaction leaves the schema
    # intact when it raises.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_security_regression', true), ''
             ) <> 'true' THEN
            RAISE EXCEPTION
              '0021 downgrade reopens the hypothesis/product INSERT pointer and '
              'mutable-parent holes; set app.allow_security_regression=true '
              'with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # Exact 0007 (hypotheses_insert) and 0011 (products_insert) text. This only
    # replaces pg_policy metadata: no revision row is updated or deleted, so
    # immutable history is intact.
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

    op.execute("DROP POLICY IF EXISTS products_insert ON products.products")
    op.execute(
        """
        CREATE POLICY products_insert ON products.products FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM analysis.hypotheses h
            WHERE h.id = hypothesis_id AND h.customer_id = products.customer_id
          )
        )
        """
    )

    # Exact 0020 text for the two UPDATE policies.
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
