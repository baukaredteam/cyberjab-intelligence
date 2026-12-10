"""M8-F: tenant-safe report revision projection (P2-3).

`intelligence.authorized_latest_report(uuid)` (0017) authorizes by a
report-level `relevance.matches` row, so two tenants holding revisions of one
shared report both receive the newest revision. This migration replaces the
body with a revision-level filter over the append-only
`intel.feed_report_link_events` journal (0041): a revision is the caller's when
a `LINKED` event names its `(report_id, content_digest)` and its `customer_id`
is in `p_customer_ids` intersected with `app.current_customer_ids()`.

A revision without a `LINKED` event (operator path 0023, legacy rows) keeps the
M7 report-level match gate. That is the deliberate OQ-1 limit: operator
revisions stay tenant-neutral until M8-G.

The 2-argument form is the frozen M8-D contract; the 1-argument form stays a
wrapper with the original argument name so `CREATE OR REPLACE` succeeds and M7
callers do not change. Both `LINKED` lookups filter on
`(report_id, report_digest, status)`, so the upgrade adds a supporting index on
that tuple and the waived downgrade drops it again. No data table is altered,
no row is backfilled, and the immutable report tables keep every 0003
invariant.

Revision ID: 0042
Revises: 0041
"""

from __future__ import annotations

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

SCOPED = "intelligence.authorized_latest_report(uuid, uuid[])"
LEGACY = "intelligence.authorized_latest_report(uuid)"
EVENTS = "intel.feed_report_link_events"
# Supports both `LINKED` lookups of the projection: the tenant-scoped EXISTS and
# the tenant-neutral NOT EXISTS that picks the operator fallback.
INDEX = "ix_intel_link_report_digest_status"

# The 0017 body, kept verbatim for a waived downgrade.
ORIGINAL_BODY = """
  SELECT rr.report_id, rr.id, rr.revision_no, rr.title, rr.summary,
         rr.affected_platforms::text[], rr.applicability::text,
         rr.sectors::text[], rr.geography::text[], rr.content_digest::text
  FROM intelligence.report_revisions rr
  WHERE rr.report_id = $1
    AND EXISTS (
      SELECT 1 FROM relevance.matches m
      WHERE m.report_id = rr.report_id
        AND m.customer_id = ANY (app.current_customer_ids())
    )
  ORDER BY rr.revision_no DESC
  LIMIT 1
"""

RETURNS = """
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
"""


def _scoped() -> None:
    # Revision-level association. A feed revision is authorized by its own
    # LINKED event, so M8-D can read a just-ingested report before any
    # relevance.matches row exists. Everything else falls back to the 0017
    # report-level gate, which keeps operator/legacy revisions and M7 working.
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION intelligence.authorized_latest_report(
          p_report_id uuid,
          p_customer_ids uuid[]
        )
        {RETURNS}
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, intel, pg_catalog
        AS $$
          WITH caller AS (
            SELECT DISTINCT unnest(
                     coalesce(p_customer_ids, '{{}}'::uuid[])) AS customer_id
            INTERSECT
            SELECT DISTINCT unnest(app.current_customer_ids())
          )
          SELECT rr.report_id, rr.id, rr.revision_no, rr.title, rr.summary,
                 rr.affected_platforms::text[], rr.applicability::text,
                 rr.sectors::text[], rr.geography::text[],
                 rr.content_digest::text
          FROM intelligence.report_revisions rr
          WHERE rr.report_id = p_report_id
            AND (
              EXISTS (
                SELECT 1 FROM intel.feed_report_link_events e, caller c
                WHERE e.report_id = rr.report_id
                  AND e.report_digest = rr.content_digest
                  AND e.status = 'LINKED'
                  AND e.customer_id = c.customer_id
              )
              OR (
                NOT EXISTS (
                  SELECT 1 FROM intel.feed_report_link_events e
                  WHERE e.report_id = rr.report_id
                    AND e.report_digest = rr.content_digest
                    AND e.status = 'LINKED'
                )
                AND EXISTS (
                  SELECT 1 FROM relevance.matches m, caller c
                  WHERE m.report_id = rr.report_id
                    AND m.customer_id = c.customer_id
                )
              )
            )
          ORDER BY rr.revision_no DESC
          LIMIT 1
        $$
        """
    )


def _legacy_wrapper() -> None:
    # The argument is referenced as $1 because its name shadows the report_id
    # output column.
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION intelligence.authorized_latest_report(
          report_id uuid
        )
        {RETURNS}
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, intel, pg_catalog
        AS $$
          SELECT * FROM intelligence.authorized_latest_report(
            $1, app.current_customer_ids())
        $$
        """
    )


def upgrade() -> None:
    # Append-only journal, so a plain CREATE INDEX (not CONCURRENTLY, which
    # cannot run inside Alembic's transaction) is a short metadata lock.
    # IF NOT EXISTS keeps a partially applied or repeated upgrade idempotent.
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDEX} "
        f"ON {EVENTS} (report_id, report_digest, status)"
    )
    _scoped()
    _legacy_wrapper()
    for function in (SCOPED, LEGACY):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def downgrade() -> None:
    # The guard is the first statement of downgrade and runs before any DDL.
    # Alembic leaves the schema untouched when it raises.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m8_f_drop', true), '')
             <> 'true'
             AND EXISTS (
               SELECT 1 FROM intel.feed_report_link_events
               WHERE status = 'LINKED'
             ) THEN
            RAISE EXCEPTION
              '0042 downgrade restores the cross-tenant function; set '
              'app.allow_m8_f_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    op.execute(f"DROP FUNCTION IF EXISTS {SCOPED}")
    op.execute(f"DROP INDEX IF EXISTS intel.{INDEX}")
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION intelligence.authorized_latest_report(
          report_id uuid
        )
        {RETURNS}
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intelligence, relevance, pg_catalog
        AS $${ORIGINAL_BODY}$$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {LEGACY} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LEGACY} TO cyberjab_app")
