"""Scoped full-text search over authorized revisions (M5-C).

Revision ID: 0032
Revises: 0029
Create Date: 2026-12-08

Chain note: M5-C is developed in its own worktree from `main` at 0029. M5-A and
M5-B add 0030/0031 and M5-E re-chains this revision to 0031 at the join; the
only thing that changes is `down_revision`, not the DDL below.

`search.search_documents` is a derived index over revision text. Each row is
bound to one `customer_id`, one exact `entity_id`/`revision_id` and a
`content_digest`, so a hit can never be a paraphrased or optimistic copy of the
text (INV-M5-04). `search_vector` is a stored generated tsvector with the fixed
`simple` configuration: it lowercases and tokenises Cyrillic and identifier
strings without a language-specific stemmer, so the result does not depend on
the database default. A GIN index serves the match; title terms are weighted A
and body terms B.

The runtime role may only append: it receives INSERT on the two tables and never
SELECT, UPDATE or DELETE. Reads go through SECURITY DEFINER projections with a
fixed `search_path`:

* `search.authorized_search(query, customer_ids)` matches the query and returns
  candidates whose `customer_id` is inside the caller's server-derived ids.
* `search.authorized_hit_ids(hit_ids, customer_ids)` re-checks the exact rows
  after the service has resolved them, so a revocation committed between the
  two statements removes the hit instead of leaking it.

Revocation is append-only in `search.revocations` and is scoped to one exact
revision. The projections exclude any indexed document with a matching
revocation row, in the same transaction that observes the insert. No embedding
or vector column exists (INV-M5-14).

The downgrade guard runs before any DDL and refuses while either table holds a
row unless the owner sets `app.allow_m5_fts_drop=true`. Forward recovery is a
repeated `upgrade head`, which recreates an empty index; rows are rebuilt from
authorized head revisions, and a revoked revision is not restored by a rebuild.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

DOCUMENTS = "search.search_documents"
REVOCATIONS = "search.revocations"
SEARCH_NAME = "search.authorized_search"
HITS_NAME = "search.authorized_hit_ids"
SEARCH_FN = f"{SEARCH_NAME}(text, uuid[])"
HITS_FN = f"{HITS_NAME}(uuid[], uuid[])"
ENTITY_TYPES = ("REPORT", "CLAIM", "PRODUCT", "MEMORY_RECORD")
_ENTITY_SQL = ", ".join(f"'{value}'" for value in ENTITY_TYPES)
TEXT_CONFIG = "simple"
VECTOR_EXPRESSION = (
    f"setweight(to_tsvector('{TEXT_CONFIG}'::regconfig, coalesce(title, '')), 'A') || "
    f"setweight(to_tsvector('{TEXT_CONFIG}'::regconfig, coalesce(body, '')), 'B')"
)


def _search_functions() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {SEARCH_NAME}(p_query text, p_customer_ids uuid[])
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          entity_type text,
          entity_id uuid,
          revision_id uuid,
          content_digest text,
          title text,
          snippet text,
          source_refs text,
          rank_position bigint
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = search, pg_catalog
        AS $$
          WITH matches AS (
            SELECT d.id,
                   d.customer_id,
                   d.entity_type::text AS entity_type,
                   d.entity_id,
                   d.revision_id,
                   d.content_digest::text AS content_digest,
                   d.title,
                   left(
                     regexp_replace(d.body, '[[:space:]]+', ' ', 'g'),
                     280
                   ) AS snippet,
                   d.source_refs::text AS source_refs,
                   ts_rank_cd(d.search_vector, q.tsq) AS rank
            FROM search.search_documents d
            CROSS JOIN (
              SELECT websearch_to_tsquery('simple', p_query) AS tsq
            ) q
            WHERE d.customer_id = ANY (p_customer_ids)
              AND d.search_vector @@ q.tsq
              AND NOT EXISTS (
                SELECT 1
                FROM search.revocations r
                WHERE r.customer_id = d.customer_id
                  AND r.entity_type = d.entity_type
                  AND r.revision_id = d.revision_id
              )
          )
          SELECT m.id, m.customer_id, m.entity_type, m.entity_id,
                 m.revision_id, m.content_digest, m.title, m.snippet,
                 m.source_refs,
                 row_number() OVER (
                   ORDER BY m.rank DESC, m.entity_type, m.entity_id,
                            m.revision_id
                 ) AS rank_position
          FROM matches m
          ORDER BY rank_position
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {HITS_NAME}(p_hit_ids uuid[], p_customer_ids uuid[])
        RETURNS TABLE (id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = search, pg_catalog
        AS $$
          SELECT d.id
          FROM search.search_documents d
          WHERE d.id = ANY (p_hit_ids)
            AND d.customer_id = ANY (p_customer_ids)
            AND NOT EXISTS (
              SELECT 1
              FROM search.revocations r
              WHERE r.customer_id = d.customer_id
                AND r.entity_type = d.entity_type
                AND r.revision_id = d.revision_id
            )
        $$
        """
    )
    for function in (SEARCH_FN, HITS_FN):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def upgrade() -> None:
    op.execute("CREATE SCHEMA search")
    op.execute("GRANT USAGE ON SCHEMA search TO cyberjab_app")
    # A schema-scoped REVOKE is a no-op for future functions in PostgreSQL; the
    # global default-privilege form is the defense-in-depth baseline used by
    # 0027, and the explicit grants below add back only the runtime entry points.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator "
        "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
    )

    op.create_table(
        "search_documents",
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
                name="fk_search_documents_customer",
            ),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(20), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column(
            "source_refs",
            postgresql.JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "indexed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR,
            sa.Computed(VECTOR_EXPRESSION, persisted=True),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"entity_type IN ({_ENTITY_SQL})",
            name="ck_search_documents_entity_type",
        ),
        sa.CheckConstraint(
            "char_length(content_digest) = 64",
            name="ck_search_documents_digest_length",
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 400",
            name="ck_search_documents_title_length",
        ),
        sa.CheckConstraint(
            "char_length(body) BETWEEN 1 AND 20000",
            name="ck_search_documents_body_length",
        ),
        sa.UniqueConstraint(
            "customer_id",
            "entity_type",
            "entity_id",
            "revision_id",
            name="uq_search_documents_revision",
        ),
        schema="search",
    )

    op.create_table(
        "revocations",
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
                name="fk_search_revocations_customer",
            ),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(20), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "revoked_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"entity_type IN ({_ENTITY_SQL})",
            name="ck_search_revocations_entity_type",
        ),
        sa.UniqueConstraint(
            "customer_id",
            "entity_type",
            "entity_id",
            "revision_id",
            name="uq_search_revocations_revision",
        ),
        schema="search",
    )

    op.execute(
        "CREATE INDEX ix_search_documents_vector "
        "ON search.search_documents USING gin (search_vector)"
    )
    op.execute(
        "CREATE INDEX ix_search_documents_scope "
        "ON search.search_documents (customer_id, entity_type, entity_id)"
    )
    op.execute(
        "CREATE INDEX ix_search_revocations_scope "
        "ON search.revocations (customer_id, entity_type, revision_id)"
    )

    for table in ("search_documents", "revocations"):
        qualified = f"search.{table}"
        op.execute(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_migrator ON {qualified} "
            "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY {table}_append ON {qualified} "
            "FOR INSERT TO cyberjab_app "
            "WITH CHECK (customer_id = ANY (app.current_customer_ids()))"
        )
        op.execute(f"REVOKE ALL ON {qualified} FROM cyberjab_app")
        op.execute(f"GRANT INSERT ON {qualified} TO cyberjab_app")

    _search_functions()


def downgrade() -> None:
    # The guard runs before any DDL; Alembic leaves the schema intact when it
    # raises. The index is derived data, but a waived downgrade would still
    # discard the authorization bindings, so the owner waiver is explicit.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(
               current_setting('app.allow_m5_fts_drop', true), ''
             ) <> 'true'
             AND (
               EXISTS (SELECT 1 FROM search.search_documents)
               OR EXISTS (SELECT 1 FROM search.revocations)
             ) THEN
            RAISE EXCEPTION
              '0032 downgrade drops the scoped search index; set '
              'app.allow_m5_fts_drop=true with an owner waiver';
          END IF;
        END
        $$
        """
    )

    op.execute(f"DROP FUNCTION IF EXISTS {HITS_FN}")
    op.execute(f"DROP FUNCTION IF EXISTS {SEARCH_FN}")
    op.execute(f"DROP TABLE IF EXISTS {REVOCATIONS}")
    op.execute(f"DROP TABLE IF EXISTS {DOCUMENTS}")
    # The global default privilege is not tied to the schema, so DROP SCHEMA
    # does not restore it. Without this a rollback would keep a hidden
    # restriction on every later migrator function in every schema.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator "
        "GRANT EXECUTE ON FUNCTIONS TO PUBLIC"
    )
    op.execute("DROP SCHEMA IF EXISTS search")
