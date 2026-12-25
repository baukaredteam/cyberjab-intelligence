"""INTEL_NOTIFICATION product type and append-only feedback triage (M13).

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-25

The migration extends `products` without touching frozen M9-M12 objects:

* `relevance.match_revisions` gets the additive `UNIQUE (customer_id, id)`
  required by the composite product FK (the only change outside `products`);
* `products.products` gets a nullable `match_revision_id`, the composite FK
  `(customer_id, match_revision_id) -> relevance.match_revisions(customer_id, id)`
  and `UNIQUE (match_revision_id)`;
* `ck_products_product_type` accepts three types and `ck_products_type_shape`
  replaces `ck_products_type_hunt` with one branch per product type;
* `products_insert`/`products_update` add the INTEL_NOTIFICATION tenant tie;
* `products.feedback_triage` stores one append-only verdict per feedback task
  with ENABLE+FORCE RLS, SELECT/INSERT-only grants for `cyberjab_app` and the
  existing `app.forbid_mutation()` guard.

The downgrade guard runs first and requires
`app.allow_m13_notification_drop=true` while any INTEL_NOTIFICATION product or
any feedback_triage row exists. The waiver drops `products.feedback_triage`,
removes only INTEL_NOTIFICATION products with their revisions, exports,
deliveries and feedback tasks, and restores the exact 0047 schema.
"""

from __future__ import annotations

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

def _restore_0047_policies() -> None:
    """Recreate the exact 0046/0047 product policies (two branches, no 0048)."""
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


def _products_policies() -> None:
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
            OR (
              product_type = 'INTEL_NOTIFICATION'
              AND match_revision_id IS NOT NULL
              AND EXISTS (
                SELECT 1 FROM relevance.match_revisions mr
                WHERE mr.id = products.match_revision_id
                  AND mr.customer_id = products.customer_id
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
            OR (
              product_type = 'INTEL_NOTIFICATION'
              AND match_revision_id IS NOT NULL
              AND EXISTS (
                SELECT 1 FROM relevance.match_revisions mr
                WHERE mr.id = products.match_revision_id
                  AND mr.customer_id = products.customer_id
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


def _feedback_triage() -> None:
    op.execute(
        """
        CREATE TABLE products.feedback_triage (
          id          uuid NOT NULL,
          customer_id uuid NOT NULL,
          feedback_id uuid NOT NULL,
          verdict     text NOT NULL,
          note        text NULL,
          actor_id    uuid NOT NULL,
          created_at  timestamptz NOT NULL DEFAULT now(),

          CONSTRAINT pk_feedback_triage PRIMARY KEY (id),
          CONSTRAINT fk_feedback_triage_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id),
          CONSTRAINT fk_feedback_triage_feedback
            FOREIGN KEY (feedback_id) REFERENCES products.feedback_tasks (id),
          CONSTRAINT fk_feedback_triage_actor
            FOREIGN KEY (actor_id) REFERENCES identity.users (id),
          CONSTRAINT uq_feedback_triage_feedback UNIQUE (feedback_id),
          CONSTRAINT ck_feedback_triage_verdict
            CHECK (verdict IN ('USEFUL', 'NOT_USEFUL', 'NEEDS_FOLLOWUP')),
          CONSTRAINT ck_feedback_triage_note_length
            CHECK (note IS NULL OR char_length(note) <= 2000)
        )
        """
    )
    op.execute(
        "CREATE TRIGGER trg_products_feedback_triage_immutable "
        "BEFORE UPDATE OR DELETE ON products.feedback_triage "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )
    op.execute("ALTER TABLE products.feedback_triage ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE products.feedback_triage FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY feedback_triage_scope ON products.feedback_triage
          FOR SELECT
          USING (customer_id = ANY (app.current_customer_ids()))
        """
    )
    op.execute(
        """
        CREATE POLICY feedback_triage_migrator ON products.feedback_triage
          FOR ALL TO cyberjab_migrator
          USING (true) WITH CHECK (true)
        """
    )
    op.execute(
        """
        CREATE POLICY feedback_triage_insert ON products.feedback_triage
          FOR INSERT
          WITH CHECK (
            customer_id = ANY (app.current_customer_ids())
            AND EXISTS (
              SELECT 1
              FROM products.feedback_tasks f
              JOIN products.deliveries d ON d.id = f.delivery_id
              JOIN products.products p ON p.id = d.product_id
              WHERE f.id = feedback_triage.feedback_id
                AND f.customer_id = feedback_triage.customer_id
                AND d.customer_id = feedback_triage.customer_id
                AND p.customer_id = feedback_triage.customer_id
            )
          )
        """
    )
    op.execute("REVOKE ALL ON products.feedback_triage FROM PUBLIC")
    op.execute("GRANT SELECT, INSERT ON products.feedback_triage TO cyberjab_app")
    op.execute("REVOKE UPDATE, DELETE ON products.feedback_triage FROM cyberjab_app")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE relevance.match_revisions "
        "ADD CONSTRAINT uq_match_revisions_customer_id_id UNIQUE (customer_id, id)"
    )
    op.execute("ALTER TABLE products.products ADD COLUMN match_revision_id uuid NULL")
    op.execute(
        "ALTER TABLE products.products ADD CONSTRAINT fk_products_match_revision "
        "FOREIGN KEY (customer_id, match_revision_id) "
        "REFERENCES relevance.match_revisions (customer_id, id)"
    )
    op.execute(
        "ALTER TABLE products.products ADD CONSTRAINT uq_products_match_revision "
        "UNIQUE (match_revision_id)"
    )
    op.execute("ALTER TABLE products.products DROP CONSTRAINT ck_products_product_type")
    op.execute(
        "ALTER TABLE products.products ADD CONSTRAINT ck_products_product_type "
        "CHECK (product_type IN ('ANALYSIS_BRIEF', 'HUNT_REPORT', 'INTEL_NOTIFICATION'))"
    )
    op.execute("ALTER TABLE products.products DROP CONSTRAINT ck_products_type_hunt")
    op.execute(
        """
        ALTER TABLE products.products ADD CONSTRAINT ck_products_type_shape
        CHECK (
          (product_type = 'ANALYSIS_BRIEF'
           AND hypothesis_id IS NOT NULL
           AND harness_run_id IS NULL
           AND match_revision_id IS NULL)
          OR
          (product_type = 'HUNT_REPORT'
           AND hypothesis_id IS NULL
           AND harness_run_id IS NOT NULL
           AND match_revision_id IS NULL)
          OR
          (product_type = 'INTEL_NOTIFICATION'
           AND hypothesis_id IS NULL
           AND harness_run_id IS NULL
           AND match_revision_id IS NOT NULL)
        )
        """
    )
    _products_policies()
    _feedback_triage()


def downgrade() -> None:
    # The guard is the first statement of downgrade and runs before any DDL.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m13_notification_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM products.products
                       WHERE product_type = 'INTEL_NOTIFICATION')
               OR EXISTS (SELECT 1 FROM products.feedback_triage)
             ) THEN
            RAISE EXCEPTION
              '0048 downgrade removes INTEL_NOTIFICATION products and all '
              'products.feedback_triage rows; set app.allow_m13_notification_drop=true '
              'with an owner waiver';
          END IF;
        END
        $$
        """
    )

    op.execute("DROP TABLE products.feedback_triage")

    for table, trigger in (
        ("products.product_revisions", "trg_products_product_revisions_immutable"),
        ("products.export_artifacts", "trg_products_export_artifacts_immutable"),
        ("products.deliveries", "trg_products_deliveries_immutable"),
        ("products.feedback_tasks", "trg_products_feedback_tasks_immutable"),
    ):
        op.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")

    op.execute(
        """
        DELETE FROM products.feedback_tasks f
        USING products.deliveries d, products.products p
        WHERE f.delivery_id = d.id
          AND d.product_id = p.id
          AND p.product_type = 'INTEL_NOTIFICATION'
        """
    )
    op.execute(
        """
        DELETE FROM products.deliveries d
        USING products.products p
        WHERE d.product_id = p.id
          AND p.product_type = 'INTEL_NOTIFICATION'
        """
    )
    op.execute(
        """
        DELETE FROM products.export_artifacts e
        USING products.products p
        WHERE e.product_id = p.id
          AND p.product_type = 'INTEL_NOTIFICATION'
        """
    )
    op.execute(
        """
        DELETE FROM products.product_revisions r
        USING products.products p
        WHERE r.product_id = p.id
          AND p.product_type = 'INTEL_NOTIFICATION'
        """
    )
    op.execute(
        "DELETE FROM products.products WHERE product_type = 'INTEL_NOTIFICATION'"
    )
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # The check above forces the deferred revision-pointer FK after both sides
    # are gone; restore the initial mode so chained downgrades (0048 -> 0045)
    # keep their 0046 IMMEDIATE/DEFERRED semantics in the same transaction.
    op.execute("SET CONSTRAINTS ALL DEFERRED")

    for table, trigger in (
        ("products.product_revisions", "trg_products_product_revisions_immutable"),
        ("products.export_artifacts", "trg_products_export_artifacts_immutable"),
        ("products.deliveries", "trg_products_deliveries_immutable"),
        ("products.feedback_tasks", "trg_products_feedback_tasks_immutable"),
    ):
        op.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")

    _restore_0047_policies()

    op.execute("ALTER TABLE products.products DROP CONSTRAINT ck_products_type_shape")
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
    op.execute("ALTER TABLE products.products DROP CONSTRAINT ck_products_product_type")
    op.execute(
        "ALTER TABLE products.products ADD CONSTRAINT ck_products_product_type "
        "CHECK (product_type IN ('ANALYSIS_BRIEF', 'HUNT_REPORT'))"
    )

    op.execute("ALTER TABLE products.products DROP CONSTRAINT fk_products_match_revision")
    op.execute("ALTER TABLE products.products DROP CONSTRAINT uq_products_match_revision")
    op.execute("ALTER TABLE products.products DROP COLUMN match_revision_id")
    op.execute(
        "ALTER TABLE relevance.match_revisions "
        "DROP CONSTRAINT uq_match_revisions_customer_id_id"
    )
