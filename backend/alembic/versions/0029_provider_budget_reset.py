"""Provider budget readiness: Toronto reset windows, cost codes, terminal errors.

Revision ID: 0029
Revises: 0026
Create Date: 2026-12-08

This revision turns the abstract M3 unit counter into an operator-ready budget:

* `operations.budget_accounts` gains the reset timezone (default
  `America/Toronto`), the next `reset_at` and a `cost_model` label that stays
  `abstract-unit`. No price, currency or tariff is stored.
* `operations.budget_ledger_entries` gains `cost_code`, `tool_family`,
  `composite` and `terminal_error`, so one composite call (a batch of at most
  20 ids, a bulk CVE lookup or one hunt aggregate) is one ledger row.
* `operations.provider_reset_windows` records closed Toronto-day windows:
  `UNIQUE(scope_key, reset_at)`, append-only, ENABLE+FORCE RLS with the same
  operator policy as 0024. A row is written when the next window opens and
  carries the previous window's `used_units`, so the history is immutable and
  the per-window spend stays auditable. The total `used_units` counter on the
  account and `sum(delta_units)` are unchanged (INV-24-1).
* `operations.ingestion_jobs` gains `deferred_until`. A terminal provider
  refusal (credits required, API cap reached, free MCP limit/tool refusal)
  leaves the job `FAILED` with `error_category = 'BUDGET_EXHAUSTED'` and
  `deferred_until` set to the next Toronto midnight. The precise terminal code
  lives on the ledger row (operator-only), never in the analyst contract. The
  frozen operator DTO keeps its four status values and five error categories;
  the deferred state is derived from `deferred_until`, so no contract or
  interface file changes.

`ck_budget_accounts_ceiling` and `used_units = sum(delta_units)` are untouched.

The downgrade is guarded before any DDL: `app.allow_budget_history_drop=true`
is required while a reset window, a terminal ledger row or a deferred job
exists. The waiver path drops the new columns and table; it never touches
0001-0026 data or immutable tables.

Parallel-lineage note: 0027 (assessment) and 0028 (hypothesis lifecycle) are
built on separate M4 branches from 0026. This file therefore revises 0026 so
the slice is independently gateable; the M4-E join rebases it onto 0028 to
restore the 0026 -> 0027 -> 0028 -> 0029 chain from the locked spec.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0029"
down_revision = "0026"
branch_labels = None
depends_on = None

RESET_TIMEZONE = "America/Toronto"
COST_MODEL = "abstract-unit"
TERMINAL_ERRORS = (
    "CREDITS_REQUIRED",
    "API_CAP_REACHED",
    "FREE_MCP_LIMIT_REACHED",
    "FREE_MCP_TOOL_EXCLUDED",
    "NONE",
)
_TERMINAL_SQL = ", ".join(f"'{code}'" for code in TERMINAL_ERRORS)


def upgrade() -> None:
    op.add_column(
        "budget_accounts",
        sa.Column(
            "reset_timezone",
            sa.Text,
            nullable=False,
            server_default=RESET_TIMEZONE,
        ),
        schema="operations",
    )
    op.add_column(
        "budget_accounts",
        sa.Column("reset_at", sa.DateTime(timezone=True), nullable=True),
        schema="operations",
    )
    op.add_column(
        "budget_accounts",
        sa.Column(
            "cost_model",
            sa.String(30),
            nullable=False,
            server_default=COST_MODEL,
        ),
        schema="operations",
    )
    # The runtime may refresh the derived reset marker, never the limit
    # (0025 keeps `limit_units` migrator-only).
    op.execute(
        "GRANT UPDATE (reset_at) ON operations.budget_accounts TO cyberjab_app"
    )

    op.add_column(
        "budget_ledger_entries",
        sa.Column("cost_code", sa.String(40), nullable=True),
        schema="operations",
    )
    op.add_column(
        "budget_ledger_entries",
        sa.Column("tool_family", sa.String(40), nullable=True),
        schema="operations",
    )
    op.add_column(
        "budget_ledger_entries",
        sa.Column(
            "composite",
            sa.Boolean,
            nullable=False,
            server_default=sa.text("false"),
        ),
        schema="operations",
    )
    op.add_column(
        "budget_ledger_entries",
        sa.Column(
            "terminal_error",
            sa.String(40),
            nullable=False,
            server_default="NONE",
        ),
        schema="operations",
    )
    op.create_check_constraint(
        "ck_budget_ledger_terminal_error",
        "budget_ledger_entries",
        f"terminal_error IN ({_TERMINAL_SQL})",
        schema="operations",
    )

    op.create_table(
        "provider_reset_windows",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("scope_key", sa.Text, nullable=False),
        sa.Column("reset_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "timezone",
            sa.Text,
            nullable=False,
            server_default=RESET_TIMEZONE,
        ),
        sa.Column(
            "used_units",
            sa.Integer,
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("used_units >= 0", name="ck_provider_reset_used"),
        sa.UniqueConstraint(
            "scope_key", "reset_at", name="uq_provider_reset_scope_reset"
        ),
        schema="operations",
    )

    op.execute(
        "ALTER TABLE operations.provider_reset_windows "
        "ENABLE ROW LEVEL SECURITY"
    )
    op.execute(
        "ALTER TABLE operations.provider_reset_windows "
        "FORCE ROW LEVEL SECURITY"
    )
    op.execute(
        "CREATE POLICY provider_reset_windows_migrator "
        "ON operations.provider_reset_windows "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY provider_reset_windows_operator "
        "ON operations.provider_reset_windows "
        "FOR ALL TO cyberjab_app USING (app.operator()) "
        "WITH CHECK (app.operator())"
    )
    # Window history is append-only for the runtime role.
    op.execute(
        "GRANT SELECT, INSERT ON operations.provider_reset_windows "
        "TO cyberjab_app"
    )
    op.execute(
        "REVOKE UPDATE, DELETE ON operations.provider_reset_windows "
        "FROM cyberjab_app"
    )

    # A deferred job is a terminal refusal waiting for the provider's window.
    op.add_column(
        "ingestion_jobs",
        sa.Column("deferred_until", sa.DateTime(timezone=True), nullable=True),
        schema="operations",
    )
    op.create_check_constraint(
        "ck_ingestion_jobs_deferred",
        "ingestion_jobs",
        "deferred_until IS NULL OR status = 'FAILED'",
        schema="operations",
    )


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. Dropping the new columns would silently erase terminal/cost
    # history, so the same owner waiver as 0024 is required.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_budget_history_drop', true), ''
             ) <> 'true'
             AND (
               EXISTS (SELECT 1 FROM operations.provider_reset_windows)
               OR EXISTS (
                 SELECT 1 FROM operations.budget_ledger_entries
                 WHERE terminal_error <> 'NONE'
                    OR composite
                    OR cost_code IS NOT NULL
                    OR tool_family IS NOT NULL
               )
               OR EXISTS (
                 SELECT 1 FROM operations.ingestion_jobs
                 WHERE deferred_until IS NOT NULL
               )
             ) THEN
            RAISE EXCEPTION
              '0029 downgrade drops provider budget history; set '
              'app.allow_budget_history_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    # The waiver discards the deferral marker; the job rows stay FAILED, which
    # is the pre-0029 status for a terminal attempt.
    op.drop_constraint(
        "ck_ingestion_jobs_deferred", "ingestion_jobs", schema="operations"
    )
    op.drop_column("ingestion_jobs", "deferred_until", schema="operations")

    op.drop_table("provider_reset_windows", schema="operations")

    op.drop_constraint(
        "ck_budget_ledger_terminal_error",
        "budget_ledger_entries",
        schema="operations",
    )
    op.drop_column("budget_ledger_entries", "terminal_error", schema="operations")
    op.drop_column("budget_ledger_entries", "composite", schema="operations")
    op.drop_column("budget_ledger_entries", "tool_family", schema="operations")
    op.drop_column("budget_ledger_entries", "cost_code", schema="operations")

    op.drop_column("budget_accounts", "cost_model", schema="operations")
    op.execute(
        "REVOKE UPDATE (reset_at) ON operations.budget_accounts FROM cyberjab_app"
    )
    op.drop_column("budget_accounts", "reset_at", schema="operations")
    op.drop_column("budget_accounts", "reset_timezone", schema="operations")
