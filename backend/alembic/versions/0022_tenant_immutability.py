"""Make customer_id immutable on the two mutable entity rows (M3-01 T1).

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-07

0018-0021 closed the pointer, INSERT and mutable-parent holes inside one
tenant. `analysis.hypotheses` and `products.products` still carry a table-level
UPDATE grant and a mutable `customer_id`, and their UPDATE policies compare the
new tenant with the caller's scope but never with the old row (`WITH CHECK`
cannot see `OLD`). A caller holding both tenants can therefore move the row --
and its whole lineage -- to the other tenant with a single UPDATE that also
re-parents it to that tenant's analysis/hypothesis. The follow-up pointer
UPDATE then attaches the other tenant's revision.

A `BEFORE UPDATE OF customer_id` trigger compares NEW and OLD and refuses the
move with SQLSTATE 42501 for every role except the trusted migrator, which
seeds and cleans fixtures. The trigger does not fire for updates that leave
`customer_id` untouched, so the legal paths (`status`, pointer, reason,
same-tenant parent) keep working. `relevance.matches` needs no trigger: its
column-level UPDATE grant (0016) does not include `customer_id`.

A downgrade only drops the two triggers and the function; grants, RLS
ENABLE+FORCE, policies 0018-0021 and immutable revisions are untouched.
Removing the guard reopens the move, so the downgrade requires an explicit
`app.allow_security_regression=true` session setting (CI sets it for the full
base round-trip).
"""

from __future__ import annotations

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

TENANT_TABLES = ("analysis.hypotheses", "products.products")


def upgrade() -> None:
    # `current_user` is the invoking role inside a trigger, so the migrator
    # bypass covers seed/fixtures/cleanup only. No SECURITY DEFINER is needed:
    # the function reads no table and writes nothing.
    op.execute(
        """
        CREATE FUNCTION app.forbid_tenant_move() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF current_user = 'cyberjab_migrator' THEN
            RETURN NEW;
          END IF;
          IF NEW.customer_id IS DISTINCT FROM OLD.customer_id THEN
            RAISE EXCEPTION
              'customer_id is immutable for role %', current_user
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN NEW;
        END
        $$
        """
    )

    # BEFORE UPDATE OF customer_id: an UPDATE that never names the column does
    # not pay for the check. The combined customer+parent move names it, so the
    # only way across tenants is refused here regardless of the RLS parent tie.
    op.execute(
        "CREATE TRIGGER trg_hypotheses_tenant_immutable "
        "BEFORE UPDATE OF customer_id ON analysis.hypotheses "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_tenant_move()"
    )
    op.execute(
        "CREATE TRIGGER trg_products_tenant_immutable "
        "BEFORE UPDATE OF customer_id ON products.products "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_tenant_move()"
    )


def downgrade() -> None:
    # Dropping the guard reopens the cross-tenant move, so it must be an
    # explicit owner decision, not a routine rollback. The guard runs before
    # any DDL; Alembic's transaction leaves the schema intact when it raises.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_security_regression', true), ''
             ) <> 'true' THEN
            RAISE EXCEPTION
              '0022 downgrade reopens the cross-tenant customer_id move; set '
              'app.allow_security_regression=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # Only the guard objects are removed: RLS, grants, policies 0018-0021 and
    # immutable revision rows stay exactly as they were.
    op.execute(
        "DROP TRIGGER IF EXISTS trg_hypotheses_tenant_immutable "
        "ON analysis.hypotheses"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_products_tenant_immutable "
        "ON products.products"
    )
    op.execute("DROP FUNCTION IF EXISTS app.forbid_tenant_move()")
