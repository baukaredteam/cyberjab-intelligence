"""Tie relevance INSERTs to the report they claim (M2-07 hardening).

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-06

0018 tied the pointer UPDATEs and the override pointer, but two INSERT holes
stayed open. A match INSERT could name another tenant's revision in
`current_revision_id` / `effective_revision_id`; the app role has no path that
inserts a match (recompute runs as the migrator, whose FOR ALL policy still
permits it), so both pointers must be NULL on INSERT and can only be set by the
0018-checked UPDATE afterwards. A match-revision INSERT could name a report
revision of a different report; the FK only checks that the id exists, so the
pair is now checked by a definer helper because the app role cannot SELECT
`intelligence.report_revisions`.

No new indexes, columns, table grants or backfill. A downgrade only rewrites
pg_policy and pg_proc; immutable revisions are never updated or deleted.
Reopening the holes is a security regression, so the downgrade requires an
explicit `app.allow_security_regression=true` session setting (CI sets it for
the full base round-trip).
"""

from __future__ import annotations

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

HELPER = "intelligence.report_revision_belongs_to_report(uuid, uuid)"


def upgrade() -> None:
    # 0003 revokes SELECT on intelligence.report_revisions from the app role and
    # test_shared_reports_are_not_directly_readable keeps it that way, so the
    # provenance check has to run as the owner. The body is fully qualified and
    # the search_path is pinned: the 0007/0008 lesson applies to definer code.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION
          intelligence.report_revision_belongs_to_report(
            p_revision_id uuid, p_report_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT EXISTS (
            SELECT 1 FROM intelligence.report_revisions rr
            WHERE rr.id = p_revision_id
              AND rr.report_id = p_report_id
          )
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {HELPER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {HELPER} TO cyberjab_app")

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

    # The 0018 formulation plus one condition: the reported revision must belong
    # to the report the row itself claims. Every outer reference is qualified.
    op.execute(
        "DROP POLICY IF EXISTS match_revisions_insert ON relevance.match_revisions"
    )
    op.execute(
        """
        CREATE POLICY match_revisions_insert ON relevance.match_revisions FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM relevance.matches m
            WHERE m.id = match_revisions.match_id
              AND m.customer_id = match_revisions.customer_id
              AND m.report_id = match_revisions.report_id)
          AND (profile_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.profile_revisions p
            WHERE p.id = match_revisions.profile_revision_id
              AND p.customer_id = match_revisions.customer_id))
          AND (pir_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.pir_revisions p
            WHERE p.id = match_revisions.pir_revision_id
              AND p.customer_id = match_revisions.customer_id))
          AND (inventory_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.inventory_revisions i
            WHERE i.id = match_revisions.inventory_revision_id
              AND i.customer_id = match_revisions.customer_id))
          AND (overrides_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM relevance.match_revisions ov
            WHERE ov.id = match_revisions.overrides_revision_id
              AND ov.customer_id = match_revisions.customer_id
              AND ov.match_id = match_revisions.match_id
              AND ov.report_id = match_revisions.report_id))
          AND intelligence.report_revision_belongs_to_report(
                match_revisions.report_revision_id,
                match_revisions.report_id)
        )
        """
    )


def downgrade() -> None:
    # Restoring the weaker checks reopens two known privilege-escalation paths,
    # so it must be an explicit owner decision, not a routine rollback. The
    # guard runs before any DDL; Alembic's transaction leaves the schema intact
    # when it raises.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_security_regression', true), ''
             ) <> 'true' THEN
            RAISE EXCEPTION
              '0019 downgrade reopens the relevance INSERT pointer holes; set '
              'app.allow_security_regression=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # Exact 0016 (matches_insert) and 0018 (match_revisions_insert) text. This
    # only replaces pg_policy metadata: no revision row is updated or deleted,
    # so immutable history is intact.
    op.execute("DROP POLICY IF EXISTS matches_insert ON relevance.matches")
    op.execute(
        """
        CREATE POLICY matches_insert ON relevance.matches FOR INSERT
        WITH CHECK (customer_id = ANY (app.current_customer_ids()))
        """
    )
    op.execute(
        "DROP POLICY IF EXISTS match_revisions_insert ON relevance.match_revisions"
    )
    op.execute(
        """
        CREATE POLICY match_revisions_insert ON relevance.match_revisions FOR INSERT
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM relevance.matches m
            WHERE m.id = match_revisions.match_id
              AND m.customer_id = match_revisions.customer_id
              AND m.report_id = match_revisions.report_id)
          AND (profile_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.profile_revisions p
            WHERE p.id = match_revisions.profile_revision_id
              AND p.customer_id = match_revisions.customer_id))
          AND (pir_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.pir_revisions p
            WHERE p.id = match_revisions.pir_revision_id
              AND p.customer_id = match_revisions.customer_id))
          AND (inventory_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.inventory_revisions i
            WHERE i.id = match_revisions.inventory_revision_id
              AND i.customer_id = match_revisions.customer_id))
          AND (overrides_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM relevance.match_revisions ov
            WHERE ov.id = match_revisions.overrides_revision_id
              AND ov.customer_id = match_revisions.customer_id
              AND ov.match_id = match_revisions.match_id
              AND ov.report_id = match_revisions.report_id))
        )
        """
    )

    # Drop the dependent policy first, then the function; one transaction, so
    # no intermediate state is visible outside.
    op.execute(f"REVOKE ALL ON FUNCTION {HELPER} FROM cyberjab_app")
    op.execute(f"DROP FUNCTION IF EXISTS {HELPER}")
