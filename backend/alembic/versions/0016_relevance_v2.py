"""Relevance v2: reassessment provenance and the effective revision (M2-05).

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-06

Existing v1 match revisions are not rewritten. The new columns are nullable so
every historical row keeps meaning; only rules producing `relevance-v2` fill
them. The runtime role may append match revisions/reasons and may move the
match's current/effective pointers, but cannot update or delete immutable rows.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

MATCHES = "relevance.matches"
MATCH_REVISIONS = "relevance.match_revisions"
MATCH_REASONS = "relevance.match_reasons"


def _feed_function_sql(*, effective: bool) -> str:
    revision_join = (
        "COALESCE(m.effective_revision_id, m.current_revision_id)"
        if effective
        else "m.current_revision_id"
    )
    extra_columns = (
        ",\n          sectors text[],\n          geography text[]"
        if effective
        else ""
    )
    extra_values = (
        ",\n                 rr.sectors::text[], rr.geography::text[]"
        if effective
        else ""
    )
    return f"""
        CREATE FUNCTION intelligence.authorized_report_feed()
        RETURNS TABLE (
          customer_id uuid,
          report_id uuid,
          report_revision_id uuid,
          title text,
          summary text,
          affected_platforms text[],
          applicability text,
          outcome text{extra_columns}
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, pg_catalog
        AS $$
          SELECT m.customer_id, rr.report_id, rr.id, rr.title, rr.summary,
                 rr.affected_platforms::text[], rr.applicability::text,
                 mr.outcome::text{extra_values}
          FROM relevance.matches m
          JOIN relevance.match_revisions mr ON mr.id = {revision_join}
          JOIN intelligence.report_revisions rr ON rr.id = mr.report_revision_id
          WHERE m.customer_id = ANY (app.current_customer_ids())
        $$
    """


def _replace_feed_function(*, effective: bool) -> None:
    op.execute("DROP FUNCTION IF EXISTS intelligence.authorized_report_feed()")
    op.execute(_feed_function_sql(effective=effective))
    op.execute(
        "REVOKE ALL ON FUNCTION intelligence.authorized_report_feed() FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION intelligence.authorized_report_feed() TO cyberjab_app"
    )


def upgrade() -> None:
    op.add_column(
        "matches",
        sa.Column("effective_revision_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema="relevance",
    )
    op.execute(
        "ALTER TABLE relevance.matches ADD CONSTRAINT fk_matches_effective_revision "
        "FOREIGN KEY (effective_revision_id) REFERENCES relevance.match_revisions(id) "
        "DEFERRABLE INITIALLY DEFERRED"
    )
    index = "ix_matches_effective_revision"
    op.execute(
        f"CREATE INDEX {index} ON relevance.matches (effective_revision_id) "
        "WHERE effective_revision_id IS NOT NULL"
    )

    for column, target, name in (
        (
            "pir_revision_id",
            "customers.pir_revisions",
            "fk_match_revisions_pir_revision",
        ),
        (
            "inventory_revision_id",
            "customers.inventory_revisions",
            "fk_match_revisions_inventory_revision",
        ),
    ):
        op.add_column(
            "match_revisions",
            sa.Column(column, postgresql.UUID(as_uuid=True), nullable=True),
            schema="relevance",
        )
        op.execute(
            f"ALTER TABLE relevance.match_revisions ADD CONSTRAINT {name} "
            f"FOREIGN KEY ({column}) REFERENCES {target}(id)"
        )

    op.add_column(
        "match_revisions",
        sa.Column("overrides_revision_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema="relevance",
    )
    op.execute(
        "ALTER TABLE relevance.match_revisions "
        "ADD CONSTRAINT fk_match_revisions_overrides_revision "
        "FOREIGN KEY (overrides_revision_id) REFERENCES relevance.match_revisions(id)"
    )

    op.create_check_constraint(
        "ck_match_revisions_actor",
        "match_revisions",
        "actor IN ('system','human')",
        schema="relevance",
    )

    # A v2 revision with incomplete context has no approved profile to point at.
    # The original NOT NULL stays the rule for v1 rows; v2 may use NULL.
    op.alter_column(
        "match_revisions",
        "profile_revision_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
        schema="relevance",
    )

    # 0007 pattern: an append is allowed only for the caller's tenant and only
    # when every referenced revision belongs to that same tenant.
    op.execute(
        "CREATE POLICY matches_insert ON relevance.matches FOR INSERT "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY matches_update ON relevance.matches FOR UPDATE "
        "USING (customer_id = ANY (app.current_customer_ids())) "
        "WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()) "
        "AND (current_revision_id IS NULL OR EXISTS ("
        "SELECT 1 FROM relevance.match_revisions mr "
        "WHERE mr.id = current_revision_id AND mr.customer_id = matches.customer_id)) "
        "AND (effective_revision_id IS NULL OR EXISTS ("
        "SELECT 1 FROM relevance.match_revisions mr "
        "WHERE mr.id = effective_revision_id AND mr.customer_id = matches.customer_id))"
        ")"
    )
    op.execute(
        "CREATE POLICY match_revisions_insert ON relevance.match_revisions FOR INSERT "
        "WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()) "
        "AND EXISTS ("
        "SELECT 1 FROM relevance.matches m WHERE m.id = match_id "
        "AND m.customer_id = match_revisions.customer_id "
        "AND m.report_id = match_revisions.report_id) "
        "AND (profile_revision_id IS NULL OR EXISTS ("
        "SELECT 1 FROM customers.profile_revisions p "
        "WHERE p.id = profile_revision_id "
        "AND p.customer_id = match_revisions.customer_id)) "
        "AND (pir_revision_id IS NULL OR EXISTS ("
        "SELECT 1 FROM customers.pir_revisions p "
        "WHERE p.id = pir_revision_id "
        "AND p.customer_id = match_revisions.customer_id)) "
        "AND (inventory_revision_id IS NULL OR EXISTS ("
        "SELECT 1 FROM customers.inventory_revisions i "
        "WHERE i.id = inventory_revision_id "
        "AND i.customer_id = match_revisions.customer_id))"
        ")"
    )
    op.execute(
        "CREATE POLICY match_reasons_insert ON relevance.match_reasons FOR INSERT "
        "WITH CHECK (EXISTS ("
        "SELECT 1 FROM relevance.match_revisions mr "
        "WHERE mr.id = match_revision_id "
        "AND mr.customer_id = ANY (app.current_customer_ids())))"
    )

    op.execute(f"GRANT INSERT ON {MATCHES} TO cyberjab_app")
    op.execute(f"GRANT INSERT ON {MATCH_REVISIONS} TO cyberjab_app")
    op.execute(f"GRANT INSERT ON {MATCH_REASONS} TO cyberjab_app")
    # Only the two pointer columns are writable; revisions stay immutable.
    op.execute(
        "GRANT UPDATE (current_revision_id, effective_revision_id) "
        f"ON {MATCHES} TO cyberjab_app"
    )

    _replace_feed_function(effective=True)

    # Denial audit needs the tenant of a row RLS hides from the caller. The
    # function exposes only the customer id, never match content.
    op.execute(
        """
        CREATE FUNCTION relevance.match_tenant(match_id uuid)
        RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = relevance, pg_catalog
        AS $$
          SELECT customer_id FROM relevance.matches WHERE id = match_id
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION relevance.match_tenant(uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION relevance.match_tenant(uuid) TO cyberjab_app"
    )

    # Latest report revision for a report the caller already has a match for.
    # This is what an explicit reassessment evaluates, not the revision pinned
    # to the previous match revision.
    op.execute(
        """
        CREATE FUNCTION intelligence.authorized_latest_report(report_id uuid)
        RETURNS TABLE (
          report_id uuid,
          report_revision_id uuid,
          revision_no integer,
          title text,
          summary text,
          affected_platforms text[],
          applicability text,
          sectors text[],
          geography text[],
          content_digest text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, pg_catalog
        AS $$
          SELECT rr.report_id, rr.id, rr.revision_no, rr.title, rr.summary,
                 rr.affected_platforms::text[], rr.applicability::text,
                 rr.sectors::text[], rr.geography::text[],
                 rr.content_digest::text
          FROM intelligence.report_revisions rr
          WHERE rr.report_id = $1
            AND EXISTS (
              SELECT 1 FROM relevance.matches m
              WHERE m.report_id = rr.report_id
                AND m.customer_id = ANY (app.current_customer_ids())
            )
          ORDER BY rr.revision_no DESC
          LIMIT 1
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION intelligence.authorized_latest_report(uuid) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION intelligence.authorized_latest_report(uuid) "
        "TO cyberjab_app"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS intelligence.authorized_latest_report(uuid)")
    op.execute("DROP FUNCTION IF EXISTS relevance.match_tenant(uuid)")
    _replace_feed_function(effective=False)

    op.execute(
        "REVOKE UPDATE (current_revision_id, effective_revision_id) "
        f"ON {MATCHES} FROM cyberjab_app"
    )
    op.execute(f"REVOKE INSERT ON {MATCH_REASONS} FROM cyberjab_app")
    op.execute(f"REVOKE INSERT ON {MATCH_REVISIONS} FROM cyberjab_app")
    op.execute(f"REVOKE INSERT ON {MATCHES} FROM cyberjab_app")

    op.execute("DROP POLICY IF EXISTS match_reasons_insert ON relevance.match_reasons")
    op.execute(
        "DROP POLICY IF EXISTS match_revisions_insert ON relevance.match_revisions"
    )
    op.execute("DROP POLICY IF EXISTS matches_update ON relevance.matches")
    op.execute("DROP POLICY IF EXISTS matches_insert ON relevance.matches")

    # v1 schema cannot represent v2 revision history. Refuse rather than
    # rewrite immutable rows or silently drop PIR/inventory provenance.
    op.execute(
        """
        DO $$
        DECLARE v2_count integer;
        BEGIN
          SELECT count(*) INTO v2_count
          FROM relevance.match_revisions
          WHERE rule_version = 'relevance-v2';
          IF v2_count > 0 THEN
            RAISE EXCEPTION
              '0016 downgrade refused: % relevance-v2 match revisions exist; '
              'export and remove them (and dependent analyses) first',
              v2_count;
          END IF;
        END
        $$
        """
    )
    op.alter_column(
        "match_revisions",
        "profile_revision_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
        schema="relevance",
    )

    op.drop_constraint(
        "ck_match_revisions_actor", "match_revisions", schema="relevance", type_="check"
    )
    op.drop_constraint(
        "fk_match_revisions_overrides_revision",
        "match_revisions",
        schema="relevance",
        type_="foreignkey",
    )
    op.drop_column("match_revisions", "overrides_revision_id", schema="relevance")
    op.drop_constraint(
        "fk_match_revisions_inventory_revision",
        "match_revisions",
        schema="relevance",
        type_="foreignkey",
    )
    op.drop_column("match_revisions", "inventory_revision_id", schema="relevance")
    op.drop_constraint(
        "fk_match_revisions_pir_revision",
        "match_revisions",
        schema="relevance",
        type_="foreignkey",
    )
    op.drop_column("match_revisions", "pir_revision_id", schema="relevance")

    op.execute("DROP INDEX IF EXISTS relevance.ix_matches_effective_revision")
    op.drop_constraint(
        "fk_matches_effective_revision",
        "matches",
        schema="relevance",
        type_="foreignkey",
    )
    op.drop_column("matches", "effective_revision_id", schema="relevance")
