"""Narrow the runtime budget-account grant (follow-up to 0024, P3-1).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-07

0024 originally granted table-level `INSERT, UPDATE` on
`operations.budget_accounts`. That lets the runtime role raise its own
`limit_units`; 0024 is already applied on existing dev/test databases, so
editing it in place would be a no-op there. This idempotent revision narrows the
grant on every database:

* table-level `INSERT` and `UPDATE` are revoked;
* `UPDATE (used_units)` is granted (the only counter the intake may move);
* `limit_units` stays migrator-only.

The downgrade restores the pre-0025 table-level grant and is guarded by the same
explicit security-regression waiver as 0018-0021, because widening a grant is a
deliberate owner action.
"""

from __future__ import annotations

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Safe to repeat: REVOKE of a missing privilege is a no-op, GRANT of an
    # existing one is idempotent.
    op.execute(
        "REVOKE INSERT, UPDATE ON operations.budget_accounts FROM cyberjab_app"
    )
    op.execute("GRANT SELECT ON operations.budget_accounts TO cyberjab_app")
    op.execute(
        "GRANT UPDATE (used_units) ON operations.budget_accounts TO cyberjab_app"
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_security_regression', true), ''
             ) <> 'true' THEN
            RAISE EXCEPTION
              '0025 downgrade widens budget_accounts grants; set '
              'app.allow_security_regression=true with an owner waiver';
          END IF;
        END
        $$
        """
    )
    op.execute(
        "REVOKE UPDATE (used_units) ON operations.budget_accounts FROM cyberjab_app"
    )
    op.execute(
        "GRANT INSERT, UPDATE ON operations.budget_accounts TO cyberjab_app"
    )
