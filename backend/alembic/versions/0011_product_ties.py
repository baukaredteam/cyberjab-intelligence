"""Exact report revision metadata and tenant-tied product inserts.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Exact revision metadata for provenance: authorized when that revision was
    # ever matched to one of the caller's reports (match revisions are immutable).
    op.execute(
        """
        CREATE FUNCTION intelligence.report_revision_meta(revision_id uuid)
        RETURNS TABLE (id uuid, revision_no integer, content_digest text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, pg_catalog
        AS $$
          SELECT rr.id, rr.revision_no, rr.content_digest::text
          FROM intelligence.report_revisions rr
          WHERE rr.id = revision_id
            AND EXISTS (
              SELECT 1 FROM relevance.match_revisions mr
              JOIN relevance.matches m ON m.id = mr.match_id
              WHERE mr.report_revision_id = rr.id
                AND m.customer_id = ANY (app.current_customer_ids())
            )
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION intelligence.report_revision_meta(uuid) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION intelligence.report_revision_meta(uuid) TO cyberjab_app"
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
    op.execute("DROP POLICY IF EXISTS product_revisions_insert ON products.product_revisions")
    op.execute(
        """
        CREATE POLICY product_revisions_insert ON products.product_revisions FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM products.products p
            WHERE p.id = product_id AND p.customer_id = product_revisions.customer_id
          )
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS intelligence.report_revision_meta(uuid)")
    # Restore the 0009 insert policies so the previous version keeps working
    # after a downgrade instead of failing closed on every product draft.
    op.execute("DROP POLICY IF EXISTS products_insert ON products.products")
    op.execute(
        "CREATE POLICY products_insert ON products.products FOR INSERT "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute("DROP POLICY IF EXISTS product_revisions_insert ON products.product_revisions")
    op.execute(
        "CREATE POLICY product_revisions_insert ON products.product_revisions "
        "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
