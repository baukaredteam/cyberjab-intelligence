"""Harden relevance match INSERT pointers (M2-07, slice 1).

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-06

0018 tied the pointer UPDATEs, but a match INSERT could still name another
tenant's revision in `current_revision_id` / `effective_revision_id`. The app
role has no path that inserts a match (recompute runs as the migrator, whose
FOR ALL policy still permits it), so both pointers must be NULL on INSERT and
can only be set by the 0018-checked UPDATE afterwards.

No new indexes, columns, grants or backfill. A downgrade only rewrites
pg_policy; immutable revisions are never updated or deleted. Reopening the hole
is a security regression, so the downgrade requires an explicit
`app.allow_security_regression=true` session setting.
"""

from __future__ import annotations

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # PERMISSIVE policies combine with OR, so a second INSERT policy would not
    # close anything: replace the 0016 policy by name. The migrator FOR ALL
    # policy from 0004 stays and keeps seed/recompute working.
    op.execute("DROP POLICY IF EXISTS matches_insert ON relevance.matches")
    op.execute(
        """
        CREATE POLICY matches_insert ON relevance.matches FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND current_revision_id IS NULL
          AND effective_revision_id IS NULL
        )
        """
    )


def downgrade() -> None:
    # Restoring the weaker check reopens a known privilege-escalation path, so
    # it must be an explicit owner decision, not a routine rollback. The guard
    # runs before any DDL; Alembic's transaction leaves the schema intact when
    # it raises.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_security_regression', true), ''
             ) <> 'true' THEN
            RAISE EXCEPTION
              '0019 downgrade reopens the relevance INSERT pointer hole; set '
              'app.allow_security_regression=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # Exact 0016 text. This only replaces pg_policy metadata: no revision row
    # is updated or deleted, so immutable history is intact.
    op.execute("DROP POLICY IF EXISTS matches_insert ON relevance.matches")
    op.execute(
        """
        CREATE POLICY matches_insert ON relevance.matches FOR INSERT
        WITH CHECK (customer_id = ANY (app.current_customer_ids()))
        """
    )
