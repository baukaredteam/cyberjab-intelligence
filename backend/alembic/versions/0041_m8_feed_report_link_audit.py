"""M8-C feed/report link: one server-side commit path and an append-only audit.

The active link already exists as `intel.feed_items.report_id` (0035) and is
returned by `intel.authorized_feed_items`, so this migration never rewrites an
immutable feed row. It adds only:

* `intel.commit_feed_report_revision(...)`, the single SECURITY DEFINER write
  path into `intelligence.*` for feed ingestion. It mirrors
  `operations.commit_report_revision` but is gated on the transaction-local
  `app.feed_ingest` service flag, a non-empty customer scope, a `feed:`
  source key and a lowercase sha256 digest; a feed fetch is an analyst-scoped
  action, not an operator one.
* `intel.feed_report_link_events`, an append-only journal of each resolution
  (`LINKED` or `NO_MATCH`), with forced row security and an INSERT-only grant.
* `intel.authorized_feed_report_events(scope_key, customer_ids)`, the read
  projection that intersects the caller ids with `app.current_customer_ids()`
  and derives the revision number from the linked revision.

The downgrade guard runs before any DDL and requires `app.allow_m8_c_drop=true`
while any event row exists. A waived downgrade drops only the objects created
here; active `feed_items.report_id` values and report revisions stay intact.

Revision ID: 0041
Revises: 0040
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

EVENTS = "intel.feed_report_link_events"
AUTHORIZED_EVENTS = "intel.authorized_feed_report_events(text, uuid[])"
COMMIT = (
    "intel.commit_feed_report_revision(uuid, text, text, text, text[], text, "
    "text[], text[], text, text)"
)
FUNCTIONS = (AUTHORIZED_EVENTS, COMMIT)
STATUSES = ("LINKED", "NO_MATCH")


def _events_table() -> None:
    op.create_table(
        "feed_report_link_events",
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
                "customers.organizations.id", name="fk_intel_link_customer"
            ),
            nullable=False,
        ),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column("feed_item_digest", sa.String(64), nullable=False),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("intelligence.reports.id", name="fk_intel_link_report"),
        ),
        sa.Column("report_digest", sa.String(64)),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"status IN ({', '.join(repr(value) for value in STATUSES)})",
            name="ck_intel_link_status",
        ),
        sa.CheckConstraint(
            "char_length(feed_item_digest) = 64", name="ck_intel_link_feed_digest"
        ),
        sa.CheckConstraint(
            "report_digest IS NULL OR char_length(report_digest) = 64",
            name="ck_intel_link_report_digest",
        ),
        # A LINKED event always names its report and digest; NO_MATCH never does.
        sa.CheckConstraint(
            "(status = 'LINKED') = "
            "(report_id IS NOT NULL AND report_digest IS NOT NULL)",
            name="ck_intel_link_report_presence",
        ),
        schema="intel",
    )
    op.execute(
        "CREATE INDEX ix_intel_link_customer "
        "ON intel.feed_report_link_events (customer_id, created_at DESC, id)"
    )
    op.execute(
        "CREATE INDEX ix_intel_link_feed_digest "
        "ON intel.feed_report_link_events (customer_id, feed_item_digest)"
    )
    op.execute(
        "CREATE TRIGGER trg_intel_feed_report_link_events_immutable "
        "BEFORE UPDATE OR DELETE ON intel.feed_report_link_events "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )


def _row_security() -> None:
    op.execute(f"ALTER TABLE {EVENTS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {EVENTS} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY feed_report_link_events_migrator ON {EVENTS} "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    op.execute(
        f"CREATE POLICY feed_report_link_events_insert ON {EVENTS} "
        "FOR INSERT TO cyberjab_app WITH CHECK ("
        "  customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(f"REVOKE ALL ON {EVENTS} FROM cyberjab_app")
    op.execute(f"GRANT INSERT ON {EVENTS} TO cyberjab_app")


def _functions() -> None:
    # The only runtime write path into intelligence.* for feed ingestion. It is
    # gated on the transaction-local `app.feed_ingest` service flag (set only
    # around a feed insert), a non-empty customer scope, a `feed:` source key
    # and a lowercase sha256 digest. It takes the same per-source advisory lock
    # as the operator helper and stores the feed digest as the immutable
    # revision digest so the link is verifiable.
    op.execute(
        """
        CREATE FUNCTION intel.commit_feed_report_revision(
          p_report_id uuid,
          p_source_key text,
          p_title text,
          p_summary text,
          p_affected_platforms text[],
          p_applicability text,
          p_sectors text[],
          p_geography text[],
          p_content_digest text,
          p_source_kind text
        )
        RETURNS TABLE (
          linked_report_id uuid,
          linked_revision_id uuid,
          linked_revision_no integer
        )
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_report_id uuid;
          v_revision_id uuid;
          v_revision_no integer;
        BEGIN
          IF coalesce(current_setting('app.feed_ingest', true), '')
             <> 'true' THEN
            RAISE EXCEPTION
              'feed report link requires the ingestion flag'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          IF coalesce(array_length(app.current_customer_ids(), 1), 0) = 0 THEN
            RAISE EXCEPTION
              'feed report link requires a customer scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          IF p_source_key NOT LIKE 'feed:%' THEN
            RAISE EXCEPTION
              'feed report link requires a feed: source key'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          IF p_content_digest !~ '^[0-9a-f]{64}$' THEN
            RAISE EXCEPTION
              'feed report link requires a lowercase sha256 digest'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          PERFORM pg_advisory_xact_lock(hashtextextended(p_source_key, 0));

          INSERT INTO intelligence.reports (id, source_key)
          VALUES (p_report_id, p_source_key)
          ON CONFLICT (source_key) DO NOTHING;

          SELECT r.id INTO v_report_id
          FROM intelligence.reports r
          WHERE r.source_key = p_source_key;

          SELECT rr.id, rr.revision_no INTO v_revision_id, v_revision_no
          FROM intelligence.report_revisions rr
          WHERE rr.report_id = v_report_id
            AND rr.content_digest = p_content_digest;

          IF v_revision_id IS NULL THEN
            SELECT coalesce(max(rr.revision_no), 0) + 1 INTO v_revision_no
            FROM intelligence.report_revisions rr
            WHERE rr.report_id = v_report_id;

            INSERT INTO intelligence.report_revisions (
              id, report_id, revision_no, title, summary, affected_platforms,
              applicability, sectors, geography, content_digest)
            VALUES (
              gen_random_uuid(), v_report_id, v_revision_no, p_title, p_summary,
              p_affected_platforms::varchar(100)[], p_applicability::varchar(20),
              p_sectors::varchar(100)[], p_geography::varchar(100)[],
              p_content_digest)
            RETURNING id INTO v_revision_id;

            INSERT INTO intelligence.source_refs (
              id, report_revision_id, source_kind, source_key)
            VALUES (
              gen_random_uuid(), v_revision_id, p_source_kind, p_source_key)
            ON CONFLICT (report_revision_id, source_key) DO NOTHING;
          END IF;

          RETURN QUERY SELECT v_report_id, v_revision_id, v_revision_no;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION intel.authorized_feed_report_events(
          p_scope_key text, p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          feed_item_digest text,
          report_id uuid,
          report_digest text,
          status text,
          report_version integer,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intel, pg_catalog
        AS $$
          SELECT e.id, e.customer_id, e.feed_item_digest::text, e.report_id,
                 e.report_digest::text, e.status::text, rr.revision_no,
                 e.created_at
          FROM intel.feed_report_link_events e
          LEFT JOIN intelligence.report_revisions rr
            ON rr.report_id = e.report_id
           AND rr.content_digest = e.report_digest
          WHERE e.scope_key = p_scope_key
            AND e.customer_id = ANY (p_customer_ids)
            AND e.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def upgrade() -> None:
    _events_table()
    _row_security()
    _functions()


def downgrade() -> None:
    # The guard is the first statement of downgrade and runs before any DDL.
    # Alembic leaves the schema intact when it raises.
    op.execute(
        f"""
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m8_c_drop', true), '')
             <> 'true'
             AND EXISTS (SELECT 1 FROM {EVENTS}) THEN
            RAISE EXCEPTION
              '0041 downgrade drops feed report link audit history; set '
              'app.allow_m8_c_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(f"DROP TABLE IF EXISTS {EVENTS}")
