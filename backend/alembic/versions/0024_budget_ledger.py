"""Budget account and append-only ledger for the operator intake.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-07

A paid adapter call must never start without a durable unit reservation. This
revision adds one `operations.budget_accounts` row per scope (M3-01 has exactly
one, `mock-intelligence`) and an append-only `operations.budget_ledger_entries`
table whose `sum(delta_units)` is the account's `used_units` (INV-24-1).

The ledger carries the three reasons the intake and reconciliation need:
RESERVATION (+1, before the paid fetch), COMMIT (+1, only for a recovered job
that has no reservation) and REVERSAL (-1, an explicit adapter refusal or a lost
reservation race). `delta_units` is never zero.

Every table carries ENABLE+FORCE RLS with the same two policies as 0023: the
migrator sees all rows, the runtime role sees a row only while `app.operator()`
is true. The runtime role gets SELECT/INSERT/UPDATE on accounts (the counter),
and SELECT/INSERT only on the ledger: history is append-only and the migration
revokes UPDATE/DELETE on it.

The downgrade drops both tables, so it refuses while the account has spent units
or any ledger row exists. An owner waiver (`app.allow_budget_history_drop=true`)
is required, mirroring 0023's pending-job guard; without it a rollback can never
silently erase cost history. It never touches `operations` tables from 0023 or
the 0018-0022 grants, policies and data.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

SCOPE_KEY = "mock-intelligence"
DEFAULT_LIMIT_UNITS = 1000
BUDGET_TABLES = (
    "budget_accounts",
    "budget_ledger_entries",
)


def upgrade() -> None:
    op.create_table(
        "budget_accounts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("scope_key", sa.Text, nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("limit_units", sa.Integer, nullable=False),
        sa.Column(
            "used_units", sa.Integer, nullable=False, server_default=sa.text("0")
        ),
        sa.CheckConstraint("limit_units >= 0", name="ck_budget_accounts_limit"),
        sa.CheckConstraint("used_units >= 0", name="ck_budget_accounts_used"),
        sa.CheckConstraint(
            "used_units <= limit_units", name="ck_budget_accounts_ceiling"
        ),
        sa.CheckConstraint(
            "period_start < period_end", name="ck_budget_accounts_period"
        ),
        sa.UniqueConstraint("scope_key", name="uq_budget_accounts_scope_key"),
        schema="operations",
    )

    op.create_table(
        "budget_ledger_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "operations.budget_accounts.id", name="fk_budget_ledger_account"
            ),
            nullable=False,
        ),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "operations.ingestion_jobs.id", name="fk_budget_ledger_job"
            ),
        ),
        sa.Column(
            "adapter_call_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "operations.adapter_calls.id", name="fk_budget_ledger_adapter_call"
            ),
        ),
        sa.Column("delta_units", sa.Integer, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "delta_units <> 0", name="ck_budget_ledger_delta_nonzero"
        ),
        sa.CheckConstraint(
            "reason IN ('RESERVATION','COMMIT','REVERSAL')",
            name="ck_budget_ledger_reason",
        ),
        schema="operations",
    )

    op.execute(
        "CREATE INDEX ix_budget_ledger_account_created "
        "ON operations.budget_ledger_entries (account_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_budget_ledger_job "
        "ON operations.budget_ledger_entries (job_id)"
    )

    for table in BUDGET_TABLES:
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

    # The account counter is mutable; the ledger is not. No DELETE anywhere.
    # 0025 narrows the account UPDATE to the used_units column; keeping this
    # original grant here makes 0024 unchanged for databases that already ran it.
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON operations.budget_accounts "
        "TO cyberjab_app"
    )
    op.execute(
        "GRANT SELECT, INSERT ON operations.budget_ledger_entries TO cyberjab_app"
    )
    op.execute(
        "REVOKE UPDATE, DELETE ON operations.budget_ledger_entries "
        "FROM cyberjab_app"
    )

    # M3-01 has exactly one scope. Period bounds are UTC calendar months; the
    # row is created once and the account period is display metadata, not a
    # second identity: `scope_key` stays the unique key.
    op.execute(
        f"""
        INSERT INTO operations.budget_accounts
          (scope_key, period_start, period_end, limit_units, used_units)
        VALUES (
          '{SCOPE_KEY}',
          date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC',
          (date_trunc('month', now() AT TIME ZONE 'UTC') + interval '1 month')
            AT TIME ZONE 'UTC',
          {DEFAULT_LIMIT_UNITS},
          0
        )
        ON CONFLICT (scope_key) DO NOTHING
        """
    )


def downgrade() -> None:
    # A spent unit or any ledger row is cost history; a rollback must not drop it
    # silently. The guard runs before any DDL; Alembic's transaction leaves the
    # schema intact when it raises. The explicit owner waiver mirrors 0023.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_budget_history_drop', true), ''
             ) <> 'true'
             AND (
               EXISTS (SELECT 1 FROM operations.budget_ledger_entries)
               OR EXISTS (
                 SELECT 1 FROM operations.budget_accounts
                 WHERE used_units > 0
               )
             ) THEN
            RAISE EXCEPTION
              '0024 downgrade drops budget history; set '
              'app.allow_budget_history_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )
    op.execute("DROP TABLE IF EXISTS operations.budget_ledger_entries")
    op.execute("DROP TABLE IF EXISTS operations.budget_accounts")
