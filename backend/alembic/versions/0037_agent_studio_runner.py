"""Agent studio and append-only runner storage (M7-C).

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-09

Four append-only tables live in the new `agents` schema:

* `agent_definitions` — one immutable row per version of a logical definition.
  A new version is a new row; the human approval is an append-only
  `governance.audit_events` decision, so the row itself is only ever `PROPOSED`
  and an agent can never write its own status.
* `skills` — a bounded text/rules library (never executable code) with an
  explicit `review_state`; only an `APPROVED` version can be bound.
* `workers` — definition version + trigger + budgets; it binds to an existing
  definition version of the same customer.
* `agent_runs` — append-only run history: input digest, prompt version, model,
  tool calls, tokens, cost, status and a mandatory reason. Idempotent on
  `(customer_id, worker_id, input_digest, definition_version)`.

Every table is ENABLE+FORCE RLS. The runtime role gets INSERT and a scoped
SELECT; reads in the service use SECURITY DEFINER projections with a fixed
`search_path` that intersect the caller-supplied ids with the server-set
`app.current_customer_ids()`. `app.forbid_mutation()` blocks UPDATE/DELETE for
every role, so a run, a definition version and a skill are never rewritten.

The downgrade guard runs before any DDL: `app.allow_m7_c_drop=true` is required
while any M7-C row exists. A waived downgrade drops only `agents` objects and
never touches M7-A/B, M5/M6 or human decisions.

Chain note: `0035` (M7-A) and `0036` (M7-B) are not edited here.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

DEFINITIONS = "agents.agent_definitions"
SKILLS = "agents.skills"
WORKERS = "agents.workers"
RUNS = "agents.agent_runs"
TABLES = (DEFINITIONS, SKILLS, WORKERS, RUNS)

AUTHORIZED_DEFINITIONS = "agents.authorized_definitions(uuid[])"
AUTHORIZED_SKILLS = "agents.authorized_skills(uuid[])"
AUTHORIZED_WORKERS = "agents.authorized_workers(uuid[])"
AUTHORIZED_RUNS = "agents.authorized_runs(uuid[])"

AGENT_ROLES = (
    "intel_ingest_triager",
    "field_onboarding",
    "hypothesis_generator",
    "hunt_planner",
)
REVIEW_STATES = ("PENDING", "APPROVED")
WORKER_TRIGGERS = ("schedule", "event", "manual")
RUN_STATUSES = (
    "requested",
    "running",
    "completed",
    "paused",
    "failed",
    "budget_stopped",
)
LIMIT_KEYS = (
    "maxTokens",
    "maxCost",
    "maxToolCalls",
    "maxDurationSeconds",
)


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(repr(value) for value in values)


def _functions() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {AUTHORIZED_DEFINITIONS.split('(')[0]}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          revision_id uuid,
          customer_id uuid,
          definition_id uuid,
          version integer,
          name text,
          role text,
          system_prompt text,
          skills jsonb,
          model text,
          tool_allowlist text[],
          customer_scope uuid,
          guardrails jsonb,
          output_schema jsonb,
          status text,
          created_by uuid,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = agents, pg_catalog
        AS $$
          SELECT d.revision_id, d.customer_id, d.definition_id, d.version,
                 d.name, d.role, d.system_prompt, d.skills, d.model,
                 d.tool_allowlist, d.customer_scope, d.guardrails,
                 d.output_schema, d.status, d.created_by, d.created_at
          FROM agents.agent_definitions d
          WHERE d.customer_id = ANY (p_customer_ids)
            AND d.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {AUTHORIZED_SKILLS.split('(')[0]}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          revision_id uuid,
          customer_id uuid,
          skill_id uuid,
          version integer,
          name text,
          content text,
          content_digest text,
          review_state text,
          created_by uuid,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = agents, pg_catalog
        AS $$
          SELECT s.revision_id, s.customer_id, s.skill_id, s.version, s.name,
                 s.content, s.content_digest::text, s.review_state, s.created_by,
                 s.created_at
          FROM agents.skills s
          WHERE s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {AUTHORIZED_WORKERS.split('(')[0]}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          definition_id uuid,
          definition_version integer,
          trigger text,
          limits jsonb,
          status text,
          created_by uuid,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = agents, pg_catalog
        AS $$
          SELECT w.id, w.customer_id, w.definition_id, w.definition_version,
                 w.trigger, w.limits, w.status, w.created_by, w.created_at
          FROM agents.workers w
          WHERE w.customer_id = ANY (p_customer_ids)
            AND w.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {AUTHORIZED_RUNS.split('(')[0]}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          worker_id uuid,
          definition_id uuid,
          definition_version integer,
          input_digest text,
          prompt_version integer,
          model text,
          tool_calls jsonb,
          tokens integer,
          cost numeric,
          status text,
          reason text,
          result_digest text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = agents, pg_catalog
        AS $$
          SELECT r.id, r.customer_id, r.worker_id, r.definition_id,
                 r.definition_version, r.input_digest::text, r.prompt_version,
                 r.model, r.tool_calls, r.tokens, r.cost, r.status, r.reason,
                 r.result_digest::text, r.created_at
          FROM agents.agent_runs r
          WHERE r.customer_id = ANY (p_customer_ids)
            AND r.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    for function in (
        AUTHORIZED_DEFINITIONS,
        AUTHORIZED_SKILLS,
        AUTHORIZED_WORKERS,
        AUTHORIZED_RUNS,
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def _immutable(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table.replace('.', '_')}_immutable "
        f"BEFORE UPDATE OR DELETE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )


def upgrade() -> None:
    # The global form is the only effective default-privilege revoke: a
    # schema-scoped REVOKE is a no-op in PostgreSQL.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator "
        "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
    )
    op.execute("CREATE SCHEMA agents")
    op.execute("GRANT USAGE ON SCHEMA agents TO cyberjab_app")

    op.create_table(
        "agent_definitions",
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_agents_definitions_customer"
            ),
            nullable=False,
        ),
        sa.Column("definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("role", sa.String(40), nullable=False),
        sa.Column("system_prompt", sa.Text, nullable=False),
        sa.Column(
            "skills", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column(
            "tool_allowlist",
            postgresql.ARRAY(sa.String(64)),
            nullable=False,
        ),
        sa.Column("customer_scope", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("guardrails", postgresql.JSONB, nullable=False),
        sa.Column("output_schema", postgresql.JSONB, nullable=False),
        # A definition row is only ever written as PROPOSED; the human decision
        # lives in the append-only audit trail, never on this immutable row.
        sa.Column(
            "status", sa.String(10), nullable=False, server_default="PROPOSED"
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_agents_definitions_creator"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("version >= 1", name="ck_agents_definitions_version"),
        sa.CheckConstraint(
            f"role IN ({_sql_list(AGENT_ROLES)})", name="ck_agents_definitions_role"
        ),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120",
            name="ck_agents_definitions_name",
        ),
        sa.CheckConstraint(
            "char_length(system_prompt) BETWEEN 1 AND 8000",
            name="ck_agents_definitions_prompt",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(skills) = 'array' AND jsonb_array_length(skills) <= 32",
            name="ck_agents_definitions_skills",
        ),
        sa.CheckConstraint(
            "char_length(model) BETWEEN 1 AND 120",
            name="ck_agents_definitions_model",
        ),
        sa.CheckConstraint(
            "cardinality(tool_allowlist) BETWEEN 1 AND 32 "
            "AND array_position(tool_allowlist, NULL) IS NULL",
            name="ck_agents_definitions_tools",
        ),
        # The server-side scope is the tenant itself; a forged scope can never
        # be stored, so a cross-tenant definition is refused by the database.
        sa.CheckConstraint(
            "customer_scope = customer_id", name="ck_agents_definitions_scope"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(guardrails) = 'object'",
            name="ck_agents_definitions_guardrails",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(output_schema) = 'object'",
            name="ck_agents_definitions_output_schema",
        ),
        sa.CheckConstraint(
            "status = 'PROPOSED'", name="ck_agents_definitions_status"
        ),
        sa.UniqueConstraint(
            "customer_id", "definition_id", "version",
            name="uq_agents_definitions_version",
        ),
        sa.UniqueConstraint(
            "customer_id", "revision_id", name="uq_agents_definitions_customer"
        ),
        schema="agents",
    )

    op.create_table(
        "skills",
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_agents_skills_customer"
            ),
            nullable=False,
        ),
        sa.Column("skill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("review_state", sa.String(10), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_agents_skills_creator"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("version >= 1", name="ck_agents_skills_version"),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120", name="ck_agents_skills_name"
        ),
        sa.CheckConstraint(
            "char_length(content) BETWEEN 1 AND 20000",
            name="ck_agents_skills_content",
        ),
        sa.CheckConstraint(
            "content_digest ~ '^[0-9a-f]{64}$'", name="ck_agents_skills_digest"
        ),
        sa.CheckConstraint(
            f"review_state IN ({_sql_list(REVIEW_STATES)})",
            name="ck_agents_skills_review",
        ),
        sa.UniqueConstraint(
            "customer_id", "skill_id", "version", name="uq_agents_skills_version"
        ),
        sa.UniqueConstraint(
            "customer_id", "revision_id", name="uq_agents_skills_customer"
        ),
        schema="agents",
    )

    op.create_table(
        "workers",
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
                "customers.organizations.id", name="fk_agents_workers_customer"
            ),
            nullable=False,
        ),
        sa.Column("definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("definition_version", sa.Integer, nullable=False),
        sa.Column("trigger", sa.String(10), nullable=False),
        sa.Column("limits", postgresql.JSONB, nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="ACTIVE"),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_agents_workers_creator"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"trigger IN ({_sql_list(WORKER_TRIGGERS)})",
            name="ck_agents_workers_trigger",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(limits) = 'object' "
            "AND limits ? 'maxTokens' AND limits ? 'maxCost' "
            "AND limits ? 'maxToolCalls' AND limits ? 'maxDurationSeconds'",
            name="ck_agents_workers_limits",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'PAUSED')", name="ck_agents_workers_status"
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "definition_id", "definition_version"],
            [
                "agents.agent_definitions.customer_id",
                "agents.agent_definitions.definition_id",
                "agents.agent_definitions.version",
            ],
            name="fk_agents_workers_definition",
        ),
        sa.UniqueConstraint("customer_id", "id", name="uq_agents_workers_customer"),
        schema="agents",
    )

    op.create_table(
        "agent_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("worker_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("definition_version", sa.Integer, nullable=False),
        sa.Column("input_digest", sa.String(64), nullable=False),
        sa.Column("prompt_version", sa.Integer, nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column(
            "tool_calls", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "cost", sa.Numeric(12, 6), nullable=False, server_default="0"
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(2000), nullable=False),
        sa.Column("result_digest", sa.String(64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'", name="ck_agents_runs_input_digest"
        ),
        sa.CheckConstraint(
            "result_digest IS NULL OR result_digest ~ '^[0-9a-f]{64}$'",
            name="ck_agents_runs_result_digest",
        ),
        sa.CheckConstraint("prompt_version >= 1", name="ck_agents_runs_prompt_version"),
        sa.CheckConstraint(
            "definition_version >= 1", name="ck_agents_runs_definition_version"
        ),
        sa.CheckConstraint(
            "char_length(model) BETWEEN 1 AND 120", name="ck_agents_runs_model"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(tool_calls) = 'array'", name="ck_agents_runs_tool_calls"
        ),
        sa.CheckConstraint("tokens >= 0", name="ck_agents_runs_tokens"),
        sa.CheckConstraint("cost >= 0", name="ck_agents_runs_cost"),
        sa.CheckConstraint(
            f"status IN ({_sql_list(RUN_STATUSES)})", name="ck_agents_runs_status"
        ),
        sa.CheckConstraint(
            "char_length(reason) BETWEEN 1 AND 2000", name="ck_agents_runs_reason"
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "worker_id"],
            ["agents.workers.customer_id", "agents.workers.id"],
            name="fk_agents_runs_worker",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "definition_id", "definition_version"],
            [
                "agents.agent_definitions.customer_id",
                "agents.agent_definitions.definition_id",
                "agents.agent_definitions.version",
            ],
            name="fk_agents_runs_definition",
        ),
        # Run idempotency: a replay of the same worker input returns this row.
        sa.UniqueConstraint(
            "customer_id", "worker_id", "input_digest", "definition_version",
            name="uq_agents_runs_idempotency",
        ),
        sa.UniqueConstraint("customer_id", "id", name="uq_agents_runs_customer"),
        schema="agents",
    )

    op.execute(
        "CREATE INDEX ix_agents_definitions_version "
        f"ON {DEFINITIONS} (customer_id, definition_id, version DESC)"
    )
    op.execute(
        "CREATE INDEX ix_agents_skills_version "
        f"ON {SKILLS} (customer_id, skill_id, version DESC)"
    )
    op.execute(
        "CREATE INDEX ix_agents_runs_worker "
        f"ON {RUNS} (customer_id, worker_id, created_at DESC, id)"
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        _immutable(table)
        op.execute(f"REVOKE ALL ON {table} FROM cyberjab_app")
        op.execute(f"GRANT INSERT, SELECT ON {table} TO cyberjab_app")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_scope ON {table} "
            "FOR SELECT TO cyberjab_app USING ("
            "customer_id = ANY (app.current_customer_ids()))"
        )

    for table in TABLES:
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_insert ON {table} "
            "FOR INSERT TO cyberjab_app WITH CHECK ("
            "customer_id = ANY (app.current_customer_ids()))"
        )

    # A worker may only bind to a definition version of its own customer (the
    # composite foreign key enforces it); the extra existence check keeps the
    # write path tenant-tied even before the constraint is evaluated.
    op.execute(
        "CREATE POLICY workers_definition_tie ON agents.workers "
        "FOR INSERT TO cyberjab_app WITH CHECK (EXISTS ("
        "  SELECT 1 FROM agents.agent_definitions d "
        "  WHERE d.customer_id = workers.customer_id "
        "    AND d.definition_id = workers.definition_id "
        "    AND d.version = workers.definition_version))"
    )
    op.execute(
        "CREATE POLICY agent_runs_worker_tie ON agents.agent_runs "
        "FOR INSERT TO cyberjab_app WITH CHECK (EXISTS ("
        "  SELECT 1 FROM agents.workers w "
        "  WHERE w.customer_id = agent_runs.customer_id "
        "    AND w.id = agent_runs.worker_id))"
    )

    _functions()


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. Agent history is append-only, so a waived drop is explicit.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m7_c_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM agents.agent_definitions)
               OR EXISTS (SELECT 1 FROM agents.skills)
               OR EXISTS (SELECT 1 FROM agents.workers)
               OR EXISTS (SELECT 1 FROM agents.agent_runs)
             ) THEN
            RAISE EXCEPTION
              '0037 downgrade drops agent studio and run history; set '
              'app.allow_m7_c_drop=true with an owner waiver';
          END IF;
        END
        $$;
        """
    )

    for table in TABLES:
        op.execute(
            f"DROP TRIGGER IF EXISTS trg_{table.replace('.', '_')}_immutable "
            f"ON {table}"
        )
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_RUNS}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_WORKERS}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_SKILLS}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_DEFINITIONS}")
    op.execute(f"DROP TABLE IF EXISTS {RUNS}")
    op.execute(f"DROP TABLE IF EXISTS {WORKERS}")
    op.execute(f"DROP TABLE IF EXISTS {SKILLS}")
    op.execute(f"DROP TABLE IF EXISTS {DEFINITIONS}")
    op.execute("DROP SCHEMA IF EXISTS agents")
