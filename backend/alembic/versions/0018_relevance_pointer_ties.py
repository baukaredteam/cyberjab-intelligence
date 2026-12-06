"""Tie relevance pointers to the same match and tenant (M2-07 hardening).

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-06

0016 checked the tenant of `matches.current_revision_id`,
`matches.effective_revision_id` and `match_revisions.overrides_revision_id`,
but not that the referenced revision belongs to the same match (or, for an
override, the same tenant/match/report). Both holes are fixed by replacing
the two WITH CHECK policies in place. Policies combine with OR, so adding a
second policy would not close anything.

No new indexes, columns, grants or backfill. A downgrade only rewrites
pg_policy; immutable revisions are never updated or deleted. Reopening the
hole is a security regression, so the downgrade requires an explicit
`app.allow_security_regression=true` session setting (CI sets it for the
full base round-trip).
"""

from __future__ import annotations

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A pointer on `matches` may only name a revision of this very match: the
    # same match, tenant and report. Tenant alone let a caller graft another
    # match's revision into this one and forge the feed/history provenance.
    op.execute("DROP POLICY IF EXISTS matches_update ON relevance.matches")
    op.execute(
        """
        CREATE POLICY matches_update ON relevance.matches FOR UPDATE
        USING (customer_id = ANY (app.current_customer_ids()))
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND (current_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM relevance.match_revisions mr
            WHERE mr.id = matches.current_revision_id
              AND mr.match_id = matches.id
              AND mr.customer_id = matches.customer_id
              AND mr.report_id = matches.report_id))
          AND (effective_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM relevance.match_revisions mr
            WHERE mr.id = matches.effective_revision_id
              AND mr.match_id = matches.id
              AND mr.customer_id = matches.customer_id
              AND mr.report_id = matches.report_id))
        )
        """
    )

    # Every outer reference is qualified (the 0007/0008 lesson: an unqualified
    # name can resolve inside the subquery). `overrides_revision_id` must name
    # a revision of the same tenant, match and report; the FK alone bypasses
    # RLS and would otherwise accept another tenant's revision id.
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


def downgrade() -> None:
    # Restoring the weaker checks reopens a known privilege-escalation path,
    # so it must be an explicit owner decision, not a routine rollback.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_security_regression', true), ''
             ) <> 'true' THEN
            RAISE EXCEPTION
              '0018 downgrade reopens the relevance pointer-tie hole; set '
              'app.allow_security_regression=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # Exact 0016 formulations. This only replaces pg_policy metadata: no
    # revision row is updated or deleted, so immutable history is intact.
    op.execute("DROP POLICY IF EXISTS matches_update ON relevance.matches")
    op.execute(
        """
        CREATE POLICY matches_update ON relevance.matches FOR UPDATE
        USING (customer_id = ANY (app.current_customer_ids()))
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND (current_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM relevance.match_revisions mr
            WHERE mr.id = current_revision_id AND mr.customer_id = matches.customer_id))
          AND (effective_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM relevance.match_revisions mr
            WHERE mr.id = effective_revision_id AND mr.customer_id = matches.customer_id))
        )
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
            SELECT 1 FROM relevance.matches m WHERE m.id = match_id
            AND m.customer_id = match_revisions.customer_id
            AND m.report_id = match_revisions.report_id)
          AND (profile_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.profile_revisions p
            WHERE p.id = profile_revision_id
            AND p.customer_id = match_revisions.customer_id))
          AND (pir_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.pir_revisions p
            WHERE p.id = pir_revision_id
            AND p.customer_id = match_revisions.customer_id))
          AND (inventory_revision_id IS NULL OR EXISTS (
            SELECT 1 FROM customers.inventory_revisions i
            WHERE i.id = inventory_revision_id
            AND i.customer_id = match_revisions.customer_id))
        )
        """
    )
