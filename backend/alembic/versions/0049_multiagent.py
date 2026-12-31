"""Multi-agent hypothesis generation storage (M15-01).

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-31

The migration adds the `multiagent` schema with eight append-only tables:

* `agent_profiles` - immutable profile revisions bound to a same-tenant
  `agents.agent_definitions` version through a composite FK; no `system_prompt`;
* `agent_memory` - per-agent, per-tenant digest/fact entries;
* `provider_keys` - per-user Vault references and a fixed key mask, never a key;
* `candidate_runs` - pinned report/inventory/PIR revisions, YAML snapshot digest,
  routing snapshot and a closed four-key budget object;
* `worker_tasks` - idempotent per-profile scoped tasks bound to a candidate run;
* `hypothesis_candidates` - LLM draft bodies in a closed JSONB envelope, never
  frozen v2 artifacts, with validation status and reason codes;
* `model_calls` - digest/token/cost/status audit with only a Vault ref and mask;
* `consolidations` - one deterministic consolidation per candidate run.

Every table is ENABLE+FORCE RLS with `cyberjab_migrator FOR ALL USING(true)`,
scoped SELECT/INSERT policies for `cyberjab_app` and `app.forbid_mutation()`
BEFORE UPDATE OR DELETE. Reads go through eight STABLE SECURITY DEFINER
`authorized_*` projections with `SET search_path = multiagent, pg_catalog` and a
double `p_customer_ids` / `app.current_customer_ids()` filter; the internal
`key_ref_for_provider()` returns the caller's own Vault ref only.

The downgrade guard always requires `app.allow_m15_drop=true` and drops only the
0049 objects. Migrations 0001-0048 are untouched.
"""

from __future__ import annotations

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

TABLES = (
    "agent_profiles",
    "agent_memory",
    "provider_keys",
    "candidate_runs",
    "worker_tasks",
    "hypothesis_candidates",
    "model_calls",
    "consolidations",
)

PROJECTIONS = (
    "multiagent.authorized_profiles(uuid[])",
    "multiagent.authorized_memory(uuid[])",
    "multiagent.authorized_provider_keys(uuid[])",
    "multiagent.authorized_candidate_runs(uuid[])",
    "multiagent.authorized_worker_tasks(uuid[])",
    "multiagent.authorized_candidates(uuid[])",
    "multiagent.authorized_model_calls(uuid[])",
    "multiagent.authorized_consolidations(uuid[])",
)
KEY_REF_FUNCTION = "multiagent.key_ref_for_provider(uuid, uuid, text)"

ROLE_SPECIALTIES = (
    "cti_analyst",
    "threat_hunter",
    "detection_engineer",
    "soc_lead",
)
PROVIDER_ALIASES = (
    "in_contour",
    "opencode",
    "openrouter",
    "openai",
    "anthropic",
)
ENTRY_TYPES = (
    "REPORT_PROCESSED",
    "HYPOTHESIS_GENERATED",
    "HYPOTHESIS_REJECTED",
    "TOOL_RESULT_DIGEST",
    "ROUTING_DECISION",
)
RUN_STATUSES = (
    "QUEUED",
    "RUNNING",
    "CONSOLIDATING",
    "AWAITING_H1",
    "REJECTED",
    "FAILED",
    "CANCELLED",
)
TASK_STATUSES = (
    "QUEUED",
    "RUNNING",
    "COMPLETED",
    "BUDGET_STOPPED",
    "FAILED",
    "DENIED",
)
CANDIDATE_CLASSES = ("FLAMES", "EMBERS", "ALCHEMY")
VALIDATION_STATUSES = ("PENDING", "PASS", "FAIL", "PROMOTED", "REJECTED")
CALL_STATUSES = ("OK", "DENIED", "FAILED", "KILLED")
CONSOLIDATION_STRATEGIES = ("DEDUP_RANK", "ROLE_MERGE")
FORBIDDEN_JSON_KEYS = (
    "provider",
    "providerName",
    "provider_name",
    "protocol",
    "spend",
    "rawError",
    "raw_error",
    "credential",
    "credentials",
    "password",
    "secret",
    "apiKey",
    "api_key",
    "token",
)

DIGEST_CHECK = "~ '^[0-9a-f]{64}$'"
VAULT_REF_CHECK = "~ '^vault://[A-Za-z0-9._/-]{1,200}$'"


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(repr(value) for value in values)


def _forbidden_keys_check(column: str) -> str:
    return f"NOT ({column} ?| ARRAY[{_sql_list(FORBIDDEN_JSON_KEYS)}])"


def _tables() -> None:
    op.execute(
        f"""
        CREATE TABLE multiagent.agent_profiles (
          revision_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          profile_id uuid NOT NULL,
          version integer NOT NULL,
          definition_id uuid NOT NULL,
          definition_version integer NOT NULL,
          role_specialty varchar(32) NOT NULL,
          provider_alias varchar(24) NOT NULL,
          routing_policy jsonb NOT NULL,
          memory_policy jsonb NOT NULL,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_profiles_version CHECK (version >= 1),
          CONSTRAINT ck_multiagent_profiles_def_version CHECK (definition_version >= 1),
          CONSTRAINT ck_multiagent_profiles_role
            CHECK (role_specialty IN ({_sql_list(ROLE_SPECIALTIES)})),
          CONSTRAINT ck_multiagent_profiles_provider
            CHECK (provider_alias IN ({_sql_list(PROVIDER_ALIASES)})),
          CONSTRAINT ck_multiagent_profiles_routing_policy CHECK (
            jsonb_typeof(routing_policy) = 'object'
            AND pg_column_size(routing_policy) <= 4096
            AND {_forbidden_keys_check('routing_policy')}
          ),
          CONSTRAINT ck_multiagent_profiles_memory_policy CHECK (
            jsonb_typeof(memory_policy) = 'object'
            AND pg_column_size(memory_policy) <= 4096
            AND {_forbidden_keys_check('memory_policy')}
          ),
          CONSTRAINT fk_multiagent_profiles_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_profiles_creator
            FOREIGN KEY (created_by) REFERENCES identity.users (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_profiles_definition
            FOREIGN KEY (customer_id, definition_id, definition_version)
            REFERENCES agents.agent_definitions (customer_id, definition_id, version)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_profiles_customer_id UNIQUE (customer_id, revision_id),
          CONSTRAINT uq_multiagent_profiles_version
            UNIQUE (customer_id, profile_id, version)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.agent_memory (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          agent_profile_id uuid NOT NULL,
          profile_version integer NOT NULL,
          candidate_run_id uuid,
          report_revision_id uuid,
          entry_type varchar(32) NOT NULL,
          content_digest varchar(64) NOT NULL,
          payload jsonb NOT NULL,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_memory_profile_version CHECK (profile_version >= 1),
          CONSTRAINT ck_multiagent_memory_entry_type
            CHECK (entry_type IN ({_sql_list(ENTRY_TYPES)})),
          CONSTRAINT ck_multiagent_memory_content_digest
            CHECK (content_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_memory_payload CHECK (
            jsonb_typeof(payload) = 'object'
            AND pg_column_size(payload) <= 8192
            AND {_forbidden_keys_check('payload')}
          ),
          CONSTRAINT fk_multiagent_memory_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_memory_creator
            FOREIGN KEY (created_by) REFERENCES identity.users (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_memory_profile
            FOREIGN KEY (customer_id, agent_profile_id, profile_version)
            REFERENCES multiagent.agent_profiles (customer_id, profile_id, version)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_memory_customer_id UNIQUE (customer_id, id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.provider_keys (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          user_id uuid NOT NULL,
          provider_alias varchar(24) NOT NULL,
          api_key_ref varchar(256) NOT NULL,
          key_mask varchar(12) NOT NULL DEFAULT '************',
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_keys_provider
            CHECK (provider_alias IN ({_sql_list(PROVIDER_ALIASES)})),
          CONSTRAINT ck_multiagent_keys_ref CHECK (api_key_ref {VAULT_REF_CHECK}),
          CONSTRAINT ck_multiagent_keys_mask CHECK (key_mask = '************'),
          CONSTRAINT fk_multiagent_keys_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_keys_user
            FOREIGN KEY (user_id) REFERENCES identity.users (id)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_keys_tenant_provider
            UNIQUE (customer_id, user_id, provider_alias),
          CONSTRAINT uq_multiagent_keys_customer_id UNIQUE (customer_id, id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.candidate_runs (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          analyst_id uuid NOT NULL,
          report_revision_id uuid NOT NULL,
          report_digest varchar(64) NOT NULL,
          inventory_revision_id uuid NOT NULL,
          inventory_digest varchar(64) NOT NULL,
          pir_revision_id uuid NOT NULL,
          pir_digest varchar(64) NOT NULL,
          yaml_snapshot_digest varchar(64) NOT NULL,
          status varchar(24) NOT NULL DEFAULT 'QUEUED',
          routing_snapshot jsonb NOT NULL DEFAULT '{{}}'::jsonb,
          budget jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_runs_report_digest
            CHECK (report_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_runs_inventory_digest
            CHECK (inventory_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_runs_pir_digest
            CHECK (pir_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_runs_yaml_digest
            CHECK (yaml_snapshot_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_runs_status
            CHECK (status IN ({_sql_list(RUN_STATUSES)})),
          CONSTRAINT ck_multiagent_runs_routing_snapshot CHECK (
            jsonb_typeof(routing_snapshot) = 'object'
            AND pg_column_size(routing_snapshot) <= 8192
            AND {_forbidden_keys_check('routing_snapshot')}
          ),
          CONSTRAINT ck_multiagent_runs_budget CHECK (
            jsonb_typeof(budget) = 'object'
            AND budget ?& ARRAY['maxTokens','maxCost','maxToolCalls','maxDurationSeconds']
            AND (budget - ARRAY['maxTokens','maxCost','maxToolCalls','maxDurationSeconds'])
                = '{{}}'::jsonb
            AND CASE WHEN jsonb_typeof(budget->'maxTokens') = 'number'
                     THEN (budget->>'maxTokens')::numeric BETWEEN 0 AND 1000000
                     ELSE false END
            AND CASE WHEN jsonb_typeof(budget->'maxCost') = 'number'
                     THEN (budget->>'maxCost')::numeric BETWEEN 0 AND 1000
                     ELSE false END
            AND CASE WHEN jsonb_typeof(budget->'maxToolCalls') = 'number'
                     THEN (budget->>'maxToolCalls')::numeric BETWEEN 0 AND 64
                     ELSE false END
            AND CASE WHEN jsonb_typeof(budget->'maxDurationSeconds') = 'number'
                     THEN (budget->>'maxDurationSeconds')::numeric BETWEEN 0 AND 3600
                     ELSE false END
          ),
          CONSTRAINT fk_multiagent_runs_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_runs_analyst
            FOREIGN KEY (analyst_id) REFERENCES identity.users (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_runs_report
            FOREIGN KEY (report_revision_id, report_digest)
            REFERENCES intelligence.report_revisions (id, content_digest)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_runs_inventory
            FOREIGN KEY (customer_id, inventory_revision_id)
            REFERENCES customers.inventory_revisions (customer_id, id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_runs_inventory_digest
            FOREIGN KEY (customer_id, inventory_digest)
            REFERENCES customers.inventory_revisions (customer_id, content_digest)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_runs_pir
            FOREIGN KEY (customer_id, pir_digest)
            REFERENCES customers.pir_revisions (customer_id, content_digest)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_runs_pir_revision
            FOREIGN KEY (pir_revision_id)
            REFERENCES customers.pir_revisions (id)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_runs_customer_id UNIQUE (customer_id, id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.worker_tasks (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          candidate_run_id uuid NOT NULL,
          agent_profile_id uuid NOT NULL,
          profile_version integer NOT NULL,
          role_specialty varchar(32) NOT NULL,
          input_digest varchar(64) NOT NULL,
          status varchar(20) NOT NULL DEFAULT 'QUEUED',
          result_digest varchar(64),
          tokens integer NOT NULL DEFAULT 0,
          cost numeric(12, 6) NOT NULL DEFAULT 0,
          reason_code varchar(128),
          attempts integer NOT NULL DEFAULT 0,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_tasks_profile_version CHECK (profile_version >= 1),
          CONSTRAINT ck_multiagent_tasks_role
            CHECK (role_specialty IN ({_sql_list(ROLE_SPECIALTIES)})),
          CONSTRAINT ck_multiagent_tasks_input_digest
            CHECK (input_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_tasks_result_digest
            CHECK (result_digest IS NULL OR result_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_tasks_status
            CHECK (status IN ({_sql_list(TASK_STATUSES)})),
          CONSTRAINT ck_multiagent_tasks_tokens CHECK (tokens >= 0),
          CONSTRAINT ck_multiagent_tasks_cost CHECK (cost >= 0),
          CONSTRAINT ck_multiagent_tasks_attempts CHECK (attempts >= 0),
          CONSTRAINT ck_multiagent_tasks_reason_code
            CHECK (reason_code IS NULL OR char_length(reason_code) <= 128),
          CONSTRAINT fk_multiagent_tasks_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_tasks_run
            FOREIGN KEY (customer_id, candidate_run_id)
            REFERENCES multiagent.candidate_runs (customer_id, id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_tasks_profile
            FOREIGN KEY (customer_id, agent_profile_id, profile_version)
            REFERENCES multiagent.agent_profiles (customer_id, profile_id, version)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_tasks_idempotency
            UNIQUE (customer_id, candidate_run_id, agent_profile_id,
                    profile_version, input_digest),
          CONSTRAINT uq_multiagent_tasks_customer_run_id
            UNIQUE (customer_id, candidate_run_id, id),
          CONSTRAINT uq_multiagent_tasks_customer_id UNIQUE (customer_id, id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.hypothesis_candidates (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          candidate_run_id uuid NOT NULL,
          worker_task_id uuid NOT NULL,
          report_revision_id uuid NOT NULL,
          report_digest varchar(64) NOT NULL,
          technique_id varchar(16) NOT NULL,
          hypothesis_class varchar(16) NOT NULL,
          content_digest varchar(64) NOT NULL,
          candidate_body jsonb NOT NULL,
          validation_status varchar(16) NOT NULL DEFAULT 'PENDING',
          reason_codes text[] NOT NULL DEFAULT '{{}}'::text[],
          assessment_digest varchar(64),
          promoted_artifact_id uuid,
          promoted_proposal_digest varchar(64),
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_candidates_technique_id
            CHECK (technique_id ~ '^T[0-9]{{4}}(\\.[0-9]{{3}})?$'),
          CONSTRAINT ck_multiagent_candidates_class
            CHECK (hypothesis_class IN ({_sql_list(CANDIDATE_CLASSES)})),
          CONSTRAINT ck_multiagent_candidates_report_digest
            CHECK (report_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_candidates_content_digest
            CHECK (content_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_candidates_body CHECK (
            jsonb_typeof(candidate_body) = 'object'
            AND pg_column_size(candidate_body) <= 32768
            AND {_forbidden_keys_check('candidate_body')}
          ),
          CONSTRAINT ck_multiagent_candidates_status
            CHECK (validation_status IN ({_sql_list(VALIDATION_STATUSES)})),
          CONSTRAINT ck_multiagent_candidates_assessment_digest
            CHECK (assessment_digest IS NULL OR assessment_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_candidates_promoted_digest
            CHECK (promoted_proposal_digest IS NULL
                   OR promoted_proposal_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_candidates_reason_codes
            CHECK (cardinality(reason_codes) <= 32
                   AND array_position(reason_codes, NULL) IS NULL),
          CONSTRAINT fk_multiagent_candidates_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_candidates_run
            FOREIGN KEY (customer_id, candidate_run_id)
            REFERENCES multiagent.candidate_runs (customer_id, id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_candidates_task
            FOREIGN KEY (customer_id, candidate_run_id, worker_task_id)
            REFERENCES multiagent.worker_tasks (customer_id, candidate_run_id, id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_candidates_report
            FOREIGN KEY (report_revision_id, report_digest)
            REFERENCES intelligence.report_revisions (id, content_digest)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_candidates_run_digest
            UNIQUE (customer_id, candidate_run_id, content_digest),
          CONSTRAINT uq_multiagent_candidates_customer_id UNIQUE (customer_id, id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.model_calls (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          analyst_id uuid NOT NULL,
          candidate_run_id uuid NOT NULL,
          worker_task_id uuid,
          provider_alias varchar(24) NOT NULL,
          endpoint_ref varchar(256) NOT NULL,
          prompt_digest varchar(64) NOT NULL,
          request_bytes integer NOT NULL,
          response_digest varchar(64),
          prompt_tokens integer NOT NULL DEFAULT 0,
          completion_tokens integer NOT NULL DEFAULT 0,
          cost_estimate numeric(12, 6) NOT NULL DEFAULT 0,
          status varchar(16) NOT NULL,
          attempts integer NOT NULL DEFAULT 0,
          api_key_ref varchar(256) NOT NULL,
          key_mask varchar(12) NOT NULL DEFAULT '************',
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_calls_provider
            CHECK (provider_alias IN ({_sql_list(PROVIDER_ALIASES)})),
          CONSTRAINT ck_multiagent_calls_endpoint_ref
            CHECK (char_length(endpoint_ref) BETWEEN 1 AND 256),
          CONSTRAINT ck_multiagent_calls_prompt_digest
            CHECK (prompt_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_calls_response_digest
            CHECK (response_digest IS NULL OR response_digest {DIGEST_CHECK}),
          CONSTRAINT ck_multiagent_calls_request_bytes
            CHECK (request_bytes BETWEEN 0 AND 262144),
          CONSTRAINT ck_multiagent_calls_prompt_tokens CHECK (prompt_tokens >= 0),
          CONSTRAINT ck_multiagent_calls_completion_tokens
            CHECK (completion_tokens >= 0),
          CONSTRAINT ck_multiagent_calls_cost_estimate CHECK (cost_estimate >= 0),
          CONSTRAINT ck_multiagent_calls_status
            CHECK (status IN ({_sql_list(CALL_STATUSES)})),
          CONSTRAINT ck_multiagent_calls_attempts CHECK (attempts >= 0),
          CONSTRAINT ck_multiagent_calls_key_ref CHECK (api_key_ref {VAULT_REF_CHECK}),
          CONSTRAINT ck_multiagent_calls_key_mask CHECK (key_mask = '************'),
          CONSTRAINT fk_multiagent_calls_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_calls_analyst
            FOREIGN KEY (analyst_id) REFERENCES identity.users (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_calls_run
            FOREIGN KEY (customer_id, candidate_run_id)
            REFERENCES multiagent.candidate_runs (customer_id, id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_calls_task
            FOREIGN KEY (customer_id, candidate_run_id, worker_task_id)
            REFERENCES multiagent.worker_tasks (customer_id, candidate_run_id, id)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_calls_customer_id UNIQUE (customer_id, id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.consolidations (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          candidate_run_id uuid NOT NULL,
          strategy varchar(16) NOT NULL,
          input_digests jsonb NOT NULL,
          output_digest varchar(64) NOT NULL,
          selected_candidate_ids uuid[] NOT NULL DEFAULT '{{}}'::uuid[],
          rejected_candidate_ids uuid[] NOT NULL DEFAULT '{{}}'::uuid[],
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_consolidations_strategy
            CHECK (strategy IN ({_sql_list(CONSOLIDATION_STRATEGIES)})),
          CONSTRAINT ck_multiagent_consolidations_input_digests CHECK (
            jsonb_typeof(input_digests) = 'array'
            AND pg_column_size(input_digests) <= 8192
          ),
          CONSTRAINT ck_multiagent_consolidations_output_digest
            CHECK (output_digest {DIGEST_CHECK}),
          CONSTRAINT fk_multiagent_consolidations_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_consolidations_run
            FOREIGN KEY (customer_id, candidate_run_id)
            REFERENCES multiagent.candidate_runs (customer_id, id)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_consolidations_run
            UNIQUE (customer_id, candidate_run_id),
          CONSTRAINT uq_multiagent_consolidations_customer_id
            UNIQUE (customer_id, id)
        )
        """
    )

    op.execute(
        "CREATE INDEX ix_multiagent_profiles_version ON multiagent.agent_profiles "
        "(customer_id, profile_id, version DESC)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_memory_profile ON multiagent.agent_memory "
        "(customer_id, agent_profile_id, created_at DESC, id)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_keys_owner ON multiagent.provider_keys "
        "(customer_id, user_id, provider_alias)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_runs_report ON multiagent.candidate_runs "
        "(customer_id, report_revision_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_tasks_run ON multiagent.worker_tasks "
        "(customer_id, candidate_run_id, status, created_at)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_candidates_status "
        "ON multiagent.hypothesis_candidates "
        "(customer_id, candidate_run_id, validation_status)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_calls_run ON multiagent.model_calls "
        "(customer_id, candidate_run_id, created_at)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_consolidations_run "
        "ON multiagent.consolidations (customer_id, candidate_run_id)"
    )


def _rls() -> None:
    for table in TABLES:
        qualified = f"multiagent.{table}"
        op.execute(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_migrator ON {qualified} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(f"CREATE TRIGGER trg_multiagent_{table}_immutable "
                   f"BEFORE UPDATE OR DELETE ON {qualified} "
                   "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()")
        op.execute(f"REVOKE ALL ON {qualified} FROM PUBLIC")
        op.execute(f"REVOKE ALL ON {qualified} FROM cyberjab_app")
        op.execute(f"GRANT INSERT, SELECT ON {qualified} TO cyberjab_app")
        op.execute(
            f"CREATE POLICY {table}_scope ON {qualified} "
            "FOR SELECT TO cyberjab_app USING ("
            "customer_id = ANY (app.current_customer_ids()))"
        )
        op.execute(
            f"CREATE POLICY {table}_insert ON {qualified} "
            "FOR INSERT TO cyberjab_app WITH CHECK ("
            "customer_id = ANY (app.current_customer_ids()))"
        )


def _projections() -> None:
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_profiles(p_customer_ids uuid[])
        RETURNS TABLE (
          revision_id uuid, customer_id uuid, profile_id uuid, version integer,
          definition_id uuid, definition_version integer,
          role_specialty varchar(32), provider_alias varchar(24),
          routing_policy jsonb, memory_policy jsonb,
          created_by uuid, created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT p.revision_id, p.customer_id, p.profile_id, p.version,
                 p.definition_id, p.definition_version, p.role_specialty,
                 p.provider_alias, p.routing_policy, p.memory_policy,
                 p.created_by, p.created_at
          FROM multiagent.agent_profiles p
          WHERE p.customer_id = ANY (p_customer_ids)
            AND p.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_memory(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid, customer_id uuid, agent_profile_id uuid,
          profile_version integer, candidate_run_id uuid,
          report_revision_id uuid, entry_type varchar(32),
          content_digest varchar(64), payload jsonb,
          created_by uuid, created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT m.id, m.customer_id, m.agent_profile_id, m.profile_version,
                 m.candidate_run_id, m.report_revision_id, m.entry_type,
                 m.content_digest, m.payload, m.created_by, m.created_at
          FROM multiagent.agent_memory m
          WHERE m.customer_id = ANY (p_customer_ids)
            AND m.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_provider_keys(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid, customer_id uuid, user_id uuid, provider_alias varchar(24),
          api_key_ref_present boolean, key_mask varchar(12),
          updated_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT k.id, k.customer_id, k.user_id, k.provider_alias,
                 (k.api_key_ref IS NOT NULL) AS api_key_ref_present,
                 k.key_mask, k.updated_at
          FROM multiagent.provider_keys k
          WHERE k.customer_id = ANY (p_customer_ids)
            AND k.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.key_ref_for_provider(
          p_customer_id uuid, p_user_id uuid, p_provider_alias text
        )
        RETURNS text
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT k.api_key_ref::text
          FROM multiagent.provider_keys k
          WHERE k.customer_id = p_customer_id
            AND k.user_id = p_user_id
            AND k.provider_alias = p_provider_alias
            AND p_customer_id = ANY (app.current_customer_ids())
            AND p_user_id = app.current_user_id()
          LIMIT 1
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_candidate_runs(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid, customer_id uuid, analyst_id uuid,
          report_revision_id uuid, report_digest varchar(64),
          inventory_revision_id uuid, inventory_digest varchar(64),
          pir_revision_id uuid, pir_digest varchar(64),
          yaml_snapshot_digest varchar(64), status varchar(24),
          routing_snapshot jsonb, budget jsonb, created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT r.id, r.customer_id, r.analyst_id,
                 r.report_revision_id, r.report_digest,
                 r.inventory_revision_id, r.inventory_digest,
                 r.pir_revision_id, r.pir_digest,
                 r.yaml_snapshot_digest, r.status,
                 r.routing_snapshot, r.budget, r.created_at
          FROM multiagent.candidate_runs r
          WHERE r.customer_id = ANY (p_customer_ids)
            AND r.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_worker_tasks(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid, customer_id uuid, candidate_run_id uuid,
          agent_profile_id uuid, profile_version integer,
          role_specialty varchar(32), input_digest varchar(64),
          status varchar(20), result_digest varchar(64),
          tokens integer, cost numeric(12, 6), reason_code varchar(128),
          attempts integer, created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT t.id, t.customer_id, t.candidate_run_id,
                 t.agent_profile_id, t.profile_version,
                 t.role_specialty, t.input_digest,
                 t.status, t.result_digest,
                 t.tokens, t.cost, t.reason_code,
                 t.attempts, t.created_at
          FROM multiagent.worker_tasks t
          WHERE t.customer_id = ANY (p_customer_ids)
            AND t.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_candidates(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid, customer_id uuid, candidate_run_id uuid,
          worker_task_id uuid, report_revision_id uuid,
          report_digest varchar(64), technique_id varchar(16),
          hypothesis_class varchar(16), content_digest varchar(64),
          candidate_body jsonb, validation_status varchar(16),
          reason_codes text[], assessment_digest varchar(64),
          promoted_artifact_id uuid, promoted_proposal_digest varchar(64),
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT c.id, c.customer_id, c.candidate_run_id,
                 c.worker_task_id, c.report_revision_id,
                 c.report_digest, c.technique_id,
                 c.hypothesis_class, c.content_digest,
                 c.candidate_body, c.validation_status,
                 c.reason_codes, c.assessment_digest,
                 c.promoted_artifact_id, c.promoted_proposal_digest,
                 c.created_at
          FROM multiagent.hypothesis_candidates c
          WHERE c.customer_id = ANY (p_customer_ids)
            AND c.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_model_calls(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid, customer_id uuid, analyst_id uuid,
          candidate_run_id uuid, worker_task_id uuid,
          provider_alias varchar(24), endpoint_ref varchar(256),
          prompt_digest varchar(64), request_bytes integer,
          response_digest varchar(64), prompt_tokens integer,
          completion_tokens integer, cost_estimate numeric(12, 6),
          status varchar(16), attempts integer,
          api_key_ref varchar(256), key_mask varchar(12),
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT c.id, c.customer_id, c.analyst_id,
                 c.candidate_run_id, c.worker_task_id,
                 c.provider_alias, c.endpoint_ref,
                 c.prompt_digest, c.request_bytes,
                 c.response_digest, c.prompt_tokens,
                 c.completion_tokens, c.cost_estimate,
                 c.status, c.attempts,
                 c.api_key_ref, c.key_mask,
                 c.created_at
          FROM multiagent.model_calls c
          WHERE c.customer_id = ANY (p_customer_ids)
            AND c.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_consolidations(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid, customer_id uuid, candidate_run_id uuid,
          strategy varchar(16), input_digests jsonb,
          output_digest varchar(64), selected_candidate_ids uuid[],
          rejected_candidate_ids uuid[], created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT s.id, s.customer_id, s.candidate_run_id,
                 s.strategy, s.input_digests,
                 s.output_digest, s.selected_candidate_ids,
                 s.rejected_candidate_ids, s.created_at
          FROM multiagent.consolidations s
          WHERE s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    for function in (*PROJECTIONS, KEY_REF_FUNCTION):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def upgrade() -> None:
    # The global form is the only effective default-privilege revoke: a
    # schema-scoped REVOKE is a no-op in PostgreSQL.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator "
        "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
    )
    op.execute("CREATE SCHEMA multiagent")
    op.execute("REVOKE ALL ON SCHEMA multiagent FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA multiagent TO cyberjab_app")

    _tables()
    _rls()
    _projections()


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m15_drop', true), '') <> 'true' THEN
            RAISE EXCEPTION
              '0049 downgrade drops the M15 multiagent schema; set '
              'app.allow_m15_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )
    for table in reversed(TABLES):
        op.execute(
            f"DROP TRIGGER IF EXISTS trg_multiagent_{table}_immutable "
            f"ON multiagent.{table}"
        )
    for function in (*PROJECTIONS, KEY_REF_FUNCTION):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS multiagent.{table}")
    op.execute("DROP SCHEMA IF EXISTS multiagent")
