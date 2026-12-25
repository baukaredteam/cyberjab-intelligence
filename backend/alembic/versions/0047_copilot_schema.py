"""AI Analyst Copilot schema: sessions, append-only messages and suggestions.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-24

The migration adds the `copilot` schema with the three MVP tables of the
analyst copilot:

* `copilot.sessions` - one dialog owned by a user inside a customer; the
  context pin is one of CLIENT, REPORT, HUNT_HYPOTHESIS, HARNESS_RUN or
  FIELD_ONBOARDING and is validated by CHECK constraints and composite FKs
  (the report pin goes through `relevance.matches(customer_id, report_id)` and
  `intelligence.report_revisions(id, content_digest)`);
* `copilot.messages` - append-only transcript with a gapless per-session `seq`
  and idempotent `client_message_id`;
* `copilot.suggestions` - immutable proposal bodies with typed target pins,
  a canonical `content_digest` and CAS-only decision columns.

All three tables are ENABLE+FORCE RLS with `cyberjab_migrator` and owner
policies, and `cyberjab_app` has zero direct table privileges. Reads go
through three SECURITY DEFINER projections; writes, CAS transitions and
append-only inserts go through seven SECURITY DEFINER functions with
`SET search_path = pg_catalog` and tenant/owner guards. `copilot.purge_expired`
is executable only by the owner (not `cyberjab_app`). Three guard functions
enforce append-only messages, CAS-only suggestion decisions and purge-only
deletes.

The downgrade guard requires `app.allow_m12_drop=true` while any copilot row
exists, then drops only the 0047 objects.
"""

from __future__ import annotations

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None

SESSIONS = "copilot.sessions"
MESSAGES = "copilot.messages"
SUGGESTIONS = "copilot.suggestions"
TABLES = (SESSIONS, MESSAGES, SUGGESTIONS)

DIGEST_CHECK = "~ '^[0-9a-f]{64}$'"
AGENT_KEY_CHECK = "~ '^[a-z][a-z0-9_]{1,63}$'"
CONTEXT_KINDS = ("CLIENT", "REPORT", "HUNT_HYPOTHESIS", "HARNESS_RUN", "FIELD_ONBOARDING")
MESSAGE_ROLES = ("user", "assistant")
AUTHOR_KINDS = ("human", "agent", "system")
TARGET_KINDS = (
    "HUNT_HYPOTHESIS",
    "HUNT_PLAN",
    "QUERY_DRAFT",
    "FIELD_MAPPING",
    "REPORT_DRAFT",
    "MEMORY_CANDIDATE",
    "NOTE",
)
SUGGESTION_STATUSES = ("PROPOSED", "APPLIED", "DISCARDED", "SUPERSEDED")

PROJECTIONS = (
    "copilot.authorized_sessions(uuid, uuid[])",
    "copilot.authorized_messages(uuid, uuid[], uuid)",
    "copilot.authorized_suggestions(uuid, uuid[], uuid)",
)
WRITERS = (
    "copilot.create_session(uuid, uuid, text, text, uuid, uuid, text, uuid, uuid, uuid, text)",
    (
        "copilot.update_session(uuid, uuid, text, text, uuid, uuid, text, uuid, uuid, uuid, "
        "text, boolean)"
    ),
    "copilot.lock_suggestion(uuid, uuid)",
    (
        "copilot.append_message(uuid, uuid, text, text, uuid, text, uuid, integer, text, "
        "jsonb, jsonb, uuid)"
    ),
    (
        "copilot.create_suggestion(uuid, uuid, uuid, text, uuid, uuid, uuid, uuid, uuid, text, "
        "uuid, uuid, jsonb, jsonb, text, text)"
    ),
)
CAS_FUNCTIONS = (
    "copilot.apply_suggestion(uuid, text, jsonb)",
    "copilot.discard_suggestion(uuid, text)",
)
APP_FUNCTIONS = PROJECTIONS + WRITERS + CAS_FUNCTIONS
GUARD_FUNCTIONS = (
    "copilot.guard_message_mutation()",
    "copilot.guard_suggestion_mutation()",
    "copilot.guard_session_delete()",
)
PURGE_FUNCTION = "copilot.purge_expired(timestamptz, integer)"
TRIGGERS = (
    ("trg_copilot_sessions_guard", SESSIONS, "BEFORE DELETE", "copilot.guard_session_delete()"),
    (
        "trg_copilot_messages_immutable",
        MESSAGES,
        "BEFORE UPDATE OR DELETE",
        "copilot.guard_message_mutation()",
    ),
    (
        "trg_copilot_suggestions_guard",
        SUGGESTIONS,
        "BEFORE UPDATE OR DELETE",
        "copilot.guard_suggestion_mutation()",
    ),
)


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(repr(value) for value in values)


def _tables() -> None:
    op.execute(
        f"""
        CREATE TABLE copilot.sessions (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          user_id uuid NOT NULL,
          title varchar(120) NOT NULL DEFAULT 'Новый диалог',
          context_kind varchar(24) NOT NULL DEFAULT 'CLIENT',
          report_id uuid,
          report_revision_id uuid,
          report_digest varchar(64),
          hunt_hypothesis_id uuid,
          harness_run_id uuid,
          onboarding_thread_id uuid,
          context_digest varchar(64),
          status varchar(16) NOT NULL DEFAULT 'OPEN',
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          last_message_at timestamptz NOT NULL DEFAULT now(),
          archived_at timestamptz,
          CONSTRAINT ck_copilot_sessions_title
            CHECK (char_length(btrim(title)) BETWEEN 1 AND 120),
          CONSTRAINT ck_copilot_sessions_context_kind
            CHECK (context_kind IN ({_sql_list(CONTEXT_KINDS)})),
          CONSTRAINT ck_copilot_sessions_report_digest
            CHECK (report_digest IS NULL OR report_digest {DIGEST_CHECK}),
          CONSTRAINT ck_copilot_sessions_context_digest
            CHECK (context_digest IS NULL OR context_digest {DIGEST_CHECK}),
          CONSTRAINT ck_copilot_sessions_status
            CHECK (status IN ('OPEN', 'ARCHIVED')),
          CONSTRAINT ck_copilot_sessions_archived
            CHECK ((status = 'ARCHIVED') = (archived_at IS NOT NULL)),
          CONSTRAINT ck_copilot_sessions_context CHECK (
            (context_kind = 'CLIENT'
              AND report_id IS NULL AND report_revision_id IS NULL
              AND report_digest IS NULL AND hunt_hypothesis_id IS NULL
              AND harness_run_id IS NULL AND onboarding_thread_id IS NULL
              AND context_digest IS NULL)
            OR (context_kind = 'REPORT'
              AND report_id IS NOT NULL AND report_revision_id IS NOT NULL
              AND report_digest IS NOT NULL AND hunt_hypothesis_id IS NULL
              AND harness_run_id IS NULL AND onboarding_thread_id IS NULL
              AND context_digest IS NOT NULL)
            OR (context_kind = 'HUNT_HYPOTHESIS'
              AND hunt_hypothesis_id IS NOT NULL AND report_id IS NULL
              AND report_revision_id IS NULL AND report_digest IS NULL
              AND harness_run_id IS NULL AND onboarding_thread_id IS NULL
              AND context_digest IS NOT NULL)
            OR (context_kind = 'HARNESS_RUN'
              AND harness_run_id IS NOT NULL AND report_id IS NULL
              AND report_revision_id IS NULL AND report_digest IS NULL
              AND hunt_hypothesis_id IS NULL AND onboarding_thread_id IS NULL
              AND context_digest IS NOT NULL)
            OR (context_kind = 'FIELD_ONBOARDING'
              AND onboarding_thread_id IS NOT NULL AND report_id IS NULL
              AND report_revision_id IS NULL AND report_digest IS NULL
              AND hunt_hypothesis_id IS NULL AND harness_run_id IS NULL
              AND context_digest IS NOT NULL)
          ),
          CONSTRAINT fk_copilot_sessions_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_sessions_user
            FOREIGN KEY (user_id) REFERENCES identity.users (id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_sessions_match
            FOREIGN KEY (customer_id, report_id)
            REFERENCES relevance.matches (customer_id, report_id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_sessions_report
            FOREIGN KEY (report_revision_id, report_digest)
            REFERENCES intelligence.report_revisions (id, content_digest)
            ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_sessions_hypothesis
            FOREIGN KEY (customer_id, hunt_hypothesis_id)
            REFERENCES hunting.hunt_hypotheses (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_sessions_run
            FOREIGN KEY (customer_id, harness_run_id)
            REFERENCES harness.runs (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_sessions_thread
            FOREIGN KEY (customer_id, onboarding_thread_id)
            REFERENCES onboarding.chat_threads (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT uq_copilot_sessions_customer_id UNIQUE (customer_id, id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE copilot.messages (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          session_id uuid NOT NULL,
          seq integer NOT NULL,
          role varchar(16) NOT NULL,
          author_kind varchar(16) NOT NULL,
          author_user_id uuid,
          agent_key varchar(64),
          agent_definition_id uuid,
          agent_definition_version integer,
          content text NOT NULL,
          context_ref jsonb NOT NULL,
          tool_calls jsonb NOT NULL DEFAULT '[]'::jsonb,
          client_message_id uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_copilot_messages_seq CHECK (seq >= 1),
          CONSTRAINT ck_copilot_messages_role CHECK (role IN ({_sql_list(MESSAGE_ROLES)})),
          CONSTRAINT ck_copilot_messages_author_kind
            CHECK (author_kind IN ({_sql_list(AUTHOR_KINDS)})),
          CONSTRAINT ck_copilot_messages_agent_key
            CHECK (agent_key IS NULL OR agent_key {AGENT_KEY_CHECK}),
          CONSTRAINT ck_copilot_messages_agent_def_version
            CHECK (agent_definition_version IS NULL OR agent_definition_version >= 1),
          CONSTRAINT ck_copilot_messages_content
            CHECK (char_length(content) BETWEEN 1 AND 8000),
          CONSTRAINT ck_copilot_messages_user_len
            CHECK (role <> 'user' OR char_length(content) <= 4000),
          CONSTRAINT ck_copilot_messages_context_ref
            CHECK (jsonb_typeof(context_ref) = 'object' AND context_ref ? 'kind'),
          CONSTRAINT ck_copilot_messages_tool_calls
            CHECK (jsonb_typeof(tool_calls) = 'array'),
          CONSTRAINT ck_copilot_messages_tool_calls_assistant
            CHECK (role = 'assistant' OR tool_calls = '[]'::jsonb),
          CONSTRAINT ck_copilot_messages_author CHECK (
            (role = 'user' AND author_kind = 'human' AND author_user_id IS NOT NULL
              AND agent_key IS NULL AND agent_definition_id IS NULL
              AND agent_definition_version IS NULL)
            OR (role = 'assistant' AND author_kind IN ('agent', 'system')
              AND author_user_id IS NULL AND agent_key IS NOT NULL
              AND ((agent_definition_id IS NULL) = (agent_definition_version IS NULL)))
          ),
          CONSTRAINT fk_copilot_messages_session
            FOREIGN KEY (customer_id, session_id)
            REFERENCES copilot.sessions (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_messages_author
            FOREIGN KEY (author_user_id) REFERENCES identity.users (id) ON DELETE RESTRICT,
          CONSTRAINT uq_copilot_messages_session_seq UNIQUE (session_id, seq),
          CONSTRAINT uq_copilot_messages_customer_id UNIQUE (customer_id, id),
          CONSTRAINT uq_copilot_messages_customer_session_id
            UNIQUE (customer_id, session_id, id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE copilot.suggestions (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          session_id uuid NOT NULL,
          message_id uuid NOT NULL,
          target_kind varchar(24) NOT NULL,
          target_run_id uuid,
          target_hypothesis_id uuid,
          target_artifact_id uuid,
          target_report_id uuid,
          target_report_revision_id uuid,
          target_report_digest varchar(64),
          target_inventory_revision_id uuid,
          target_onboarding_thread_id uuid,
          target_ref jsonb NOT NULL DEFAULT '{{}}'::jsonb,
          body jsonb NOT NULL,
          content_digest varchar(64) NOT NULL,
          status varchar(16) NOT NULL DEFAULT 'PROPOSED',
          agent_key varchar(64) NOT NULL,
          applied_by uuid,
          applied_at timestamptz,
          discarded_by uuid,
          discarded_at timestamptz,
          result_ref jsonb,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_copilot_suggestions_target_kind
            CHECK (target_kind IN ({_sql_list(TARGET_KINDS)})),
          CONSTRAINT ck_copilot_suggestions_target_digest
            CHECK (target_report_digest IS NULL OR target_report_digest {DIGEST_CHECK}),
          CONSTRAINT ck_copilot_suggestions_target_ref
            CHECK (jsonb_typeof(target_ref) = 'object'),
          CONSTRAINT ck_copilot_suggestions_body
            CHECK (jsonb_typeof(body) = 'object'),
          CONSTRAINT ck_copilot_suggestions_content_digest
            CHECK (content_digest {DIGEST_CHECK}),
          CONSTRAINT ck_copilot_suggestions_status
            CHECK (status IN ({_sql_list(SUGGESTION_STATUSES)})),
          CONSTRAINT ck_copilot_suggestions_agent_key
            CHECK (agent_key {AGENT_KEY_CHECK}),
          CONSTRAINT ck_copilot_suggestions_result_ref
            CHECK (result_ref IS NULL OR jsonb_typeof(result_ref) = 'object'),
          CONSTRAINT ck_copilot_suggestions_report_triple CHECK (
            (target_report_id IS NULL AND target_report_revision_id IS NULL
              AND target_report_digest IS NULL)
            OR (target_report_id IS NOT NULL AND target_report_revision_id IS NOT NULL
              AND target_report_digest IS NOT NULL)
          ),
          CONSTRAINT ck_copilot_suggestions_decision CHECK (
            (status = 'APPLIED') = (applied_by IS NOT NULL AND applied_at IS NOT NULL
              AND result_ref IS NOT NULL)
            AND (status = 'DISCARDED') = (discarded_by IS NOT NULL AND discarded_at IS NOT NULL)
            AND NOT (applied_by IS NOT NULL AND discarded_by IS NOT NULL)
            AND (status IN ('PROPOSED', 'SUPERSEDED')
              = (applied_by IS NULL AND discarded_by IS NULL))
          ),
          CONSTRAINT ck_copilot_suggestions_target_cols CHECK (
            (target_kind = 'HUNT_HYPOTHESIS'
              AND target_run_id IS NOT NULL
              AND target_report_id IS NULL AND target_report_revision_id IS NULL
              AND target_report_digest IS NULL
              AND target_inventory_revision_id IS NULL
              AND target_onboarding_thread_id IS NULL)
            OR (target_kind IN ('HUNT_PLAN', 'QUERY_DRAFT')
              AND target_run_id IS NOT NULL AND target_artifact_id IS NOT NULL
              AND target_hypothesis_id IS NULL
              AND target_report_id IS NULL AND target_report_revision_id IS NULL
              AND target_report_digest IS NULL
              AND target_inventory_revision_id IS NULL
              AND target_onboarding_thread_id IS NULL)
            OR (target_kind = 'FIELD_MAPPING'
              AND target_inventory_revision_id IS NOT NULL
              AND target_run_id IS NULL AND target_hypothesis_id IS NULL
              AND target_artifact_id IS NULL
              AND target_report_id IS NULL AND target_report_revision_id IS NULL
              AND target_report_digest IS NULL)
            OR (target_kind IN ('REPORT_DRAFT', 'MEMORY_CANDIDATE')
              AND target_run_id IS NOT NULL AND target_artifact_id IS NOT NULL
              AND target_report_id IS NOT NULL
              AND target_report_revision_id IS NOT NULL
              AND target_report_digest IS NOT NULL
              AND target_hypothesis_id IS NULL
              AND target_inventory_revision_id IS NULL
              AND target_onboarding_thread_id IS NULL)
            OR (target_kind = 'NOTE'
              AND target_artifact_id IS NULL
              AND target_onboarding_thread_id IS NULL)
          ),
          CONSTRAINT fk_copilot_suggestions_session
            FOREIGN KEY (customer_id, session_id)
            REFERENCES copilot.sessions (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_message
            FOREIGN KEY (customer_id, session_id, message_id)
            REFERENCES copilot.messages (customer_id, session_id, id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_run
            FOREIGN KEY (customer_id, target_run_id)
            REFERENCES harness.runs (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_hypothesis
            FOREIGN KEY (customer_id, target_hypothesis_id)
            REFERENCES hunting.hunt_hypotheses (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_artifact
            FOREIGN KEY (customer_id, target_run_id, target_artifact_id)
            REFERENCES harness.artifacts (customer_id, run_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_match
            FOREIGN KEY (customer_id, target_report_id)
            REFERENCES relevance.matches (customer_id, report_id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_report
            FOREIGN KEY (target_report_revision_id, target_report_digest)
            REFERENCES intelligence.report_revisions (id, content_digest)
            ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_inventory
            FOREIGN KEY (customer_id, target_inventory_revision_id)
            REFERENCES customers.inventory_revisions (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_thread
            FOREIGN KEY (customer_id, target_onboarding_thread_id)
            REFERENCES onboarding.chat_threads (customer_id, id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_applied_by
            FOREIGN KEY (applied_by) REFERENCES identity.users (id) ON DELETE RESTRICT,
          CONSTRAINT fk_copilot_suggestions_discarded_by
            FOREIGN KEY (discarded_by) REFERENCES identity.users (id) ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        "CREATE INDEX ix_copilot_sessions_owner ON copilot.sessions "
        "(customer_id, user_id, last_message_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_copilot_sessions_retention ON copilot.sessions (last_message_at)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_copilot_messages_client_id ON copilot.messages "
        "(session_id, client_message_id) WHERE client_message_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_copilot_messages_session ON copilot.messages "
        "(customer_id, session_id, seq)"
    )
    op.execute(
        "CREATE INDEX ix_copilot_suggestions_message ON copilot.suggestions "
        "(customer_id, message_id, created_at)"
    )
    op.execute(
        "CREATE INDEX ix_copilot_suggestions_session_status ON copilot.suggestions "
        "(customer_id, session_id, status)"
    )


def _rls() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        op.execute(f"REVOKE ALL ON {table} FROM cyberjab_app")
    op.execute(
        """
        CREATE POLICY sessions_owner ON copilot.sessions FOR ALL TO cyberjab_app
        USING (
          customer_id = ANY (app.current_customer_ids())
          AND user_id = app.current_user_id()
        )
        WITH CHECK (
          customer_id = ANY (app.current_customer_ids())
          AND user_id = app.current_user_id()
        )
        """
    )
    op.execute(
        """
        CREATE POLICY messages_owner ON copilot.messages FOR SELECT TO cyberjab_app
        USING (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM copilot.sessions s
            WHERE s.customer_id = messages.customer_id
              AND s.id = messages.session_id
              AND s.user_id = app.current_user_id()
          )
        )
        """
    )
    op.execute(
        """
        CREATE POLICY suggestions_owner ON copilot.suggestions FOR SELECT TO cyberjab_app
        USING (
          customer_id = ANY (app.current_customer_ids())
          AND EXISTS (
            SELECT 1 FROM copilot.sessions s
            WHERE s.customer_id = suggestions.customer_id
              AND s.id = suggestions.session_id
              AND s.user_id = app.current_user_id()
          )
        )
        """
    )


def _projections() -> None:
    op.execute(
        """
        CREATE FUNCTION copilot.authorized_sessions(
          p_user_id uuid,
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid, customer_id uuid, user_id uuid, title varchar(120),
          context_kind varchar(24), report_id uuid, report_revision_id uuid,
          report_digest varchar(64), hunt_hypothesis_id uuid, harness_run_id uuid,
          onboarding_thread_id uuid, context_digest varchar(64), status varchar(16),
          created_at timestamptz, updated_at timestamptz, last_message_at timestamptz,
          archived_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT s.id, s.customer_id, s.user_id, s.title, s.context_kind,
                 s.report_id, s.report_revision_id, s.report_digest,
                 s.hunt_hypothesis_id, s.harness_run_id, s.onboarding_thread_id,
                 s.context_digest, s.status, s.created_at, s.updated_at,
                 s.last_message_at, s.archived_at
          FROM copilot.sessions s
          WHERE s.user_id = p_user_id
            AND s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
          ORDER BY s.last_message_at DESC, s.id DESC
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.authorized_messages(
          p_user_id uuid,
          p_customer_ids uuid[],
          p_session_id uuid
        )
        RETURNS TABLE (
          id uuid, customer_id uuid, session_id uuid, seq integer, role varchar(16),
          author_kind varchar(16), author_user_id uuid, agent_key varchar(64),
          agent_definition_id uuid, agent_definition_version integer, content text,
          context_ref jsonb, tool_calls jsonb, client_message_id uuid,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT m.id, m.customer_id, m.session_id, m.seq, m.role, m.author_kind,
                 m.author_user_id, m.agent_key, m.agent_definition_id,
                 m.agent_definition_version, m.content, m.context_ref, m.tool_calls,
                 m.client_message_id, m.created_at
          FROM copilot.messages m
          JOIN copilot.sessions s
            ON s.customer_id = m.customer_id AND s.id = m.session_id
          WHERE s.user_id = p_user_id
            AND s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
            AND m.session_id = p_session_id
          ORDER BY m.seq
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.authorized_suggestions(
          p_user_id uuid,
          p_customer_ids uuid[],
          p_session_id uuid
        )
        RETURNS TABLE (
          id uuid, customer_id uuid, session_id uuid, message_id uuid,
          target_kind varchar(24), target_run_id uuid, target_hypothesis_id uuid,
          target_artifact_id uuid, target_report_id uuid,
          target_report_revision_id uuid, target_report_digest varchar(64),
          target_inventory_revision_id uuid, target_onboarding_thread_id uuid,
          target_ref jsonb, body jsonb, content_digest varchar(64), status varchar(16),
          agent_key varchar(64), applied_by uuid, applied_at timestamptz,
          discarded_by uuid, discarded_at timestamptz, result_ref jsonb,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT g.id, g.customer_id, g.session_id, g.message_id, g.target_kind,
                 g.target_run_id, g.target_hypothesis_id, g.target_artifact_id,
                 g.target_report_id, g.target_report_revision_id,
                 g.target_report_digest, g.target_inventory_revision_id,
                 g.target_onboarding_thread_id, g.target_ref, g.body,
                 g.content_digest, g.status, g.agent_key, g.applied_by,
                 g.applied_at, g.discarded_by, g.discarded_at, g.result_ref,
                 g.created_at
          FROM copilot.suggestions g
          JOIN copilot.sessions s
            ON s.customer_id = g.customer_id AND s.id = g.session_id
          WHERE s.user_id = p_user_id
            AND s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
            AND g.session_id = p_session_id
          ORDER BY g.created_at, g.id
        $$
        """
    )


def _guards() -> None:
    op.execute(
        """
        CREATE FUNCTION copilot.guard_session_delete()
        RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF coalesce(current_setting('app.copilot_purge', true), '') <> 'true'
             OR current_user <> 'cyberjab_migrator' THEN
            RAISE EXCEPTION 'copilot:session_delete_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN OLD;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.guard_message_mutation()
        RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            IF coalesce(current_setting('app.copilot_purge', true), '') = 'true'
               AND current_user = 'cyberjab_migrator' THEN
              RETURN OLD;
            END IF;
            RAISE EXCEPTION 'copilot:message_delete_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RAISE EXCEPTION 'copilot:message_append_only:'
            USING ERRCODE = 'insufficient_privilege';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.guard_suggestion_mutation()
        RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            IF coalesce(current_setting('app.copilot_purge', true), '') = 'true'
               AND current_user = 'cyberjab_migrator' THEN
              RETURN OLD;
            END IF;
            RAISE EXCEPTION 'copilot:suggestion_delete_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF coalesce(current_setting('app.copilot_suggestion_cas', true), '') <> 'true'
             OR current_user <> 'cyberjab_migrator' THEN
            RAISE EXCEPTION 'copilot:suggestion_cas_required:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NEW.id IS DISTINCT FROM OLD.id
             OR NEW.customer_id IS DISTINCT FROM OLD.customer_id
             OR NEW.session_id IS DISTINCT FROM OLD.session_id
             OR NEW.message_id IS DISTINCT FROM OLD.message_id
             OR NEW.target_kind IS DISTINCT FROM OLD.target_kind
             OR NEW.target_run_id IS DISTINCT FROM OLD.target_run_id
             OR NEW.target_hypothesis_id IS DISTINCT FROM OLD.target_hypothesis_id
             OR NEW.target_artifact_id IS DISTINCT FROM OLD.target_artifact_id
             OR NEW.target_report_id IS DISTINCT FROM OLD.target_report_id
             OR NEW.target_report_revision_id IS DISTINCT FROM OLD.target_report_revision_id
             OR NEW.target_report_digest IS DISTINCT FROM OLD.target_report_digest
             OR NEW.target_inventory_revision_id
                IS DISTINCT FROM OLD.target_inventory_revision_id
             OR NEW.target_onboarding_thread_id
                IS DISTINCT FROM OLD.target_onboarding_thread_id
             OR NEW.target_ref IS DISTINCT FROM OLD.target_ref
             OR NEW.body IS DISTINCT FROM OLD.body
             OR NEW.content_digest IS DISTINCT FROM OLD.content_digest
             OR NEW.agent_key IS DISTINCT FROM OLD.agent_key
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'copilot:suggestion_immutable:'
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
        CREATE FUNCTION copilot.create_session(
          p_customer_id uuid,
          p_user_id uuid,
          p_title text,
          p_context_kind text,
          p_report_id uuid,
          p_report_revision_id uuid,
          p_report_digest text,
          p_hunt_hypothesis_id uuid,
          p_harness_run_id uuid,
          p_onboarding_thread_id uuid,
          p_context_digest text
        )
        RETURNS SETOF copilot.sessions
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_title text;
          v_kind text := coalesce(p_context_kind, 'CLIENT');
          v_row copilot.sessions%ROWTYPE;
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'copilot:customer_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_user_id IS NULL OR p_user_id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'copilot:user_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          v_title := btrim(coalesce(p_title, 'Новый диалог'));
          IF v_title = '' THEN
            v_title := 'Новый диалог';
          END IF;
          IF char_length(v_title) > 120 THEN
            RAISE EXCEPTION 'copilot:title_too_long:'
              USING ERRCODE = 'check_violation';
          END IF;
          INSERT INTO copilot.sessions (
            customer_id, user_id, title, context_kind, report_id,
            report_revision_id, report_digest, hunt_hypothesis_id,
            harness_run_id, onboarding_thread_id, context_digest
          ) VALUES (
            p_customer_id, p_user_id, v_title, v_kind, p_report_id,
            p_report_revision_id, p_report_digest, p_hunt_hypothesis_id,
            p_harness_run_id, p_onboarding_thread_id, p_context_digest
          )
          RETURNING * INTO v_row;
          RETURN NEXT v_row;
          RETURN;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.update_session(
          p_customer_id uuid,
          p_session_id uuid,
          p_title text,
          p_context_kind text,
          p_report_id uuid,
          p_report_revision_id uuid,
          p_report_digest text,
          p_hunt_hypothesis_id uuid,
          p_harness_run_id uuid,
          p_onboarding_thread_id uuid,
          p_context_digest text,
          p_archive boolean
        )
        RETURNS SETOF copilot.sessions
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_row copilot.sessions%ROWTYPE;
          v_title text;
          v_has_context boolean;
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RETURN;
          END IF;
          SELECT * INTO v_row
          FROM copilot.sessions s
          WHERE s.id = p_session_id
            AND s.customer_id = p_customer_id
            AND s.user_id = app.current_user_id()
          FOR UPDATE;
          IF NOT FOUND THEN
            RETURN;
          END IF;
          IF p_title IS NOT NULL THEN
            v_title := btrim(p_title);
            IF char_length(v_title) < 1 OR char_length(v_title) > 120 THEN
              RAISE EXCEPTION 'copilot:title_invalid:'
                USING ERRCODE = 'check_violation';
            END IF;
            v_row.title := v_title;
          END IF;
          v_has_context := p_context_kind IS NOT NULL
            OR p_report_id IS NOT NULL
            OR p_report_revision_id IS NOT NULL
            OR p_report_digest IS NOT NULL
            OR p_hunt_hypothesis_id IS NOT NULL
            OR p_harness_run_id IS NOT NULL
            OR p_onboarding_thread_id IS NOT NULL
            OR p_context_digest IS NOT NULL;
          IF v_has_context THEN
            IF p_context_kind IS NULL THEN
              RAISE EXCEPTION 'copilot:context_kind_required:'
                USING ERRCODE = 'check_violation';
            END IF;
            IF v_row.status <> 'OPEN' THEN
              RAISE EXCEPTION 'copilot:session_archived:'
                USING ERRCODE = 'check_violation';
            END IF;
            v_row.context_kind := p_context_kind;
            v_row.report_id := p_report_id;
            v_row.report_revision_id := p_report_revision_id;
            v_row.report_digest := p_report_digest;
            v_row.hunt_hypothesis_id := p_hunt_hypothesis_id;
            v_row.harness_run_id := p_harness_run_id;
            v_row.onboarding_thread_id := p_onboarding_thread_id;
            v_row.context_digest := p_context_digest;
          END IF;
          IF coalesce(p_archive, false) THEN
            IF v_row.status = 'OPEN' THEN
              v_row.status := 'ARCHIVED';
              v_row.archived_at := now();
            END IF;
          END IF;
          UPDATE copilot.sessions SET
            title = v_row.title,
            context_kind = v_row.context_kind,
            report_id = v_row.report_id,
            report_revision_id = v_row.report_revision_id,
            report_digest = v_row.report_digest,
            hunt_hypothesis_id = v_row.hunt_hypothesis_id,
            harness_run_id = v_row.harness_run_id,
            onboarding_thread_id = v_row.onboarding_thread_id,
            context_digest = v_row.context_digest,
            status = v_row.status,
            archived_at = v_row.archived_at,
            updated_at = now()
          WHERE id = p_session_id
          RETURNING * INTO v_row;
          RETURN NEXT v_row;
          RETURN;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.lock_suggestion(
          p_suggestion_id uuid,
          p_customer_id uuid
        )
        RETURNS SETOF copilot.suggestions
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_row copilot.suggestions%ROWTYPE;
        BEGIN
          SELECT g.* INTO v_row
          FROM copilot.suggestions g
          JOIN copilot.sessions s
            ON s.customer_id = g.customer_id AND s.id = g.session_id
          WHERE g.id = p_suggestion_id
            AND s.customer_id = p_customer_id
            AND s.customer_id = ANY (app.current_customer_ids())
            AND s.user_id = app.current_user_id()
          FOR UPDATE OF g;
          IF NOT FOUND THEN
            RETURN;
          END IF;
          RETURN NEXT v_row;
          RETURN;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.append_message(
          p_customer_id uuid,
          p_session_id uuid,
          p_role text,
          p_author_kind text,
          p_author_user_id uuid,
          p_agent_key text,
          p_agent_definition_id uuid,
          p_agent_definition_version integer,
          p_content text,
          p_context_ref jsonb,
          p_tool_calls jsonb,
          p_client_message_id uuid
        )
        RETURNS SETOF copilot.messages
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_session copilot.sessions%ROWTYPE;
          v_row copilot.messages%ROWTYPE;
          v_seq integer;
          v_tool_calls jsonb := coalesce(p_tool_calls, '[]'::jsonb);
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'copilot:customer_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT * INTO v_session
          FROM copilot.sessions s
          WHERE s.customer_id = p_customer_id
            AND s.id = p_session_id
            AND s.user_id = app.current_user_id()
          FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'copilot:session_outside_scope:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF v_session.status <> 'OPEN' THEN
            RAISE EXCEPTION 'copilot:session_archived:'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_client_message_id IS NOT NULL THEN
            SELECT * INTO v_row
            FROM copilot.messages m
            WHERE m.customer_id = p_customer_id
              AND m.session_id = p_session_id
              AND m.client_message_id = p_client_message_id
            LIMIT 1;
            IF FOUND THEN
              RETURN NEXT v_row;
              RETURN;
            END IF;
          END IF;
          SELECT coalesce(max(m.seq), 0) + 1 INTO v_seq
          FROM copilot.messages m
          WHERE m.customer_id = p_customer_id
            AND m.session_id = p_session_id;
          INSERT INTO copilot.messages (
            customer_id, session_id, seq, role, author_kind, author_user_id,
            agent_key, agent_definition_id, agent_definition_version, content,
            context_ref, tool_calls, client_message_id
          ) VALUES (
            p_customer_id, p_session_id, v_seq, p_role, p_author_kind,
            p_author_user_id, p_agent_key, p_agent_definition_id,
            p_agent_definition_version, p_content, p_context_ref, v_tool_calls,
            p_client_message_id
          )
          RETURNING * INTO v_row;
          IF v_row.role = 'user'
             AND v_session.title = 'Новый диалог'
             AND btrim(v_row.content) <> ''
             AND NOT EXISTS (
               SELECT 1 FROM copilot.messages m
               WHERE m.customer_id = p_customer_id
                 AND m.session_id = p_session_id
                 AND m.role = 'user'
                 AND m.id <> v_row.id
             ) THEN
            UPDATE copilot.sessions
            SET title = left(btrim(v_row.content), 120),
                last_message_at = now(),
                updated_at = now()
            WHERE id = p_session_id;
          ELSE
            UPDATE copilot.sessions
            SET last_message_at = now(), updated_at = now()
            WHERE id = p_session_id;
          END IF;
          RETURN NEXT v_row;
          RETURN;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.create_suggestion(
          p_customer_id uuid,
          p_session_id uuid,
          p_message_id uuid,
          p_target_kind text,
          p_target_run_id uuid,
          p_target_hypothesis_id uuid,
          p_target_artifact_id uuid,
          p_target_report_id uuid,
          p_target_report_revision_id uuid,
          p_target_report_digest text,
          p_target_inventory_revision_id uuid,
          p_target_onboarding_thread_id uuid,
          p_target_ref jsonb,
          p_body jsonb,
          p_content_digest text,
          p_agent_key text
        )
        RETURNS SETOF copilot.suggestions
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_row copilot.suggestions%ROWTYPE;
          v_session_id uuid;
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'copilot:customer_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT s.id INTO v_session_id
          FROM copilot.sessions s
          WHERE s.id = p_session_id
            AND s.customer_id = p_customer_id
            AND s.user_id = app.current_user_id()
          FOR SHARE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'copilot:session_outside_scope:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NOT EXISTS (
            SELECT 1 FROM copilot.messages m
            WHERE m.id = p_message_id
              AND m.customer_id = p_customer_id
              AND m.session_id = p_session_id
              AND m.role = 'assistant'
          ) THEN
            RAISE EXCEPTION 'copilot:suggestion_message_invalid:'
              USING ERRCODE = 'check_violation';
          END IF;
          INSERT INTO copilot.suggestions (
            customer_id, session_id, message_id, target_kind, target_run_id,
            target_hypothesis_id, target_artifact_id, target_report_id,
            target_report_revision_id, target_report_digest,
            target_inventory_revision_id, target_onboarding_thread_id,
            target_ref, body, content_digest, status, agent_key
          ) VALUES (
            p_customer_id, p_session_id, p_message_id, p_target_kind,
            p_target_run_id, p_target_hypothesis_id, p_target_artifact_id,
            p_target_report_id, p_target_report_revision_id,
            p_target_report_digest, p_target_inventory_revision_id,
            p_target_onboarding_thread_id, coalesce(p_target_ref, '{}'::jsonb),
            p_body, p_content_digest, 'PROPOSED', p_agent_key
          )
          RETURNING * INTO v_row;
          RETURN NEXT v_row;
          RETURN;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.apply_suggestion(
          p_suggestion_id uuid,
          p_expected_digest text,
          p_result_ref jsonb
        )
        RETURNS SETOF copilot.suggestions
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_row copilot.suggestions%ROWTYPE;
        BEGIN
          IF app.current_user_id() IS NULL THEN
            RAISE EXCEPTION 'copilot:user_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          PERFORM set_config('app.copilot_suggestion_cas', 'true', true);
          UPDATE copilot.suggestions g
          SET status = 'APPLIED',
              applied_by = app.current_user_id(),
              applied_at = now(),
              result_ref = p_result_ref
          WHERE g.id = p_suggestion_id
            AND g.content_digest = p_expected_digest
            AND g.status = 'PROPOSED'
            AND EXISTS (
              SELECT 1 FROM copilot.sessions s
              WHERE s.customer_id = g.customer_id
                AND s.id = g.session_id
                AND s.user_id = app.current_user_id()
                AND s.customer_id = ANY (app.current_customer_ids())
            )
          RETURNING * INTO v_row;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'copilot:already_decided_or_digest_mismatch:'
              USING ERRCODE = 'serialization_failure';
          END IF;
          RETURN NEXT v_row;
          RETURN;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.discard_suggestion(
          p_suggestion_id uuid,
          p_expected_digest text
        )
        RETURNS SETOF copilot.suggestions
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_row copilot.suggestions%ROWTYPE;
        BEGIN
          IF app.current_user_id() IS NULL THEN
            RAISE EXCEPTION 'copilot:user_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          PERFORM set_config('app.copilot_suggestion_cas', 'true', true);
          UPDATE copilot.suggestions g
          SET status = 'DISCARDED',
              discarded_by = app.current_user_id(),
              discarded_at = now()
          WHERE g.id = p_suggestion_id
            AND g.content_digest = p_expected_digest
            AND g.status = 'PROPOSED'
            AND EXISTS (
              SELECT 1 FROM copilot.sessions s
              WHERE s.customer_id = g.customer_id
                AND s.id = g.session_id
                AND s.user_id = app.current_user_id()
                AND s.customer_id = ANY (app.current_customer_ids())
            )
          RETURNING * INTO v_row;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'copilot:already_decided_or_digest_mismatch:'
              USING ERRCODE = 'serialization_failure';
          END IF;
          RETURN NEXT v_row;
          RETURN;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION copilot.purge_expired(
          p_before timestamptz,
          p_limit integer
        )
        RETURNS TABLE (
          sessions_deleted integer,
          messages_deleted integer,
          suggestions_deleted integer
        )
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_ids uuid[];
          v_sessions integer := 0;
          v_messages integer := 0;
          v_suggestions integer := 0;
        BEGIN
          IF p_before IS NULL THEN
            RAISE EXCEPTION 'copilot:purge_before_required:'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_limit IS NULL THEN
            p_limit := 100;
          END IF;
          IF p_limit < 1 OR p_limit > 1000 THEN
            RAISE EXCEPTION 'copilot:purge_limit_invalid:'
              USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.copilot_purge', 'true', true);
          WITH picked AS (
            SELECT s.id
            FROM copilot.sessions s
            WHERE s.last_message_at < p_before
            ORDER BY s.last_message_at, s.id
            LIMIT p_limit
            FOR UPDATE SKIP LOCKED
          )
          SELECT coalesce(array_agg(picked.id), ARRAY[]::uuid[]) INTO v_ids
          FROM picked;
          IF cardinality(v_ids) > 0 THEN
            DELETE FROM copilot.suggestions g WHERE g.session_id = ANY (v_ids);
            GET DIAGNOSTICS v_suggestions = ROW_COUNT;
            DELETE FROM copilot.messages m WHERE m.session_id = ANY (v_ids);
            GET DIAGNOSTICS v_messages = ROW_COUNT;
            DELETE FROM copilot.sessions s WHERE s.id = ANY (v_ids);
            GET DIAGNOSTICS v_sessions = ROW_COUNT;
          END IF;
          RETURN QUERY SELECT v_sessions, v_messages, v_suggestions;
        END
        $$
        """
    )


def _grants() -> None:
    for function in APP_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")
    for function in (*GUARD_FUNCTIONS, PURGE_FUNCTION):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM cyberjab_app")


def upgrade() -> None:
    op.execute("CREATE SCHEMA copilot")
    op.execute("REVOKE ALL ON SCHEMA copilot FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA copilot TO cyberjab_app")

    _tables()
    _rls()
    _projections()
    _guards()
    _writers()
    for name, table, events, function in TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {name} {events} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}"
        )
    _grants()


def downgrade() -> None:
    # The guard is the first statement of downgrade and runs before any DDL.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m12_drop', true), '') <> 'true'
             AND (
               EXISTS (SELECT 1 FROM copilot.suggestions)
               OR EXISTS (SELECT 1 FROM copilot.messages)
               OR EXISTS (SELECT 1 FROM copilot.sessions)
             ) THEN
            RAISE EXCEPTION
              '0047 downgrade drops the M12 copilot objects; set '
              'app.allow_m12_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # Triggers hold the guard functions and the functions return table rowtypes,
    # so triggers and functions go before their tables.
    for name, table, _, _ in TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
    for function in (*APP_FUNCTIONS, *GUARD_FUNCTIONS, PURGE_FUNCTION):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute("DROP TABLE IF EXISTS copilot.suggestions")
    op.execute("DROP TABLE IF EXISTS copilot.messages")
    op.execute("DROP TABLE IF EXISTS copilot.sessions")
    op.execute("DROP SCHEMA IF EXISTS copilot")
