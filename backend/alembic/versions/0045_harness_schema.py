"""M11 harness schema: runs, events, artifacts and gate results.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-23

The migration adds the `harness` schema with the four MVP tables of the hunt
hypothesis harness:

* `harness.runs` — one durable run per `(customer_id, idempotency_key)` with a
  CAS revision token and a validated budget.
* `harness.artifacts` — immutable, digest-addressed stage outputs. The body and
  digest never change; only `status` moves through the CAS function.
* `harness.run_events` — append-only timeline with gapless per-run `seq`.
* `harness.gate_results` — append-only quality/human gate decisions.

All four tables are ENABLE+FORCE RLS with a `cyberjab_migrator` policy and no
direct privilege for `cyberjab_app`. Reads go through six SECURITY DEFINER
projections; writes and CAS transitions go through eight SECURITY DEFINER
functions with `SET search_path = pg_catalog` and tenant guards.

The migration also adds the two composite UNIQUE constraints needed by the
artifact revision pins and replaces `hunting.insert_hunt_hypothesis_evidence`
with the exact-substring evidence check. The downgrade guard requires
`app.allow_m11_drop=true` while any harness row exists, then drops only the
0045 objects and restores the previous evidence function.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

RUNS = "harness.runs"
RUN_EVENTS = "harness.run_events"
ARTIFACTS = "harness.artifacts"
GATE_RESULTS = "harness.gate_results"
TABLES = (RUNS, RUN_EVENTS, ARTIFACTS, GATE_RESULTS)

TRIGGER_KINDS = ("REPORT_REVISION", "ANALYST_QUESTION", "PRIOR_OUTCOME")
RUN_STATUSES = ("RUNNING", "WAITING_HUMAN", "COMPLETED", "CANCELLED", "FAILED", "NO_GO")
RUN_STAGES = ("S0", "S1", "S2", "S3", "S4", "H1", "S6", "H2", "S7", "H3", "DONE")
EVENT_STAGES = (
    "S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2", "H3", "POLICY", "ORCH",
)
EVENT_TYPES = (
    "RUN_CREATED", "STAGE_STARTED", "ARTIFACT_APPENDED", "GATE_RESULT", "TOOL_DECISION",
    "HUMAN_DECISION", "STAGE_FAILED", "RUN_FINISHED", "KILLED", "CANCELLED",
)
ACTOR_KINDS = ("USER", "AGENT", "SYSTEM")
ARTIFACT_STAGES = ("S0", "S1", "S2", "S3", "S4", "S4_VIEW", "S6", "S7")
ARTIFACT_TYPES = (
    "RUN_CONTEXT", "INTEL_BRIEF", "HYPOTHESIS_PROPOSAL", "HUNT_PLAN", "QUERY_DRAFT",
    "HUNT_HYPOTHESIS_CARD_VIEW", "HUNT_OUTCOME", "HUNT_REPORT_DRAFT", "MEMORY_CANDIDATE",
)
ARTIFACT_STATUSES = ("PROPOSED", "ACCEPTED", "REJECTED", "SUPERSEDED")
GATES = ("G0", "G1", "G2", "G3", "G4", "G5", "H1", "H2", "H3")
OUTCOMES = (
    "PASS", "FAIL", "NEEDS_CONTEXT", "SKIP", "GO", "CONDITIONAL", "NO_GO", "INCONCLUSIVE",
    "ESCALATE", "ACCEPT", "REJECT", "REQUEST_CHANGES",
)
TRIGGER_REF_KEYS = (
    "reportId", "reportRevisionId", "reportDigest",
    "analystQuestionDigest", "priorOutcomeId", "priorOutcomeDigest",
)
BUDGET_KEYS = ("maxTokens", "maxCost", "maxToolCalls", "maxStages")
FORBIDDEN_KEYS = (
    "provider", "providername", "provider_name", "protocol", "spend", "rawerror",
    "raw_error", "credential", "credentials", "password", "secret", "apikey",
    "api_key", "token",
)

DIGEST_CHECK = "~ '^[0-9a-f]{64}$'"
NUMBER_RE = "^[0-9]+([.][0-9]+)?$"
INTEGER_RE = "^[0-9]+$"
REASON_CHECK = "reason_code IS NULL OR reason_code ~ '^[A-Z0-9_]{1,64}$'"

FUNCTIONS = (
    "harness.authorized_runs(uuid[])",
    "harness.authorized_run(uuid, uuid[])",
    "harness.authorized_run_events(uuid, uuid[])",
    "harness.authorized_artifacts(uuid, uuid[])",
    "harness.authorized_artifact(uuid, uuid[])",
    "harness.authorized_gate_results(uuid, uuid[])",
    "harness.create_run(uuid, uuid, text, jsonb, uuid, text, jsonb)",
    "harness.next_run_event_seq(uuid, uuid)",
    "harness.append_run_event(uuid, uuid, uuid, integer, text, text, uuid, uuid, text, jsonb)",
    (
        "harness.append_artifact(uuid, uuid, uuid, text, text, integer, uuid, jsonb, text, "
        "uuid, uuid, text, uuid, uuid, uuid)"
    ),
    "harness.append_gate_result(uuid, uuid, uuid, uuid, text, text, text, jsonb, uuid)",
    "harness.cas_run_state(uuid, uuid, uuid, text, text)",
    "harness.cas_artifact_status(uuid, uuid, uuid, text)",
    "harness.cancel_run(uuid, uuid, uuid, text)",
)
GUARD_FUNCTIONS = (
    "harness.guard_run_mutation()",
    "harness.guard_artifact_mutation()",
)

TRIGGERS = (
    ("trg_harness_runs_guard", RUNS, "harness.guard_run_mutation()"),
    ("trg_harness_artifacts_guard", ARTIFACTS, "harness.guard_artifact_mutation()"),
    ("trg_harness_run_events_immutable", RUN_EVENTS, "app.forbid_mutation()"),
    ("trg_harness_gate_results_immutable", GATE_RESULTS, "app.forbid_mutation()"),
)


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(repr(value) for value in values)


def _budget_value_check(column: str, key: str, integer: bool = False) -> str:
    pattern = INTEGER_RE if integer else NUMBER_RE
    return (
        f"(jsonb_typeof({column}->'{key}') = 'number' "
        f"AND ({column}->>'{key}') ~ '{pattern}')"
    )


def _keys_subset_check(column: str, keys: tuple[str, ...]) -> str:
    array = ", ".join(f"'{key}'" for key in keys)
    return f"({column} - ARRAY[{array}]) = '{{}}'::jsonb"


def _jsonb_keys_check(column: str, keys: tuple[str, ...]) -> str:
    array = ", ".join(f"'{key}'" for key in keys)
    return f"{column} ?& ARRAY[{array}]"


BUDGET_CHECK = (
    "coalesce(jsonb_typeof(budget) = 'object' "
    f"AND {_keys_subset_check('budget', BUDGET_KEYS)} "
    f"AND {_jsonb_keys_check('budget', BUDGET_KEYS)} "
    f"AND {_budget_value_check('budget', 'maxTokens')} "
    f"AND {_budget_value_check('budget', 'maxCost')} "
    f"AND {_budget_value_check('budget', 'maxToolCalls', integer=True)} "
    f"AND {_budget_value_check('budget', 'maxStages', integer=True)} "
    "AND octet_length(budget::text) <= 1024, false)"
)
BUDGET_SPENT_CHECK = (
    "coalesce(jsonb_typeof(budget_spent) = 'object' "
    f"AND {_keys_subset_check('budget_spent', BUDGET_KEYS)} "
    "AND (NOT jsonb_exists(budget_spent, 'maxTokens') "
    f"  OR {_budget_value_check('budget_spent', 'maxTokens')}) "
    "AND (NOT jsonb_exists(budget_spent, 'maxCost') "
    f"  OR {_budget_value_check('budget_spent', 'maxCost')}) "
    "AND (NOT jsonb_exists(budget_spent, 'maxToolCalls') "
    f"  OR {_budget_value_check('budget_spent', 'maxToolCalls', integer=True)}) "
    "AND (NOT jsonb_exists(budget_spent, 'maxStages') "
    f"  OR {_budget_value_check('budget_spent', 'maxStages', integer=True)}) "
    "AND octet_length(budget_spent::text) <= 1024, false)"
)
TRIGGER_REF_CHECK = (
    "coalesce(jsonb_typeof(trigger_ref) = 'object' "
    f"AND {_keys_subset_check('trigger_ref', TRIGGER_REF_KEYS)} "
    "AND octet_length(trigger_ref::text) <= 4096, false)"
)
PAYLOAD_CHECK = (
    "coalesce(jsonb_typeof(payload) = 'object' "
    "AND octet_length(payload::text) <= 8192, false)"
)
DETAILS_CHECK = (
    "coalesce(jsonb_typeof(details) = 'object' "
    "AND octet_length(details::text) <= 4096, false)"
)
REPORT_PINS_CHECK = (
    "(report_id IS NULL AND report_revision_id IS NULL AND report_digest IS NULL) "
    "OR (report_id IS NOT NULL AND report_revision_id IS NOT NULL "
    "AND report_digest IS NOT NULL)"
)
GATE_OUTCOME_CHECK = (
    "(gate = 'G0' AND outcome IN ('PASS', 'NEEDS_CONTEXT', 'SKIP')) "
    "OR (gate = 'G1' AND outcome IN ('PASS', 'FAIL', 'NEEDS_CONTEXT')) "
    "OR (gate = 'G2' AND outcome IN ('PASS', 'FAIL')) "
    "OR (gate = 'G3' AND outcome IN ('GO', 'CONDITIONAL', 'NO_GO')) "
    "OR (gate = 'G4' AND outcome IN ('PASS', 'FAIL')) "
    "OR (gate = 'G5' AND outcome IN ('PASS', 'INCONCLUSIVE', 'ESCALATE')) "
    "OR (gate IN ('H1', 'H2', 'H3') "
    "AND outcome IN ('ACCEPT', 'REJECT', 'REQUEST_CHANGES'))"
)


def _forbidden_keys_sql(variable: str) -> str:
    array = ", ".join(f"'{key}'" for key in FORBIDDEN_KEYS)
    return f"""
    IF EXISTS (
      WITH RECURSIVE nodes(value) AS (
        SELECT {variable}
        UNION ALL
        SELECT child.value
        FROM nodes n
        CROSS JOIN LATERAL (
          SELECT e.value
          FROM jsonb_each(
            CASE WHEN jsonb_typeof(n.value) = 'object'
                 THEN n.value ELSE '{{}}'::jsonb END
          ) AS e(key, value)
          UNION ALL
          SELECT a.value
          FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(n.value) = 'array'
                 THEN n.value ELSE '[]'::jsonb END
          ) AS a(value)
        ) AS child
      )
      SELECT 1
      FROM nodes n
      CROSS JOIN LATERAL jsonb_object_keys(
        CASE WHEN jsonb_typeof(n.value) = 'object'
             THEN n.value ELSE '{{}}'::jsonb END
      ) AS k(name)
      WHERE lower(k.name) = ANY (ARRAY[{array}])
    ) THEN
      RAISE EXCEPTION '{variable} contains a forbidden key'
        USING ERRCODE = 'check_violation';
    END IF;
    """


def _projections() -> None:
    run_columns = (
        "id uuid, customer_id uuid, trigger_kind text, trigger_ref jsonb, "
        "requested_by uuid, status text, current_stage text, revision_id uuid, "
        "idempotency_key text, budget jsonb, budget_spent jsonb, "
        "created_at timestamptz, updated_at timestamptz"
    )
    run_select = (
        "r.id, r.customer_id, r.trigger_kind, r.trigger_ref, r.requested_by, "
        "r.status, r.current_stage, r.revision_id, r.idempotency_key::text, "
        "r.budget, r.budget_spent, r.created_at, r.updated_at"
    )
    op.execute(
        f"""
        CREATE FUNCTION harness.authorized_runs(p_customer_ids uuid[])
        RETURNS TABLE ({run_columns})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT {run_select}
          FROM harness.runs r
          WHERE r.customer_id = ANY (p_customer_ids)
            AND r.customer_id = ANY (app.current_customer_ids())
          ORDER BY r.created_at DESC, r.id
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION harness.authorized_run(
          p_run_id uuid,
          p_customer_ids uuid[]
        )
        RETURNS TABLE ({run_columns})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT {run_select}
          FROM harness.runs r
          WHERE r.id = p_run_id
            AND r.customer_id = ANY (p_customer_ids)
            AND r.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    event_columns = (
        "id uuid, customer_id uuid, run_id uuid, seq integer, stage text, "
        "event_type text, artifact_id uuid, actor_id uuid, actor_kind text, "
        "payload jsonb, occurred_at timestamptz"
    )
    event_select = (
        "e.id, e.customer_id, e.run_id, e.seq, e.stage, e.event_type, "
        "e.artifact_id, e.actor_id, e.actor_kind, e.payload, e.occurred_at"
    )
    op.execute(
        f"""
        CREATE FUNCTION harness.authorized_run_events(
          p_run_id uuid,
          p_customer_ids uuid[]
        )
        RETURNS TABLE ({event_columns})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT {event_select}
          FROM harness.run_events e
          WHERE e.run_id = p_run_id
            AND e.customer_id = ANY (p_customer_ids)
            AND e.customer_id = ANY (app.current_customer_ids())
          ORDER BY e.seq
        $$
        """
    )
    artifact_columns = (
        "id uuid, revision_id uuid, customer_id uuid, run_id uuid, stage text, "
        "artifact_type text, schema_version integer, parent_artifact_id uuid, "
        "body jsonb, digest text, report_id uuid, report_revision_id uuid, "
        "report_digest text, profile_revision_id uuid, inventory_revision_id uuid, "
        "status text, created_by uuid, created_at timestamptz, updated_at timestamptz"
    )
    artifact_select = (
        "a.id, a.revision_id, a.customer_id, a.run_id, a.stage, a.artifact_type, "
        "a.schema_version, a.parent_artifact_id, a.body, a.digest::text, "
        "a.report_id, a.report_revision_id, a.report_digest::text, "
        "a.profile_revision_id, a.inventory_revision_id, a.status, a.created_by, "
        "a.created_at, a.updated_at"
    )
    op.execute(
        f"""
        CREATE FUNCTION harness.authorized_artifacts(
          p_run_id uuid,
          p_customer_ids uuid[]
        )
        RETURNS TABLE ({artifact_columns})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT {artifact_select}
          FROM harness.artifacts a
          WHERE a.run_id = p_run_id
            AND a.customer_id = ANY (p_customer_ids)
            AND a.customer_id = ANY (app.current_customer_ids())
          ORDER BY a.created_at, a.id
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION harness.authorized_artifact(
          p_artifact_id uuid,
          p_customer_ids uuid[]
        )
        RETURNS TABLE ({artifact_columns})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT {artifact_select}
          FROM harness.artifacts a
          WHERE a.id = p_artifact_id
            AND a.customer_id = ANY (p_customer_ids)
            AND a.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    gate_columns = (
        "id uuid, customer_id uuid, run_id uuid, artifact_id uuid, gate text, "
        "outcome text, reason_code text, details jsonb, decided_by uuid, "
        "decided_at timestamptz"
    )
    gate_select = (
        "g.id, g.customer_id, g.run_id, g.artifact_id, g.gate, g.outcome, "
        "g.reason_code::text, g.details, g.decided_by, g.decided_at"
    )
    op.execute(
        f"""
        CREATE FUNCTION harness.authorized_gate_results(
          p_run_id uuid,
          p_customer_ids uuid[]
        )
        RETURNS TABLE ({gate_columns})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT {gate_select}
          FROM harness.gate_results g
          WHERE g.run_id = p_run_id
            AND g.customer_id = ANY (p_customer_ids)
            AND g.customer_id = ANY (app.current_customer_ids())
          ORDER BY g.decided_at, g.id
        $$
        """
    )


def _guards() -> None:
    op.execute(
        """
        CREATE FUNCTION harness.guard_run_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'harness runs cannot be deleted'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF coalesce(current_setting('app.harness_run_cas', true), '') <> 'true' THEN
            RAISE EXCEPTION 'harness run changes only through the CAS function'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NEW.id IS DISTINCT FROM OLD.id
             OR NEW.customer_id IS DISTINCT FROM OLD.customer_id
             OR NEW.trigger_kind IS DISTINCT FROM OLD.trigger_kind
             OR NEW.trigger_ref IS DISTINCT FROM OLD.trigger_ref
             OR NEW.requested_by IS DISTINCT FROM OLD.requested_by
             OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
             OR NEW.budget IS DISTINCT FROM OLD.budget
             OR NEW.budget_spent IS DISTINCT FROM OLD.budget_spent
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'harness run immutable columns cannot change'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION harness.guard_artifact_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'harness artifacts cannot be deleted'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF coalesce(current_setting('app.harness_artifact_cas', true), '') <> 'true' THEN
            RAISE EXCEPTION 'harness artifact changes only through the CAS function'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NEW.id IS DISTINCT FROM OLD.id
             OR NEW.customer_id IS DISTINCT FROM OLD.customer_id
             OR NEW.run_id IS DISTINCT FROM OLD.run_id
             OR NEW.stage IS DISTINCT FROM OLD.stage
             OR NEW.artifact_type IS DISTINCT FROM OLD.artifact_type
             OR NEW.schema_version IS DISTINCT FROM OLD.schema_version
             OR NEW.parent_artifact_id IS DISTINCT FROM OLD.parent_artifact_id
             OR NEW.body IS DISTINCT FROM OLD.body
             OR NEW.digest IS DISTINCT FROM OLD.digest
             OR NEW.report_id IS DISTINCT FROM OLD.report_id
             OR NEW.report_revision_id IS DISTINCT FROM OLD.report_revision_id
             OR NEW.report_digest IS DISTINCT FROM OLD.report_digest
             OR NEW.profile_revision_id IS DISTINCT FROM OLD.profile_revision_id
             OR NEW.inventory_revision_id IS DISTINCT FROM OLD.inventory_revision_id
             OR NEW.created_by IS DISTINCT FROM OLD.created_by
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'harness artifact immutable columns cannot change'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN NEW;
        END
        $$
        """
    )


def _writers() -> None:
    op.execute(
        """
        CREATE FUNCTION harness.create_run(
          p_id uuid,
          p_customer_id uuid,
          p_trigger_kind text,
          p_trigger_ref jsonb,
          p_requested_by uuid,
          p_idempotency_key text,
          p_budget jsonb
        )
        RETURNS TABLE (run_id uuid, created boolean)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_id uuid;
          v_created boolean := false;
        BEGIN
          IF p_id IS NULL THEN
            RAISE EXCEPTION 'harness run id is required'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'harness run belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_requested_by IS NULL
             OR p_requested_by IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'harness run requester must be the caller'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          INSERT INTO harness.runs (
            id, customer_id, trigger_kind, trigger_ref, requested_by, status,
            current_stage, idempotency_key, budget
          ) VALUES (
            p_id, p_customer_id, p_trigger_kind, p_trigger_ref, p_requested_by,
            'RUNNING', 'S0', p_idempotency_key, p_budget
          )
          ON CONFLICT (customer_id, idempotency_key) DO NOTHING
          RETURNING id INTO v_id;

          IF v_id IS NULL THEN
            SELECT r.id INTO v_id
            FROM harness.runs r
            WHERE r.customer_id = p_customer_id
              AND r.idempotency_key = p_idempotency_key;
          ELSE
            v_created := true;
            INSERT INTO harness.run_events (
              id, customer_id, run_id, seq, stage, event_type, actor_id,
              actor_kind, payload
            ) VALUES (
              gen_random_uuid(), p_customer_id, v_id, 1, 'S0', 'RUN_CREATED',
              p_requested_by, 'USER',
              jsonb_build_object('triggerKind', p_trigger_kind)
            );
          END IF;
          RETURN QUERY SELECT v_id, v_created;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION harness.next_run_event_seq(
          p_customer_id uuid,
          p_run_id uuid
        )
        RETURNS integer
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_next integer;
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'harness run belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          PERFORM 1
          FROM harness.runs r
          WHERE r.id = p_run_id
            AND r.customer_id = p_customer_id
          FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'harness run is outside the tenant scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT coalesce(max(e.seq), 0) + 1 INTO v_next
          FROM harness.run_events e
          WHERE e.run_id = p_run_id
            AND e.customer_id = p_customer_id;
          RETURN v_next;
        END
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION harness.append_run_event(
          p_id uuid,
          p_customer_id uuid,
          p_run_id uuid,
          p_seq integer,
          p_stage text,
          p_event_type text,
          p_artifact_id uuid,
          p_actor_id uuid,
          p_actor_kind text,
          p_payload jsonb
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_id uuid;
          v_next integer;
          v_run_status text;
          v_payload jsonb := coalesce(p_payload, '{{}}'::jsonb);
        BEGIN
          IF p_id IS NULL THEN
            RAISE EXCEPTION 'run event id is required'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'run event belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT r.status INTO v_run_status
          FROM harness.runs r
          WHERE r.id = p_run_id
            AND r.customer_id = p_customer_id
          FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'harness run is outside the tenant scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF v_run_status IN ('COMPLETED', 'CANCELLED', 'FAILED', 'NO_GO') THEN
            RAISE EXCEPTION 'harness run is terminal'
              USING ERRCODE = 'check_violation';
          END IF;
          v_next := harness.next_run_event_seq(p_customer_id, p_run_id);
          IF p_seq IS NULL OR p_seq <> v_next THEN
            RAISE EXCEPTION 'run event seq must be the next gapless sequence'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_actor_kind = 'USER'
             AND (p_actor_id IS NULL
                  OR p_actor_id IS DISTINCT FROM app.current_user_id()) THEN
            RAISE EXCEPTION 'run event user actor must be the caller'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_artifact_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM harness.artifacts a
            WHERE a.id = p_artifact_id
              AND a.customer_id = p_customer_id
              AND a.run_id = p_run_id
          ) THEN
            RAISE EXCEPTION 'run event artifact is outside the run'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          {_forbidden_keys_sql('v_payload')}
          INSERT INTO harness.run_events (
            id, customer_id, run_id, seq, stage, event_type, artifact_id,
            actor_id, actor_kind, payload
          ) VALUES (
            p_id, p_customer_id, p_run_id, p_seq, p_stage, p_event_type,
            p_artifact_id, p_actor_id, p_actor_kind, v_payload
          )
          RETURNING id INTO v_id;
          RETURN v_id;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION harness.append_artifact(
          p_id uuid,
          p_customer_id uuid,
          p_run_id uuid,
          p_stage text,
          p_artifact_type text,
          p_schema_version integer,
          p_parent_artifact_id uuid,
          p_body jsonb,
          p_digest text,
          p_report_id uuid,
          p_report_revision_id uuid,
          p_report_digest text,
          p_profile_revision_id uuid,
          p_inventory_revision_id uuid,
          p_created_by uuid
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_id uuid;
          v_run_status text;
        BEGIN
          IF p_id IS NULL THEN
            RAISE EXCEPTION 'artifact id is required'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'artifact belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT r.status INTO v_run_status
          FROM harness.runs r
          WHERE r.id = p_run_id
            AND r.customer_id = p_customer_id
          FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'harness run is outside the tenant scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF v_run_status NOT IN ('RUNNING', 'WAITING_HUMAN') THEN
            RAISE EXCEPTION 'harness run is not accepting artifacts'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_created_by IS NOT NULL
             AND p_created_by IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'artifact author must be the caller or system'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_parent_artifact_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM harness.artifacts a
            WHERE a.id = p_parent_artifact_id
              AND a.customer_id = p_customer_id
              AND a.run_id = p_run_id
          ) THEN
            RAISE EXCEPTION 'parent artifact is outside the run'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_report_id IS NOT NULL THEN
            IF p_report_revision_id IS NULL OR p_report_digest IS NULL THEN
              RAISE EXCEPTION 'report pins must be all set or all null'
                USING ERRCODE = 'check_violation';
            END IF;
            IF NOT EXISTS (
              SELECT 1
              FROM intelligence.authorized_latest_report(
                     p_report_id, app.current_customer_ids()) r
              WHERE r.report_id = p_report_id
                AND r.report_revision_id = p_report_revision_id
                AND r.content_digest = p_report_digest
            ) THEN
              RAISE EXCEPTION 'report revision is not authorized for this tenant'
                USING ERRCODE = 'insufficient_privilege';
            END IF;
          ELSIF p_report_revision_id IS NOT NULL OR p_report_digest IS NOT NULL THEN
            RAISE EXCEPTION 'report pins must be all set or all null'
              USING ERRCODE = 'check_violation';
          END IF;

          INSERT INTO harness.artifacts (
            id, customer_id, run_id, stage, artifact_type, schema_version,
            parent_artifact_id, body, digest, report_id, report_revision_id,
            report_digest, profile_revision_id, inventory_revision_id, created_by
          ) VALUES (
            p_id, p_customer_id, p_run_id, p_stage, p_artifact_type,
            p_schema_version, p_parent_artifact_id, p_body, p_digest,
            p_report_id, p_report_revision_id, p_report_digest,
            p_profile_revision_id, p_inventory_revision_id, p_created_by
          )
          ON CONFLICT (run_id, artifact_type, digest) DO NOTHING
          RETURNING id INTO v_id;
          IF v_id IS NULL THEN
            SELECT a.id INTO v_id
            FROM harness.artifacts a
            WHERE a.run_id = p_run_id
              AND a.artifact_type = p_artifact_type
              AND a.digest = p_digest
              AND a.customer_id = p_customer_id;
          END IF;
          IF v_id IS NULL THEN
            RAISE EXCEPTION 'artifact write conflicted without an existing row'
              USING ERRCODE = 'unique_violation';
          END IF;
          RETURN v_id;
        END
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION harness.append_gate_result(
          p_id uuid,
          p_customer_id uuid,
          p_run_id uuid,
          p_artifact_id uuid,
          p_gate text,
          p_outcome text,
          p_reason_code text,
          p_details jsonb,
          p_decided_by uuid
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_id uuid;
          v_details jsonb := coalesce(p_details, '{{}}'::jsonb);
          v_run_status text;
          v_artifact_revision uuid;
          v_artifact_digest text;
          v_artifact_author uuid;
        BEGIN
          IF p_id IS NULL THEN
            RAISE EXCEPTION 'gate result id is required'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'gate result belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT r.status INTO v_run_status
          FROM harness.runs r
          WHERE r.id = p_run_id
            AND r.customer_id = p_customer_id
          FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'harness run is outside the tenant scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF v_run_status IN ('COMPLETED', 'CANCELLED', 'FAILED', 'NO_GO') THEN
            RAISE EXCEPTION 'harness run is terminal'
              USING ERRCODE = 'check_violation';
          END IF;
          IF jsonb_typeof(v_details) IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'gate details must be a JSON object'
              USING ERRCODE = 'check_violation';
          END IF;
          {_forbidden_keys_sql('v_details')}
          IF p_artifact_id IS NOT NULL THEN
            SELECT a.revision_id, a.digest::text, a.created_by
              INTO v_artifact_revision, v_artifact_digest, v_artifact_author
            FROM harness.artifacts a
            WHERE a.id = p_artifact_id
              AND a.customer_id = p_customer_id
              AND a.run_id = p_run_id
            FOR UPDATE;
            IF NOT FOUND THEN
              RAISE EXCEPTION 'gate artifact is outside the run'
                USING ERRCODE = 'insufficient_privilege';
            END IF;
          END IF;
          IF p_gate IN ('H1', 'H2', 'H3') THEN
            IF p_artifact_id IS NULL THEN
              RAISE EXCEPTION 'human gate requires an artifact'
                USING ERRCODE = 'check_violation';
            END IF;
            IF p_decided_by IS NULL
               OR p_decided_by IS DISTINCT FROM app.current_user_id() THEN
              RAISE EXCEPTION 'human gate decider must be the caller'
                USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF v_artifact_author IS NULL OR v_artifact_author = p_decided_by THEN
              RAISE EXCEPTION 'self-review is not allowed'
                USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF NOT (v_details ? 'expectedArtifactDigest') THEN
              RAISE EXCEPTION 'human gate requires expectedArtifactDigest'
                USING ERRCODE = 'check_violation';
            END IF;
            IF v_details->>'expectedArtifactDigest' IS DISTINCT FROM v_artifact_digest THEN
              RAISE EXCEPTION 'stale artifact digest'
                USING ERRCODE = 'serialization_failure';
            END IF;
            IF v_details ? 'expectedArtifactId'
               AND v_details->>'expectedArtifactId' IS DISTINCT FROM p_artifact_id::text THEN
              RAISE EXCEPTION 'stale artifact id'
                USING ERRCODE = 'serialization_failure';
            END IF;
            IF v_details ? 'expectedRevisionId'
               AND v_details->>'expectedRevisionId'
                   IS DISTINCT FROM v_artifact_revision::text THEN
              RAISE EXCEPTION 'stale artifact revision'
                USING ERRCODE = 'serialization_failure';
            END IF;
            PERFORM pg_advisory_xact_lock(
              hashtextextended(
                p_customer_id::text || ':' || p_artifact_id::text || ':' || p_gate, 0));
            IF EXISTS (
              SELECT 1 FROM harness.gate_results g
              WHERE g.customer_id = p_customer_id
                AND g.artifact_id = p_artifact_id
                AND g.gate = p_gate
                AND g.outcome IN ('ACCEPT', 'REJECT')
            ) THEN
              RAISE EXCEPTION 'a final human decision already exists'
                USING ERRCODE = 'serialization_failure';
            END IF;
          ELSIF p_decided_by IS NOT NULL
                AND p_decided_by IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'gate decider must be the caller'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          INSERT INTO harness.gate_results (
            id, customer_id, run_id, artifact_id, gate, outcome,
            reason_code, details, decided_by
          ) VALUES (
            p_id, p_customer_id, p_run_id, p_artifact_id, p_gate,
            p_outcome, p_reason_code, v_details, p_decided_by
          )
          RETURNING id INTO v_id;
          INSERT INTO governance.audit_events (
            id, actor_id, action, object_type, object_id, revision_id,
            customer_id, correlation_id, payload
          ) VALUES (
            gen_random_uuid(), p_decided_by, 'HARNESS_GATE_RESULT',
            'harness_gate_result', v_id, NULL, p_customer_id, p_run_id::text,
            jsonb_build_object(
              'gate', p_gate, 'outcome', p_outcome, 'reasonCode', p_reason_code,
              'artifactId', p_artifact_id, 'artifactDigest', v_artifact_digest)
          );
          RETURN v_id;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION harness.cas_run_state(
          p_customer_id uuid,
          p_run_id uuid,
          p_expected_revision_id uuid,
          p_status text,
          p_current_stage text
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_current_revision uuid;
          v_status text;
          v_stage text;
          v_new uuid;
          v_status_allowed boolean;
          v_stage_allowed boolean;
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'harness run belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT r.revision_id, r.status, r.current_stage
            INTO v_current_revision, v_status, v_stage
          FROM harness.runs r
          WHERE r.id = p_run_id
            AND r.customer_id = p_customer_id
          FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'harness run is outside the tenant scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_expected_revision_id IS NULL
             OR v_current_revision IS DISTINCT FROM p_expected_revision_id THEN
            RAISE EXCEPTION 'stale harness run revision'
              USING ERRCODE = 'serialization_failure';
          END IF;
          v_status_allowed := CASE
            WHEN v_status = 'RUNNING'
              THEN p_status IN ('RUNNING', 'WAITING_HUMAN', 'COMPLETED',
                                'NO_GO', 'FAILED', 'CANCELLED')
            WHEN v_status = 'WAITING_HUMAN'
              THEN p_status IN ('RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED')
            ELSE false
          END;
          IF NOT coalesce(v_status_allowed, false) THEN
            RAISE EXCEPTION 'run status transition is not allowed'
              USING ERRCODE = 'check_violation';
          END IF;
          v_stage_allowed :=
            coalesce(p_current_stage = v_stage, false)
            OR coalesce(
              array_position(
                ARRAY['S0', 'S1', 'S2', 'S3', 'S4', 'H1', 'S6', 'H2', 'S7', 'H3', 'DONE'],
                p_current_stage)
              > array_position(
                ARRAY['S0', 'S1', 'S2', 'S3', 'S4', 'H1', 'S6', 'H2', 'S7', 'H3', 'DONE'],
                v_stage),
              false)
            OR (v_stage = 'H1' AND p_current_stage IN ('S2', 'S3', 'S4'))
            OR (v_stage = 'H2' AND p_current_stage = 'S6');
          IF NOT coalesce(v_stage_allowed, false) THEN
            RAISE EXCEPTION 'run stage transition is not allowed'
              USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.harness_run_cas', 'true', true);
          UPDATE harness.runs
          SET status = p_status,
              current_stage = p_current_stage,
              revision_id = gen_random_uuid(),
              updated_at = now()
          WHERE id = p_run_id
            AND customer_id = p_customer_id
            AND revision_id = p_expected_revision_id
          RETURNING revision_id INTO v_new;
          PERFORM set_config('app.harness_run_cas', '', true);
          IF v_new IS NULL THEN
            RAISE EXCEPTION 'stale harness run revision'
              USING ERRCODE = 'serialization_failure';
          END IF;
          RETURN v_new;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION harness.cas_artifact_status(
          p_customer_id uuid,
          p_artifact_id uuid,
          p_expected_revision_id uuid,
          p_status text
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_current uuid;
          v_status text;
          v_run_id uuid;
          v_new uuid;
          v_allowed boolean;
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'artifact belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT a.revision_id, a.status, a.run_id
            INTO v_current, v_status, v_run_id
          FROM harness.artifacts a
          WHERE a.id = p_artifact_id
            AND a.customer_id = p_customer_id
          FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'artifact is outside the tenant scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_expected_revision_id IS NULL
             OR v_current IS DISTINCT FROM p_expected_revision_id THEN
            RAISE EXCEPTION 'stale artifact revision'
              USING ERRCODE = 'serialization_failure';
          END IF;
          v_allowed :=
            (v_status = 'PROPOSED' AND p_status IN ('ACCEPTED', 'REJECTED', 'SUPERSEDED'))
            OR (v_status = 'ACCEPTED' AND p_status = 'SUPERSEDED' AND EXISTS (
              SELECT 1 FROM harness.artifacts child
              WHERE child.parent_artifact_id = p_artifact_id
                AND child.customer_id = p_customer_id
                AND child.run_id = v_run_id
            ));
          IF NOT coalesce(v_allowed, false) THEN
            RAISE EXCEPTION 'artifact status transition is not allowed'
              USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.harness_artifact_cas', 'true', true);
          UPDATE harness.artifacts
          SET status = p_status,
              revision_id = gen_random_uuid(),
              updated_at = now()
          WHERE id = p_artifact_id
            AND customer_id = p_customer_id
            AND revision_id = p_expected_revision_id
          RETURNING revision_id INTO v_new;
          PERFORM set_config('app.harness_artifact_cas', '', true);
          IF v_new IS NULL THEN
            RAISE EXCEPTION 'stale artifact revision'
              USING ERRCODE = 'serialization_failure';
          END IF;
          RETURN v_new;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION harness.cancel_run(
          p_customer_id uuid,
          p_run_id uuid,
          p_actor_id uuid,
          p_reason_code text
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_current uuid;
          v_status text;
          v_stage text;
          v_new uuid;
          v_seq integer;
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'harness run belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_actor_id IS NULL
             OR p_actor_id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'run canceller must be the caller'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT r.revision_id, r.status, r.current_stage
            INTO v_current, v_status, v_stage
          FROM harness.runs r
          WHERE r.id = p_run_id
            AND r.customer_id = p_customer_id
          FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'harness run is outside the tenant scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF v_status IN ('COMPLETED', 'CANCELLED', 'FAILED', 'NO_GO') THEN
            RAISE EXCEPTION 'harness run is already terminal'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_reason_code IS NOT NULL
             AND p_reason_code !~ '^[A-Z0-9_]{1,64}$' THEN
            RAISE EXCEPTION 'run reason code must be a neutral code'
              USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.harness_run_cas', 'true', true);
          UPDATE harness.runs
          SET status = 'CANCELLED',
              current_stage = 'DONE',
              revision_id = gen_random_uuid(),
              updated_at = now()
          WHERE id = p_run_id
            AND customer_id = p_customer_id
            AND revision_id = v_current
          RETURNING revision_id INTO v_new;
          PERFORM set_config('app.harness_run_cas', '', true);
          IF v_new IS NULL THEN
            RAISE EXCEPTION 'stale harness run revision'
              USING ERRCODE = 'serialization_failure';
          END IF;
          SELECT coalesce(max(e.seq), 0) + 1 INTO v_seq
          FROM harness.run_events e
          WHERE e.run_id = p_run_id
            AND e.customer_id = p_customer_id;
          INSERT INTO harness.run_events (
            id, customer_id, run_id, seq, stage, event_type, actor_id,
            actor_kind, payload
          ) VALUES (
            gen_random_uuid(), p_customer_id, p_run_id, v_seq,
            CASE WHEN v_stage IN ('S0', 'S1', 'S2', 'S3', 'S4', 'S6', 'S7', 'H1', 'H2', 'H3')
                 THEN v_stage ELSE NULL END,
            'CANCELLED', p_actor_id, 'USER',
            CASE WHEN p_reason_code IS NULL THEN '{}'::jsonb
                 ELSE jsonb_build_object('reasonCode', p_reason_code) END
          );
          INSERT INTO governance.audit_events (
            id, actor_id, action, object_type, object_id, revision_id,
            customer_id, correlation_id, payload
          ) VALUES (
            gen_random_uuid(), p_actor_id, 'HARNESS_RUN_CANCELLED', 'harness_run',
            p_run_id, v_new, p_customer_id, p_run_id::text,
            CASE WHEN p_reason_code IS NULL THEN '{}'::jsonb
                 ELSE jsonb_build_object('reasonCode', p_reason_code) END
          );
          RETURN v_new;
        END
        $$
        """
    )


def _grant_functions() -> None:
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")
    for function in GUARD_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")


def _hunting_evidence_function(with_substring_check: bool) -> None:
    check = ""
    if with_substring_check:
        substring_message = (
            "verified evidence quote must be an exact substring "
            "of the authorized report revision"
        )
        check = f"""
          -- A verified quote must be a non-blank exact substring
          -- (position() is case-sensitive and does not normalise whitespace).
          IF coalesce(p_verified, false) THEN
            IF p_quote IS NULL OR btrim(p_quote) = '' THEN
              RAISE EXCEPTION 'verified evidence quote must not be blank'
                USING ERRCODE = 'check_violation';
            END IF;
            IF NOT EXISTS (
              SELECT 1
              FROM hunting.hunt_hypotheses h
              JOIN intelligence.report_revisions rr
                ON rr.id = p_report_revision_id
               AND rr.report_id = h.report_id
               AND rr.content_digest = h.report_digest
              WHERE h.id = p_hypothesis_id
                AND h.customer_id = p_customer_id
                AND position(p_quote IN rr.summary) > 0
            ) THEN
              RAISE EXCEPTION
                '{substring_message}'
                USING ERRCODE = 'check_violation';
            END IF;
          END IF;
        """
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION hunting.insert_hunt_hypothesis_evidence(
          p_id uuid,
          p_customer_id uuid,
          p_hypothesis_id uuid,
          p_quote text,
          p_report_revision_id uuid,
          p_ordinal integer,
          p_verified boolean
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_id uuid;
        BEGIN
          IF p_id IS NULL THEN
            RAISE EXCEPTION 'hunt evidence id is required'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'hunt evidence belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NOT EXISTS (
            SELECT 1
            FROM hunting.hunt_hypotheses h
            JOIN intelligence.report_revisions rr
              ON rr.id = p_report_revision_id
             AND rr.report_id = h.report_id
             AND rr.content_digest = h.report_digest
            WHERE h.id = p_hypothesis_id
              AND h.customer_id = p_customer_id
          ) THEN
            RAISE EXCEPTION
              'evidence revision does not match the caller hypothesis report'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          {check}
          INSERT INTO hunting.hunt_hypothesis_evidence (
            id, customer_id, hypothesis_id, quote, report_revision_id,
            ordinal, verified
          ) VALUES (
            p_id, p_customer_id, p_hypothesis_id, p_quote,
            p_report_revision_id, p_ordinal, coalesce(p_verified, false)
          )
          RETURNING id INTO v_id;
          RETURN v_id;
        END
        $$
        """
    )


def upgrade() -> None:
    op.execute("CREATE SCHEMA harness")
    op.execute("REVOKE ALL ON SCHEMA harness FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA harness TO cyberjab_app")

    op.execute(
        "ALTER TABLE customers.profile_revisions "
        "ADD CONSTRAINT uq_profile_revisions_customer_id UNIQUE (customer_id, id)"
    )
    op.execute(
        "ALTER TABLE customers.inventory_revisions "
        "ADD CONSTRAINT uq_inventory_revisions_customer_id UNIQUE (customer_id, id)"
    )
    # The digest half of the artifact revision pin needs a unique key on
    # (id, content_digest) for its composite foreign key; `id` is already the
    # primary key, so the index is purely additive.
    op.execute(
        "CREATE UNIQUE INDEX uq_report_revisions_id_digest "
        "ON intelligence.report_revisions (id, content_digest)"
    )

    op.create_table(
        "runs",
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
                "customers.organizations.id", name="fk_harness_runs_customer"
            ),
            nullable=False,
        ),
        sa.Column("trigger_kind", sa.Text, nullable=False),
        sa.Column("trigger_ref", postgresql.JSONB, nullable=False),
        sa.Column(
            "requested_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_harness_runs_requested_by"),
            nullable=False,
        ),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("current_stage", sa.Text, nullable=False),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("budget", postgresql.JSONB, nullable=False),
        sa.Column(
            "budget_spent",
            postgresql.JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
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
            f"trigger_kind IN ({_sql_list(TRIGGER_KINDS)})",
            name="ck_harness_runs_trigger_kind",
        ),
        sa.CheckConstraint(TRIGGER_REF_CHECK, name="ck_harness_runs_trigger_ref"),
        sa.CheckConstraint(
            f"status IN ({_sql_list(RUN_STATUSES)})",
            name="ck_harness_runs_status",
        ),
        sa.CheckConstraint(
            f"current_stage IN ({_sql_list(RUN_STAGES)})",
            name="ck_harness_runs_stage",
        ),
        sa.CheckConstraint(
            f"idempotency_key {DIGEST_CHECK}",
            name="ck_harness_runs_idempotency_key",
        ),
        sa.CheckConstraint(BUDGET_CHECK, name="ck_harness_runs_budget"),
        sa.CheckConstraint(BUDGET_SPENT_CHECK, name="ck_harness_runs_budget_spent"),
        sa.UniqueConstraint(
            "customer_id", "idempotency_key", name="uq_harness_runs_idempotency"
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_harness_runs_customer_id"
        ),
        schema="harness",
    )

    op.create_table(
        "artifacts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_harness_artifacts_customer"
            ),
            nullable=False,
        ),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("stage", sa.Text, nullable=False),
        sa.Column("artifact_type", sa.Text, nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("parent_artifact_id", postgresql.UUID(as_uuid=True)),
        sa.Column("body", postgresql.JSONB, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True)),
        sa.Column("report_revision_id", postgresql.UUID(as_uuid=True)),
        sa.Column("report_digest", sa.String(64)),
        sa.Column("profile_revision_id", postgresql.UUID(as_uuid=True)),
        sa.Column("inventory_revision_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "status",
            sa.Text,
            nullable=False,
            server_default="PROPOSED",
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_harness_artifacts_created_by"),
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
            f"stage IN ({_sql_list(ARTIFACT_STAGES)})",
            name="ck_harness_artifacts_stage",
        ),
        sa.CheckConstraint(
            f"artifact_type IN ({_sql_list(ARTIFACT_TYPES)})",
            name="ck_harness_artifacts_type",
        ),
        sa.CheckConstraint(
            "schema_version >= 1", name="ck_harness_artifacts_schema_version"
        ),
        sa.CheckConstraint(
            "octet_length(body::text) <= 262144", name="ck_harness_artifacts_body"
        ),
        sa.CheckConstraint(
            f"digest {DIGEST_CHECK}", name="ck_harness_artifacts_digest"
        ),
        sa.CheckConstraint(
            "report_digest IS NULL OR report_digest ~ '^[0-9a-f]{64}$'",
            name="ck_harness_artifacts_report_digest",
        ),
        sa.CheckConstraint(
            REPORT_PINS_CHECK, name="ck_harness_artifacts_report_pins"
        ),
        sa.CheckConstraint(
            f"status IN ({_sql_list(ARTIFACT_STATUSES)})",
            name="ck_harness_artifacts_status",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "run_id"],
            ["harness.runs.customer_id", "harness.runs.id"],
            name="fk_harness_artifacts_run",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "parent_artifact_id"],
            ["harness.artifacts.customer_id", "harness.artifacts.id"],
            name="fk_harness_artifacts_parent",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "report_id"],
            ["relevance.matches.customer_id", "relevance.matches.report_id"],
            name="fk_harness_artifacts_match",
        ),
        sa.ForeignKeyConstraint(
            ["report_revision_id", "report_digest"],
            [
                "intelligence.report_revisions.id",
                "intelligence.report_revisions.content_digest",
            ],
            name="fk_harness_artifacts_revision",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "profile_revision_id"],
            ["customers.profile_revisions.customer_id", "customers.profile_revisions.id"],
            name="fk_harness_artifacts_profile",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "inventory_revision_id"],
            ["customers.inventory_revisions.customer_id", "customers.inventory_revisions.id"],
            name="fk_harness_artifacts_inventory",
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_harness_artifacts_customer_id"
        ),
        sa.UniqueConstraint(
            "customer_id", "run_id", "id", name="uq_harness_artifacts_run_id_id"
        ),
        sa.UniqueConstraint(
            "run_id", "artifact_type", "digest", name="uq_harness_artifacts_idempotency"
        ),
        schema="harness",
    )

    op.create_table(
        "run_events",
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
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("stage", sa.Text),
        sa.Column("event_type", sa.Text, nullable=False),
        sa.Column("artifact_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_harness_run_events_actor"),
        ),
        sa.Column("actor_kind", sa.Text, nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("seq > 0", name="ck_harness_run_events_seq"),
        sa.CheckConstraint(
            f"stage IS NULL OR stage IN ({_sql_list(EVENT_STAGES)})",
            name="ck_harness_run_events_stage",
        ),
        sa.CheckConstraint(
            f"event_type IN ({_sql_list(EVENT_TYPES)})",
            name="ck_harness_run_events_type",
        ),
        sa.CheckConstraint(
            f"actor_kind IN ({_sql_list(ACTOR_KINDS)})",
            name="ck_harness_run_events_actor_kind",
        ),
        sa.CheckConstraint(PAYLOAD_CHECK, name="ck_harness_run_events_payload"),
        sa.ForeignKeyConstraint(
            ["customer_id", "run_id"],
            ["harness.runs.customer_id", "harness.runs.id"],
            name="fk_harness_run_events_run",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "run_id", "artifact_id"],
            [
                "harness.artifacts.customer_id",
                "harness.artifacts.run_id",
                "harness.artifacts.id",
            ],
            name="fk_harness_run_events_artifact",
        ),
        sa.UniqueConstraint("run_id", "seq", name="uq_harness_run_events_seq"),
        schema="harness",
    )

    op.create_table(
        "gate_results",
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
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("artifact_id", postgresql.UUID(as_uuid=True)),
        sa.Column("gate", sa.Text, nullable=False),
        sa.Column("outcome", sa.Text, nullable=False),
        sa.Column("reason_code", sa.String(64)),
        sa.Column(
            "details",
            postgresql.JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "decided_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_harness_gate_results_decider"),
        ),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"gate IN ({_sql_list(GATES)})",
            name="ck_harness_gate_results_gate",
        ),
        sa.CheckConstraint(
            f"outcome IN ({_sql_list(OUTCOMES)})",
            name="ck_harness_gate_results_outcome",
        ),
        sa.CheckConstraint(
            GATE_OUTCOME_CHECK, name="ck_harness_gate_results_gate_outcome"
        ),
        sa.CheckConstraint(REASON_CHECK, name="ck_harness_gate_results_reason_code"),
        sa.CheckConstraint(DETAILS_CHECK, name="ck_harness_gate_results_details"),
        sa.CheckConstraint(
            "gate NOT IN ('H1', 'H2', 'H3') OR decided_by IS NOT NULL",
            name="ck_harness_gate_results_human_decider",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "run_id"],
            ["harness.runs.customer_id", "harness.runs.id"],
            name="fk_harness_gate_results_run",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "run_id", "artifact_id"],
            [
                "harness.artifacts.customer_id",
                "harness.artifacts.run_id",
                "harness.artifacts.id",
            ],
            name="fk_harness_gate_results_artifact",
        ),
        schema="harness",
    )

    op.execute(
        "CREATE INDEX ix_harness_runs_queue "
        "ON harness.runs (customer_id, status, created_at DESC, id)"
    )
    op.execute(
        "CREATE INDEX ix_harness_artifacts_run "
        "ON harness.artifacts (customer_id, run_id, stage, created_at DESC, id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_harness_artifact_active_per_stage "
        "ON harness.artifacts (customer_id, run_id, artifact_type) "
        "WHERE status = 'PROPOSED' AND parent_artifact_id IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_harness_run_events_timeline "
        "ON harness.run_events (customer_id, run_id, seq)"
    )
    op.execute(
        "CREATE INDEX ix_harness_gates_run "
        "ON harness.gate_results (customer_id, run_id, gate, decided_at DESC)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_harness_human_final_decision "
        "ON harness.gate_results (customer_id, artifact_id, gate) "
        "WHERE gate IN ('H1', 'H2', 'H3') AND outcome IN ('ACCEPT', 'REJECT')"
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        op.execute(f"REVOKE ALL ON {table} FROM cyberjab_app")

    _projections()
    _guards()
    _writers()
    for name, table, function in TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {name} BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}"
        )
    _grant_functions()
    _hunting_evidence_function(with_substring_check=True)


def downgrade() -> None:
    # The guard is the first statement of downgrade and runs before any DDL.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m11_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM harness.runs)
               OR EXISTS (SELECT 1 FROM harness.run_events)
               OR EXISTS (SELECT 1 FROM harness.artifacts)
               OR EXISTS (SELECT 1 FROM harness.gate_results)
             ) THEN
            RAISE EXCEPTION
              '0045 downgrade drops the M11 harness objects; set '
              'app.allow_m11_drop=true with an owner waiver';
          END IF;
        END
        $$;
        """
    )

    op.execute(f"DROP TABLE IF EXISTS {GATE_RESULTS}")
    op.execute(f"DROP TABLE IF EXISTS {RUN_EVENTS}")
    op.execute(f"DROP TABLE IF EXISTS {ARTIFACTS}")
    op.execute(f"DROP TABLE IF EXISTS {RUNS}")
    op.execute(
        "DROP INDEX IF EXISTS intelligence.uq_report_revisions_id_digest"
    )
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    for function in GUARD_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute("DROP SCHEMA IF EXISTS harness")
    op.execute(
        "ALTER TABLE customers.profile_revisions "
        "DROP CONSTRAINT IF EXISTS uq_profile_revisions_customer_id"
    )
    op.execute(
        "ALTER TABLE customers.inventory_revisions "
        "DROP CONSTRAINT IF EXISTS uq_inventory_revisions_customer_id"
    )
    _hunting_evidence_function(with_substring_check=False)
