"""Hypothesis validation lifecycle: six states, observations and outcomes (M4-C).

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-08

The hypothesis CHECK from 0005 is widened from four to exactly six states:
`DRAFT`, `UNDER_REVIEW`, `APPROVED`, `OBSERVATION_SUPPORTED`, `REJECTED` and
`INSUFFICIENT_DATA`. A seventh value is refused by the database. `status` and
`validation_outcome` stay separate columns: approval is not confirmation.

`analysis.observations` records a bounded verification (scope, period, method,
result, limitations, verifier) and `analysis.validation_outcomes` records the
derived judgement over one observation. Both are append-only: the runtime role
gets INSERT only, ENABLE+FORCE RLS is on, and `app.forbid_mutation()` blocks
UPDATE/DELETE for every role. Reads go through the SECURITY DEFINER
`analysis.observation_facts(uuid)` projection, so the runtime role never gets a
direct SELECT on the observation table. `hypotheses.validation_outcome` remains
the existing nullable `String(30)` column and is a derived projection of the
latest outcome, never the source of truth.

Tenant ties are composite foreign keys, not client-supplied customer ids:
`analysis.hypothesis_revisions` gains `UNIQUE(customer_id, id)`, observations
reference `(customer_id, hypothesis_revision_id)`, and outcomes reference both
the revision and the observation on `(customer_id, ...)` plus the revision id.
A foreign key also proves the observation belongs to the same revision. The
INSERT policy repeats the tenant tie through an `EXISTS` on
`analysis.hypothesis_revisions.customer_id`.

The validation path is separate from `review.decide()`: `review.review_decisions`
and `analysis.hypothesis_revisions` are not touched, and editing a hypothesis
while it is `UNDER_REVIEW` still returns 409 (ADR-005:14). `NOT_OBSERVED` keeps
`status = APPROVED`; `OBSERVATION_SUPPORTED` needs an observation result
`OBSERVED` on a reviewed (approved) revision; `INSUFFICIENT_DATA` comes from an
`INCONCLUSIVE` outcome, never from a review decision.

The downgrade guard runs before any DDL: it requires
`app.allow_m4_status_drop=true` and refuses while any hypothesis still carries
one of the two new states. With the waiver it restores the 0005 four-state CHECK
and drops the two tables and the projection; historical `review.review_decisions`
are untouched and immutable rows are never updated or deleted. Forward recovery
is `upgrade head`; a client that used a new state must move it to `APPROVED` or
`DRAFT` through a new human revision, never by mutating an immutable revision.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

OBSERVATIONS = "analysis.observations"
OUTCOMES = "analysis.validation_outcomes"
REVISIONS = "analysis.hypothesis_revisions"
OBSERVATION_FACTS = "analysis.observation_facts(uuid)"
STATUS_CHECK = "ck_hypotheses_status"
STATUS_FOUR = "status IN ('DRAFT','UNDER_REVIEW','APPROVED','REJECTED')"
STATUS_SIX = (
    "status IN ('DRAFT','UNDER_REVIEW','APPROVED',"
    "'OBSERVATION_SUPPORTED','REJECTED','INSUFFICIENT_DATA')"
)


def _immutable(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table.replace('.', '_')}_immutable "
        f"BEFORE UPDATE OR DELETE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )


def _observation_facts() -> None:
    """Expose only the facts the runtime needs to validate an outcome.

    The runtime role has no SELECT on `analysis.observations`; a validation
    outcome still has to prove that the cited observation exists, belongs to the
    same revision and customer, and recorded `OBSERVED`. This definer projection
    returns exactly those four fields, never the free text.
    """
    op.execute(
        """
        CREATE FUNCTION analysis.observation_facts(p_observation_id uuid)
        RETURNS TABLE (
          id uuid,
          hypothesis_revision_id uuid,
          customer_id uuid,
          result text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = analysis, pg_catalog
        AS $$
          SELECT o.id, o.hypothesis_revision_id, o.customer_id, o.result::text
          FROM analysis.observations o
          WHERE o.id = p_observation_id
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {OBSERVATION_FACTS} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {OBSERVATION_FACTS} TO cyberjab_app")


def upgrade() -> None:
    # The composite tenant FKs below need a matching unique key on the parent.
    op.execute(
        f"ALTER TABLE {REVISIONS} ADD CONSTRAINT uq_hypothesis_revisions_customer_id "
        "UNIQUE (customer_id, id)"
    )

    # `OBSERVATION_SUPPORTED` is 21 characters; the 0005 column was varchar(20).
    op.execute(
        "ALTER TABLE analysis.hypotheses ALTER COLUMN status TYPE varchar(30)"
    )

    # Exactly six states: widen the 0005 CHECK, do not replace its meaning.
    op.execute(f"ALTER TABLE analysis.hypotheses DROP CONSTRAINT {STATUS_CHECK}")
    op.execute(
        f"ALTER TABLE analysis.hypotheses ADD CONSTRAINT {STATUS_CHECK} "
        f"CHECK ({STATUS_SIX})"
    )

    op.create_table(
        "observations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "hypothesis_revision_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "claim_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assessment.claims.id", name="fk_observations_claim"),
        ),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column("period_start", sa.Date, nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("method", sa.Text, nullable=False),
        sa.Column("result", sa.String(20), nullable=False),
        sa.Column("limitations", sa.Text),
        sa.Column(
            "verifier_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_observations_verifier"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "result IN ('OBSERVED','NOT_OBSERVED','INCONCLUSIVE')",
            name="ck_observations_result",
        ),
        sa.CheckConstraint(
            "period_end >= period_start", name="ck_observations_period"
        ),
        sa.CheckConstraint("char_length(scope) > 0", name="ck_observations_scope"),
        sa.CheckConstraint("char_length(method) > 0", name="ck_observations_method"),
        sa.ForeignKeyConstraint(
            ["customer_id", "hypothesis_revision_id"],
            [
                f"{REVISIONS}.customer_id",
                f"{REVISIONS}.id",
            ],
            name="fk_observations_revision_customer",
        ),
        sa.UniqueConstraint("customer_id", "id", name="uq_observations_customer_id"),
        sa.UniqueConstraint(
            "id", "hypothesis_revision_id", name="uq_observations_id_revision"
        ),
        schema="analysis",
    )

    op.create_table(
        "validation_outcomes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "hypothesis_revision_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "observation_id",
            postgresql.UUID(as_uuid=True),
        ),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column(
            "recorded_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_outcomes_recorded_by"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "outcome IN ('OBSERVED','NOT_OBSERVED','INCONCLUSIVE')",
            name="ck_validation_outcomes_outcome",
        ),
        sa.CheckConstraint(
            "char_length(rationale) BETWEEN 1 AND 4000",
            name="ck_validation_outcomes_rationale",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "hypothesis_revision_id"],
            [
                f"{REVISIONS}.customer_id",
                f"{REVISIONS}.id",
            ],
            name="fk_outcomes_revision_customer",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "observation_id"],
            [f"{OBSERVATIONS}.customer_id", f"{OBSERVATIONS}.id"],
            name="fk_outcomes_observation_customer",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id", "hypothesis_revision_id"],
            [f"{OBSERVATIONS}.id", f"{OBSERVATIONS}.hypothesis_revision_id"],
            name="fk_outcomes_observation_revision",
        ),
        schema="analysis",
    )

    op.execute(
        "CREATE INDEX ix_observations_revision "
        f"ON {OBSERVATIONS} (hypothesis_revision_id)"
    )
    op.execute(
        "CREATE INDEX ix_validation_outcomes_revision "
        f"ON {OUTCOMES} (hypothesis_revision_id)"
    )

    for table in (OBSERVATIONS, OUTCOMES):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        # Qualify the outer column: an unqualified `customer_id` inside the
        # subquery resolves to `r.customer_id`, which would make the tenant tie
        # trivially true.
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_insert ON {table} "
            "FOR INSERT TO cyberjab_app WITH CHECK ("
            f"  {table}.customer_id = ANY (app.current_customer_ids())"
            "  AND EXISTS ("
            "    SELECT 1 FROM analysis.hypothesis_revisions r"
            "    WHERE r.id = hypothesis_revision_id"
            f"      AND r.customer_id = {table}.customer_id"
            "  )"
            ")"
        )
        _immutable(table)

    # Append-only: the runtime role may insert but never read, update or delete
    # these rows directly. Validation reads the observation through the definer.
    for table in (OBSERVATIONS, OUTCOMES):
        op.execute(f"REVOKE ALL ON {table} FROM cyberjab_app")
        op.execute(f"GRANT INSERT ON {table} TO cyberjab_app")

    _observation_facts()


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m4_status_drop', true), '')
             <> 'true' THEN
            RAISE EXCEPTION
              '0028 downgrade removes the validation lifecycle; set '
              'app.allow_m4_status_drop=true with an owner waiver';
          END IF;
          IF EXISTS (
            SELECT 1 FROM analysis.hypotheses
            WHERE status IN ('OBSERVATION_SUPPORTED','INSUFFICIENT_DATA')
          ) THEN
            RAISE EXCEPTION
              '0028 downgrade refused: hypotheses still carry a new state; '
              'move them to APPROVED or DRAFT through a new human revision';
          END IF;
        END
        $$
        """
    )

    op.execute(f"DROP FUNCTION IF EXISTS {OBSERVATION_FACTS}")
    op.execute(f"DROP TABLE IF EXISTS {OUTCOMES}")
    op.execute(f"DROP TABLE IF EXISTS {OBSERVATIONS}")
    op.execute(
        f"ALTER TABLE analysis.hypotheses DROP CONSTRAINT IF EXISTS {STATUS_CHECK}"
    )
    op.execute(
        f"ALTER TABLE analysis.hypotheses ADD CONSTRAINT {STATUS_CHECK} "
        f"CHECK ({STATUS_FOUR})"
    )
    # Only the four original values remain (the guard refused new states), so
    # the 0005 width is safe again.
    op.execute(
        "ALTER TABLE analysis.hypotheses ALTER COLUMN status TYPE varchar(20)"
    )
    op.execute(
        f"ALTER TABLE {REVISIONS} "
        "DROP CONSTRAINT IF EXISTS uq_hypothesis_revisions_customer_id"
    )
