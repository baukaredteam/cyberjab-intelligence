"""Analysis workflow, review decisions and audit events.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

SCOPED_TABLES = (
    "analysis.analyses",
    "analysis.hypotheses",
    "analysis.hypothesis_revisions",
)


def _policy(table: str, expression: str) -> None:
    name = table.split(".")[1]
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {name}_scope ON {table} FOR SELECT USING ({expression})"
    )
    op.execute(
        f"CREATE POLICY {name}_migrator ON {table} "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )


def upgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_audit_events_actor"),
        ),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("object_type", sa.String(50), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("customers.organizations.id", name="fk_audit_events_customer"),
        ),
        sa.Column("attempted_customer_id", postgresql.UUID(as_uuid=True)),
        sa.Column("correlation_id", sa.String(128), nullable=False),
        sa.Column("payload", postgresql.JSONB),
        schema="governance",
    )

    op.create_table(
        "analyses",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("customers.organizations.id", name="fk_analyses_customer"),
            nullable=False,
        ),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("intelligence.reports.id", name="fk_analyses_report"),
            nullable=False,
        ),
        sa.Column(
            "match_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "relevance.match_revisions.id", name="fk_analyses_match_revision"
            ),
            nullable=False,
        ),
        sa.Column(
            "profile_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.profile_revisions.id", name="fk_analyses_profile_revision"
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_analyses_author"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "customer_id", "report_id", "match_revision_id", name="uq_analyses_match"
        ),
        schema="analysis",
    )
    op.create_table(
        "analysis_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "analysis_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("analysis.analyses.id", name="fk_analysis_steps_analysis"),
            nullable=False,
        ),
        sa.Column("step_no", sa.Integer, nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="DONE"),
        sa.UniqueConstraint("analysis_id", "step_no", name="uq_analysis_steps_no"),
        schema="analysis",
    )
    op.create_table(
        "hypotheses",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "analysis_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("analysis.analyses.id", name="fk_hypotheses_analysis"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("customers.organizations.id", name="fk_hypotheses_customer"),
            nullable=False,
        ),
        sa.Column(
            "author_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_hypotheses_author"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="DRAFT"),
        sa.Column("current_revision_id", postgresql.UUID(as_uuid=True)),
        sa.Column("validation_outcome", sa.String(30)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT','UNDER_REVIEW','APPROVED','REJECTED')",
            name="ck_hypotheses_status",
        ),
        schema="analysis",
    )
    op.create_table(
        "hypothesis_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "hypothesis_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "analysis.hypotheses.id", name="fk_hypothesis_revisions_hypothesis"
            ),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "customers.organizations.id", name="fk_hypothesis_revisions_customer"
            ),
            nullable=False,
        ),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("statement", sa.Text, nullable=False),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column("alternatives", sa.Text, nullable=False),
        sa.Column("criteria", sa.Text, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column(
            "author_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "identity.users.id", name="fk_hypothesis_revisions_author"
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "hypothesis_id", "revision_no", name="uq_hypothesis_revisions_no"
        ),
        sa.UniqueConstraint(
            "hypothesis_id", "content_digest", name="uq_hypothesis_revisions_digest"
        ),
        schema="analysis",
    )
    op.execute(
        "ALTER TABLE analysis.hypotheses ADD CONSTRAINT fk_hypotheses_current_revision "
        "FOREIGN KEY (current_revision_id) REFERENCES analysis.hypothesis_revisions(id) "
        "DEFERRABLE INITIALLY DEFERRED"
    )
    op.create_table(
        "hypothesis_evidence",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "hypothesis_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "analysis.hypothesis_revisions.id",
                name="fk_hypothesis_evidence_revision",
            ),
            nullable=False,
        ),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("value", sa.Text, nullable=False),
        sa.Column("source_ref", sa.Text, nullable=False),
        sa.Column("payload", postgresql.JSONB),
        schema="analysis",
    )
    op.create_table(
        "review_decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "hypothesis_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "analysis.hypotheses.id", name="fk_review_decisions_hypothesis"
            ),
            nullable=False,
        ),
        sa.Column(
            "hypothesis_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "analysis.hypothesis_revisions.id", name="fk_review_decisions_revision"
            ),
            nullable=False,
        ),
        sa.Column(
            "reviewer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "identity.users.id", name="fk_review_decisions_reviewer"
            ),
            nullable=False,
        ),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "decision IN ('APPROVE','REJECT','REQUEST_CHANGES')",
            name="ck_review_decisions_decision",
        ),
        sa.UniqueConstraint(
            "hypothesis_revision_id", name="uq_review_decisions_revision"
        ),
        schema="review",
    )

    # Immutable history for revisions, evidence and decisions.
    for table in (
        "analysis.hypothesis_revisions",
        "analysis.hypothesis_evidence",
        "review.review_decisions",
    ):
        op.execute(
            f"CREATE TRIGGER trg_{table.replace('.', '_')}_immutable "
            f"BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
        )

    for table in SCOPED_TABLES:
        _policy(table, "customer_id = ANY (app.current_customer_ids())")

    _policy(
        "analysis.analysis_steps",
        "EXISTS (SELECT 1 FROM analysis.analyses a WHERE a.id = analysis_id "
        "AND a.customer_id = ANY (app.current_customer_ids()))",
    )
    _policy(
        "analysis.hypothesis_evidence",
        "EXISTS (SELECT 1 FROM analysis.hypothesis_revisions r "
        "WHERE r.id = hypothesis_revision_id "
        "AND r.customer_id = ANY (app.current_customer_ids()))",
    )
    _policy(
        "review.review_decisions",
        "EXISTS (SELECT 1 FROM analysis.hypotheses h WHERE h.id = hypothesis_id "
        "AND h.customer_id = ANY (app.current_customer_ids()))",
    )

    # The runtime role writes only through these narrow paths.
    op.execute(
        "CREATE POLICY analyses_insert ON analysis.analyses FOR INSERT "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY hypotheses_insert ON analysis.hypotheses FOR INSERT "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY hypotheses_update ON analysis.hypotheses FOR UPDATE "
        "USING (customer_id = ANY (app.current_customer_ids())) "
        "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY hypothesis_revisions_insert ON analysis.hypothesis_revisions "
        "FOR INSERT WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY analysis_steps_insert ON analysis.analysis_steps FOR INSERT "
        "WITH CHECK (EXISTS (SELECT 1 FROM analysis.analyses a WHERE a.id = analysis_id "
        "AND a.customer_id = ANY (app.current_customer_ids())))"
    )
    op.execute(
        "CREATE POLICY hypothesis_evidence_insert ON analysis.hypothesis_evidence "
        "FOR INSERT WITH CHECK (EXISTS (SELECT 1 FROM analysis.hypothesis_revisions r "
        "WHERE r.id = hypothesis_revision_id "
        "AND r.customer_id = ANY (app.current_customer_ids())))"
    )
    op.execute(
        "CREATE POLICY review_decisions_insert ON review.review_decisions FOR INSERT "
        "WITH CHECK (EXISTS (SELECT 1 FROM analysis.hypotheses h WHERE h.id = hypothesis_id "
        "AND h.customer_id = ANY (app.current_customer_ids())))"
    )

    # Audit is shared append-only: scoped reads, inserts allowed for the caller's scope.
    op.execute("ALTER TABLE governance.audit_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE governance.audit_events FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY audit_events_read ON governance.audit_events FOR SELECT "
        "USING (customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY audit_events_insert ON governance.audit_events FOR INSERT "
        "WITH CHECK (customer_id IS NULL OR customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        "CREATE POLICY audit_events_migrator ON governance.audit_events "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )

    op.execute("GRANT SELECT, INSERT ON governance.audit_events TO cyberjab_app")
    op.execute(
        "GRANT SELECT, INSERT ON review.review_decisions TO cyberjab_app"
    )
    op.execute(
        "GRANT SELECT, INSERT ON analysis.hypothesis_revisions TO cyberjab_app"
    )
    op.execute(
        "GRANT SELECT, INSERT ON analysis.hypothesis_evidence TO cyberjab_app"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON analysis.hypotheses TO cyberjab_app")
    op.execute("GRANT SELECT, INSERT ON analysis.analyses TO cyberjab_app")
    op.execute("GRANT SELECT, INSERT ON analysis.analysis_steps TO cyberjab_app")

    op.execute(
        "CREATE INDEX ix_match_reasons_revision ON relevance.match_reasons (match_revision_id)"
    )
    op.execute(
        "CREATE INDEX ix_audit_events_object ON governance.audit_events (object_id, occurred_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS governance.ix_audit_events_object")
    op.execute("DROP INDEX IF EXISTS relevance.ix_match_reasons_revision")
    op.execute("DROP TABLE review.review_decisions")
    op.execute(
        "ALTER TABLE analysis.hypotheses DROP CONSTRAINT IF EXISTS fk_hypotheses_current_revision"
    )
    op.execute("DROP TABLE analysis.hypothesis_evidence")
    op.execute("DROP TABLE analysis.hypothesis_revisions")
    op.execute("DROP TABLE analysis.hypotheses")
    op.execute("DROP TABLE analysis.analysis_steps")
    op.execute("DROP TABLE analysis.analyses")
    op.execute("DROP TABLE governance.audit_events")
