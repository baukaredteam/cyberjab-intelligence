"""Assessment schema: versioned claims, evidence and Admiralty ratings (M4-A).

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-08

Every claim and every piece of evidence points at an exact, versioned
`intelligence.source_refs` row and carries a `source_revision_no` and a content
digest. `source_ref_id` is NOT NULL and foreign-keyed, so a claim without a
source ref cannot be stored; no provider name is stored or derived here. The two
Admiralty scales (source reliability A-F, information credibility '1'-'6') are
independent columns with string codes, never a numeric score, average or percent.

The runtime role may append only: it receives INSERT on the assessment tables
and never SELECT, UPDATE or DELETE. Shared reads go through SECURITY DEFINER
projections in the `assessment` schema (the same pattern as
`intelligence.authorized_report_feed()`), and every new table carries
ENABLE+FORCE RLS with an explicit migrator policy so the definer sees all rows.
`app.forbid_mutation()` blocks UPDATE/DELETE for every role, including the owner.

`review.assessment_reviews` carries the M4-B INSERT policy: the reviewer is the
caller and the latest `CLAIM_PROPOSED` / `ADMIRALTY_PROPOSED` audit event must
name a different actor. Because shared audit rows have no customer id, the actor
is read through the definer `assessment.latest_proposal_actor(...)`; a missing
event or an equal actor fails closed. A source revision must match the cited
report revision on every claim/evidence insert (BEFORE INSERT trigger, 23514).

The downgrade guard runs before any DDL and refuses while any new table holds a
row unless the owner sets `app.allow_m4_assessment_drop=true`. With the waiver it
drops the function, the four tables and the `assessment` schema; it never touches
0001-0026, `intelligence.source_refs` or `governance.audit_events`. Forward
recovery is a repeated `upgrade head`, which recreates empty tables; rows removed
with the waiver are not restored, so export them into an evidence artifact before
a waived downgrade.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

ASSESSMENT_TABLES = (
    "claims",
    "evidence",
    "admiralty_ratings",
)
REVIEW_TABLE = "review.assessment_reviews"
CLAIM_FEED = "assessment.authorized_claim_feed()"
EVIDENCE_FEED = "assessment.authorized_evidence_feed()"
RATING_FEED = "assessment.authorized_rating_feed()"
REVIEW_FEED = "review.authorized_assessment_review_feed()"
PROPOSER_FN = "assessment.latest_proposal_actor(text, uuid)"
SOURCE_INFO_FN = "assessment.source_ref_info(uuid)"


def _immutable(table: str) -> None:
    trigger = f"trg_{table.replace('.', '_')}_immutable"
    op.execute(
        f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )


def _support_functions() -> None:
    """Definer helpers for the runtime role (no direct shared-table SELECT).

    `source_ref_info` exposes only the opaque source key and the report revision
    number behind a source ref, so the service can reject an unknown ref with
    404 without a grant on `intelligence`. `latest_proposal_actor` is the author
    source for the review policy: shared claim/rating audit rows have no customer
    id, so the runtime role cannot see them through `audit_events_read`; a
    definer projection reads the latest proposal event and returns its actor.
    `assert_source_revision` re-checks the cited source revision on every insert
    and is a definer because the runtime role cannot read `intelligence`.
    """
    op.execute(
        """
        CREATE FUNCTION assessment.source_ref_info(p_source_ref_id uuid)
        RETURNS TABLE (
          source_key text,
          report_revision_id uuid,
          report_revision_no integer
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT sr.source_key, sr.report_revision_id, rr.revision_no
          FROM intelligence.source_refs sr
          JOIN intelligence.report_revisions rr
            ON rr.id = sr.report_revision_id
          WHERE sr.id = p_source_ref_id
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION assessment.latest_proposal_actor(
          p_subject_type text, p_subject_id uuid
        )
        RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT e.actor_id
          FROM governance.audit_events e
          WHERE e.revision_id = p_subject_id
            AND e.action = CASE p_subject_type
                             WHEN 'CLAIM' THEN 'CLAIM_PROPOSED'
                             WHEN 'RATING' THEN 'ADMIRALTY_PROPOSED'
                           END
          ORDER BY e.occurred_at DESC, e.id DESC
          LIMIT 1
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION assessment.assert_source_revision()
        RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          expected integer;
        BEGIN
          -- Let NOT NULL and the FK report a missing or unknown source ref;
          -- this trigger only rejects a mismatch against a real source ref.
          IF NEW.source_ref_id IS NULL THEN
            RETURN NEW;
          END IF;
          SELECT rr.revision_no INTO expected
          FROM intelligence.source_refs sr
          JOIN intelligence.report_revisions rr
            ON rr.id = sr.report_revision_id
          WHERE sr.id = NEW.source_ref_id;
          IF NOT FOUND THEN
            RETURN NEW;
          END IF;
          IF expected <> NEW.source_revision_no THEN
            RAISE EXCEPTION
              'source_revision_no % does not match the cited source revision',
              NEW.source_revision_no
              USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END
        $$
        """
    )
    for function in (SOURCE_INFO_FN, PROPOSER_FN, "assessment.assert_source_revision()"):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SOURCE_INFO_FN} TO cyberjab_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PROPOSER_FN} TO cyberjab_app")


def _source_revision_triggers() -> None:
    for table in ("assessment.claims", "assessment.evidence"):
        op.execute(
            f"CREATE TRIGGER trg_{table.replace('.', '_')}_source_revision "
            f"BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION assessment.assert_source_revision()"
        )


def _feed_functions() -> None:
    op.execute(
        """
        CREATE FUNCTION assessment.authorized_claim_feed()
        RETURNS TABLE (
          id uuid,
          claim_key uuid,
          revision_no integer,
          content_digest text,
          statement text,
          claim_kind text,
          estimative_language text,
          confidence text,
          severity text,
          tlp text,
          owner_id uuid,
          next_step text,
          provenance text,
          pending_research boolean,
          caveat text,
          truncated boolean,
          freshness_basis text,
          as_of timestamptz,
          source_ref_id uuid,
          source_revision_no integer,
          confirmed_by_other_sources boolean,
          independent_lines integer,
          created_by uuid,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = assessment, pg_catalog
        AS $$
          SELECT c.id, c.claim_key, c.revision_no, c.content_digest::text,
                 c.statement, c.claim_kind::text, c.estimative_language,
                 c.confidence::text, c.severity, c.tlp, c.owner_id, c.next_step,
                 c.provenance::text, c.pending_research, c.caveat, c.truncated,
                 c.freshness_basis, c.as_of, c.source_ref_id, c.source_revision_no,
                 false, 1, c.created_by, c.created_at
          FROM assessment.claims c
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION assessment.authorized_evidence_feed()
        RETURNS TABLE (
          id uuid,
          claim_id uuid,
          source_ref_id uuid,
          source_revision_no integer,
          locator text,
          relation text,
          content_digest text,
          provenance text,
          pending_research boolean,
          caveat text,
          truncated boolean,
          freshness_basis text,
          as_of timestamptz,
          created_by uuid,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = assessment, pg_catalog
        AS $$
          SELECT e.id, e.claim_id, e.source_ref_id, e.source_revision_no,
                 e.locator, e.relation::text, e.content_digest::text,
                 e.provenance::text, e.pending_research, e.caveat, e.truncated,
                 e.freshness_basis, e.as_of, e.created_by, e.created_at
          FROM assessment.evidence e
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION assessment.authorized_rating_feed()
        RETURNS TABLE (
          id uuid,
          claim_id uuid,
          evidence_id uuid,
          source_reliability text,
          information_credibility text,
          analyst_confidence text,
          rationale text,
          author_id uuid,
          content_digest text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = assessment, pg_catalog
        AS $$
          SELECT r.id, r.claim_id, r.evidence_id, r.source_reliability::text,
                 r.information_credibility::text, r.analyst_confidence::text,
                 r.rationale, r.author_id, r.content_digest::text, r.created_at
          FROM assessment.admiralty_ratings r
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION review.authorized_assessment_review_feed()
        RETURNS TABLE (
          id uuid,
          subject_type text,
          subject_id uuid,
          decision text,
          from_state text,
          reviewer_id uuid,
          rationale text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = review, pg_catalog
        AS $$
          SELECT v.id, v.subject_type::text, v.subject_id, v.decision::text,
                 v.from_state, v.reviewer_id, v.rationale, v.created_at
          FROM review.assessment_reviews v
        $$
        """
    )
    for function in (CLAIM_FEED, EVIDENCE_FEED, RATING_FEED, REVIEW_FEED):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def upgrade() -> None:
    op.execute("CREATE SCHEMA assessment")
    op.execute("GRANT USAGE ON SCHEMA assessment TO cyberjab_app")
    # A schema-scoped `IN SCHEMA ... REVOKE EXECUTE ON FUNCTIONS` is a no-op in
    # PostgreSQL: it records no pg_default_acl row and a new function still gets
    # proacl = NULL, which means EXECUTE for PUBLIC. Only the global FOR ROLE
    # form removes that built-in default. It covers every function the migrator
    # creates from here on, in this schema and in later ones, so it is the
    # defense-in-depth baseline rather than an assessment-only tweak. The
    # explicit GRANTs below add back only the runtime entry points. It runs
    # before the first CREATE FUNCTION so it applies to the seven functions
    # this migration owns.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator "
        "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
    )
    _support_functions()

    op.create_table(
        "claims",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("claim_key", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("statement", sa.Text, nullable=False),
        sa.Column("claim_kind", sa.String(30), nullable=False),
        sa.Column("estimative_language", sa.Text),
        sa.Column("confidence", sa.String(10)),
        sa.Column("severity", sa.String(20)),
        sa.Column("tlp", sa.String(20)),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_claims_owner"),
        ),
        sa.Column("next_step", sa.Text),
        sa.Column("provenance", sa.String(30), nullable=False),
        sa.Column(
            "pending_research",
            sa.Boolean,
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("caveat", sa.Text),
        sa.Column(
            "truncated", sa.Boolean, nullable=False, server_default=sa.text("false")
        ),
        sa.Column("freshness_basis", sa.Text),
        sa.Column("as_of", sa.DateTime(timezone=True)),
        sa.Column(
            "source_ref_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "intelligence.source_refs.id", name="fk_claims_source_ref"
            ),
            nullable=False,
        ),
        sa.Column("source_revision_no", sa.Integer, nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("revision_no > 0", name="ck_claims_revision_no"),
        sa.CheckConstraint(
            "source_revision_no > 0", name="ck_claims_source_revision_no"
        ),
        sa.CheckConstraint(
            "claim_kind IN ('FACT','ASSESSMENT','MACHINE_CORRELATION')",
            name="ck_claims_claim_kind",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence IN ('LOW','MODERATE','HIGH')",
            name="ck_claims_confidence",
        ),
        sa.CheckConstraint(
            "provenance IN ('CURATED','RESEARCHED_ASSESSMENT','MACHINE_DERIVED',"
            "'COMMUNITY','UPSTREAM_AI_LABEL')",
            name="ck_claims_provenance",
        ),
        sa.CheckConstraint(
            "tlp IS NULL OR tlp IN "
            "('CLEAR','GREEN','AMBER','AMBER+STRICT','RED')",
            name="ck_claims_tlp",
        ),
        sa.CheckConstraint(
            "severity IS NULL OR severity IN "
            "('CRITICAL','HIGH','MEDIUM','LOW','INFO')",
            name="ck_claims_severity",
        ),
        sa.UniqueConstraint(
            "claim_key", "revision_no", name="uq_claims_key_revision"
        ),
        sa.UniqueConstraint(
            "claim_key", "content_digest", name="uq_claims_key_digest"
        ),
        schema="assessment",
    )

    op.create_table(
        "evidence",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "claim_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assessment.claims.id", name="fk_evidence_claim"),
            nullable=False,
        ),
        sa.Column(
            "source_ref_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "intelligence.source_refs.id", name="fk_evidence_source_ref"
            ),
            nullable=False,
        ),
        sa.Column("source_revision_no", sa.Integer, nullable=False),
        sa.Column("locator", sa.Text),
        sa.Column("relation", sa.String(20), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("provenance", sa.String(30), nullable=False),
        sa.Column(
            "pending_research",
            sa.Boolean,
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("caveat", sa.Text),
        sa.Column(
            "truncated", sa.Boolean, nullable=False, server_default=sa.text("false")
        ),
        sa.Column("freshness_basis", sa.Text),
        sa.Column("as_of", sa.DateTime(timezone=True)),
        sa.Column("created_by", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "source_revision_no > 0", name="ck_evidence_source_revision_no"
        ),
        sa.CheckConstraint(
            "relation IN ('SUPPORTS','CONTRADICTS','NONDIAGNOSTIC')",
            name="ck_evidence_relation",
        ),
        sa.CheckConstraint(
            "provenance IN ('CURATED','RESEARCHED_ASSESSMENT','MACHINE_DERIVED',"
            "'COMMUNITY','UPSTREAM_AI_LABEL')",
            name="ck_evidence_provenance",
        ),
        sa.UniqueConstraint("id", "claim_id", name="uq_evidence_id_claim"),
        schema="assessment",
    )

    op.create_table(
        "admiralty_ratings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "claim_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assessment.claims.id", name="fk_ratings_claim"),
            nullable=False,
        ),
        sa.Column(
            "evidence_id",
            postgresql.UUID(as_uuid=True),
        ),
        sa.Column("source_reliability", sa.String(1)),
        sa.Column("information_credibility", sa.String(1)),
        sa.Column("analyst_confidence", sa.String(10)),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column(
            "author_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_ratings_author"),
            nullable=False,
        ),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "source_reliability IS NULL "
            "OR source_reliability IN ('A','B','C','D','E','F')",
            name="ck_ratings_source_reliability",
        ),
        sa.CheckConstraint(
            "information_credibility IS NULL "
            "OR information_credibility IN ('1','2','3','4','5','6')",
            name="ck_ratings_information_credibility",
        ),
        sa.CheckConstraint(
            "analyst_confidence IS NULL "
            "OR analyst_confidence IN ('LOW','MODERATE','HIGH')",
            name="ck_ratings_analyst_confidence",
        ),
        sa.CheckConstraint(
            "char_length(rationale) BETWEEN 1 AND 2000",
            name="ck_ratings_rationale_length",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "claim_id"],
            ["assessment.evidence.id", "assessment.evidence.claim_id"],
            name="fk_ratings_evidence_claim",
        ),
        sa.UniqueConstraint(
            "claim_id",
            "evidence_id",
            "content_digest",
            name="uq_ratings_claim_evidence_digest",
        ),
        schema="assessment",
    )

    op.create_table(
        "assessment_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("subject_type", sa.String(20), nullable=False),
        sa.Column("subject_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("from_state", sa.String(20)),
        sa.Column(
            "reviewer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_assessment_reviews_reviewer"),
            nullable=False,
        ),
        sa.Column("rationale", sa.Text),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "subject_type IN ('CLAIM','RATING')",
            name="ck_assessment_reviews_subject_type",
        ),
        sa.CheckConstraint(
            "decision IN ('ACCEPT','REJECT','REQUEST_EVIDENCE')",
            name="ck_assessment_reviews_decision",
        ),
        sa.UniqueConstraint(
            "subject_type", "subject_id", name="uq_assessment_reviews_subject"
        ),
        schema="review",
    )

    _source_revision_triggers()

    op.execute(
        "CREATE INDEX ix_evidence_claim ON assessment.evidence (claim_id)"
    )
    op.execute(
        "CREATE INDEX ix_ratings_claim ON assessment.admiralty_ratings (claim_id)"
    )

    for table in ASSESSMENT_TABLES:
        qualified = f"assessment.{table}"
        op.execute(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_migrator ON {qualified} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY {table}_append ON {qualified} "
            "FOR INSERT TO cyberjab_app WITH CHECK (true)"
        )
        _immutable(qualified)

    op.execute(f"ALTER TABLE {REVIEW_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {REVIEW_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY assessment_reviews_migrator ON {REVIEW_TABLE} "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    # Fail closed: the reviewer is the caller, the latest proposal audit event
    # exists and its actor is a different user. Shared claim/rating audit rows
    # have no customer id, so the author is read through a definer function, not
    # through the scoped `audit_events_read` policy.
    op.execute(
        f"CREATE POLICY assessment_reviews_insert ON {REVIEW_TABLE} "
        "FOR INSERT TO cyberjab_app WITH CHECK ("
        "  reviewer_id = app.current_user_id()"
        "  AND assessment.latest_proposal_actor(subject_type, subject_id) "
        "IS NOT NULL"
        "  AND assessment.latest_proposal_actor(subject_type, subject_id) "
        "<> reviewer_id"
        ")"
    )
    _immutable(REVIEW_TABLE)

    for table in ASSESSMENT_TABLES:
        qualified = f"assessment.{table}"
        op.execute(f"REVOKE ALL ON {qualified} FROM cyberjab_app")
        op.execute(f"GRANT INSERT ON {qualified} TO cyberjab_app")
    op.execute(f"REVOKE ALL ON {REVIEW_TABLE} FROM cyberjab_app")
    op.execute(f"GRANT INSERT ON {REVIEW_TABLE} TO cyberjab_app")

    _feed_functions()
    op.execute(
        "REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA assessment FROM PUBLIC"
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_m4_assessment_drop', true), ''
             ) <> 'true'
             AND (
               EXISTS (SELECT 1 FROM assessment.claims)
               OR EXISTS (SELECT 1 FROM assessment.evidence)
               OR EXISTS (SELECT 1 FROM assessment.admiralty_ratings)
               OR EXISTS (SELECT 1 FROM review.assessment_reviews)
             ) THEN
            RAISE EXCEPTION
              '0027 downgrade drops assessment history; set '
              'app.allow_m4_assessment_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    op.execute(f"DROP FUNCTION IF EXISTS {REVIEW_FEED}")
    op.execute(f"DROP FUNCTION IF EXISTS {RATING_FEED}")
    op.execute(f"DROP FUNCTION IF EXISTS {EVIDENCE_FEED}")
    op.execute(f"DROP FUNCTION IF EXISTS {CLAIM_FEED}")
    op.execute(f"DROP TABLE IF EXISTS {REVIEW_TABLE}")
    op.execute("DROP TABLE IF EXISTS assessment.admiralty_ratings")
    op.execute("DROP TABLE IF EXISTS assessment.evidence")
    op.execute("DROP TABLE IF EXISTS assessment.claims")
    op.execute("DROP FUNCTION IF EXISTS assessment.assert_source_revision()")
    op.execute(f"DROP FUNCTION IF EXISTS {PROPOSER_FN}")
    op.execute(f"DROP FUNCTION IF EXISTS {SOURCE_INFO_FN}")
    # The global default privilege is not tied to the schema, so DROP SCHEMA
    # does not remove it. Restore the built-in PUBLIC EXECUTE default; otherwise
    # a rollback would leave a hidden restriction on every later migrator
    # function in every schema.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator "
        "GRANT EXECUTE ON FUNCTIONS TO PUBLIC"
    )
    op.execute("DROP SCHEMA IF EXISTS assessment")
