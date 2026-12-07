"""Database privilege and isolation checks against the real PostgreSQL.

These run only when TEST_DATABASE_URL (runtime role) and
TEST_DATABASE_URL_MIGRATOR (migration role) are set, as in CI and on the
provisioned development host. They never touch customer data.
"""

from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL / TEST_DATABASE_URL_MIGRATOR are not set",
)

PRIVATE_SCHEMAS = (
    "identity",
    "customers",
    "intelligence",
    "relevance",
    "analysis",
    "review",
    "products",
    "governance",
    "operations",
)
ALL_SCHEMAS = (*PRIVATE_SCHEMAS, "app")

OPERATIONS_TABLES = (
    "operations.ingestion_jobs",
    "operations.adapter_calls",
    "operations.outbox_events",
)

COMMIT_HELPER_SQL = text(
    "SELECT operations.commit_report_revision("
    ":source_key, :title, :summary, CAST(:platforms AS text[]), :applicability, "
    "CAST(:sectors AS text[]), CAST(:geography AS text[]), :digest)"
)


def _delete_synthetic_report(migrator_engine: Engine, source_key: str) -> None:
    """Delete a pytest-created report despite the append-only triggers.

    Only the synthetic key is touched, and the immutable triggers are enabled
    again in their own transaction (PostgreSQL refuses to re-enable a trigger in
    a transaction that has pending trigger events).
    """
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions "
                "DISABLE TRIGGER trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.source_refs "
                "DISABLE TRIGGER trg_intelligence_source_refs_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.source_refs WHERE report_revision_id IN ("
                "SELECT rr.id FROM intelligence.report_revisions rr "
                "JOIN intelligence.reports r ON r.id = rr.report_id "
                "WHERE r.source_key = :key)"
            ),
            {"key": source_key},
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key = :key)"
            ),
            {"key": source_key},
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE source_key = :key"),
            {"key": source_key},
        )
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions "
                "ENABLE TRIGGER trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.source_refs "
                "ENABLE TRIGGER trg_intelligence_source_refs_immutable"
            )
        )


def _sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


def _commit_report_revision(
    engine: Engine, source_key: str, digest: str, title: str = "pytest 0023"
) -> str:
    """Call the commit helper as the runtime role with the operator GUC."""
    parameters = {
        "source_key": source_key,
        "title": title,
        "summary": "synthetic pytest 0023 revision",
        "platforms": ["0023-synthetic"],
        "applicability": "partial",
        "sectors": ["aviation"],
        "geography": ["Kazakhstan"],
        "digest": digest,
    }
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text("SET LOCAL app.operator = 'true'"))
            revision_id = connection.execute(
                COMMIT_HELPER_SQL, parameters
            ).scalar_one()
        except Exception:
            transaction.rollback()
            raise
        transaction.commit()
        return str(revision_id)


@pytest.fixture(scope="module")
def runtime_engine() -> Engine:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def migrator_engine() -> Engine:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


def test_runtime_role_is_unprivileged(runtime_engine: Engine) -> None:
    with runtime_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT current_user, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).one()
        owned = connection.execute(
            text(
                "SELECT count(*) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE pg_get_userbyid(c.relowner) = current_user"
            )
        ).scalar_one()
    user, is_superuser, bypass_rls, createdb, createrole = row
    assert user == "cyberjab_app"
    assert not is_superuser
    assert not bypass_rls
    assert not createdb
    assert not createrole
    assert owned == 0


def test_runtime_role_can_use_but_not_create_in_schemas(runtime_engine: Engine) -> None:
    with runtime_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT nspname, has_schema_privilege(current_user, nspname, 'USAGE'), "
                "has_schema_privilege(current_user, nspname, 'CREATE') "
                "FROM pg_namespace WHERE nspname = ANY(:schemas) ORDER BY nspname"
            ),
            {"schemas": list(ALL_SCHEMAS)},
        ).all()
    assert len(rows) == len(ALL_SCHEMAS)
    for name, usage, create in rows:
        assert usage, f"{name}: USAGE expected"
        assert not create, f"{name}: CREATE must be denied"


def test_runtime_role_cannot_write_alembic_version(runtime_engine: Engine) -> None:
    with runtime_engine.connect() as connection:
        exists = connection.execute(
            text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
        ).scalar_one()
        if not exists:
            pytest.skip("alembic_version does not exist in this database")
        can_select = connection.execute(
            text("SELECT has_table_privilege(current_user, 'public.alembic_version', 'SELECT')")
        ).scalar_one()
        can_update = connection.execute(
            text("SELECT has_table_privilege(current_user, 'public.alembic_version', 'UPDATE')")
        ).scalar_one()
    assert not can_select
    assert not can_update


def test_default_privileges_grant_no_write_to_runtime_role(migrator_engine: Engine) -> None:
    with migrator_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT nspname, defaclobjtype, defaclacl::text "
                "FROM pg_default_acl d JOIN pg_namespace n ON n.oid = d.defaclnamespace "
                "WHERE defaclobjtype = 'r' ORDER BY nspname"
            )
        ).all()
    for schema, _, acl in rows:
        for entry in acl.strip("{}").split(","):
            if "cyberjab_app=" not in entry:
                continue
            privileges = entry.split("=", 1)[1].split("/", 1)[0]
            assert "w" not in privileges, f"{schema}: app must not get UPDATE by default"
            assert "d" not in privileges, f"{schema}: app must not get DELETE by default"
            assert "a" not in privileges, f"{schema}: app must not get INSERT by default"


def test_every_private_table_has_forced_row_level_security(runtime_engine: Engine) -> None:
    # Workforce directory and shared intelligence are not customer-private.
    exceptions = {
        ("identity", "users"),
        ("identity", "roles"),
        ("identity", "user_roles"),
        ("intelligence", "reports"),
        ("intelligence", "report_revisions"),
        ("intelligence", "source_refs"),
    }
    with runtime_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT n.nspname, c.relname, c.relrowsecurity, c.relforcerowsecurity "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = ANY(:schemas) AND c.relkind = 'r' ORDER BY 1, 2"
            ),
            {"schemas": list(PRIVATE_SCHEMAS)},
        ).all()
    checked = 0
    for schema, table, enabled, forced in rows:
        if (schema, table) in exceptions:
            continue
        checked += 1
        assert enabled, f"{schema}.{table}: ROW LEVEL SECURITY must be enabled"
        assert forced, f"{schema}.{table}: ROW LEVEL SECURITY must be forced"
    assert checked >= 3, "expected at least organizations, customer_access and profile_revisions"


def test_operations_tables_require_the_operator_guc(
    runtime_engine: Engine, migrator_engine: Engine
) -> None:
    job_id = uuid4()
    parameters = {
        "id": job_id,
        "key": f"pytest-0023-{job_id}",
        "dedupe": "a" * 64,
    }
    try:
        with migrator_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO operations.ingestion_jobs "
                    "(id, idempotency_key, dedupe_key, status) "
                    "VALUES (:id, :key, :dedupe, 'QUEUED')"
                ),
                parameters,
            )

        with runtime_engine.connect() as connection:
            hidden = connection.execute(
                text(
                    "SELECT count(*) FROM operations.ingestion_jobs WHERE id = :id"
                ),
                {"id": job_id},
            ).scalar_one()
        assert hidden == 0, "RLS must hide the row without app.operator"

        with runtime_engine.connect() as connection:
            connection.begin()
            with pytest.raises(DBAPIError) as error:
                connection.execute(
                    text(
                        "INSERT INTO operations.ingestion_jobs "
                        "(id, idempotency_key, dedupe_key, status) "
                        "VALUES (:id, 'pytest-0023-denied', :dedupe, 'QUEUED')"
                    ),
                    {"id": uuid4(), "dedupe": "b" * 64},
                )
            connection.rollback()
        assert _sqlstate(error.value) == "42501"

        with runtime_engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET LOCAL app.operator = 'true'"))
                visible = connection.execute(
                    text(
                        "SELECT count(*) FROM operations.ingestion_jobs WHERE id = :id"
                    ),
                    {"id": job_id},
                ).scalar_one()
                connection.execute(
                    text(
                        "INSERT INTO operations.ingestion_jobs "
                        "(id, idempotency_key, dedupe_key, status) "
                        "VALUES (:id, 'pytest-0023-allowed', :dedupe, 'QUEUED')"
                    ),
                    {"id": uuid4(), "dedupe": "c" * 64},
                )
            finally:
                transaction.rollback()
        assert visible == 1, "app.operator must reveal the row inside its transaction"

        with runtime_engine.connect() as connection:
            delete_grants = {
                table: connection.execute(
                    text(
                        "SELECT has_table_privilege(current_user, :table, 'DELETE')"
                    ),
                    {"table": table},
                ).scalar_one()
                for table in OPERATIONS_TABLES
            }
        assert not any(delete_grants.values()), (
            f"the operations history must stay append-only: {delete_grants}"
        )
    finally:
        with migrator_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM operations.ingestion_jobs WHERE id = :id"),
                {"id": job_id},
            )


def test_operations_function_contracts(migrator_engine: Engine) -> None:
    with migrator_engine.connect() as connection:
        helper = connection.execute(
            text(
                "SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.provolatile, "
                "p.proconfig, "
                "has_function_privilege('cyberjab_app', p.oid, 'EXECUTE'), "
                "EXISTS (SELECT 1 FROM aclexplode("
                "coalesce(p.proacl, acldefault('f', p.proowner))) a "
                "WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE') "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'operations' "
                "AND p.proname = 'commit_report_revision'"
            )
        ).one()
        operator = connection.execute(
            text(
                "SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.provolatile, "
                "p.proconfig, "
                "has_function_privilege('cyberjab_app', p.oid, 'EXECUTE'), "
                "EXISTS (SELECT 1 FROM aclexplode("
                "coalesce(p.proacl, acldefault('f', p.proowner))) a "
                "WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE') "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'app' AND p.proname = 'operator'"
            )
        ).one()

    assert helper[0] is True, "commit_report_revision must be SECURITY DEFINER"
    assert helper[1] == "cyberjab_migrator"
    assert helper[2] == "v", "the writing helper must be VOLATILE, not STABLE"
    assert helper[3] is not None and "search_path=pg_catalog" in helper[3]
    assert helper[4] is True
    assert helper[5] is False, "PUBLIC must not keep EXECUTE on the helper"

    assert operator[0] is False
    assert operator[1] == "cyberjab_migrator"
    assert operator[2] == "s"
    assert operator[3] is not None and "search_path=pg_catalog" in operator[3]
    assert operator[4] is True
    assert operator[5] is False, "PUBLIC must not keep EXECUTE on app.operator()"


def test_commit_helper_is_idempotent_by_digest(
    runtime_engine: Engine, migrator_engine: Engine
) -> None:
    source_key = f"pytest-0023-idempotent-{uuid4()}"
    digest = hashlib.sha256(source_key.encode()).hexdigest()

    def revision_rows() -> tuple[list[tuple[int, str]], int]:
        with migrator_engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT rr.revision_no, rr.content_digest "
                    "FROM intelligence.report_revisions rr "
                    "JOIN intelligence.reports r ON r.id = rr.report_id "
                    "WHERE r.source_key = :key ORDER BY rr.revision_no"
                ),
                {"key": source_key},
            ).all()
            refs = connection.execute(
                text(
                    "SELECT count(*) FROM intelligence.source_refs s "
                    "JOIN intelligence.report_revisions rr "
                    "ON rr.id = s.report_revision_id "
                    "JOIN intelligence.reports r ON r.id = rr.report_id "
                    "WHERE r.source_key = :key"
                ),
                {"key": source_key},
            ).scalar_one()
        return [(int(row[0]), str(row[1])) for row in rows], int(refs)

    try:
        first = _commit_report_revision(runtime_engine, source_key, digest, "first")
        retry = _commit_report_revision(runtime_engine, source_key, digest, "retry")

        assert retry == first

        rows, refs = revision_rows()
        assert [revision_no for revision_no, _ in rows] == [1]
        assert refs == 1, "the retry must not duplicate source_refs"

        other_digest = hashlib.sha256(f"{source_key}-v2".encode()).hexdigest()
        second = _commit_report_revision(
            runtime_engine, source_key, other_digest, "v2"
        )
        assert second != first

        rows, refs = revision_rows()
        assert [revision_no for revision_no, _ in rows] == [1, 2]
        assert refs == 2
    finally:
        _delete_synthetic_report(migrator_engine, source_key)


def test_commit_helper_parallel_writers_share_one_revision(
    runtime_engine: Engine, migrator_engine: Engine
) -> None:
    source_key = f"pytest-0023-parallel-{uuid4()}"
    digest = hashlib.sha256(source_key.encode()).hexdigest()

    def call(_: int) -> str:
        return _commit_report_revision(runtime_engine, source_key, digest)

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            revisions = list(pool.map(call, range(8)))

        assert len(set(revisions)) == 1, (
            "parallel writers must return one revision id"
        )
        with migrator_engine.connect() as connection:
            count = connection.execute(
                text(
                    "SELECT count(*) FROM intelligence.report_revisions rr "
                    "JOIN intelligence.reports r ON r.id = rr.report_id "
                    "WHERE r.source_key = :key"
                ),
                {"key": source_key},
            ).scalar_one()
        assert count == 1, "the advisory lock must prevent a second revision_no"
    finally:
        _delete_synthetic_report(migrator_engine, source_key)
