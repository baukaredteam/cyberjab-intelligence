"""Products and product revisions (notification drafts).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("customers.organizations.id", name="fk_products_customer"),
            nullable=False,
        ),
        sa.Column(
            "hypothesis_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("analysis.hypotheses.id", name="fk_products_hypothesis"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_products_author"),
            nullable=False,
        ),
        sa.Column("current_revision_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("hypothesis_id", name="uq_products_hypothesis"),
        schema="products",
    )
    op.create_table(
        "product_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "products.products.id", name="fk_product_revisions_product"
            ),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_product_revisions_customer"
            ),
            nullable=False,
        ),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("source_refs", postgresql.JSONB, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "identity.users.id", name="fk_product_revisions_author"
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("product_id", "revision_no", name="uq_product_revisions_no"),
        schema="products",
    )
    op.execute(
        "ALTER TABLE products.products ADD CONSTRAINT fk_products_current_revision "
        "FOREIGN KEY (current_revision_id) REFERENCES products.product_revisions(id) "
        "DEFERRABLE INITIALLY DEFERRED"
    )
    op.execute(
        "CREATE TRIGGER trg_products_product_revisions_immutable "
        "BEFORE UPDATE OR DELETE ON products.product_revisions "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )

    for table in ("products.products", "products.product_revisions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[1]}_scope ON {table} FOR SELECT "
            "USING (customer_id = ANY (app.current_customer_ids()))"
        )
        op.execute(
            f"CREATE POLICY {table.split('.')[1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
    op.execute(
        "CREATE POLICY products_insert ON products.products FOR INSERT "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY products_update ON products.products FOR UPDATE "
        "USING (customer_id = ANY (app.current_customer_ids())) "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY product_revisions_insert ON products.product_revisions "
        "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON products.products TO cyberjab_app")
    op.execute("GRANT SELECT, INSERT ON products.product_revisions TO cyberjab_app")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE products.products DROP CONSTRAINT IF EXISTS fk_products_current_revision"
    )
    op.execute("DROP TABLE products.product_revisions")
    op.execute("DROP TABLE products.products")
