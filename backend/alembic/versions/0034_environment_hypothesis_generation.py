"""Environment declarations and hypothesis-generation storage (M6-R4-A).

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-09

`m6.environment_declarations` stores one immutable, server-scoped revision of a
bounded ADEF environment declaration. `m6.technique_requirements` is a shared
synthetic catalog (technique -> required sources/fields) read by the
deterministic environment check. `m6.hypothesis_proposals` and
`m6.generation_runs` are append-only outputs of the generator; a proposal is
created only as `PROPOSED`, so human ACCEPT/REJECT can never be written back to
it (the decision belongs to an append-only audit trail, never to this row).

The runtime role may only INSERT on the three customer-scoped tables; every read
goes through a SECURITY DEFINER projection with a fixed `search_path`. Each
customer-scoped projection intersects the caller-supplied ids with the
server-set `app.current_customer_ids()`, so a forged argument can never widen
the tenant scope past the session the request authenticated:

* `m6.authorized_declarations(scope_key, customer_ids)` returns a row only when
  its customer is in both the argument and `app.current_customer_ids()`, and
  the scope key matches.
* `m6.authorized_requirements()` returns the shared synthetic requirement rows.
* `m6.authorized_proposals(customer_ids)` and
  `m6.authorized_generation_runs(customer_ids)` return the append-only outputs
  for the intersection of the argument and `app.current_customer_ids()`.

Every table is ENABLE+FORCE RLS and `app.forbid_mutation()` blocks UPDATE/DELETE
for every role. Composite foreign keys bind a proposal/run to a declaration of
the same customer, so a cross-tenant reference is refused by the database.

The downgrade guard runs before any DDL: it requires
`app.allow_m6_r4_drop=true` while any M6-R4 row exists. A waived downgrade drops
only M6-R4 objects and never touches a table from 0001-0033. Forward recovery is
a repeated `upgrade head`, which recreates empty tables; an existing revision is
not duplicated.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

DECLARATIONS = "m6.environment_declarations"
REQUIREMENTS = "m6.technique_requirements"
PROPOSALS = "m6.hypothesis_proposals"
RUNS = "m6.generation_runs"
TABLES = (DECLARATIONS, REQUIREMENTS, PROPOSALS, RUNS)
CUSTOMER_TABLES = (DECLARATIONS, PROPOSALS, RUNS)

DECLARATIONS_NAME = "m6.authorized_declarations"
REQUIREMENTS_NAME = "m6.authorized_requirements"
PROPOSALS_NAME = "m6.authorized_proposals"
RUNS_NAME = "m6.authorized_generation_runs"
AUTHORIZED_DECLARATIONS = f"{DECLARATIONS_NAME}(text, uuid[])"
AUTHORIZED_REQUIREMENTS = f"{REQUIREMENTS_NAME}()"
AUTHORIZED_PROPOSALS = f"{PROPOSALS_NAME}(uuid[])"
AUTHORIZED_RUNS = f"{RUNS_NAME}(uuid[])"

RUN_STATUSES = ("requested", "generated", "paused", "failed")


def _functions() -> None:
    """Definer projections: the runtime role never SELECTs an m6 table."""
    op.execute(
        f"""
        CREATE FUNCTION {DECLARATIONS_NAME}(
          p_scope_key text, p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          revision_no integer,
          declaration_digest text,
          scope_key text,
          source_names text[],
          field_names text[],
          provenance text,
          declaration jsonb,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = m6, pg_catalog
        AS $$
          SELECT d.id, d.customer_id, d.revision_no,
                 d.declaration_digest::text, d.scope_key, d.source_names,
                 d.field_names, d.provenance, d.declaration, d.created_at
          FROM m6.environment_declarations d
          WHERE d.scope_key = p_scope_key
            AND d.customer_id = ANY (p_customer_ids)
            AND d.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {REQUIREMENTS_NAME}()
        RETURNS TABLE (
          technique_id text,
          required_sources text[],
          required_fields text[]
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = m6, pg_catalog
        AS $$
          SELECT t.technique_id, t.required_sources, t.required_fields
          FROM m6.technique_requirements t
          ORDER BY t.technique_id
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {PROPOSALS_NAME}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          declaration_revision_id uuid,
          declaration_digest text,
          technique_id text,
          discriminator text,
          discriminator_digest text,
          title text,
          log_sources text[],
          rationale text,
          content_digest text,
          status text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = m6, pg_catalog
        AS $$
          SELECT p.id, p.customer_id, p.declaration_revision_id,
                 p.declaration_digest::text, p.technique_id, p.discriminator,
                 p.discriminator_digest::text, p.title, p.log_sources,
                 p.rationale, p.content_digest::text, p.status, p.created_at
          FROM m6.hypothesis_proposals p
          WHERE p.customer_id = ANY (p_customer_ids)
            AND p.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {RUNS_NAME}(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          declaration_revision_id uuid,
          declaration_digest text,
          technique_id text,
          discriminator_digest text,
          status text,
          reason text,
          proposal_ids uuid[],
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = m6, pg_catalog
        AS $$
          SELECT r.id, r.customer_id, r.declaration_revision_id,
                 r.declaration_digest::text, r.technique_id,
                 r.discriminator_digest::text, r.status, r.reason,
                 r.proposal_ids, r.created_at
          FROM m6.generation_runs r
          WHERE r.customer_id = ANY (p_customer_ids)
            AND r.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    for function in (
        AUTHORIZED_DECLARATIONS,
        AUTHORIZED_REQUIREMENTS,
        AUTHORIZED_PROPOSALS,
        AUTHORIZED_RUNS,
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
    op.execute("CREATE SCHEMA m6")
    op.execute("GRANT USAGE ON SCHEMA m6 TO cyberjab_app")

    op.create_table(
        "environment_declarations",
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
                "customers.organizations.id",
                name="fk_m6_declarations_customer",
            ),
            nullable=False,
        ),
        sa.Column("revision_no", sa.Integer, nullable=False),
        sa.Column("declaration_digest", sa.String(64), nullable=False),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column("source_names", postgresql.ARRAY(sa.Text), nullable=False),
        sa.Column("field_names", postgresql.ARRAY(sa.Text), nullable=False),
        sa.Column("provenance", sa.String(20), nullable=False),
        sa.Column("declaration", postgresql.JSONB, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "revision_no >= 1", name="ck_m6_declarations_revision"
        ),
        sa.CheckConstraint(
            "char_length(declaration_digest) = 64",
            name="ck_m6_declarations_digest",
        ),
        sa.CheckConstraint(
            "char_length(scope_key) BETWEEN 1 AND 160",
            name="ck_m6_declarations_scope",
        ),
        sa.CheckConstraint(
            "provenance IN ('declared', 'corrected')",
            name="ck_m6_declarations_provenance",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(declaration) = 'object'",
            name="ck_m6_declarations_body",
        ),
        sa.UniqueConstraint(
            "customer_id", "revision_no", name="uq_m6_declarations_revision"
        ),
        sa.UniqueConstraint(
            "customer_id",
            "declaration_digest",
            "revision_no",
            name="uq_m6_declarations_digest",
        ),
        sa.UniqueConstraint(
            "customer_id", "id", name="uq_m6_declarations_customer_id"
        ),
        schema="m6",
    )

    op.create_table(
        "technique_requirements",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("technique_id", sa.String(64), nullable=False),
        sa.Column("required_sources", postgresql.ARRAY(sa.Text), nullable=False),
        sa.Column("required_fields", postgresql.ARRAY(sa.Text), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "char_length(technique_id) BETWEEN 1 AND 64",
            name="ck_m6_requirements_technique",
        ),
        sa.UniqueConstraint(
            "technique_id", name="uq_m6_requirements_technique"
        ),
        schema="m6",
    )

    op.create_table(
        "hypothesis_proposals",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "declaration_revision_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("declaration_digest", sa.String(64), nullable=False),
        sa.Column("technique_id", sa.String(64), nullable=False),
        sa.Column("discriminator", sa.Text, nullable=False),
        sa.Column("discriminator_digest", sa.String(64), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("log_sources", postgresql.ARRAY(sa.Text), nullable=False),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "char_length(technique_id) BETWEEN 1 AND 64",
            name="ck_m6_proposals_technique",
        ),
        sa.CheckConstraint(
            "char_length(discriminator) BETWEEN 1 AND 2000",
            name="ck_m6_proposals_discriminator",
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 300", name="ck_m6_proposals_title"
        ),
        sa.CheckConstraint(
            "char_length(rationale) BETWEEN 1 AND 4000",
            name="ck_m6_proposals_rationale",
        ),
        sa.CheckConstraint(
            "char_length(declaration_digest) = 64 "
            "AND char_length(discriminator_digest) = 64 "
            "AND char_length(content_digest) = 64",
            name="ck_m6_proposals_digest",
        ),
        sa.CheckConstraint(
            "cardinality(log_sources) >= 1 "
            "AND array_position(log_sources, NULL) IS NULL",
            name="ck_m6_proposals_sources",
        ),
        # The only status a generator can write; a human decision is derived
        # from the append-only audit, never written back to this row.
        sa.CheckConstraint("status = 'PROPOSED'", name="ck_m6_proposals_status"),
        sa.ForeignKeyConstraint(
            ["customer_id", "declaration_revision_id"],
            [f"{DECLARATIONS}.customer_id", f"{DECLARATIONS}.id"],
            name="fk_m6_proposals_declaration",
        ),
        sa.UniqueConstraint(
            "customer_id",
            "declaration_digest",
            "technique_id",
            "discriminator_digest",
            name="uq_m6_proposals_exact",
        ),
        schema="m6",
    )

    op.create_table(
        "generation_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "declaration_revision_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("declaration_digest", sa.String(64), nullable=False),
        sa.Column("technique_id", sa.String(64), nullable=False),
        sa.Column("discriminator_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column(
            "proposal_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"status IN ({', '.join(repr(value) for value in RUN_STATUSES)})",
            name="ck_m6_runs_status",
        ),
        sa.CheckConstraint(
            "char_length(reason) BETWEEN 1 AND 2000", name="ck_m6_runs_reason"
        ),
        sa.CheckConstraint(
            "char_length(technique_id) BETWEEN 1 AND 64",
            name="ck_m6_runs_technique",
        ),
        sa.CheckConstraint(
            "char_length(declaration_digest) = 64 "
            "AND char_length(discriminator_digest) = 64",
            name="ck_m6_runs_digest",
        ),
        sa.CheckConstraint(
            "cardinality(proposal_ids) <= 3", name="ck_m6_runs_cap"
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "declaration_revision_id"],
            [f"{DECLARATIONS}.customer_id", f"{DECLARATIONS}.id"],
            name="fk_m6_runs_declaration",
        ),
        schema="m6",
    )

    op.execute(
        "CREATE INDEX ix_m6_declarations_customer "
        f"ON {DECLARATIONS} (customer_id, revision_no DESC)"
    )
    op.execute(
        "CREATE INDEX ix_m6_proposals_customer "
        f"ON {PROPOSALS} (customer_id, created_at, id)"
    )
    op.execute(
        "CREATE INDEX ix_m6_runs_customer "
        f"ON {RUNS} (customer_id, created_at, id)"
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_migrator ON {table} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        _immutable(table)

    for table in CUSTOMER_TABLES:
        op.execute(
            f"CREATE POLICY {table.split('.')[-1]}_insert ON {table} "
            "FOR INSERT TO cyberjab_app WITH CHECK ("
            "  customer_id = ANY (app.current_customer_ids()))"
        )
        op.execute(f"REVOKE ALL ON {table} FROM cyberjab_app")
        op.execute(f"GRANT INSERT ON {table} TO cyberjab_app")

    # The shared technique catalog is seeded by the migrator and read only
    # through the definer; the runtime role gets no direct privilege.
    op.execute(f"REVOKE ALL ON {REQUIREMENTS} FROM cyberjab_app")

    _functions()


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. A waived downgrade discards declarations and proposals together,
    # so the owner must set the GUC explicitly.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m6_r4_drop', true), '')
             <> 'true'
             AND (
               EXISTS (SELECT 1 FROM m6.environment_declarations)
               OR EXISTS (SELECT 1 FROM m6.technique_requirements)
               OR EXISTS (SELECT 1 FROM m6.hypothesis_proposals)
               OR EXISTS (SELECT 1 FROM m6.generation_runs)
             ) THEN
            RAISE EXCEPTION
              '0034 downgrade drops environment declarations; set '
              'app.allow_m6_r4_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    for table in TABLES:
        op.execute(
            f"DROP TRIGGER IF EXISTS trg_{table.replace('.', '_')}_immutable "
            f"ON {table}"
        )
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_RUNS}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_PROPOSALS}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_REQUIREMENTS}")
    op.execute(f"DROP FUNCTION IF EXISTS {AUTHORIZED_DECLARATIONS}")
    op.execute(f"DROP TABLE IF EXISTS {RUNS}")
    op.execute(f"DROP TABLE IF EXISTS {PROPOSALS}")
    op.execute(f"DROP TABLE IF EXISTS {REQUIREMENTS}")
    op.execute(f"DROP TABLE IF EXISTS {DECLARATIONS}")
    op.execute("DROP SCHEMA IF EXISTS m6")
