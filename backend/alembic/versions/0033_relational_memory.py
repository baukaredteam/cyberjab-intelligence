"""Relational memory: human-accepted decisions, typed links and scope history (M5-D).

Revision ID: 0033
Revises: 0029
Create Date: 2026-12-08

`memory.records` stores one immutable, human-accepted decision per exact entity
revision. A record carries the stable `entity_type`/`entity_id`, the exact
`revision_id`, a content digest over the stored statement and its source refs.
`customer_id` is NOT NULL for a private record; NULL marks an explicitly shared
record (an assessment claim is shared by design, so it has no customer). The
runtime role may only INSERT: every read goes through the SECURITY DEFINER
`memory.authorized_history(scope_key, customer_ids)`, which returns the caller's
records plus shared ones, ordered deterministically. `memory.relationships` holds
typed links (`DERIVED_FROM`, `SUPPORTS`, `CONTRADICTS`, `SUPERSEDES`,
`RELATES_TO`) between two records of the same tenant and scope.

The database, not only the service, enforces the invariants: a BEFORE INSERT
trigger resolves the cited entity revision through `memory.revision_fact` and
refuses an unknown revision, a digest mismatch, a foreign tenant, or a source ref
that crosses the tenant. `memory.assert_relationship()` refuses a cross-tenant
link with 42501. Both tables are ENABLE+FORCE RLS, INSERT-only for the runtime
role, and `app.forbid_mutation()` blocks UPDATE/DELETE for every role.

The downgrade guard runs before any DDL: it requires
`app.allow_m5_memory_drop=true` while any record or relationship exists. The
waiver drops both tables and the functions; forward recovery is a repeated
`upgrade head`, which recreates empty tables. A waived downgrade never restores
foreign links from a backup without a new human review, and an ACCEPTED decision
is never derived from a proposal automatically.

Chain note: M5-D is developed against `0029` so it can be verified alone. The
M5-E join re-chains this revision onto `0032`; the DDL itself is unaffected.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

RECORDS = "memory.records"
RELATIONSHIPS = "memory.relationships"
REVISION_FACT = "memory.revision_fact(text, uuid)"
RECORD_REF = "memory.record_ref(uuid)"
DECISION_EXISTS = "memory.decision_exists(text, uuid, uuid, text)"
HISTORY = "memory.authorized_history(text, uuid[])"
ASSERT_RECORD = "memory.assert_record()"
ASSERT_RELATIONSHIP = "memory.assert_relationship()"

ENTITY_TYPES = ("HYPOTHESIS", "CLAIM")
EPISTEMIC_CLASSES = (
    "SOURCE_ASSERTION",
    "HYPOTHESIS",
    "OBSERVATION",
    "DECISION",
    "UNKNOWN",
)
STATUSES = ("PROPOSED", "ACCEPTED", "REJECTED", "SUPERSEDED")
LINK_TYPES = ("DERIVED_FROM", "SUPPORTS", "CONTRADICTS", "SUPERSEDES", "RELATES_TO")


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _immutable(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table.replace('.', '_')}_immutable "
        f"BEFORE UPDATE OR DELETE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )


def _functions() -> None:
    """Definer projections: the runtime role never SELECTs memory tables."""
    op.execute(
        """
        CREATE FUNCTION memory.revision_fact(
          p_entity_type text, p_revision_id uuid
        )
        RETURNS TABLE (
          entity_id uuid,
          customer_id uuid,
          revision_id uuid,
          author_id uuid,
          content_digest text,
          is_head boolean
        )
        LANGUAGE plpgsql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF p_entity_type = 'HYPOTHESIS' THEN
            RETURN QUERY
              SELECT h.id, r.customer_id, r.id, r.author_id,
                     r.content_digest::text, (h.current_revision_id = r.id)
              FROM analysis.hypothesis_revisions r
              JOIN analysis.hypotheses h ON h.id = r.hypothesis_id
              WHERE r.id = p_revision_id;
          ELSIF p_entity_type = 'CLAIM' THEN
            RETURN QUERY
              SELECT c.claim_key, NULL::uuid, c.id, c.created_by,
                     c.content_digest::text,
                     (c.revision_no = (
                       SELECT max(x.revision_no)
                       FROM assessment.claims x
                       WHERE x.claim_key = c.claim_key))
              FROM assessment.claims c
              WHERE c.id = p_revision_id;
          END IF;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION memory.record_ref(p_record_id uuid)
        RETURNS TABLE (
          customer_id uuid,
          revision_id uuid,
          content_digest text,
          scope_key text,
          entity_type text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = memory, pg_catalog
        AS $$
          SELECT r.customer_id, r.revision_id, r.content_digest::text,
                 r.scope_key, r.entity_type::text
          FROM memory.records r
          WHERE r.id = p_record_id
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION memory.decision_exists(
          p_entity_type text, p_entity_id uuid, p_revision_id uuid,
          p_epistemic_class text
        )
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = memory, pg_catalog
        AS $$
          SELECT EXISTS (
            SELECT 1 FROM memory.records r
            WHERE r.entity_type = p_entity_type
              AND r.entity_id = p_entity_id
              AND r.revision_id = p_revision_id
              AND r.epistemic_class = p_epistemic_class
              AND r.status = 'ACCEPTED'
          )
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION memory.authorized_history(
          p_scope_key text, p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          scope_key text,
          entity_type text,
          entity_id uuid,
          revision_id uuid,
          content_digest text,
          epistemic_class text,
          status text,
          statement text,
          uncertainty text,
          rationale text,
          source_refs jsonb,
          links jsonb,
          occurred_at timestamptz,
          retention_until timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = memory, pg_catalog
        AS $$
          SELECT r.id, r.customer_id, r.scope_key, r.entity_type::text,
                 r.entity_id, r.revision_id, r.content_digest::text,
                 r.epistemic_class::text, r.status::text, r.statement,
                 r.uncertainty, r.rationale, r.source_refs,
                 coalesce(l.links, '[]'::jsonb), r.occurred_at,
                 r.retention_until
          FROM memory.records r
          LEFT JOIN LATERAL (
            SELECT jsonb_agg(
                     jsonb_build_object(
                       'type', rel.link_type,
                       'toId', rel.to_record_id,
                       'toRevisionId', target.revision_id,
                       'toDigest', target.content_digest
                     )
                     ORDER BY rel.link_type, rel.to_record_id
                   ) AS links
            FROM memory.relationships rel
            JOIN memory.records target ON target.id = rel.to_record_id
            WHERE rel.from_record_id = r.id
          ) l ON true
          WHERE r.scope_key = p_scope_key
            AND (r.customer_id IS NULL OR r.customer_id = ANY (p_customer_ids))
          ORDER BY r.occurred_at, r.id
        $$
        """
    )
    for function in (REVISION_FACT, RECORD_REF, DECISION_EXISTS, HISTORY):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def _triggers() -> None:
    """Reject an unknown/fake revision and a cross-tenant link before the FK."""
    op.execute(
        f"""
        CREATE FUNCTION {ASSERT_RECORD}
        RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = memory, pg_catalog
        AS $$
        DECLARE
          fact record;
          ref jsonb;
          ref_fact record;
        BEGIN
          SELECT * INTO fact
          FROM memory.revision_fact(NEW.entity_type, NEW.revision_id);
          IF NOT FOUND THEN
            RAISE EXCEPTION 'memory entity revision % is unknown', NEW.revision_id
              USING ERRCODE = '23503';
          END IF;
          IF fact.entity_id <> NEW.entity_id
             OR fact.customer_id IS DISTINCT FROM NEW.customer_id THEN
            RAISE EXCEPTION 'memory record does not match the entity tenant'
              USING ERRCODE = '42501';
          END IF;
          FOR ref IN SELECT value FROM jsonb_array_elements(NEW.source_refs)
          LOOP
            SELECT * INTO ref_fact
            FROM memory.revision_fact(
              ref->>'entity', (ref->>'revisionId')::uuid);
            IF NOT FOUND THEN
              RAISE EXCEPTION 'memory source revision is unknown'
                USING ERRCODE = '23503';
            END IF;
            IF ref_fact.content_digest <> (ref->>'digest') THEN
              RAISE EXCEPTION 'memory source digest does not match the revision'
                USING ERRCODE = '23514';
            END IF;
            IF ref_fact.customer_id IS NOT NULL
               AND ref_fact.customer_id::text
                   IS DISTINCT FROM NEW.customer_id::text THEN
              RAISE EXCEPTION 'memory source ref crosses the tenant'
                USING ERRCODE = '42501';
            END IF;
          END LOOP;
          RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {ASSERT_RELATIONSHIP}
        RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = memory, pg_catalog
        AS $$
        DECLARE
          source record;
          target record;
        BEGIN
          SELECT * INTO source FROM memory.records
          WHERE id = NEW.from_record_id;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'memory link source is unknown'
              USING ERRCODE = '23503';
          END IF;
          SELECT * INTO target FROM memory.records
          WHERE id = NEW.to_record_id;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'memory link target is unknown'
              USING ERRCODE = '23503';
          END IF;
          IF source.customer_id::text IS DISTINCT FROM NEW.customer_id::text
             OR target.customer_id::text IS DISTINCT FROM NEW.customer_id::text THEN
            RAISE EXCEPTION 'memory link crosses the tenant'
              USING ERRCODE = '42501';
          END IF;
          IF source.scope_key <> target.scope_key THEN
            RAISE EXCEPTION 'memory link crosses the scope'
              USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_memory_records_entity BEFORE INSERT ON {RECORDS} "
        f"FOR EACH ROW EXECUTE FUNCTION {ASSERT_RECORD}"
    )
    op.execute(
        "CREATE TRIGGER trg_memory_relationships_entity "
        f"BEFORE INSERT ON {RELATIONSHIPS} "
        f"FOR EACH ROW EXECUTE FUNCTION {ASSERT_RELATIONSHIP}"
    )


def upgrade() -> None:
    op.execute("CREATE SCHEMA memory")
    op.execute("GRANT USAGE ON SCHEMA memory TO cyberjab_app")

    op.create_table(
        "records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        # NULL is an explicitly shared record; a private record is never NULL.
        sa.Column("customer_id", postgresql.UUID(as_uuid=True)),
        sa.Column("entity_type", sa.String(20), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_refs", postgresql.JSONB, nullable=False),
        sa.Column("epistemic_class", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("scope_key", sa.String(120), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("statement", sa.Text, nullable=False),
        sa.Column("uncertainty", sa.String(10), nullable=False),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "retention_until",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now() + interval '5 years'"),
        ),
        sa.CheckConstraint(
            f"entity_type IN ({_in_list(ENTITY_TYPES)})",
            name="ck_memory_records_entity_type",
        ),
        sa.CheckConstraint(
            f"epistemic_class IN ({_in_list(EPISTEMIC_CLASSES)})",
            name="ck_memory_records_epistemic_class",
        ),
        sa.CheckConstraint(
            f"status IN ({_in_list(STATUSES)})",
            name="ck_memory_records_status",
        ),
        sa.CheckConstraint(
            "uncertainty IN ('LOW','MODERATE','HIGH')",
            name="ck_memory_records_uncertainty",
        ),
        sa.CheckConstraint(
            "char_length(scope_key) BETWEEN 1 AND 120",
            name="ck_memory_records_scope",
        ),
        sa.CheckConstraint(
            "char_length(statement) BETWEEN 1 AND 4000",
            name="ck_memory_records_statement",
        ),
        sa.CheckConstraint(
            "char_length(rationale) BETWEEN 1 AND 4000",
            name="ck_memory_records_rationale",
        ),
        sa.CheckConstraint(
            "char_length(content_digest) = 64",
            name="ck_memory_records_digest",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(source_refs) = 'array' "
            "AND jsonb_array_length(source_refs) > 0",
            name="ck_memory_records_source_refs",
        ),
        # A hypothesis revision is private; a shared claim has no customer.
        sa.CheckConstraint(
            "(entity_type = 'HYPOTHESIS' AND customer_id IS NOT NULL) "
            "OR (entity_type = 'CLAIM' AND customer_id IS NULL)",
            name="ck_memory_records_shared_claim",
        ),
        sa.UniqueConstraint("customer_id", "id", name="uq_memory_records_customer_id"),
        schema="memory",
    )

    op.create_table(
        "relationships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "from_record_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "to_record_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("link_type", sa.String(20), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identity.users.id", name="fk_memory_links_creator"),
            nullable=False,
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"link_type IN ({_in_list(LINK_TYPES)})",
            name="ck_memory_links_type",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "from_record_id"],
            [f"{RECORDS}.customer_id", f"{RECORDS}.id"],
            name="fk_memory_links_from_customer",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "to_record_id"],
            [f"{RECORDS}.customer_id", f"{RECORDS}.id"],
            name="fk_memory_links_to_customer",
        ),
        schema="memory",
    )

    op.execute(
        "CREATE UNIQUE INDEX uq_memory_records_decision "
        f"ON {RECORDS} (customer_id, entity_type, entity_id, revision_id, "
        "epistemic_class) NULLS NOT DISTINCT WHERE status = 'ACCEPTED'"
    )
    op.execute(
        "CREATE INDEX ix_memory_records_scope "
        f"ON {RECORDS} (scope_key, occurred_at, id)"
    )
    op.execute(
        "CREATE INDEX ix_memory_records_customer "
        f"ON {RECORDS} (customer_id, occurred_at)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_memory_links_pair "
        f"ON {RELATIONSHIPS} (customer_id, from_record_id, to_record_id, "
        "link_type) NULLS NOT DISTINCT"
    )
    op.execute(
        "CREATE INDEX ix_memory_links_from "
        f"ON {RELATIONSHIPS} (from_record_id)"
    )

    for table in (RECORDS, RELATIONSHIPS):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_insert ON {table} "
            "FOR INSERT TO cyberjab_app WITH CHECK ("
            "  customer_id IS NULL"
            "  OR customer_id = ANY (app.current_customer_ids())"
            ")"
        )
        _immutable(table)

    # INSERT only: history and link targets are read through the definer.
    for table in (RECORDS, RELATIONSHIPS):
        op.execute(f"REVOKE ALL ON {table} FROM cyberjab_app")
        op.execute(f"GRANT INSERT ON {table} TO cyberjab_app")

    _functions()
    _triggers()


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. A waived downgrade discards accepted memory, so the owner must set
    # the GUC explicitly and re-run human review after forward recovery.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m5_memory_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM memory.records)
               OR EXISTS (SELECT 1 FROM memory.relationships)
             ) THEN
            RAISE EXCEPTION
              '0033 downgrade drops relational memory history; set '
              'app.allow_m5_memory_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    op.execute("DROP TRIGGER IF EXISTS trg_memory_relationships_entity "
               f"ON {RELATIONSHIPS}")
    op.execute(f"DROP TRIGGER IF EXISTS trg_memory_records_entity ON {RECORDS}")
    op.execute(f"DROP FUNCTION IF EXISTS {ASSERT_RELATIONSHIP}")
    op.execute(f"DROP FUNCTION IF EXISTS {ASSERT_RECORD}")
    op.execute(f"DROP FUNCTION IF EXISTS {HISTORY}")
    op.execute(f"DROP FUNCTION IF EXISTS {DECISION_EXISTS}")
    op.execute(f"DROP FUNCTION IF EXISTS {RECORD_REF}")
    op.execute(f"DROP FUNCTION IF EXISTS {REVISION_FACT}")
    op.execute(f"DROP TABLE IF EXISTS {RELATIONSHIPS}")
    op.execute(f"DROP TABLE IF EXISTS {RECORDS}")
    op.execute("DROP SCHEMA IF EXISTS memory")
