"""Generic MCP feed sources, immutable feed items and Admiralty ratings (M7-A).

`intel.mcp_sources` is a per-customer configuration of one MCP source: a URL,
an authentication mode (`cimd_oauth` or `token_header`), a Vault reference (never
the secret), a closed generic tool allowlist and a sync schedule. It is disabled
by default, so creating a source cannot cause egress.

`intel.feed_sources` is the channel that belongs to one source configuration.
`intel.feed_items` is immutable: `UNIQUE(source_id, external_id, content_digest)`
makes a repeated fetch idempotent while a changed body still becomes a new row.
`intel.feed_item_ratings` is append-only: a `PROPOSAL` row (rule or AI) and a
human `DECISION` row are separate records, and the decision references exactly
one proposal. No row can be updated or deleted.

The runtime role receives INSERT only. Every read goes through a SECURITY
DEFINER projection with a fixed `search_path`; each projection intersects the
caller-supplied ids with the server-set `app.current_customer_ids()`. The only
runtime mutation of configuration is `intel.set_mcp_source_enabled`, which can
change just `enabled`/`status` inside the same scope. Cross-tenant references are
also refused by composite foreign keys.

The downgrade guard runs before any DDL and requires `app.allow_m7_a_drop=true`
while any M7-A row exists. A waived downgrade drops only this schema; the
forward path is a repeated `upgrade head`, which recreates empty tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

MCP_SOURCES = "intel.mcp_sources"
FEED_SOURCES = "intel.feed_sources"
FEED_ITEMS = "intel.feed_items"
RATINGS = "intel.feed_item_ratings"
TABLES = (MCP_SOURCES, FEED_SOURCES, FEED_ITEMS, RATINGS)

AUTHORIZED_MCP = "intel.authorized_mcp_sources(text, uuid[])"
AUTHORIZED_FEED_SOURCES = "intel.authorized_feed_sources(text, uuid[])"
AUTHORIZED_FEED_ITEMS = "intel.authorized_feed_items(text, uuid[])"
AUTHORIZED_RATINGS = "intel.authorized_feed_ratings(text, uuid[])"
SET_ENABLED = "intel.set_mcp_source_enabled(text, uuid[], uuid, boolean)"
FUNCTIONS = (
    AUTHORIZED_MCP,
    AUTHORIZED_FEED_SOURCES,
    AUTHORIZED_FEED_ITEMS,
    AUTHORIZED_RATINGS,
    SET_ENABLED,
)

SOURCE_RELIABILITIES = ("A", "B", "C", "D", "E", "F")
AUTH_MODES = ("cimd_oauth", "token_header")


def _immutable(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table.replace('.', '_')}_immutable "
        f"BEFORE UPDATE OR DELETE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )


def _functions() -> None:
    op.execute(
        """
        CREATE FUNCTION intel.authorized_mcp_sources(
          p_scope_key text, p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          url text,
          auth_mode text,
          auth_secret_ref text,
          tool_allowlist text[],
          sync_schedule text,
          enabled boolean,
          source_reliability text,
          status text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intel, pg_catalog
        AS $$
          SELECT s.id, s.customer_id, s.url, s.auth_mode::text,
                 s.auth_secret_ref, s.tool_allowlist, s.sync_schedule,
                 s.enabled, s.source_reliability::text, s.status, s.created_at
          FROM intel.mcp_sources s
          WHERE s.scope_key = p_scope_key
            AND s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION intel.authorized_feed_sources(
          p_scope_key text, p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          mcp_source_id uuid,
          channel_key text,
          source_reliability text,
          status text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intel, pg_catalog
        AS $$
          SELECT f.id, f.customer_id, f.mcp_source_id, f.channel_key,
                 f.source_reliability::text, f.status, f.created_at
          FROM intel.feed_sources f
          WHERE f.scope_key = p_scope_key
            AND f.customer_id = ANY (p_customer_ids)
            AND f.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION intel.authorized_feed_items(
          p_scope_key text, p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          source_id uuid,
          external_id text,
          content_digest text,
          raw jsonb,
          tlp text,
          published_at timestamptz,
          fetched_at timestamptz,
          report_id uuid
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intel, pg_catalog
        AS $$
          SELECT i.id, i.customer_id, i.source_id, i.external_id,
                 i.content_digest::text, i.raw, i.tlp, i.published_at,
                 i.fetched_at, i.report_id
          FROM intel.feed_items i
          WHERE i.scope_key = p_scope_key
            AND i.customer_id = ANY (p_customer_ids)
            AND i.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION intel.authorized_feed_ratings(
          p_scope_key text, p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          item_id uuid,
          record_kind text,
          proposal_id uuid,
          source_reliability text,
          credibility text,
          proposed_by text,
          author_id uuid,
          decided_by uuid,
          decision text,
          rationale text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intel, pg_catalog
        AS $$
          SELECT r.id, r.customer_id, r.item_id, r.record_kind, r.proposal_id,
                 r.source_reliability::text, r.credibility::text, r.proposed_by,
                 r.author_id, r.decided_by, r.decision, r.rationale, r.created_at
          FROM intel.feed_item_ratings r
          WHERE r.scope_key = p_scope_key
            AND r.customer_id = ANY (p_customer_ids)
            AND r.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION intel.set_mcp_source_enabled(
          p_scope_key text,
          p_customer_ids uuid[],
          p_source_id uuid,
          p_enabled boolean
        )
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = intel, pg_catalog
        AS $$
        DECLARE
          changed integer;
        BEGIN
          UPDATE intel.mcp_sources s
             SET enabled = p_enabled,
                 status = CASE WHEN p_enabled THEN 'ACTIVE' ELSE 'PAUSED' END
           WHERE s.id = p_source_id
             AND s.scope_key = p_scope_key
             AND s.customer_id = ANY (p_customer_ids)
             AND s.customer_id = ANY (app.current_customer_ids());
          GET DIAGNOSTICS changed = ROW_COUNT;
          IF changed = 0 THEN
            RETURN false;
          END IF;
          -- The feed channel row is immutable; the configuration row is the
          -- single authority for enabled/disabled.
          RETURN true;
        END
        $$
        """
    )
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def upgrade() -> None:
    op.execute("CREATE SCHEMA intel")
    op.execute("GRANT USAGE ON SCHEMA intel TO cyberjab_app")
    # Schema-scoped REVOKE is a no-op in PostgreSQL; only the global form removes
    # the built-in EXECUTE grant on every function the migrator creates.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator "
        "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
    )

    op.create_table(
        "mcp_sources",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("customers.organizations.id", name="fk_intel_mcp_customer"),
            nullable=False,
        ),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("auth_mode", sa.String(20), nullable=False),
        sa.Column("auth_secret_ref", sa.Text, nullable=False),
        sa.Column("tool_allowlist", postgresql.ARRAY(sa.Text), nullable=False),
        sa.Column("sync_schedule", sa.String(80), nullable=False),
        sa.Column(
            "enabled", sa.Boolean, nullable=False, server_default=sa.text("false")
        ),
        sa.Column("source_reliability", sa.String(1), nullable=False),
        sa.Column(
            "status", sa.String(10), nullable=False, server_default="ACTIVE"
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"auth_mode IN ({', '.join(repr(value) for value in AUTH_MODES)})",
            name="ck_intel_mcp_auth_mode",
        ),
        sa.CheckConstraint(
            "url LIKE 'https://%' AND char_length(url) <= 2048",
            name="ck_intel_mcp_url",
        ),
        sa.CheckConstraint(
            "auth_secret_ref LIKE 'vault://%' "
            "AND char_length(auth_secret_ref) <= 300",
            name="ck_intel_mcp_secret_ref",
        ),
        sa.CheckConstraint(
            "cardinality(tool_allowlist) BETWEEN 1 AND 32 "
            "AND array_position(tool_allowlist, NULL) IS NULL",
            name="ck_intel_mcp_allowlist",
        ),
        sa.CheckConstraint(
            "char_length(sync_schedule) BETWEEN 1 AND 80",
            name="ck_intel_mcp_schedule",
        ),
        sa.CheckConstraint(
            f"source_reliability IN "
            f"({', '.join(repr(value) for value in SOURCE_RELIABILITIES)})",
            name="ck_intel_mcp_reliability",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'PAUSED')", name="ck_intel_mcp_status"
        ),
        sa.UniqueConstraint(
            "customer_id", "url", "auth_mode", name="uq_intel_mcp_source"
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_intel_mcp_customer_id"
        ),
        schema="intel",
    )

    op.create_table(
        "feed_sources",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column("mcp_source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("channel_key", sa.String(80), nullable=False),
        sa.Column("source_reliability", sa.String(1), nullable=False),
        sa.Column(
            "status", sa.String(10), nullable=False, server_default="ACTIVE"
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"source_reliability IN "
            f"({', '.join(repr(value) for value in SOURCE_RELIABILITIES)})",
            name="ck_intel_feed_reliability",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'PAUSED')", name="ck_intel_feed_status"
        ),
        sa.CheckConstraint(
            "char_length(channel_key) BETWEEN 1 AND 80",
            name="ck_intel_feed_channel",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "mcp_source_id"],
            ["intel.mcp_sources.customer_id", "intel.mcp_sources.id"],
            name="fk_intel_feed_source",
        ),
        sa.UniqueConstraint(
            "customer_id", "mcp_source_id", "channel_key",
            name="uq_intel_feed_channel",
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_intel_feed_customer_id"
        ),
        schema="intel",
    )

    op.create_table(
        "feed_items",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("external_id", sa.String(300), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("raw", postgresql.JSONB, nullable=False),
        sa.Column("tlp", sa.String(20)),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("intelligence.reports.id", name="fk_intel_item_report"),
        ),
        sa.CheckConstraint(
            "char_length(external_id) BETWEEN 1 AND 300",
            name="ck_intel_item_external",
        ),
        sa.CheckConstraint(
            "char_length(content_digest) = 64", name="ck_intel_item_digest"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(raw) = 'object'", name="ck_intel_item_raw"
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "source_id"],
            ["intel.feed_sources.customer_id", "intel.feed_sources.id"],
            name="fk_intel_item_feed",
        ),
        sa.UniqueConstraint(
            "source_id", "external_id", "content_digest",
            name="uq_intel_item_exact",
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_intel_item_customer_id"
        ),
        schema="intel",
    )

    op.create_table(
        "feed_item_ratings",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("record_kind", sa.String(10), nullable=False),
        sa.Column("proposal_id", postgresql.UUID(as_uuid=True)),
        sa.Column("source_reliability", sa.String(1), nullable=False),
        sa.Column("credibility", sa.String(1), nullable=False),
        sa.Column("proposed_by", sa.String(4), nullable=False),
        sa.Column("author_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("decided_by", postgresql.UUID(as_uuid=True)),
        sa.Column("decision", sa.String(10)),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"source_reliability IN "
            f"({', '.join(repr(value) for value in SOURCE_RELIABILITIES)})",
            name="ck_intel_rating_reliability",
        ),
        sa.CheckConstraint(
            "credibility IN ('1', '2', '3', '4', '5', '6')",
            name="ck_intel_rating_credibility",
        ),
        sa.CheckConstraint(
            "proposed_by IN ('rule', 'ai')", name="ck_intel_rating_proposed_by"
        ),
        sa.CheckConstraint(
            "record_kind IN ('PROPOSAL', 'DECISION')",
            name="ck_intel_rating_kind",
        ),
        sa.CheckConstraint(
            "("
            "  record_kind = 'PROPOSAL' AND decision IS NULL "
            "  AND decided_by IS NULL AND proposal_id IS NULL"
            ") OR ("
            "  record_kind = 'DECISION' AND decision IN ('ACCEPTED', 'REJECTED') "
            "  AND decided_by IS NOT NULL AND proposal_id IS NOT NULL"
            ")",
            name="ck_intel_rating_shape",
        ),
        sa.CheckConstraint(
            "char_length(rationale) BETWEEN 1 AND 2000",
            name="ck_intel_rating_rationale",
        ),
        sa.CheckConstraint(
            "char_length(content_digest) = 64",
            name="ck_intel_rating_digest",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "item_id"],
            ["intel.feed_items.customer_id", "intel.feed_items.id"],
            name="fk_intel_rating_item",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "proposal_id"],
            ["intel.feed_item_ratings.customer_id", "intel.feed_item_ratings.id"],
            name="fk_intel_rating_proposal",
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["identity.users.id"], name="fk_intel_rating_author"
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["identity.users.id"], name="fk_intel_rating_decided_by"
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_intel_rating_customer_id"
        ),
        schema="intel",
    )

    op.execute(
        "CREATE INDEX ix_intel_feed_items_customer "
        "ON intel.feed_items (customer_id, fetched_at DESC, id)"
    )
    op.execute(
        "CREATE INDEX ix_intel_feed_ratings_item "
        "ON intel.feed_item_ratings (item_id, created_at, id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_intel_rating_proposal_content "
        "ON intel.feed_item_ratings (item_id, proposed_by, content_digest) "
        "WHERE record_kind = 'PROPOSAL'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_intel_rating_decision "
        "ON intel.feed_item_ratings (proposal_id) "
        "WHERE record_kind = 'DECISION'"
    )

    # Configuration columns are immutable; enabled/status change only through
    # the definer mutation below, so no role needs a direct UPDATE grant.
    op.execute(
        """
        CREATE FUNCTION intel.guard_mcp_source_immutable()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = intel, pg_catalog
        AS $$
        BEGIN
          IF NEW.url IS DISTINCT FROM OLD.url
             OR NEW.auth_mode IS DISTINCT FROM OLD.auth_mode
             OR NEW.auth_secret_ref IS DISTINCT FROM OLD.auth_secret_ref
             OR NEW.tool_allowlist IS DISTINCT FROM OLD.tool_allowlist
             OR NEW.sync_schedule IS DISTINCT FROM OLD.sync_schedule
             OR NEW.source_reliability IS DISTINCT FROM OLD.source_reliability
             OR NEW.customer_id IS DISTINCT FROM OLD.customer_id
             OR NEW.scope_key IS DISTINCT FROM OLD.scope_key THEN
            RAISE EXCEPTION
              'mcp source configuration is immutable except enabled/status'
              USING ERRCODE = '23514';
          END IF;
          NEW.updated_at := now();
          RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_intel_mcp_sources_immutable "
        "BEFORE UPDATE OR DELETE ON intel.mcp_sources "
        "FOR EACH ROW EXECUTE FUNCTION intel.guard_mcp_source_immutable()"
    )
    for table in (FEED_SOURCES, FEED_ITEMS, RATINGS):
        _immutable(table)

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_insert ON {table} "
            "FOR INSERT TO cyberjab_app WITH CHECK ("
            "  customer_id = ANY (app.current_customer_ids()))"
        )
        op.execute(f"REVOKE ALL ON {table} FROM cyberjab_app")
        op.execute(f"GRANT INSERT ON {table} TO cyberjab_app")

    _functions()


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. A waived downgrade discards only the intel schema.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m7_a_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM intel.mcp_sources)
               OR EXISTS (SELECT 1 FROM intel.feed_sources)
               OR EXISTS (SELECT 1 FROM intel.feed_items)
               OR EXISTS (SELECT 1 FROM intel.feed_item_ratings)
             ) THEN
            RAISE EXCEPTION
              '0035 downgrade drops feed items and Admiralty history; set '
              'app.allow_m7_a_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(f"DROP TABLE IF EXISTS {RATINGS}")
    op.execute(f"DROP TABLE IF EXISTS {FEED_ITEMS}")
    op.execute(f"DROP TABLE IF EXISTS {FEED_SOURCES}")
    # Dropping the table removes the trigger, which is the guard function's
    # only dependent object.
    op.execute(f"DROP TABLE IF EXISTS {MCP_SOURCES}")
    op.execute(
        "DROP FUNCTION IF EXISTS intel.guard_mcp_source_immutable()"
    )
    op.execute("DROP SCHEMA IF EXISTS intel")
