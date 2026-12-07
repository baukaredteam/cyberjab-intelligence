"""Operations schema: durable intake jobs, adapter ledger, outbox, commit helper.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-07

The operator intake needs durability before it can call a paid adapter and a
single audited path into the append-only `intelligence.*` tables, which 0003
closed to the runtime role. This revision adds the `operations` schema with
three tables (job intent, adapter-call ledger, transactional outbox) and the
`operations.commit_report_revision` definer helper.

Every table carries ENABLE+FORCE RLS with two policies: the migrator sees all
rows, the runtime role sees a row only while `app.operator()` is true. The
runtime role gets SELECT/INSERT/UPDATE and no DELETE: jobs, calls and events
are append-only history. The schema is not part of `roles-and-databases.sql`,
so the provisioning default privileges (SELECT only) do not apply here; the
grants below are explicit.

`app.operator()` reads a transaction-local GUC, exactly like the 0002 scope
helpers. It is the only gate: a caller without `SET LOCAL app.operator='true'`
sees no operations row, cannot insert one, and the helper raises 42501 before
it touches `intelligence.*`. The helper runs as the schema owner (SECURITY
DEFINER), so the app role keeps its 0003 REVOKE ALL on intelligence tables.

The downgrade is data-destructive by design (an outbox/work ledger has no
meaning without its tables) and refuses while intake work is still open: a
QUEUED/NEEDS_RECONCILIATION job, a RESERVED adapter call or a PENDING/PROCESSING
outbox event blocks it unless the owner sets
`app.allow_pending_job_drop=true`. It never touches `intelligence.*`, grants or
policies from 0018-0022.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

OPERATIONS_TABLES = (
    "ingestion_jobs",
    "adapter_calls",
    "outbox_events",
)

HELPER = (
    "operations.commit_report_revision("
    "text, text, text, text[], text, text[], text[], text, text)"
)


def upgrade() -> None:
    op.execute("CREATE SCHEMA operations")
    op.execute("GRANT USAGE ON SCHEMA operations TO cyberjab_app")

    op.create_table(
        "ingestion_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("idempotency_key", sa.Text, nullable=False),
        sa.Column("dedupe_key", sa.Text, nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("result_revision_id", postgresql.UUID(as_uuid=True)),
        sa.Column("error_category", sa.Text),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('QUEUED','NEEDS_RECONCILIATION','SUCCEEDED','FAILED')",
            name="ck_ingestion_jobs_status",
        ),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_ingestion_jobs_idempotency_key"
        ),
        schema="operations",
    )
    op.create_table(
        "adapter_calls",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "adapter_key",
            sa.Text,
            nullable=False,
            server_default=sa.text("'mock-v1'"),
        ),
        sa.Column("dedupe_key", sa.Text, nullable=False),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "operations.ingestion_jobs.id", name="fk_adapter_calls_job"
            ),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "invoke_count", sa.Integer, nullable=False, server_default=sa.text("0")
        ),
        sa.Column("result_revision_id", postgresql.UUID(as_uuid=True)),
        sa.CheckConstraint(
            "status IN ('RESERVED','SUCCEEDED','FAILED')",
            name="ck_adapter_calls_status",
        ),
        sa.CheckConstraint("invoke_count >= 0", name="ck_adapter_calls_invoke_count"),
        sa.UniqueConstraint(
            "adapter_key", "dedupe_key", name="uq_adapter_calls_dedupe"
        ),
        schema="operations",
    )
    op.create_table(
        "outbox_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("operations.ingestion_jobs.id", name="fk_outbox_events_job"),
            nullable=False,
        ),
        sa.Column("event_type", sa.Text, nullable=False),
        sa.Column("dedupe_key", sa.Text, nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("last_error_category", sa.Text),
        sa.CheckConstraint(
            "status IN ('PENDING','PROCESSING','DONE','FAILED')",
            name="ck_outbox_events_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_outbox_events_attempts"),
        sa.UniqueConstraint(
            "job_id", "event_type", "dedupe_key", name="uq_outbox_events_dedupe"
        ),
        schema="operations",
    )

    # Drain scans only live events; a partial index keeps the queue bounded even
    # when the history table grows.
    op.execute(
        "CREATE INDEX ix_outbox_events_pending "
        "ON operations.outbox_events (status, available_at) "
        "WHERE status IN ('PENDING','PROCESSING')"
    )
    op.execute(
        "CREATE INDEX ix_ingestion_jobs_created "
        "ON operations.ingestion_jobs (created_at DESC)"
    )

    # Same GUC gate as the 0002 scope helpers: NULL-safe, fixed search_path.
    op.execute(
        """
        CREATE FUNCTION app.operator() RETURNS boolean
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$ SELECT coalesce(current_setting('app.operator', true), '') = 'true' $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.operator() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.operator() TO cyberjab_app")

    for table in OPERATIONS_TABLES:
        op.execute(f"ALTER TABLE operations.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE operations.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_migrator ON operations.{table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY {table}_operator ON operations.{table} "
            "FOR ALL TO cyberjab_app USING (app.operator()) "
            "WITH CHECK (app.operator())"
        )

    # No DELETE: the three tables are append-only history for the runtime role.
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON "
        + ", ".join(f"operations.{table}" for table in OPERATIONS_TABLES)
        + " TO cyberjab_app"
    )

    # The only write path into intelligence.* for the runtime role. The advisory
    # lock is keyed on the report, not the digest: two different digests of one
    # report must take revision_no 1 and 2, never two 1s. The unique
    # (report_id, content_digest) index still backs the existing-by-digest read.
    op.execute(
        """
        CREATE FUNCTION operations.commit_report_revision(
          p_source_key text,
          p_title text,
          p_summary text,
          p_affected_platforms text[],
          p_applicability text,
          p_sectors text[],
          p_geography text[],
          p_content_digest text,
          p_source_kind text DEFAULT 'synthetic-advisory'
        ) RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_report_id uuid;
          v_revision_id uuid;
          v_revision_no integer;
        BEGIN
          IF NOT app.operator() THEN
            RAISE EXCEPTION
              'operations.commit_report_revision requires app.operator'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          PERFORM pg_advisory_xact_lock(hashtextextended(p_source_key, 0));

          INSERT INTO intelligence.reports (id, source_key)
          VALUES (gen_random_uuid(), p_source_key)
          ON CONFLICT (source_key) DO NOTHING;

          SELECT r.id INTO v_report_id
          FROM intelligence.reports r
          WHERE r.source_key = p_source_key;

          SELECT rr.id INTO v_revision_id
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

          RETURN v_revision_id;
        END
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {HELPER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {HELPER} TO cyberjab_app")


def downgrade() -> None:
    # Dropping the tables loses durable intake work, so an open job, a reserved
    # adapter call or a live outbox event blocks the downgrade unless the owner
    # explicitly waives it. The guard runs before any DDL; Alembic's transaction
    # leaves the schema intact when it raises.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_pending_job_drop', true), ''
             ) <> 'true'
             AND (
               EXISTS (
                 SELECT 1 FROM operations.ingestion_jobs
                 WHERE status IN ('QUEUED','NEEDS_RECONCILIATION')
               )
               OR EXISTS (
                 SELECT 1 FROM operations.outbox_events
                 WHERE status IN ('PENDING','PROCESSING')
               )
               OR EXISTS (
                 SELECT 1 FROM operations.adapter_calls
                 WHERE status = 'RESERVED'
               )
             ) THEN
            RAISE EXCEPTION
              '0023 downgrade drops open intake work; set '
              'app.allow_pending_job_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    op.execute(f"DROP FUNCTION IF EXISTS {HELPER}")
    # Reverse dependency order; the helper no longer references the tables.
    op.execute("DROP TABLE IF EXISTS operations.outbox_events")
    op.execute("DROP TABLE IF EXISTS operations.adapter_calls")
    op.execute("DROP TABLE IF EXISTS operations.ingestion_jobs")
    op.execute("DROP SCHEMA IF EXISTS operations")
    op.execute("DROP FUNCTION IF EXISTS app.operator()")
