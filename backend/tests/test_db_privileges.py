"""Database privilege and isolation checks against the real PostgreSQL.

These run only when TEST_DATABASE_URL (runtime role) and
TEST_DATABASE_URL_MIGRATOR (migration role) are set, as in CI and on the
provisioned development host. They never touch customer data.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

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
)
ALL_SCHEMAS = (*PRIVATE_SCHEMAS, "app")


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
