"""Alembic environment: migrations run as the migrator role, never the app role."""

from __future__ import annotations

import os
from logging.config import fileConfig

from sqlalchemy import create_engine, text

from alembic import context

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

EXPECTED_MIGRATION_ROLE = "cyberjab_migrator"


def database_url() -> str:
    url = os.environ.get("DATABASE_URL_MIGRATOR")
    if not url:
        raise RuntimeError("DATABASE_URL_MIGRATOR is required to run migrations")
    return url


def assert_migration_role(connection: object) -> None:
    """Refuse to migrate as a superuser or the runtime role."""
    from sqlalchemy.engine import Connection

    assert isinstance(connection, Connection)
    row = connection.execute(
        text(
            "SELECT session_user, r.rolsuper, r.rolbypassrls "
            "FROM pg_roles r WHERE r.rolname = session_user"
        )
    ).one()
    user, is_superuser, bypass_rls = row
    if user != EXPECTED_MIGRATION_ROLE:
        raise RuntimeError(
            f"Migrations must run as {EXPECTED_MIGRATION_ROLE}, not {user}"
        )
    if is_superuser or bypass_rls:
        raise RuntimeError("The migration role must not be superuser or bypass RLS")


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url())
    try:
        # Check the role on a short-lived connection so that the migration
        # connection starts without an implicit transaction (Alembic commits
        # its own transaction only when it owns it).
        with engine.connect() as check:
            assert_migration_role(check)
            check.rollback()
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=None)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
