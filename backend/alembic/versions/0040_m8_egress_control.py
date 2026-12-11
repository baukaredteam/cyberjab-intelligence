"""M8-A egress control plane: per-source policy and append-only audit.

`intel.mcp_sources` gains a second, independent `egress_enabled` flag plus a
destination allowlist, a query-profile reference and conservative rate/retry
limits. `intel.mcp_egress_audit` records one row per gated fetch cycle (the
`attempts` column records how many attempts ran) and is append-only for every
role. The runtime role receives INSERT only; every read goes through a
SECURITY DEFINER projection that intersects the caller ids with
`app.current_customer_ids()`.

The downgrade guard runs before any DDL and requires `app.allow_m8_a_drop=true`
while any egress configuration or audit row exists. A waived downgrade drops
only the objects created here; 0035/0039 are not edited in place.

Revision ID: 0040
Revises: 0039
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

MCP_SOURCES = "intel.mcp_sources"
AUDIT = "intel.mcp_egress_audit"
AUTHORIZED_AUDIT = "intel.authorized_egress_audit(text, uuid[])"
AUTHORIZED_POLICY = "intel.authorized_egress_policy(text, uuid[])"
FUNCTIONS = (AUTHORIZED_AUDIT, AUTHORIZED_POLICY)

EGRESS_COLUMNS = {
    "egress_enabled": "boolean NOT NULL DEFAULT false",
    "destination_allowlist": "text[] NOT NULL DEFAULT ARRAY[]::text[]",
    "query_profile_ref": "text NOT NULL DEFAULT ''",
    "max_attempts": "smallint NOT NULL DEFAULT 1",
    "timeout_ms": "integer NOT NULL DEFAULT 5000",
    "rate_per_minute": "integer NOT NULL DEFAULT 6",
    "max_concurrency": "smallint NOT NULL DEFAULT 1",
}

EGRESS_STATUSES = ("ATTEMPTED", "SENT", "OK", "DENIED", "FAILED", "KILLED")
TLP_DECISIONS = ("STORED", "REJECTED", "UNKNOWN")
FAILURE_REASON_MAX = 200
# Non-default limits also mean the source was explicitly configured; a waived
# downgrade must not silently discard them.
DEFAULT_LIMITS = {
    "max_attempts": 1,
    "timeout_ms": 5000,
    "rate_per_minute": 6,
    "max_concurrency": 1,
}


def _columns() -> None:
    for name, definition in EGRESS_COLUMNS.items():
        op.execute(f"ALTER TABLE {MCP_SOURCES} ADD COLUMN {name} {definition}")

    for name, expression in (
        (
            "ck_intel_mcp_egress_allowlist",
            "cardinality(destination_allowlist) <= 16 "
            "AND array_position(destination_allowlist, NULL) IS NULL",
        ),
        ("ck_intel_mcp_egress_profile", "char_length(query_profile_ref) <= 200"),
        ("ck_intel_mcp_egress_attempts", "max_attempts BETWEEN 1 AND 5"),
        ("ck_intel_mcp_egress_timeout", "timeout_ms BETWEEN 100 AND 30000"),
        ("ck_intel_mcp_egress_rate", "rate_per_minute BETWEEN 1 AND 600"),
        ("ck_intel_mcp_egress_concurrency", "max_concurrency BETWEEN 1 AND 8"),
    ):
        op.execute(
            f"ALTER TABLE {MCP_SOURCES} ADD CONSTRAINT {name} CHECK ({expression})"
        )


def _audit_table() -> None:
    op.create_table(
        "mcp_egress_audit",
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
                "customers.organizations.id", name="fk_intel_egress_customer"
            ),
            nullable=False,
        ),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool", sa.String(64), nullable=False),
        sa.Column("query_digest", sa.String(64), nullable=False),
        sa.Column("destination_host", sa.Text, nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column(
            "bytes_out", sa.BigInteger, nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "bytes_in", sa.BigInteger, nullable=False, server_default=sa.text("0")
        ),
        sa.Column("attempts", sa.SmallInteger, nullable=False, server_default=sa.text("1")),
        sa.Column(
            "tlp_decision",
            sa.String(12),
            nullable=False,
            server_default="UNKNOWN",
        ),
        sa.Column("failure_reason", sa.Text),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"status IN ({', '.join(repr(value) for value in EGRESS_STATUSES)})",
            name="ck_intel_egress_status",
        ),
        sa.CheckConstraint(
            f"tlp_decision IN "
            f"({', '.join(repr(value) for value in TLP_DECISIONS)})",
            name="ck_intel_egress_tlp",
        ),
        sa.CheckConstraint(
            "char_length(query_digest) = 64", name="ck_intel_egress_digest"
        ),
        sa.CheckConstraint(
            "char_length(tool) BETWEEN 1 AND 64", name="ck_intel_egress_tool"
        ),
        sa.CheckConstraint(
            "char_length(destination_host) BETWEEN 1 AND 255",
            name="ck_intel_egress_host",
        ),
        sa.CheckConstraint("bytes_out >= 0", name="ck_intel_egress_bytes_out"),
        sa.CheckConstraint("bytes_in >= 0", name="ck_intel_egress_bytes_in"),
        sa.CheckConstraint(
            "attempts BETWEEN 0 AND 100", name="ck_intel_egress_attempts"
        ),
        sa.CheckConstraint(
            f"char_length(failure_reason) <= {FAILURE_REASON_MAX}",
            name="ck_intel_egress_reason",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "source_id"],
            ["intel.mcp_sources.customer_id", "intel.mcp_sources.id"],
            name="fk_intel_egress_source",
        ),
        schema="intel",
    )
    op.execute(
        "CREATE INDEX ix_intel_egress_audit_customer "
        "ON intel.mcp_egress_audit (customer_id, created_at DESC, id)"
    )
    op.execute(
        "CREATE TRIGGER trg_intel_mcp_egress_audit_immutable "
        "BEFORE UPDATE OR DELETE ON intel.mcp_egress_audit "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )


def _functions() -> None:
    op.execute(
        """
        CREATE FUNCTION intel.authorized_egress_audit(
          p_scope_key text, p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          source_id uuid,
          tool text,
          query_digest text,
          destination_host text,
          status text,
          bytes_out bigint,
          bytes_in bigint,
          attempts smallint,
          tlp_decision text,
          failure_reason text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intel, pg_catalog
        AS $$
          SELECT a.id, a.customer_id, a.source_id, a.tool, a.query_digest,
                 a.destination_host, a.status, a.bytes_out, a.bytes_in,
                 a.attempts, a.tlp_decision, a.failure_reason, a.created_at
          FROM intel.mcp_egress_audit a
          WHERE a.scope_key = p_scope_key
            AND a.customer_id = ANY (p_customer_ids)
            AND a.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION intel.authorized_egress_policy(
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
          egress_enabled boolean,
          destination_allowlist text[],
          query_profile_ref text,
          max_attempts smallint,
          timeout_ms integer,
          rate_per_minute integer,
          max_concurrency smallint,
          source_reliability text,
          status text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = intel, pg_catalog
        AS $$
          SELECT s.id, s.customer_id, s.url, s.auth_mode::text,
                 s.auth_secret_ref, s.tool_allowlist, s.sync_schedule,
                 s.enabled, s.egress_enabled, s.destination_allowlist,
                 s.query_profile_ref, s.max_attempts, s.timeout_ms,
                 s.rate_per_minute, s.max_concurrency,
                 s.source_reliability::text, s.status, s.created_at
          FROM intel.mcp_sources s
          WHERE s.scope_key = p_scope_key
            AND s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def _row_security() -> None:
    op.execute(f"ALTER TABLE {AUDIT} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {AUDIT} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY mcp_egress_audit_migrator ON {AUDIT} "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    op.execute(
        f"CREATE POLICY mcp_egress_audit_insert ON {AUDIT} "
        "FOR INSERT TO cyberjab_app WITH CHECK ("
        "  customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(f"REVOKE ALL ON {AUDIT} FROM cyberjab_app")
    op.execute(f"GRANT INSERT ON {AUDIT} TO cyberjab_app")


def upgrade() -> None:
    _columns()
    _audit_table()
    _row_security()
    _functions()


def downgrade() -> None:
    # The guard is the first statement of downgrade and runs before any DDL.
    # Alembic leaves the schema intact when it raises.
    op.execute(
        f"""
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m8_a_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM intel.mcp_egress_audit)
               OR EXISTS (
                 SELECT 1 FROM intel.mcp_sources
                 WHERE egress_enabled
                    OR cardinality(destination_allowlist) > 0
                    OR query_profile_ref <> ''
                    OR max_attempts <> {DEFAULT_LIMITS["max_attempts"]}
                    OR timeout_ms <> {DEFAULT_LIMITS["timeout_ms"]}
                    OR rate_per_minute <> {DEFAULT_LIMITS["rate_per_minute"]}
                    OR max_concurrency <> {DEFAULT_LIMITS["max_concurrency"]}
               )
             ) THEN
            RAISE EXCEPTION
              '0040 downgrade drops egress policy and audit history; set '
              'app.allow_m8_a_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(f"DROP TABLE IF EXISTS {AUDIT}")
    for column in EGRESS_COLUMNS:
        op.execute(f"ALTER TABLE {MCP_SOURCES} DROP COLUMN IF EXISTS {column}")
