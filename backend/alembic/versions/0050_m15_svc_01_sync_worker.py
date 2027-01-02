"""Threadlinqs sync worker storage (M15-SVC-01).

Revision ID: 0050
Revises: 0049
Create Date: 2026-01-01

Four append-only tables in the existing ``multiagent`` schema:

* ``sync_runs`` -- one global, customer-free row per sync run;
* ``sync_cursor`` -- the global ``external_id -> payload_digest`` cursor;
* ``sync_credit_ledger`` -- the global credit audit trail;
* ``sync_client_fanouts`` -- the tenant-scoped per-client H1 queue rows.

The global tables carry no tenant column, so the shared cache can never hold
client data. Every table uses ENABLE+FORCE RLS with an append-only trigger; the
runtime role is INSERT-only and reads through definer projections. Downgrade
requires ``app.allow_m15_drop=true`` (the same M15 waiver 0049 uses).
"""

from __future__ import annotations

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

GLOBAL_TABLES = ("sync_runs", "sync_cursor", "sync_credit_ledger")
TENANT_TABLES = ("sync_client_fanouts",)
TABLES = (*GLOBAL_TABLES, *TENANT_TABLES)

PROJECTIONS = (
    "multiagent.authorized_sync_runs()",
    "multiagent.authorized_sync_cursor()",
    "multiagent.authorized_sync_credit_ledger()",
    "multiagent.authorized_sync_client_fanouts(uuid[])",
)

RUN_STATUSES = ("COMPLETED", "STOPPED", "FAILED")
LEDGER_STATUSES = (
    "ALLOW",
    "BUDGET_STOP",
    "CREDITS_REQUIRED",
    "API_CAP_REACHED",
    "RATE_LIMITED",
    "ACCOUNT_UNAVAILABLE",
    "FAILED",
)
FANOUT_STATUSES = ("PASS", "FAIL")

DIGEST_CHECK = "~ '^[0-9a-f]{64}$'"


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(repr(value) for value in values)


def _tables() -> None:
    op.execute(
        f"""
        CREATE TABLE multiagent.sync_runs (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          started_at timestamptz NOT NULL,
          finished_at timestamptz NOT NULL DEFAULT now(),
          cursor_before varchar(200),
          cursor_after varchar(200),
          threats_fetched integer NOT NULL DEFAULT 0,
          credits_spent integer NOT NULL DEFAULT 0,
          status varchar(16) NOT NULL,
          reason_code varchar(32) NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_sync_runs_threats CHECK (threats_fetched >= 0),
          CONSTRAINT ck_multiagent_sync_runs_credits CHECK (credits_spent >= 0),
          CONSTRAINT ck_multiagent_sync_runs_status
            CHECK (status IN ({_sql_list(RUN_STATUSES)})),
          CONSTRAINT ck_multiagent_sync_runs_reason
            CHECK (char_length(reason_code) BETWEEN 1 AND 32),
          CONSTRAINT ck_multiagent_sync_runs_cursor_before
            CHECK (cursor_before IS NULL OR char_length(cursor_before) <= 200),
          CONSTRAINT ck_multiagent_sync_runs_cursor_after
            CHECK (cursor_after IS NULL OR char_length(cursor_after) <= 200)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.sync_cursor (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          external_id varchar(300) NOT NULL,
          payload_digest varchar(64) NOT NULL,
          seen_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_sync_cursor_external_id
            CHECK (char_length(external_id) BETWEEN 1 AND 300),
          CONSTRAINT ck_multiagent_sync_cursor_digest
            CHECK (payload_digest {DIGEST_CHECK}),
          CONSTRAINT uq_multiagent_sync_cursor_entry
            UNIQUE (external_id, payload_digest)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.sync_credit_ledger (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          sync_run_id uuid NOT NULL,
          day_window varchar(10) NOT NULL,
          status varchar(24) NOT NULL,
          cost integer NOT NULL,
          spent integer NOT NULL,
          remaining integer NOT NULL,
          reason varchar(128) NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_sync_ledger_window
            CHECK (day_window ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$'),
          CONSTRAINT ck_multiagent_sync_ledger_status
            CHECK (status IN ({_sql_list(LEDGER_STATUSES)})),
          CONSTRAINT ck_multiagent_sync_ledger_cost CHECK (cost >= 0),
          CONSTRAINT ck_multiagent_sync_ledger_spent CHECK (spent >= 0),
          CONSTRAINT ck_multiagent_sync_ledger_remaining CHECK (remaining >= 0),
          CONSTRAINT ck_multiagent_sync_ledger_reason
            CHECK (char_length(reason) BETWEEN 1 AND 128),
          CONSTRAINT fk_multiagent_sync_ledger_run
            FOREIGN KEY (sync_run_id) REFERENCES multiagent.sync_runs (id)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_sync_ledger_id UNIQUE (id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE multiagent.sync_client_fanouts (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          customer_id uuid NOT NULL,
          sync_run_id uuid NOT NULL,
          report_revision_id uuid NOT NULL,
          inventory_revision_id uuid NOT NULL,
          artifact_id uuid,
          queue_ref varchar(200),
          hypothesis_status varchar(8) NOT NULL,
          reason_codes text[] NOT NULL DEFAULT '{{}}'::text[],
          score integer NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_multiagent_sync_fanouts_status
            CHECK (hypothesis_status IN ({_sql_list(FANOUT_STATUSES)})),
          CONSTRAINT ck_multiagent_sync_fanouts_score
            CHECK (score BETWEEN 0 AND 100),
          CONSTRAINT ck_multiagent_sync_fanouts_reasons
            CHECK (cardinality(reason_codes) <= 32
                   AND array_position(reason_codes, NULL) IS NULL),
          CONSTRAINT ck_multiagent_sync_fanouts_queue_ref
            CHECK (queue_ref IS NULL OR char_length(queue_ref) <= 200),
          CONSTRAINT fk_multiagent_sync_fanouts_customer
            FOREIGN KEY (customer_id) REFERENCES customers.organizations (id)
            ON DELETE RESTRICT,
          CONSTRAINT fk_multiagent_sync_fanouts_run
            FOREIGN KEY (sync_run_id) REFERENCES multiagent.sync_runs (id)
            ON DELETE RESTRICT,
          CONSTRAINT uq_multiagent_sync_fanouts_customer_id
            UNIQUE (customer_id, id)
        )
        """
    )

    op.execute(
        "CREATE INDEX ix_multiagent_sync_runs_started ON multiagent.sync_runs "
        "(started_at DESC, id)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_sync_cursor_external ON multiagent.sync_cursor "
        "(external_id, seen_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_sync_ledger_run "
        "ON multiagent.sync_credit_ledger (sync_run_id, created_at, id)"
    )
    op.execute(
        "CREATE INDEX ix_multiagent_sync_fanouts_run "
        "ON multiagent.sync_client_fanouts (customer_id, sync_run_id, created_at, id)"
    )


def _rls() -> None:
    for table in GLOBAL_TABLES:
        qualified = f"multiagent.{table}"
        op.execute(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_migrator ON {qualified} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE TRIGGER trg_multiagent_{table}_immutable "
            f"BEFORE UPDATE OR DELETE ON {qualified} "
            "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
        )
        op.execute(f"REVOKE ALL ON {qualified} FROM PUBLIC")
        op.execute(f"REVOKE ALL ON {qualified} FROM cyberjab_app")
        # Global rows are customer-free, so the runtime only ever inserts them.
        op.execute(f"GRANT INSERT ON {qualified} TO cyberjab_app")
        op.execute(
            f"CREATE POLICY {table}_insert ON {qualified} "
            "FOR INSERT TO cyberjab_app WITH CHECK (true)"
        )

    for table in TENANT_TABLES:
        qualified = f"multiagent.{table}"
        op.execute(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_migrator ON {qualified} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE TRIGGER trg_multiagent_{table}_immutable "
            f"BEFORE UPDATE OR DELETE ON {qualified} "
            "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
        )
        op.execute(f"REVOKE ALL ON {qualified} FROM PUBLIC")
        op.execute(f"REVOKE ALL ON {qualified} FROM cyberjab_app")
        op.execute(f"GRANT INSERT ON {qualified} TO cyberjab_app")
        op.execute(
            f"CREATE POLICY {table}_insert ON {qualified} "
            "FOR INSERT TO cyberjab_app WITH CHECK ("
            "customer_id = ANY (app.current_customer_ids()))"
        )


def _projections() -> None:
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_sync_runs()
        RETURNS TABLE (
          id uuid, started_at timestamptz, finished_at timestamptz,
          cursor_before varchar(200), cursor_after varchar(200),
          threats_fetched integer, credits_spent integer,
          status varchar(16), reason_code varchar(32), created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT r.id, r.started_at, r.finished_at,
                 r.cursor_before, r.cursor_after,
                 r.threats_fetched, r.credits_spent,
                 r.status, r.reason_code, r.created_at
          FROM multiagent.sync_runs r
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_sync_cursor()
        RETURNS TABLE (
          id uuid, external_id varchar(300), payload_digest varchar(64),
          seen_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT c.id, c.external_id, c.payload_digest, c.seen_at
          FROM multiagent.sync_cursor c
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_sync_credit_ledger()
        RETURNS TABLE (
          id uuid, sync_run_id uuid, day_window varchar(10), status varchar(24),
          cost integer, spent integer, remaining integer, reason varchar(128),
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT l.id, l.sync_run_id, l.day_window, l.status,
                 l.cost, l.spent, l.remaining, l.reason, l.created_at
          FROM multiagent.sync_credit_ledger l
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION multiagent.authorized_sync_client_fanouts(p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid, customer_id uuid, sync_run_id uuid,
          report_revision_id uuid, inventory_revision_id uuid,
          artifact_id uuid, queue_ref varchar(200),
          hypothesis_status varchar(8), reason_codes text[], score integer,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = multiagent, pg_catalog
        AS $$
          SELECT f.id, f.customer_id, f.sync_run_id,
                 f.report_revision_id, f.inventory_revision_id,
                 f.artifact_id, f.queue_ref,
                 f.hypothesis_status, f.reason_codes, f.score,
                 f.created_at
          FROM multiagent.sync_client_fanouts f
          WHERE f.customer_id = ANY (p_customer_ids)
            AND f.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    for function in PROJECTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def upgrade() -> None:
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator "
        "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
    )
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
              '0050 downgrade drops the M15-SVC-01 sync tables; set '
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
    for function in reversed(PROJECTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS multiagent.{table}")
