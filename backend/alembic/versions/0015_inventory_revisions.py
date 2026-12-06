"""Inventory revisions and the field catalog (M2-04).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-06

Inventory is a bounded versioned document; the field catalog is a normalized
projection of its `fields` list keyed by (inventory_revision_id, name, scope),
so the same field name can exist in different scopes. Both tables are
append-only for every role and tenant-scoped by RLS.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

INVENTORY = "customers.inventory_revisions"
CATALOG = "customers.field_catalog_entries"


def upgrade() -> None:
    op.create_table(
        "inventory_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_inventory_revisions_customer"
            ),
            nullable=False,
        ),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("content", postgresql.JSONB, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("schema_marker", sa.String(64), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "identity.users.id", name="fk_inventory_revisions_creator"
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "customer_id", "revision_no", name="uq_inventory_revisions_no"
        ),
        sa.UniqueConstraint(
            "customer_id", "content_digest", name="uq_inventory_revisions_digest"
        ),
        schema="customers",
    )

    op.create_table(
        "field_catalog_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_field_catalog_entries_customer"
            ),
            nullable=False,
        ),
        sa.Column(
            "inventory_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.inventory_revisions.id",
                name="fk_field_catalog_entries_revision",
            ),
            nullable=False,
        ),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("scope", sa.String(200), nullable=False),
        sa.Column("source", sa.String(100), nullable=False),
        sa.Column("status_code", sa.String(20), nullable=False),
        sa.Column("gap_reason", sa.String(500)),
        sa.Column("last_validated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status_code IN ('declared','source_sampled','verified')",
            name="ck_field_catalog_entries_status",
        ),
        sa.UniqueConstraint(
            "inventory_revision_id",
            "name",
            "scope",
            name="uq_field_catalog_entries_key",
        ),
        schema="customers",
    )

    op.execute(
        f"CREATE TRIGGER trg_customers_inventory_revisions_immutable "
        f"BEFORE UPDATE OR DELETE ON {INVENTORY} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )
    op.execute(
        f"CREATE TRIGGER trg_customers_field_catalog_entries_immutable "
        f"BEFORE UPDATE OR DELETE ON {CATALOG} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )

    for table, prefix in (
        (INVENTORY, "inventory_revisions"),
        (CATALOG, "field_catalog_entries"),
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {prefix}_scope ON {table} "
            "FOR SELECT USING (customer_id = ANY (app.current_customer_ids()))"
        )
        if table == CATALOG:
            # Tenant-tied insert (0007 pattern): the revision must belong to
            # the same customer, not just be readable by it.
            op.execute(
                f"CREATE POLICY {prefix}_insert ON {table} "
                "FOR INSERT WITH CHECK ("
                "customer_id = ANY (app.current_customer_ids()) "
                "AND EXISTS ("
                "SELECT 1 FROM customers.inventory_revisions r "
                "WHERE r.id = field_catalog_entries.inventory_revision_id "
                "AND r.customer_id = field_catalog_entries.customer_id"
                "))"
            )
        else:
            op.execute(
                f"CREATE POLICY {prefix}_insert ON {table} "
                "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
            )
        op.execute(
            f"CREATE POLICY {prefix}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(f"GRANT SELECT, INSERT ON {table} TO cyberjab_app")
        op.execute(f"GRANT ALL ON {table} TO cyberjab_migrator")

    op.execute(
        "CREATE INDEX ix_field_catalog_entries_customer "
        "ON customers.field_catalog_entries (customer_id, name)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS customers.ix_field_catalog_entries_customer")
    op.execute(f"REVOKE ALL ON {CATALOG} FROM cyberjab_app")
    op.drop_table("field_catalog_entries", schema="customers")
    op.execute(f"REVOKE ALL ON {INVENTORY} FROM cyberjab_app")
    op.drop_table("inventory_revisions", schema="customers")
