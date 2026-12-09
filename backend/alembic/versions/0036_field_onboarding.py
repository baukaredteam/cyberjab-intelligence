"""Raw-log onboarding: chat, bounded uploads, field suggestions (M7-B).

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-09

Four append-only tables live in the new `onboarding` schema:

* `chat_threads` — one thread per client conversation, tenant-scoped.
* `chat_messages` — user/assistant/tool history, immutable.
* `uploaded_files` — one bounded, redacted file per message, with digest and a
  storage reference; the raw bytes never leave this tenant.
* `field_suggestions` — a `PROPOSED` field set `{name,type,examples,aliases}`
  with PII marks. A human decision is appended to `governance.audit_events`;
  the suggestion row itself is never updated, so the agent cannot approve it.

Every table is ENABLE+FORCE RLS. The runtime role gets INSERT and a scoped
SELECT; all cross-row reads in the service use SECURITY DEFINER projections
with a fixed `search_path` that intersect the caller-supplied ids with the
server-set `app.current_customer_ids()`. The direct SELECT policy is also
tenant-scoped, so it can never widen past the session. Composite foreign keys
bind a message, upload and suggestion to a thread of the same customer, so a
cross-tenant reference is refused by the database.

The downgrade guard runs before any DDL: `app.allow_m7_b_drop=true` is required
while any M7-B row exists. A waived downgrade drops only onboarding objects;
revisions in `customers` and declarations in `m6` are never touched.

Chain note: `0035` belongs to M7-A and is not edited here. Until A lands, a
local `alembic upgrade head` cannot reach 0036; the SQL probes report that as a
PARTIAL, never as a pass.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

THREADS = "onboarding.chat_threads"
MESSAGES = "onboarding.chat_messages"
UPLOADS = "onboarding.uploaded_files"
SUGGESTIONS = "onboarding.field_suggestions"
TABLES = (THREADS, MESSAGES, UPLOADS, SUGGESTIONS)

AUTHORIZED_THREADS = "onboarding.authorized_threads(uuid[])"
AUTHORIZED_MESSAGES = "onboarding.authorized_messages(uuid[], uuid)"
AUTHORIZED_UPLOADS = "onboarding.authorized_uploads(uuid[], uuid)"
AUTHORIZED_SUGGESTIONS = "onboarding.authorized_suggestions(uuid[], uuid)"

MESSAGE_ROLES = ("user", "assistant", "tool")
DETECTED_FORMATS = ("json", "ndjson", "syslog", "cef", "leef", "key_value", "unknown")
CONTENT_TYPES = (
    "text/plain",
    "text/x-log",
    "application/json",
    "application/x-ndjson",
    "application/jsonl",
    "application/octet-stream",
)
MAX_UPLOAD_BYTES = 1024 * 1024


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(repr(value) for value in values)


def _functions() -> None:
    op.execute(
        """
        CREATE FUNCTION onboarding.authorized_threads(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          title text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = onboarding, pg_catalog
        AS $$
          SELECT t.id, t.customer_id, t.title, t.created_at
          FROM onboarding.chat_threads t
          WHERE t.customer_id = ANY (p_customer_ids)
            AND t.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION onboarding.authorized_messages(
          p_customer_ids uuid[], p_thread_id uuid
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          thread_id uuid,
          role text,
          content text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = onboarding, pg_catalog
        AS $$
          SELECT m.id, m.customer_id, m.thread_id, m.role, m.content,
                 m.created_at
          FROM onboarding.chat_messages m
          WHERE m.customer_id = ANY (p_customer_ids)
            AND m.customer_id = ANY (app.current_customer_ids())
            AND (p_thread_id IS NULL OR m.thread_id = p_thread_id)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION onboarding.authorized_uploads(
          p_customer_ids uuid[], p_thread_id uuid
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          thread_id uuid,
          message_id uuid,
          filename text,
          content_type text,
          size_bytes integer,
          digest text,
          storage_ref text,
          payload bytea,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = onboarding, pg_catalog
        AS $$
          SELECT f.id, f.customer_id, f.thread_id, f.message_id, f.filename,
                 f.content_type, f.size_bytes, f.digest, f.storage_ref,
                 f.payload, f.created_at
          FROM onboarding.uploaded_files f
          WHERE f.customer_id = ANY (p_customer_ids)
            AND f.customer_id = ANY (app.current_customer_ids())
            AND (p_thread_id IS NULL OR f.thread_id = p_thread_id)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION onboarding.authorized_suggestions(
          p_customer_ids uuid[], p_thread_id uuid
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          thread_id uuid,
          upload_id uuid,
          source_category text,
          product text,
          detected_format text,
          source_digest text,
          suggestion jsonb,
          proposed_by text,
          status text,
          rationale text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = onboarding, pg_catalog
        AS $$
          SELECT s.id, s.customer_id, s.thread_id, s.upload_id,
                 s.source_category, s.product, s.detected_format,
                 s.source_digest, s.suggestion, s.proposed_by, s.status,
                 s.rationale, s.created_at
          FROM onboarding.field_suggestions s
          WHERE s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
            AND (p_thread_id IS NULL OR s.thread_id = p_thread_id)
        $$
        """
    )
    for function in (
        AUTHORIZED_THREADS,
        AUTHORIZED_MESSAGES,
        AUTHORIZED_UPLOADS,
        AUTHORIZED_SUGGESTIONS,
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
    op.execute("CREATE SCHEMA onboarding")
    op.execute("GRANT USAGE ON SCHEMA onboarding TO cyberjab_app")

    op.create_table(
        "chat_threads",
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
                "customers.organizations.id", name="fk_onboarding_threads_customer"
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_onboarding_threads_creator"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 200",
            name="ck_onboarding_threads_title",
        ),
        sa.CheckConstraint(
            "char_length(scope_key) BETWEEN 1 AND 160",
            name="ck_onboarding_threads_scope",
        ),
        sa.UniqueConstraint("customer_id", "id", name="uq_onboarding_threads_customer"),
        schema="onboarding",
    )

    op.create_table(
        "chat_messages",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("thread_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_onboarding_messages_creator"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"role IN ({_sql_list(MESSAGE_ROLES)})",
            name="ck_onboarding_messages_role",
        ),
        sa.CheckConstraint(
            "char_length(content) BETWEEN 1 AND 20000",
            name="ck_onboarding_messages_content",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "thread_id"],
            [f"{THREADS}.customer_id", f"{THREADS}.id"],
            name="fk_onboarding_messages_thread",
        ),
        sa.UniqueConstraint("customer_id", "id", name="uq_onboarding_messages_customer"),
        schema="onboarding",
    )

    op.create_table(
        "uploaded_files",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("thread_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("storage_ref", sa.String(300), nullable=False),
        sa.Column("payload", postgresql.BYTEA, nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_onboarding_uploads_creator"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"content_type IN ({_sql_list(CONTENT_TYPES)})",
            name="ck_onboarding_uploads_type",
        ),
        sa.CheckConstraint(
            f"size_bytes BETWEEN 1 AND {MAX_UPLOAD_BYTES}",
            name="ck_onboarding_uploads_size",
        ),
        sa.CheckConstraint(
            "octet_length(payload) = size_bytes",
            name="ck_onboarding_uploads_payload",
        ),
        sa.CheckConstraint(
            "char_length(digest) = 64", name="ck_onboarding_uploads_digest"
        ),
        sa.CheckConstraint(
            "char_length(filename) BETWEEN 1 AND 255",
            name="ck_onboarding_uploads_filename",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "thread_id"],
            [f"{THREADS}.customer_id", f"{THREADS}.id"],
            name="fk_onboarding_uploads_thread",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "message_id"],
            [f"{MESSAGES}.customer_id", f"{MESSAGES}.id"],
            name="fk_onboarding_uploads_message",
        ),
        sa.UniqueConstraint("message_id", name="uq_onboarding_uploads_message"),
        sa.UniqueConstraint("customer_id", "id", name="uq_onboarding_uploads_customer"),
        schema="onboarding",
    )

    op.create_table(
        "field_suggestions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("thread_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_category", sa.String(120), nullable=False),
        sa.Column("product", sa.String(120), nullable=False),
        sa.Column("detected_format", sa.String(32), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("suggestion", postgresql.JSONB, nullable=False),
        sa.Column("proposed_by", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("rationale", sa.String(4000), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "identity.users.id", name="fk_onboarding_suggestions_creator"
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "char_length(source_category) BETWEEN 1 AND 120",
            name="ck_onboarding_suggestions_category",
        ),
        sa.CheckConstraint(
            "char_length(product) BETWEEN 1 AND 120",
            name="ck_onboarding_suggestions_product",
        ),
        sa.CheckConstraint(
            f"detected_format IN ({_sql_list(DETECTED_FORMATS)})",
            name="ck_onboarding_suggestions_format",
        ),
        sa.CheckConstraint(
            "proposed_by IN ('parser', 'model')",
            name="ck_onboarding_suggestions_proposer",
        ),
        # A proposal is only ever written as PROPOSED; the human decision lives
        # in the append-only audit trail and never mutates this row.
        sa.CheckConstraint(
            "status = 'PROPOSED'", name="ck_onboarding_suggestions_status"
        ),
        sa.CheckConstraint(
            "char_length(source_digest) = 64",
            name="ck_onboarding_suggestions_digest",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(suggestion) = 'object' "
            "AND jsonb_typeof(suggestion->'fields') = 'array' "
            "AND jsonb_array_length(suggestion->'fields') BETWEEN 1 AND 500",
            name="ck_onboarding_suggestions_body",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "thread_id"],
            [f"{THREADS}.customer_id", f"{THREADS}.id"],
            name="fk_onboarding_suggestions_thread",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "upload_id"],
            [f"{UPLOADS}.customer_id", f"{UPLOADS}.id"],
            name="fk_onboarding_suggestions_upload",
        ),
        sa.UniqueConstraint(
            "customer_id",
            "upload_id",
            "source_digest",
            name="uq_onboarding_suggestions_source",
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_onboarding_suggestions_customer"
        ),
        schema="onboarding",
    )

    op.execute(
        "CREATE INDEX ix_onboarding_messages_thread "
        f"ON {MESSAGES} (customer_id, thread_id, created_at, id)"
    )
    op.execute(
        "CREATE INDEX ix_onboarding_suggestions_thread "
        f"ON {SUGGESTIONS} (customer_id, thread_id, created_at, id)"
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

    op.execute(
        "CREATE POLICY chat_threads_insert ON onboarding.chat_threads "
        "FOR INSERT TO cyberjab_app WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY chat_messages_insert ON onboarding.chat_messages "
        "FOR INSERT TO cyberjab_app WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()) AND EXISTS ("
        "  SELECT 1 FROM onboarding.chat_threads t "
        "  WHERE t.id = chat_messages.thread_id "
        "    AND t.customer_id = chat_messages.customer_id))"
    )
    op.execute(
        "CREATE POLICY uploaded_files_insert ON onboarding.uploaded_files "
        "FOR INSERT TO cyberjab_app WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()) AND EXISTS ("
        "  SELECT 1 FROM onboarding.chat_threads t "
        "  WHERE t.id = uploaded_files.thread_id "
        "    AND t.customer_id = uploaded_files.customer_id) AND EXISTS ("
        "  SELECT 1 FROM onboarding.chat_messages m "
        "  WHERE m.id = uploaded_files.message_id "
        "    AND m.customer_id = uploaded_files.customer_id "
        "    AND m.thread_id = uploaded_files.thread_id))"
    )
    op.execute(
        "CREATE POLICY field_suggestions_insert ON onboarding.field_suggestions "
        "FOR INSERT TO cyberjab_app WITH CHECK ("
        "customer_id = ANY (app.current_customer_ids()) AND EXISTS ("
        "  SELECT 1 FROM onboarding.chat_threads t "
        "  WHERE t.id = field_suggestions.thread_id "
        "    AND t.customer_id = field_suggestions.customer_id) AND EXISTS ("
        "  SELECT 1 FROM onboarding.uploaded_files f "
        "  WHERE f.id = field_suggestions.upload_id "
        "    AND f.customer_id = field_suggestions.customer_id "
        "    AND f.thread_id = field_suggestions.thread_id))"
    )

    _functions()


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. Onboarding history is append-only, so a waived drop is explicit.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m7_b_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM onboarding.chat_threads)
               OR EXISTS (SELECT 1 FROM onboarding.chat_messages)
               OR EXISTS (SELECT 1 FROM onboarding.uploaded_files)
               OR EXISTS (SELECT 1 FROM onboarding.field_suggestions)
             ) THEN
            RAISE EXCEPTION
              '0036 downgrade drops raw-log onboarding history; set '
              'app.allow_m7_b_drop=true with an owner waiver';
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
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_SUGGESTIONS}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_UPLOADS}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_MESSAGES}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_THREADS}")
    op.execute(f"DROP TABLE IF EXISTS {SUGGESTIONS}")
    op.execute(f"DROP TABLE IF EXISTS {UPLOADS}")
    op.execute(f"DROP TABLE IF EXISTS {MESSAGES}")
    op.execute(f"DROP TABLE IF EXISTS {THREADS}")
    op.execute("DROP SCHEMA IF EXISTS onboarding")
