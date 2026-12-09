"""Human-recorded delivery history and the feedback task it opens (M5-B).

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-08

`products.deliveries` is an append-only human fact: a named actor records that
an approved export was handed to the customer. Nothing is sent, queued or
notified here. `products.feedback_tasks` is opened in the same transaction in
status `DRAFT`, due after two business hours (the P1 triage clock).

* `channel_code` is fixed to `HUMAN_RECORDED` by a check constraint: no
  transport, provider or automatic status can be stored.
* `export_id` references `products.export_artifacts`; there is no foreign key
  and no row in `operations.outbox_events` by design.
* `UNIQUE(export_id)` keeps one human delivery per artifact and makes a
  repeated record a read of the existing row. `UNIQUE(delivery_id)` on
  `feedback_tasks` makes forward-recovery duplicate-free.
* The runtime role gets SELECT and INSERT only; UPDATE and DELETE are revoked
  and `app.forbid_mutation()` blocks them for every role.
* RLS is ENABLE + FORCE. Reads use the SECURITY DEFINER projections
  `products.authorized_delivery_feed()` and `products.authorized_feedback_feed()`
  with a pinned `search_path`.

The downgrade guard runs before any DDL: `app.allow_m5_delivery_drop=true` is
required while any human delivery exists, so the fact is never silently erased.

Chain note: the slice is developed on its own branch and revises 0030 locally.
The M5 integration (M5-E) re-chains it after the merged predecessor set.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

DELIVERIES = "products.deliveries"
FEEDBACK_TASKS = "products.feedback_tasks"
DELIVERY_FEED = "products.authorized_delivery_feed()"
FEEDBACK_FEED = "products.authorized_feedback_feed()"

MAX_NOTE_LENGTH = 2000


def upgrade() -> None:
    op.create_table(
        "deliveries",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_deliveries_customer"
            ),
            nullable=False,
        ),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("products.products.id", name="fk_deliveries_product"),
            nullable=False,
        ),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "products.product_revisions.id", name="fk_deliveries_revision"
            ),
            nullable=False,
        ),
        sa.Column(
            "export_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "products.export_artifacts.id", name="fk_deliveries_export"
            ),
            nullable=False,
        ),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_deliveries_actor"),
            nullable=False,
        ),
        sa.Column(
            "channel_code",
            sa.String(32),
            nullable=False,
            server_default=sa.text("'HUMAN_RECORDED'"),
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("note", sa.Text, nullable=True),
        sa.CheckConstraint(
            "channel_code = 'HUMAN_RECORDED'", name="ck_deliveries_channel"
        ),
        sa.CheckConstraint(
            f"note IS NULL OR char_length(note) <= {MAX_NOTE_LENGTH}",
            name="ck_deliveries_note_length",
        ),
        sa.UniqueConstraint("export_id", name="uq_deliveries_export"),
        schema="products",
    )

    op.create_table(
        "feedback_tasks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_feedback_tasks_customer"
            ),
            nullable=False,
        ),
        sa.Column(
            "delivery_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "products.deliveries.id", name="fk_feedback_tasks_delivery"
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(16),
            nullable=False,
            server_default=sa.text("'DRAFT'"),
        ),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_feedback_tasks_creator"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status = 'DRAFT'", name="ck_feedback_tasks_status_draft"
        ),
        sa.CheckConstraint(
            "due_at > occurred_at", name="ck_feedback_tasks_due_after_detected"
        ),
        sa.UniqueConstraint("delivery_id", name="uq_feedback_tasks_delivery"),
        schema="products",
    )

    op.create_index(
        "ix_deliveries_product_occurred",
        "deliveries",
        ["product_id", "occurred_at"],
        schema="products",
    )
    op.create_index(
        "ix_feedback_tasks_customer_due",
        "feedback_tasks",
        ["customer_id", "due_at"],
        schema="products",
    )

    op.execute(
        "CREATE TRIGGER trg_products_deliveries_immutable "
        "BEFORE UPDATE OR DELETE ON products.deliveries "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )
    op.execute(
        "CREATE TRIGGER trg_products_feedback_tasks_immutable "
        "BEFORE UPDATE OR DELETE ON products.feedback_tasks "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )

    for table, name in (
        ("deliveries", "deliveries"),
        ("feedback_tasks", "feedback_tasks"),
    ):
        op.execute(f"ALTER TABLE products.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE products.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {name}_scope ON products.{table} "
            "FOR SELECT USING (customer_id = ANY (app.current_customer_ids()))"
        )
        op.execute(
            f"CREATE POLICY {name}_migrator ON products.{table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )

    # The tenant tie is checked against the parent rows, not the caller claim:
    # a caller with two tenants cannot file a delivery under the other one.
    op.execute(
        "CREATE POLICY deliveries_insert ON products.deliveries "
        "FOR INSERT WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()) AND "
        "EXISTS (SELECT 1 FROM products.products p "
        "        WHERE p.id = deliveries.product_id "
        "          AND p.customer_id = deliveries.customer_id) AND "
        "EXISTS (SELECT 1 FROM products.product_revisions r "
        "        WHERE r.id = deliveries.revision_id "
        "          AND r.product_id = deliveries.product_id "
        "          AND r.customer_id = deliveries.customer_id) AND "
        "EXISTS (SELECT 1 FROM products.export_artifacts e "
        "        WHERE e.id = deliveries.export_id "
        "          AND e.product_id = deliveries.product_id "
        "          AND e.revision_id = deliveries.revision_id "
        "          AND e.customer_id = deliveries.customer_id))"
    )
    op.execute(
        "CREATE POLICY feedback_tasks_insert ON products.feedback_tasks "
        "FOR INSERT WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()) AND "
        "EXISTS (SELECT 1 FROM products.deliveries d "
        "        WHERE d.id = feedback_tasks.delivery_id "
        "          AND d.customer_id = feedback_tasks.customer_id))"
    )

    for table in ("deliveries", "feedback_tasks"):
        op.execute(f"GRANT SELECT, INSERT ON products.{table} TO cyberjab_app")
        op.execute(f"REVOKE UPDATE, DELETE ON products.{table} FROM cyberjab_app")

    op.execute(
        f"""
        CREATE FUNCTION {DELIVERY_FEED}
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          product_id uuid,
          revision_id uuid,
          export_id uuid,
          actor_id uuid,
          channel_code text,
          occurred_at timestamptz,
          note text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = products, pg_catalog
        AS $$
          SELECT d.id, d.customer_id, d.product_id, d.revision_id, d.export_id,
                 d.actor_id, d.channel_code, d.occurred_at, d.note
          FROM products.deliveries d
          WHERE d.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {FEEDBACK_FEED}
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          delivery_id uuid,
          status text,
          due_at timestamptz,
          occurred_at timestamptz,
          created_by uuid
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = products, pg_catalog
        AS $$
          SELECT f.id, f.customer_id, f.delivery_id, f.status, f.due_at,
                 f.occurred_at, f.created_by
          FROM products.feedback_tasks f
          WHERE f.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DELIVERY_FEED} FROM PUBLIC")
    op.execute(f"REVOKE ALL ON FUNCTION {FEEDBACK_FEED} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {DELIVERY_FEED} TO cyberjab_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FEEDBACK_FEED} TO cyberjab_app")


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. Dropping the tables would erase a human-recorded delivery fact.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_m5_delivery_drop', true), ''
             ) <> 'true'
             AND EXISTS (SELECT 1 FROM products.deliveries) THEN
            RAISE EXCEPTION
              '0031 downgrade drops human-recorded deliveries; set '
              'app.allow_m5_delivery_drop=true with an owner waiver';
          END IF;
        END
        $$;
        """
    )

    op.execute(f"DROP FUNCTION IF EXISTS {FEEDBACK_FEED}")
    op.execute(f"DROP FUNCTION IF EXISTS {DELIVERY_FEED}")
    op.drop_table("feedback_tasks", schema="products")
    op.drop_table("deliveries", schema="products")
