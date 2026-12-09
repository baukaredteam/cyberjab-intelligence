"""Definer projection for a proposal author's current customer access.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-09

The M7-B accept path commits an inventory revision under the proposal author's
identity. `identity.customer_access` is FORCE RLS and readable only by the
caller (`user_id = app.current_user_id()`), so the reviewer cannot read the
author's access row directly. This projection resolves it as the schema owner,
intersected with the reviewer's server-set scope; it never widens the caller's
tenant. A revoked author is therefore refused instead of being granted the
customer by the service.

0035/0036 are not edited: this is a new projection only.
"""

from __future__ import annotations

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

FUNCTION = "identity.authorized_customer_access(uuid)"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION identity.authorized_customer_access(p_user_id uuid)
        RETURNS TABLE (customer_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = identity, pg_catalog
        AS $$
          SELECT a.customer_id
          FROM identity.customer_access a
          WHERE a.user_id = p_user_id
            AND a.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO cyberjab_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
