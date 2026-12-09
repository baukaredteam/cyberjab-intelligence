"""Approved export artifacts for head product revisions (M5-A).

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-08

`products.export_artifacts` is an immutable record of one human-approved export
of an exact product revision:

* `UNIQUE(product_id, revision_id, content_digest, format)` makes a repeated
  export of the same bytes return the existing artifact instead of a duplicate.
* `customer_id` is NOT NULL and tied to the product/revision pair by the INSERT
  policy, so a caller who can see two tenants cannot file an artifact under a
  foreign product.
* The runtime role gets SELECT and INSERT only; UPDATE and DELETE are revoked
  and `app.forbid_mutation()` blocks them for every role.
* RLS is ENABLE + FORCE. Reads use the SECURITY DEFINER projection
  `products.authorized_export_feed()`, which re-checks
  `app.current_customer_ids()` and pins `search_path`.

The downgrade guard runs before any DDL: `app.allow_m5_release_drop=true` is
required while any artifact exists, so export history is not silently erased.
The waiver path drops only 0030 objects; 0001-0029 data is untouched.

Chain note: the slice is developed on its own branch and revises 0029 locally.
The M5 integration (M5-E) re-chains it after the merged predecessor set.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

TABLE = "products.export_artifacts"
FEED = "products.authorized_export_feed()"
EXPORT_FORMATS = ("md", "json")
_FORMAT_SQL = ", ".join(f"'{name}'" for name in EXPORT_FORMATS)


def upgrade() -> None:
    op.create_table(
        "export_artifacts",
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
                "customers.organizations.id", name="fk_export_artifacts_customer"
            ),
            nullable=False,
        ),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("products.products.id", name="fk_export_artifacts_product"),
            nullable=False,
        ),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "products.product_revisions.id",
                name="fk_export_artifacts_revision",
            ),
            nullable=False,
        ),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("format", sa.String(8), nullable=False),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_export_artifacts_actor"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.CheckConstraint(
            f"format IN ({_FORMAT_SQL})", name="ck_export_artifacts_format"
        ),
        sa.CheckConstraint(
            "char_length(content_digest) = 64", name="ck_export_artifacts_digest"
        ),
        sa.UniqueConstraint(
            "product_id",
            "revision_id",
            "content_digest",
            "format",
            name="uq_export_artifacts_revision_digest_format",
        ),
        schema="products",
    )

    op.execute(
        "CREATE TRIGGER trg_products_export_artifacts_immutable "
        "BEFORE UPDATE OR DELETE ON products.export_artifacts "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )
    op.execute("ALTER TABLE products.export_artifacts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE products.export_artifacts FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY export_artifacts_scope ON products.export_artifacts "
        "FOR SELECT USING (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY export_artifacts_migrator ON products.export_artifacts "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    # The tenant tie is checked against the parent rows, not the caller claim:
    # a caller with two tenants cannot file an artifact under the other one.
    op.execute(
        "CREATE POLICY export_artifacts_insert ON products.export_artifacts "
        "FOR INSERT WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()) AND "
        "EXISTS (SELECT 1 FROM products.products p "
        "        WHERE p.id = export_artifacts.product_id "
        "          AND p.customer_id = export_artifacts.customer_id) AND "
        "EXISTS (SELECT 1 FROM products.product_revisions r "
        "        WHERE r.id = export_artifacts.revision_id "
        "          AND r.product_id = export_artifacts.product_id "
        "          AND r.customer_id = export_artifacts.customer_id))"
    )
    op.execute(
        "GRANT SELECT, INSERT ON products.export_artifacts TO cyberjab_app"
    )
    op.execute(
        "REVOKE UPDATE, DELETE ON products.export_artifacts FROM cyberjab_app"
    )

    op.execute(
        f"""
        CREATE FUNCTION {FEED}
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          product_id uuid,
          revision_id uuid,
          content_digest text,
          format text,
          actor_id uuid,
          created_at timestamptz,
          payload jsonb
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = products, pg_catalog
        AS $$
          SELECT e.id, e.customer_id, e.product_id, e.revision_id,
                 e.content_digest, e.format, e.actor_id, e.created_at, e.payload
          FROM products.export_artifacts e
          WHERE e.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FEED} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FEED} TO cyberjab_app")


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. Dropping the table would erase the immutable export history.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_m5_release_drop', true), ''
             ) <> 'true'
             AND EXISTS (SELECT 1 FROM products.export_artifacts) THEN
            RAISE EXCEPTION
              '0030 downgrade drops approved export artifacts; set '
              'app.allow_m5_release_drop=true with an owner waiver';
          END IF;
        END
        $$;
        """
    )

    op.execute(f"DROP FUNCTION IF EXISTS {FEED}")
    op.drop_table("export_artifacts", schema="products")
