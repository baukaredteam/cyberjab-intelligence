"""HUNT_REPORT product type for the M11 harness report draft (H-07).

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-23

The migration is additive to `products.products`:

* `product_type text NOT NULL DEFAULT 'ANALYSIS_BRIEF'` constrained to
  `ANALYSIS_BRIEF` or `HUNT_REPORT`;
* `hypothesis_id` becomes nullable so a harness report does not need an
  automatically promoted analysis hypothesis;
* `harness_run_id uuid NULL` tied by composite FK
  `(customer_id, harness_run_id) -> harness.runs(customer_id, id)`;
* CHECK invariant: a `HUNT_REPORT` has `harness_run_id` and no `hypothesis_id`,
  an `ANALYSIS_BRIEF` has `hypothesis_id` and no `harness_run_id`;
* `products_insert`/`products_update` accept a HUNT_REPORT only when the run
  belongs to the same tenant (through the existing `harness.authorized_run`
  definer projection), keeping the 0021 hypothesis tie and revision pointer.

`products.create_draft` is untouched. A downgrade is refused while HUNT_REPORT
rows exist unless `app.allow_m11_report_drop=true` is set; with the waiver the
HUNT_REPORT draft rows are removed and the 0021 policies are restored.
"""

from __future__ import annotations

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE products.products ADD COLUMN product_type text NOT NULL "
        "DEFAULT 'ANALYSIS_BRIEF'"
    )
    op.execute(
        "ALTER TABLE products.products ADD CONSTRAINT ck_products_product_type "
        "CHECK (product_type IN ('ANALYSIS_BRIEF', 'HUNT_REPORT'))"
    )
    op.execute("ALTER TABLE products.products ALTER COLUMN hypothesis_id DROP NOT NULL")
    op.execute("ALTER TABLE products.products ADD COLUMN harness_run_id uuid NULL")
    op.execute(
        "ALTER TABLE products.products ADD CONSTRAINT fk_products_harness_run "
        "FOREIGN KEY (customer_id, harness_run_id) "
        "REFERENCES harness.runs (customer_id, id)"
    )
    op.execute(
        """
        ALTER TABLE products.products ADD CONSTRAINT ck_products_type_hunt
        CHECK (
          (product_type = 'HUNT_REPORT'
           AND harness_run_id IS NOT NULL
           AND hypothesis_id IS NULL)
          OR
          (product_type = 'ANALYSIS_BRIEF'
           AND hypothesis_id IS NOT NULL
           AND harness_run_id IS NULL)
        )
        """
    )

    op.execute("DROP POLICY IF EXISTS products_insert ON products.products")
    op.execute(
        """
        CREATE POLICY products_insert ON products.products FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND current_revision_id IS NULL
          AND (
            (
              product_type = 'ANALYSIS_BRIEF'
              AND harness_run_id IS NULL
              AND hypothesis_id IS NOT NULL
              AND EXISTS (
                SELECT 1 FROM analysis.hypotheses h
                WHERE h.id = products.hypothesis_id
                  AND h.customer_id = products.customer_id
              )
            )
            OR (
              product_type = 'HUNT_REPORT'
              AND hypothesis_id IS NULL
              AND harness_run_id IS NOT NULL
              AND EXISTS (
                SELECT 1 FROM harness.authorized_run(
                  products.harness_run_id, ARRAY[products.customer_id]) r
                WHERE r.id = products.harness_run_id
              )
            )
          )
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
          AND (
            (
              product_type = 'ANALYSIS_BRIEF'
              AND harness_run_id IS NULL
              AND hypothesis_id IS NOT NULL
              AND EXISTS (
                SELECT 1 FROM analysis.hypotheses h
                WHERE h.id = products.hypothesis_id
                  AND h.customer_id = products.customer_id
              )
            )
            OR (
              product_type = 'HUNT_REPORT'
              AND hypothesis_id IS NULL
              AND harness_run_id IS NOT NULL
              AND EXISTS (
                SELECT 1 FROM harness.authorized_run(
                  products.harness_run_id, ARRAY[products.customer_id]) r
                WHERE r.id = products.harness_run_id
              )
            )
          )
          AND (
            current_revision_id IS NULL
            OR EXISTS (
              SELECT 1 FROM products.product_revisions r
              WHERE r.id = products.current_revision_id
                AND r.product_id = products.id
                AND r.customer_id = products.customer_id
            )
          )
        )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m11_report_drop', true), '')
             <> 'true'
             AND EXISTS (
               SELECT 1 FROM products.products
               WHERE product_type = 'HUNT_REPORT'
             ) THEN
            RAISE EXCEPTION
              '0046 downgrade removes HUNT_REPORT products; set '
              'app.allow_m11_report_drop=true with an owner waiver';
          END IF;
        END
        $$;
        """
    )

    op.execute(
        "ALTER TABLE products.product_revisions "
        "DISABLE TRIGGER trg_products_product_revisions_immutable"
    )
    op.execute(
        """
        DELETE FROM products.product_revisions r
        USING products.products p
        WHERE r.product_id = p.id
          AND p.product_type = 'HUNT_REPORT'
        """
    )
    op.execute(
        "DELETE FROM products.products WHERE product_type = 'HUNT_REPORT'"
    )
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(
        "ALTER TABLE products.product_revisions "
        "ENABLE TRIGGER trg_products_product_revisions_immutable"
    )

    op.execute("DROP POLICY IF EXISTS products_insert ON products.products")
    op.execute("DROP POLICY IF EXISTS products_update ON products.products")
    op.execute(
        "ALTER TABLE products.products DROP CONSTRAINT IF EXISTS ck_products_type_hunt"
    )
    op.execute(
        "ALTER TABLE products.products DROP CONSTRAINT IF EXISTS fk_products_harness_run"
    )
    op.execute(
        "ALTER TABLE products.products DROP CONSTRAINT IF EXISTS ck_products_product_type"
    )
    op.execute("ALTER TABLE products.products DROP COLUMN IF EXISTS harness_run_id")
    op.execute("ALTER TABLE products.products DROP COLUMN IF EXISTS product_type")
    op.execute("ALTER TABLE products.products ALTER COLUMN hypothesis_id SET NOT NULL")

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
