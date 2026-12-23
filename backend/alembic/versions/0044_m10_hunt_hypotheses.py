"""M10 hunt hypotheses: cards, verified evidence and append-only feedback.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-17

Three tenant-private tables live in the new `hunting` schema:

* `hunting.hunt_hypotheses` — one reviewable hunt hypothesis per
  `(customer_id, report_id, technique_id, content_digest)`. A repeated insert
  of the same content is idempotent and returns the existing row id. The
  composite foreign key `(customer_id, report_id)` to `relevance.matches`
  keeps the tenant tie, and `(report_id, report_digest)` to
  `intelligence.report_revisions` keeps the revision digest honest. Only the
  review fields (`status`, `note`, `linked_customer_id`, `linked_asset`,
  `feedback_ref`) change through a CAS definer function that rotates
  `revision_id`; every other column and DELETE are refused by a trigger.
* `hunting.hunt_hypothesis_evidence` — verbatim report quotes with a revision
  id and ordinal. Append-only through `app.forbid_mutation()`; only
  `verified = true` rows are exposed by the projection.
* `hunting.hunt_hypothesis_feedback` — append-only human decisions and notes
  for in-contour few-shot. Accepted text is required only for ACCEPT/EDIT.

Every table is ENABLE+FORCE RLS with a `cyberjab_migrator` policy. The runtime
role has no direct table privilege: reads go through SECURITY DEFINER
projections with `SET search_path = pg_catalog` that intersect the caller ids
with `app.current_customer_ids()`, and writes go through SECURITY DEFINER
functions that check the same scope. An evidence revision must belong to the
hypothesis report and digest.

The downgrade guard is the first statement of `downgrade()`: it requires
`app.allow_m10_drop=true` while any hypothesis, evidence or feedback row
exists. A waived downgrade drops only the 0044 objects and the `hunting`
schema; 0043 and earlier objects stay untouched.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

HYPOTHESES = "hunting.hunt_hypotheses"
EVIDENCE = "hunting.hunt_hypothesis_evidence"
FEEDBACK = "hunting.hunt_hypothesis_feedback"
TABLES = (HYPOTHESES, EVIDENCE, FEEDBACK)

STATUSES = ("PROPOSED", "IN_REVIEW", "ACCEPTED", "REJECTED")
FEEDBACK_KINDS = ("ACCEPT", "REJECT", "EDIT", "NOTE")
CONFIDENCES = ("LOW", "MODERATE", "HIGH")

TECHNIQUE_CHECK = "technique_id ~ '^T[0-9]{4}([.][0-9]{3})?$'"
DIGEST_CHECK = "~ '^[0-9a-f]{64}$'"

FUNCTIONS = (
    "hunting.authorized_hunt_hypotheses(uuid[])",
    "hunting.authorized_hunt_hypothesis(uuid, uuid[])",
    "hunting.authorized_hunt_hypothesis_evidence(uuid[], uuid)",
    "hunting.authorized_hunt_hypothesis_feedback(uuid[], uuid)",
    "hunting.insert_hunt_hypothesis(uuid, uuid, uuid, text, text, text, text, jsonb, jsonb, text)",
    "hunting.insert_hunt_hypothesis_evidence(uuid, uuid, uuid, text, uuid, integer, boolean)",
    "hunting.insert_hunt_hypothesis_feedback(uuid, uuid, uuid, text, text, text, text, uuid)",
    "hunting.cas_hunt_hypothesis(uuid, uuid, uuid, text, text, uuid, jsonb, uuid)",
)
GUARD_FUNCTION = "hunting.guard_hunt_hypothesis_mutation()"

ADMIRALTY_CHECK = (
    "coalesce("
    "jsonb_typeof(admiralty) = 'object' "
    "AND jsonb_exists(admiralty, 'confidence') "
    "AND admiralty->>'confidence' IN ('LOW', 'MODERATE', 'HIGH') "
    "AND jsonb_exists(admiralty, 'sourceReliability') "
    "AND (admiralty->'sourceReliability' = 'null'::jsonb "
    "  OR admiralty->>'sourceReliability' IN ('A', 'B', 'C', 'D', 'E', 'F')) "
    "AND jsonb_exists(admiralty, 'informationCredibility') "
    "AND (admiralty->'informationCredibility' = 'null'::jsonb "
    "  OR admiralty->>'informationCredibility' IN ('1', '2', '3', '4', '5', '6')) "
    "AND (admiralty - ARRAY["
    "'sourceReliability', 'informationCredibility', 'confidence']) = '{}'::jsonb"
    ", false)"
)
AQL_CHECK = (
    "coalesce("
    "jsonb_typeof(aql) = 'object' "
    "AND jsonb_typeof(aql->'query') = 'string' "
    "AND jsonb_typeof(aql->'mapping') = 'array' "
    "AND aql->>'staticCheck' IN ('PASS', 'FAIL') "
    "AND (NOT jsonb_exists(aql, 'note') OR jsonb_typeof(aql->'note') = 'string') "
    "AND (aql - ARRAY['query', 'mapping', 'staticCheck', 'note']) = '{}'::jsonb"
    ", false)"
)
LINKED_ASSET_CHECK = (
    "linked_asset IS NULL OR coalesce("
    "jsonb_typeof(linked_asset) = 'object' "
    "AND jsonb_typeof(linked_asset->'name') = 'string' "
    "AND jsonb_typeof(linked_asset->'scope') = 'string' "
    "AND char_length(linked_asset->>'name') BETWEEN 1 AND 200 "
    "AND char_length(linked_asset->>'scope') BETWEEN 1 AND 300 "
    "AND (linked_asset - ARRAY['name', 'scope']) = '{}'::jsonb"
    ", false)"
)
FEEDBACK_STATEMENT_CHECK = (
    "CASE WHEN kind IN ('ACCEPT', 'EDIT') "
    "THEN accepted_statement IS NOT NULL "
    "AND char_length(accepted_statement) BETWEEN 1 AND 2000 "
    "ELSE accepted_statement IS NULL END"
)


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(repr(value) for value in values)


def _projections() -> None:
    op.execute(
        """
        CREATE FUNCTION hunting.authorized_hunt_hypotheses(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          revision_id uuid,
          customer_id uuid,
          report_id uuid,
          report_digest text,
          technique_id text,
          log_source_type text,
          statement text,
          admiralty jsonb,
          aql jsonb,
          status text,
          note text,
          linked_customer_id uuid,
          linked_asset jsonb,
          feedback_ref uuid,
          content_digest text,
          created_at timestamptz,
          updated_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT h.id, h.revision_id, h.customer_id, h.report_id,
                 h.report_digest::text, h.technique_id, h.log_source_type,
                 h.statement, h.admiralty, h.aql, h.status, h.note,
                 h.linked_customer_id, h.linked_asset, h.feedback_ref,
                 h.content_digest::text, h.created_at, h.updated_at
          FROM hunting.hunt_hypotheses h
          WHERE h.customer_id = ANY (p_customer_ids)
            AND h.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION hunting.authorized_hunt_hypothesis(
          p_hypothesis_id uuid,
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          revision_id uuid,
          customer_id uuid,
          report_id uuid,
          report_digest text,
          technique_id text,
          log_source_type text,
          statement text,
          admiralty jsonb,
          aql jsonb,
          status text,
          note text,
          linked_customer_id uuid,
          linked_asset jsonb,
          feedback_ref uuid,
          content_digest text,
          created_at timestamptz,
          updated_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT h.id, h.revision_id, h.customer_id, h.report_id,
                 h.report_digest::text, h.technique_id, h.log_source_type,
                 h.statement, h.admiralty, h.aql, h.status, h.note,
                 h.linked_customer_id, h.linked_asset, h.feedback_ref,
                 h.content_digest::text, h.created_at, h.updated_at
          FROM hunting.hunt_hypotheses h
          WHERE h.id = p_hypothesis_id
            AND h.customer_id = ANY (p_customer_ids)
            AND h.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION hunting.authorized_hunt_hypothesis_evidence(
          p_customer_ids uuid[],
          p_hypothesis_id uuid
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          hypothesis_id uuid,
          quote text,
          report_revision_id uuid,
          ordinal integer,
          verified boolean,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT e.id, e.customer_id, e.hypothesis_id, e.quote,
                 e.report_revision_id, e.ordinal, e.verified, e.created_at
          FROM hunting.hunt_hypothesis_evidence e
          WHERE e.hypothesis_id = p_hypothesis_id
            AND e.verified
            AND e.customer_id = ANY (p_customer_ids)
            AND e.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION hunting.authorized_hunt_hypothesis_feedback(
          p_customer_ids uuid[],
          p_hypothesis_id uuid
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          hypothesis_id uuid,
          kind text,
          sector text,
          technique_id text,
          accepted_statement text,
          reviewer_id uuid,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT f.id, f.customer_id, f.hypothesis_id, f.kind, f.sector,
                 f.technique_id, f.accepted_statement, f.reviewer_id,
                 f.created_at
          FROM hunting.hunt_hypothesis_feedback f
          WHERE f.hypothesis_id = p_hypothesis_id
            AND f.customer_id = ANY (p_customer_ids)
            AND f.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )


def _writers() -> None:
    # Idempotent card write: only after the tenant-authorized latest revision
    # matches the supplied digest. A repeated content returns the existing id.
    op.execute(
        """
        CREATE FUNCTION hunting.insert_hunt_hypothesis(
          p_id uuid,
          p_customer_id uuid,
          p_report_id uuid,
          p_report_digest text,
          p_technique_id text,
          p_log_source_type text,
          p_statement text,
          p_admiralty jsonb,
          p_aql jsonb,
          p_content_digest text
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_id uuid;
        BEGIN
          IF p_id IS NULL THEN
            RAISE EXCEPTION 'hunt hypothesis id is required'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'hunt hypothesis belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NOT EXISTS (
            SELECT 1
            FROM intelligence.authorized_latest_report(
                   p_report_id, app.current_customer_ids()) r
            WHERE r.report_id = p_report_id
              AND r.content_digest = p_report_digest
          ) THEN
            RAISE EXCEPTION 'report revision is not authorized for this tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          INSERT INTO hunting.hunt_hypotheses (
            id, customer_id, report_id, report_digest, technique_id,
            log_source_type, statement, admiralty, aql, status, content_digest
          ) VALUES (
            p_id, p_customer_id, p_report_id, p_report_digest, p_technique_id,
            p_log_source_type, p_statement, p_admiralty, p_aql, 'PROPOSED',
            p_content_digest
          )
          ON CONFLICT (customer_id, report_id, technique_id, content_digest)
          DO NOTHING
          RETURNING id INTO v_id;

          IF v_id IS NULL THEN
            SELECT h.id INTO v_id
            FROM hunting.hunt_hypotheses h
            WHERE h.customer_id = p_customer_id
              AND h.report_id = p_report_id
              AND h.technique_id = p_technique_id
              AND h.content_digest = p_content_digest;
          END IF;
          RETURN v_id;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION hunting.insert_hunt_hypothesis_evidence(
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
    op.execute(
        """
        CREATE FUNCTION hunting.insert_hunt_hypothesis_feedback(
          p_id uuid,
          p_customer_id uuid,
          p_hypothesis_id uuid,
          p_kind text,
          p_sector text,
          p_technique_id text,
          p_accepted_statement text,
          p_reviewer_id uuid
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_id uuid;
        BEGIN
          IF p_id IS NULL THEN
            RAISE EXCEPTION 'hunt feedback id is required'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'hunt feedback belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_reviewer_id IS NULL
             OR p_reviewer_id IS DISTINCT FROM app.current_user_id() THEN
            RAISE EXCEPTION 'hunt feedback reviewer must be the caller'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NOT EXISTS (
            SELECT 1
            FROM hunting.hunt_hypotheses h
            WHERE h.id = p_hypothesis_id
              AND h.customer_id = p_customer_id
              AND h.technique_id = p_technique_id
          ) THEN
            RAISE EXCEPTION
              'hunt feedback hypothesis or technique is outside the tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          INSERT INTO hunting.hunt_hypothesis_feedback (
            id, customer_id, hypothesis_id, kind, sector, technique_id,
            accepted_statement, reviewer_id
          ) VALUES (
            p_id, p_customer_id, p_hypothesis_id, p_kind, p_sector,
            p_technique_id, p_accepted_statement, p_reviewer_id
          )
          RETURNING id INTO v_id;
          RETURN v_id;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION hunting.guard_hunt_hypothesis_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'hunt hypotheses are append-only (DELETE rejected)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF coalesce(current_setting('app.hunt_cas', true), '') <> 'true' THEN
            RAISE EXCEPTION
              'hunt hypothesis changes only through the CAS function'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NEW.customer_id IS DISTINCT FROM OLD.customer_id
             OR NEW.report_id IS DISTINCT FROM OLD.report_id
             OR NEW.report_digest IS DISTINCT FROM OLD.report_digest
             OR NEW.technique_id IS DISTINCT FROM OLD.technique_id
             OR NEW.log_source_type IS DISTINCT FROM OLD.log_source_type
             OR NEW.statement IS DISTINCT FROM OLD.statement
             OR NEW.admiralty IS DISTINCT FROM OLD.admiralty
             OR NEW.aql IS DISTINCT FROM OLD.aql
             OR NEW.content_digest IS DISTINCT FROM OLD.content_digest
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'hunt hypothesis immutable columns cannot change'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION hunting.cas_hunt_hypothesis(
          p_id uuid,
          p_customer_id uuid,
          p_expected_revision_id uuid,
          p_status text,
          p_note text,
          p_linked_customer_id uuid,
          p_linked_asset jsonb,
          p_feedback_ref uuid
        )
        RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_current uuid;
          v_new uuid;
        BEGIN
          IF p_customer_id IS NULL
             OR NOT (p_customer_id = ANY (app.current_customer_ids())) THEN
            RAISE EXCEPTION 'hunt hypothesis belongs to another tenant'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT h.revision_id INTO v_current
          FROM hunting.hunt_hypotheses h
          WHERE h.id = p_id
            AND h.customer_id = p_customer_id
          FOR UPDATE;
          IF v_current IS NULL THEN
            RAISE EXCEPTION 'hunt hypothesis is outside the tenant scope'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_expected_revision_id IS NULL
             OR v_current IS DISTINCT FROM p_expected_revision_id THEN
            RAISE EXCEPTION 'stale hunt hypothesis revision'
              USING ERRCODE = 'serialization_failure';
          END IF;
          IF p_feedback_ref IS NOT NULL AND NOT EXISTS (
            SELECT 1
            FROM hunting.hunt_hypothesis_feedback f
            WHERE f.id = p_feedback_ref
              AND f.customer_id = p_customer_id
              AND f.hypothesis_id = p_id
          ) THEN
            RAISE EXCEPTION 'feedback does not belong to the tenant hypothesis'
              USING ERRCODE = 'insufficient_privilege';
          END IF;

          PERFORM set_config('app.hunt_cas', 'true', true);
          UPDATE hunting.hunt_hypotheses
          SET status = p_status,
              note = p_note,
              linked_customer_id = p_linked_customer_id,
              linked_asset = p_linked_asset,
              feedback_ref = p_feedback_ref,
              revision_id = gen_random_uuid(),
              updated_at = now()
          WHERE id = p_id
            AND customer_id = p_customer_id
            AND revision_id = p_expected_revision_id
          RETURNING revision_id INTO v_new;
          PERFORM set_config('app.hunt_cas', '', true);

          IF v_new IS NULL THEN
            RAISE EXCEPTION 'stale hunt hypothesis revision'
              USING ERRCODE = 'serialization_failure';
          END IF;
          RETURN v_new;
        END
        $$
        """
    )


def _grant_functions() -> None:
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")
    op.execute(f"REVOKE ALL ON FUNCTION {GUARD_FUNCTION} FROM PUBLIC")


def upgrade() -> None:
    op.execute("CREATE SCHEMA hunting")
    op.execute("REVOKE ALL ON SCHEMA hunting FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA hunting TO cyberjab_app")

    op.create_table(
        "hunt_hypotheses",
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
                "customers.organizations.id", name="fk_hunting_hypotheses_customer"
            ),
            nullable=False,
        ),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_digest", sa.String(64), nullable=False),
        sa.Column("technique_id", sa.Text, nullable=False),
        sa.Column("log_source_type", sa.Text, nullable=False),
        sa.Column("statement", sa.Text, nullable=False),
        sa.Column("admiralty", postgresql.JSONB, nullable=False),
        sa.Column("aql", postgresql.JSONB, nullable=False),
        sa.Column(
            "status",
            sa.String(16),
            nullable=False,
            server_default="PROPOSED",
        ),
        sa.Column("note", sa.Text),
        sa.Column(
            "linked_customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id",
                name="fk_hunting_hypotheses_linked_customer",
            ),
        ),
        sa.Column("linked_asset", postgresql.JSONB),
        sa.Column("feedback_ref", postgresql.UUID(as_uuid=True)),
        sa.Column("content_digest", sa.String(64), nullable=False),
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
        sa.CheckConstraint(TECHNIQUE_CHECK, name="ck_hunting_hypotheses_technique"),
        sa.CheckConstraint(
            f"report_digest {DIGEST_CHECK}", name="ck_hunting_hypotheses_report_digest"
        ),
        sa.CheckConstraint(
            f"content_digest {DIGEST_CHECK}",
            name="ck_hunting_hypotheses_content_digest",
        ),
        sa.CheckConstraint(
            "char_length(log_source_type) BETWEEN 1 AND 200",
            name="ck_hunting_hypotheses_log_source_type",
        ),
        sa.CheckConstraint(
            "char_length(statement) BETWEEN 1 AND 2000",
            name="ck_hunting_hypotheses_statement",
        ),
        sa.CheckConstraint(
            "note IS NULL OR char_length(note) <= 4000",
            name="ck_hunting_hypotheses_note",
        ),
        sa.CheckConstraint(
            f"status IN ({_sql_list(STATUSES)})",
            name="ck_hunting_hypotheses_status",
        ),
        sa.CheckConstraint(ADMIRALTY_CHECK, name="ck_hunting_hypotheses_admiralty"),
        sa.CheckConstraint(AQL_CHECK, name="ck_hunting_hypotheses_aql"),
        sa.CheckConstraint(
            LINKED_ASSET_CHECK, name="ck_hunting_hypotheses_linked_asset"
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "report_id"],
            ["relevance.matches.customer_id", "relevance.matches.report_id"],
            name="fk_hunting_hypotheses_match",
        ),
        sa.ForeignKeyConstraint(
            ["report_id", "report_digest"],
            [
                "intelligence.report_revisions.report_id",
                "intelligence.report_revisions.content_digest",
            ],
            name="fk_hunting_hypotheses_revision",
        ),
        sa.UniqueConstraint(
            "customer_id",
            "report_id",
            "technique_id",
            "content_digest",
            name="uq_hunting_hypotheses_content",
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_hunting_hypotheses_customer_id"
        ),
        schema="hunting",
    )

    op.create_table(
        "hunt_hypothesis_feedback",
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
                "customers.organizations.id", name="fk_hunting_feedback_customer"
            ),
            nullable=False,
        ),
        sa.Column("hypothesis_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("sector", sa.Text),
        sa.Column("technique_id", sa.Text, nullable=False),
        sa.Column("accepted_statement", sa.Text),
        sa.Column(
            "reviewer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_hunting_feedback_reviewer"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"kind IN ({_sql_list(FEEDBACK_KINDS)})",
            name="ck_hunting_feedback_kind",
        ),
        sa.CheckConstraint(TECHNIQUE_CHECK, name="ck_hunting_feedback_technique"),
        sa.CheckConstraint(
            "sector IS NULL OR char_length(sector) BETWEEN 1 AND 100",
            name="ck_hunting_feedback_sector",
        ),
        sa.CheckConstraint(
            FEEDBACK_STATEMENT_CHECK, name="ck_hunting_feedback_accepted_statement"
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "hypothesis_id"],
            ["hunting.hunt_hypotheses.customer_id", "hunting.hunt_hypotheses.id"],
            name="fk_hunting_feedback_hypothesis",
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_hunting_feedback_customer_id"
        ),
        schema="hunting",
    )

    op.create_table(
        "hunt_hypothesis_evidence",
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
                "customers.organizations.id", name="fk_hunting_evidence_customer"
            ),
            nullable=False,
        ),
        sa.Column("hypothesis_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("quote", sa.Text, nullable=False),
        sa.Column(
            "report_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "intelligence.report_revisions.id",
                name="fk_hunting_evidence_revision",
            ),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column(
            "verified", sa.Boolean, nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "char_length(quote) BETWEEN 1 AND 2000",
            name="ck_hunting_evidence_quote",
        ),
        sa.CheckConstraint("ordinal >= 0", name="ck_hunting_evidence_ordinal"),
        sa.ForeignKeyConstraint(
            ["customer_id", "hypothesis_id"],
            ["hunting.hunt_hypotheses.customer_id", "hunting.hunt_hypotheses.id"],
            name="fk_hunting_evidence_hypothesis",
        ),
        sa.UniqueConstraint(
            "customer_id",
            "hypothesis_id",
            "ordinal",
            name="uq_hunting_evidence_ordinal",
        ),
        schema="hunting",
    )

    op.execute(
        "ALTER TABLE hunting.hunt_hypotheses "
        "ADD CONSTRAINT fk_hunting_hypotheses_feedback "
        "FOREIGN KEY (customer_id, feedback_ref) "
        "REFERENCES hunting.hunt_hypothesis_feedback (customer_id, id)"
    )
    op.execute(
        "CREATE INDEX ix_hunting_hypotheses_queue "
        "ON hunting.hunt_hypotheses (customer_id, status, created_at DESC, id)"
    )
    op.execute(
        "CREATE INDEX ix_hunting_feedback_fewshot "
        "ON hunting.hunt_hypothesis_feedback "
        "(sector, technique_id, created_at DESC, id)"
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

    for table in (EVIDENCE, FEEDBACK):
        op.execute(
            f"CREATE TRIGGER trg_{table.replace('.', '_')}_immutable "
            f"BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
        )

    _projections()
    _writers()
    op.execute(
        "CREATE TRIGGER trg_hunting_hunt_hypotheses_guard "
        f"BEFORE UPDATE OR DELETE ON {HYPOTHESES} "
        "FOR EACH ROW EXECUTE FUNCTION hunting.guard_hunt_hypothesis_mutation()"
    )
    _grant_functions()


def downgrade() -> None:
    # The guard is the first statement of downgrade and runs before any DDL.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m10_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM hunting.hunt_hypotheses)
               OR EXISTS (SELECT 1 FROM hunting.hunt_hypothesis_evidence)
               OR EXISTS (SELECT 1 FROM hunting.hunt_hypothesis_feedback)
             ) THEN
            RAISE EXCEPTION
              '0044 downgrade drops the M10 hunt hypotheses objects; set '
              'app.allow_m10_drop=true with an owner waiver';
          END IF;
        END
        $$;
        """
    )

    op.execute(f"DROP TABLE IF EXISTS {EVIDENCE}")
    op.execute(
        "ALTER TABLE IF EXISTS hunting.hunt_hypotheses "
        "DROP CONSTRAINT IF EXISTS fk_hunting_hypotheses_feedback"
    )
    op.execute(f"DROP TABLE IF EXISTS {FEEDBACK}")
    op.execute(f"DROP TABLE IF EXISTS {HYPOTHESES}")

    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(f"DROP FUNCTION IF EXISTS {GUARD_FUNCTION}")
    op.execute("DROP SCHEMA IF EXISTS hunting")
