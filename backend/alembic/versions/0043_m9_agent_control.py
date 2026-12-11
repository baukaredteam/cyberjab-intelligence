"""M9 agent control layer: sessions, analyst keys and the enabled flag.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-11

Purely additive DDL on top of the immutable M7-C agent studio (0037):

* `agents.agent_sessions` — one append-only companion row per `agent_runs`
  row. `agent_id` is the stable `definition_id`, the run tie is a composite
  foreign key to `(customer_id, id)` and `uq_agents_runs_idempotency`, so a
  replay cannot create a second session. Only terminal orchestration statuses
  live here; `queued`/`running` stay in the in-process pool (M9-04).
* `agents.analyst_keys` — one `vault://` reference per `(customer_id,
  user_id)`. A raw key is refused by the CHECK; the app role can only read it
  through `agents.authorized_analyst_keys` and write it through
  `agents.upsert_analyst_key`, both SECURITY DEFINER.
* `agents.agent_enabled` — a separate toggle table. `agent_definitions` is
  never altered for it, so approved versions stay immutable.

Every table is ENABLE+FORCE RLS with a `cyberjab_migrator` policy. The app
role gets no direct table privilege on any of the three: reads go through
SECURITY DEFINER projections with a fixed `search_path` that intersect the
caller-supplied ids with `app.current_customer_ids()`, and sessions are
additionally filtered by `app.current_user_id()`. Writes go through
SECURITY DEFINER functions only.

`agent_sessions` is guarded by `app.forbid_mutation()` like the 0037 tables.
`analyst_keys` and `agent_enabled` stay mutable: key rotation and the toggle
are the only writes they accept, and neither may rewrite a definition version
or a run.

The role CHECK on `agents.agent_definitions` is widened with `log_parser` and
`field_mapper` (M9-03 maps role to tools in Python). No version is rewritten,
no row is backfilled.

The downgrade guard runs before any DDL: `app.allow_m9_drop=true` is required
while any session, key, toggle row or widened role row exists. A waived
downgrade drops only the 0043 objects and restores the 0037 role CHECK.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

SESSIONS = "agents.agent_sessions"
ANALYST_KEYS = "agents.analyst_keys"
AGENT_ENABLED = "agents.agent_enabled"
TABLES = (SESSIONS, ANALYST_KEYS, AGENT_ENABLED)

DEFINITIONS = "agents.agent_definitions"
RUNS = "agents.agent_runs"

AUTHORIZED_SESSIONS = "agents.authorized_sessions(uuid[])"
INSERT_SESSION = (
    "agents.insert_session_for_run("
    "uuid, uuid, uuid, integer, uuid, uuid, uuid, text, text, text, text, integer)"
)
AUTHORIZED_ANALYST_KEYS = "agents.authorized_analyst_keys(uuid[])"
UPSERT_ANALYST_KEY = "agents.upsert_analyst_key(uuid, text)"
AUTHORIZED_AGENT_ENABLED = "agents.authorized_agent_enabled(uuid[])"
SET_AGENT_ENABLED = "agents.set_agent_enabled(uuid, uuid, boolean)"

BASE_ROLES = (
    "intel_ingest_triager",
    "field_onboarding",
    "hypothesis_generator",
    "hunt_planner",
)
AGENT_ROLES = (*BASE_ROLES, "log_parser", "field_mapper")
SESSION_STATUSES = ("completed", "failed", "budget_stopped", "cancelled")

# The frozen application contract from `cloud_model_config.py`: `vault://` plus
# a non-empty path. The database keeps the wider section 4 bound (300 bytes)
# because the app-side 200-character body is the stricter of the two.
VAULT_REF = (
    "api_key_ref LIKE 'vault://%' "
    "AND char_length(api_key_ref) <= 300 "
    "AND api_key_ref ~ '^vault://[A-Za-z0-9._/-]+$'"
)


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(repr(value) for value in values)


def _projections() -> None:
    # Session reads: tenant scope plus the owning analyst. The projection never
    # exposes the ref itself, only its presence, matching AgentSessionOut.
    op.execute(
        f"""
        CREATE FUNCTION {AUTHORIZED_SESSIONS.split('(')[0]}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          agent_id uuid,
          definition_version integer,
          worker_id uuid,
          run_id uuid,
          user_id uuid,
          api_key_ref_present boolean,
          input_digest text,
          output_digest text,
          status text,
          cost_tokens integer,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT s.id, s.customer_id, s.agent_id, s.definition_version,
                 s.worker_id, s.run_id, s.user_id, true,
                 s.input_digest::text, s.output_digest::text, s.status,
                 s.cost_tokens, s.created_at
          FROM agents.agent_sessions s
          WHERE s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
            AND s.user_id = app.current_user_id()
        $$
        """
    )

    # One session per run, written in the same transaction as the run. The
    # definer checks that the run is the caller's own by every id component,
    # so a forged run/worker/definition tuple cannot attach a session.
    op.execute(
        f"""
        CREATE FUNCTION {INSERT_SESSION.split('(')[0]}(
          p_id uuid,
          p_customer_id uuid,
          p_agent_id uuid,
          p_definition_version integer,
          p_worker_id uuid,
          p_run_id uuid,
          p_user_id uuid,
          p_api_key_ref text,
          p_input_digest text,
          p_output_digest text,
          p_status text,
          p_cost_tokens integer
        )
        RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_id uuid;
        BEGIN
          IF p_api_key_ref IS NULL
             OR char_length(p_api_key_ref) > 300
             OR p_api_key_ref !~ '^vault://[A-Za-z0-9._/-]+$' THEN
            RAISE EXCEPTION
              'analyst api key must be a vault:// reference'
              USING ERRCODE = 'check_violation';
          END IF;
          IF NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION
              'session belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_user_id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION
              'session belongs to another user'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NOT EXISTS (
            SELECT 1
            FROM agents.authorized_runs(app.current_customer_ids()) r
            WHERE r.id = p_run_id
              AND r.customer_id = p_customer_id
              AND r.worker_id = p_worker_id
              AND r.definition_id = p_agent_id
              AND r.definition_version = p_definition_version
              AND r.input_digest = p_input_digest
          ) THEN
            RAISE EXCEPTION
              'run is not the caller''s'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          INSERT INTO agents.agent_sessions (
            id, customer_id, agent_id, definition_version, worker_id, run_id,
            user_id, api_key_ref, input_digest, output_digest, status,
            cost_tokens
          ) VALUES (
            p_id, p_customer_id, p_agent_id, p_definition_version, p_worker_id,
            p_run_id, p_user_id, p_api_key_ref, p_input_digest, p_output_digest,
            p_status, p_cost_tokens
          )
          RETURNING id INTO v_id;
          RETURN v_id;
        END
        $$
        """
    )

    # Key reads: the caller's own row only, inside the current tenant scope.
    op.execute(
        f"""
        CREATE FUNCTION {AUTHORIZED_ANALYST_KEYS.split('(')[0]}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          customer_id uuid,
          user_id uuid,
          api_key_ref text,
          updated_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT k.customer_id, k.user_id, k.api_key_ref, k.updated_at
          FROM agents.analyst_keys k
          WHERE k.customer_id = ANY (p_customer_ids)
            AND k.customer_id = ANY (app.current_customer_ids())
            AND k.user_id = app.current_user_id()
        $$
        """
    )

    # Key writes: the ref is validated here as well as by the CHECK, and the
    # owner is always the server-set user, never a caller-supplied id.
    op.execute(
        f"""
        CREATE FUNCTION {UPSERT_ANALYST_KEY.split('(')[0]}(
          p_customer_id uuid,
          p_api_key_ref text
        )
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_user_id uuid := app.current_user_id();
        BEGIN
          IF v_user_id IS NULL THEN
            RAISE EXCEPTION
              'analyst key write needs an authenticated user'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_api_key_ref IS NULL
             OR char_length(p_api_key_ref) > 300
             OR p_api_key_ref !~ '^vault://[A-Za-z0-9._/-]+$' THEN
            RAISE EXCEPTION
              'analyst api key must be a vault:// reference'
              USING ERRCODE = 'check_violation';
          END IF;
          IF NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION
              'analyst key belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          INSERT INTO agents.analyst_keys (
            customer_id, user_id, api_key_ref
          ) VALUES (
            p_customer_id, v_user_id, p_api_key_ref
          )
          ON CONFLICT (customer_id, user_id)
          DO UPDATE SET api_key_ref = EXCLUDED.api_key_ref,
                        updated_at = now();
          RETURN p_api_key_ref;
        END
        $$
        """
    )

    op.execute(
        f"""
        CREATE FUNCTION {AUTHORIZED_AGENT_ENABLED.split('(')[0]}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          customer_id uuid,
          definition_id uuid,
          enabled boolean,
          updated_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT e.customer_id, e.definition_id, e.enabled, e.updated_at
          FROM agents.agent_enabled e
          WHERE e.customer_id = ANY (p_customer_ids)
            AND e.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )

    # The role check (REVIEWER/admin) stays in the application; the definer
    # only guarantees tenant scope and the upsert semantics.
    op.execute(
        f"""
        CREATE FUNCTION {SET_AGENT_ENABLED.split('(')[0]}(
          p_customer_id uuid,
          p_definition_id uuid,
          p_enabled boolean
        )
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION
              'agent toggle belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          INSERT INTO agents.agent_enabled (
            customer_id, definition_id, enabled
          ) VALUES (
            p_customer_id, p_definition_id, p_enabled
          )
          ON CONFLICT (customer_id, definition_id)
          DO UPDATE SET enabled = EXCLUDED.enabled, updated_at = now();
          RETURN p_enabled;
        END
        $$
        """
    )

    for function in (
        AUTHORIZED_SESSIONS,
        INSERT_SESSION,
        AUTHORIZED_ANALYST_KEYS,
        UPSERT_ANALYST_KEY,
        AUTHORIZED_AGENT_ENABLED,
        SET_AGENT_ENABLED,
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def upgrade() -> None:
    op.create_table(
        "agent_sessions",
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
                "customers.organizations.id", name="fk_agents_sessions_customer"
            ),
            nullable=False,
        ),
        # Stable logical agent identity: the definition id, never the worker id.
        sa.Column("agent_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("definition_version", sa.Integer, nullable=False),
        sa.Column("worker_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_agents_sessions_user"),
            nullable=False,
        ),
        sa.Column("api_key_ref", sa.Text, nullable=False),
        sa.Column("input_digest", sa.String(64), nullable=False),
        sa.Column("output_digest", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("cost_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "definition_version >= 1", name="ck_agents_sessions_version"
        ),
        sa.CheckConstraint(VAULT_REF, name="ck_agents_sessions_api_key_ref"),
        sa.CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'", name="ck_agents_sessions_input_digest"
        ),
        sa.CheckConstraint(
            "output_digest IS NULL OR output_digest ~ '^[0-9a-f]{64}$'",
            name="ck_agents_sessions_output_digest",
        ),
        sa.CheckConstraint(
            f"status IN ({_sql_list(SESSION_STATUSES)})",
            name="ck_agents_sessions_status",
        ),
        sa.CheckConstraint("cost_tokens >= 0", name="ck_agents_sessions_cost"),
        # Exactly one session per run, tied to the immutable run row.
        sa.ForeignKeyConstraint(
            ["customer_id", "run_id"],
            ["agents.agent_runs.customer_id", "agents.agent_runs.id"],
            name="fk_agents_sessions_run",
        ),
        # The replay key is the run idempotency key itself (0037:529-533).
        sa.ForeignKeyConstraint(
            ["customer_id", "worker_id", "input_digest", "definition_version"],
            [
                "agents.agent_runs.customer_id",
                "agents.agent_runs.worker_id",
                "agents.agent_runs.input_digest",
                "agents.agent_runs.definition_version",
            ],
            name="fk_agents_sessions_run_idempotency",
        ),
        sa.UniqueConstraint(
            "customer_id", "run_id", name="uq_agents_sessions_run"
        ),
        sa.UniqueConstraint(
            "customer_id",
            "worker_id",
            "input_digest",
            "definition_version",
            name="uq_agents_sessions_idempotency",
        ),
        sa.UniqueConstraint("customer_id", "id", name="uq_agents_sessions_customer"),
        schema="agents",
    )

    op.create_table(
        "analyst_keys",
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_agents_analyst_keys_customer"
            ),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_agents_analyst_keys_user"),
            primary_key=True,
        ),
        sa.Column("api_key_ref", sa.Text, nullable=False),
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
        sa.CheckConstraint(VAULT_REF, name="ck_agents_analyst_keys_ref"),
        schema="agents",
    )

    # The toggle is not a definition version: a separate row keeps every
    # approved version byte-identical.
    op.create_table(
        "agent_enabled",
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_agents_enabled_customer"
            ),
            primary_key=True,
        ),
        sa.Column(
            "definition_id", postgresql.UUID(as_uuid=True), primary_key=True
        ),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema="agents",
    )

    op.execute(
        "CREATE INDEX ix_agents_sessions_customer "
        f"ON {SESSIONS} (customer_id, created_at DESC, id)"
    )

    # Widen the frozen 0037 role CHECK. Rows are not rewritten and the
    # append-only trigger is not involved: this is a constraint change only.
    op.execute(
        f"ALTER TABLE {DEFINITIONS} "
        "DROP CONSTRAINT IF EXISTS ck_agents_definitions_role"
    )
    op.execute(
        f"ALTER TABLE {DEFINITIONS} "
        "ADD CONSTRAINT ck_agents_definitions_role "
        f"CHECK (role IN ({_sql_list(AGENT_ROLES)}))"
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        # The runtime role has no direct table privilege: every read and write
        # goes through a SECURITY DEFINER projection or writer below.
        op.execute(f"REVOKE ALL ON {table} FROM cyberjab_app")

    op.execute(
        f"CREATE TRIGGER trg_{SESSIONS.replace('.', '_')}_immutable "
        f"BEFORE UPDATE OR DELETE ON {SESSIONS} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )

    _projections()


def downgrade() -> None:
    # The guard is the first statement and runs before any DDL; Alembic leaves
    # the schema intact when it raises. Sessions, keys, toggles and the widened
    # roles are all owner-waived drops.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m9_drop', true), '') <> 'true'
             AND (
               EXISTS (SELECT 1 FROM agents.agent_sessions)
               OR EXISTS (SELECT 1 FROM agents.analyst_keys)
               OR EXISTS (SELECT 1 FROM agents.agent_enabled)
               OR EXISTS (
                 SELECT 1 FROM agents.agent_definitions
                 WHERE role IN ('log_parser', 'field_mapper')
               )
             ) THEN
            RAISE EXCEPTION
              '0043 downgrade drops the M9 agent control objects; set '
              'app.allow_m9_drop=true with an owner waiver';
          END IF;
        END
        $$;
        """
    )

    for function in (
        INSERT_SESSION,
        AUTHORIZED_SESSIONS,
        UPSERT_ANALYST_KEY,
        AUTHORIZED_ANALYST_KEYS,
        SET_AGENT_ENABLED,
        AUTHORIZED_AGENT_ENABLED,
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(
        f"DROP TRIGGER IF EXISTS trg_{SESSIONS.replace('.', '_')}_immutable "
        f"ON {SESSIONS}"
    )
    op.execute(f"DROP TABLE IF EXISTS {SESSIONS}")
    op.execute(f"DROP TABLE IF EXISTS {ANALYST_KEYS}")
    op.execute(f"DROP TABLE IF EXISTS {AGENT_ENABLED}")

    # Restore the 0037 role CHECK as NOT VALID: a waived downgrade must not
    # rewrite an immutable definition row that already uses log_parser or
    # field_mapper. Existing rows stay untouched; every new write is checked.
    op.execute(
        f"ALTER TABLE {DEFINITIONS} "
        "DROP CONSTRAINT IF EXISTS ck_agents_definitions_role"
    )
    op.execute(
        f"ALTER TABLE {DEFINITIONS} "
        "ADD CONSTRAINT ck_agents_definitions_role "
        f"CHECK (role IN ({_sql_list(BASE_ROLES)})) NOT VALID"
    )
