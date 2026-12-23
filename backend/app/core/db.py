"""Database engine, session factories and runtime role checks.

The runtime connects as the unprivileged application role; migrations use a
separate migrator DSN. No connection is opened at import time.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, bindparam, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool

_ALLOWED_URL_PREFIX = "postgresql+psycopg://"

# Every schema created by the application migrations (19 at head 0045). The
# runtime role must not own any object in any of them.
APPLICATION_SCHEMAS: tuple[str, ...] = (
    "app",
    "identity",
    "customers",
    "intelligence",
    "relevance",
    "analysis",
    "assessment",
    "review",
    "products",
    "search",
    "memory",
    "m6",
    "intel",
    "onboarding",
    "agents",
    "hunting",
    "governance",
    "operations",
    "harness",
)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def create_db_engine(database_url: str) -> Engine:
    """Create an engine for a PostgreSQL runtime DSN."""
    if not database_url.startswith(_ALLOWED_URL_PREFIX):
        raise ValueError(f"DATABASE_URL must start with {_ALLOWED_URL_PREFIX!r}")
    return create_engine(database_url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def create_null_pool_engine(database_url: str) -> Engine:
    """Short-lived engine for denial audit writes.

    It must never compete with the request pool: a denied request already holds
    one pooled connection when it records the denial.
    """
    if not database_url.startswith(_ALLOWED_URL_PREFIX):
        raise ValueError(f"DATABASE_URL must start with {_ALLOWED_URL_PREFIX!r}")
    return create_engine(database_url, poolclass=NullPool)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to an engine."""
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Yield a session and always close it."""
    session = factory()
    try:
        yield session
    finally:
        session.close()


def assert_unprivileged_runtime_role(engine: Engine) -> None:
    """Refuse to start if the runtime role can bypass isolation or own the DB."""
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT session_user, current_user, r.rolsuper, r.rolbypassrls, "
                "r.rolcreatedb, r.rolcreaterole "
                "FROM pg_roles r WHERE r.rolname = current_user"
            )
        ).one()
        owned = connection.execute(
            text(
                "SELECT count(*) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname IN :schemas "
                "AND pg_get_userbyid(c.relowner) = current_user"
            ).bindparams(bindparam("schemas", expanding=True)),
            {"schemas": list(APPLICATION_SCHEMAS)},
        ).scalar_one()
    session_user, current_user, *flags = row
    if session_user != current_user:
        raise RuntimeError("The runtime must not use SET ROLE to change identity")
    if any(flags):
        raise RuntimeError(
            "The runtime role must not be superuser, bypass RLS, create DBs or roles"
        )
    if owned:
        raise RuntimeError("The runtime role must not own application tables")


def database_is_reachable(engine: Engine) -> bool:
    """Return True when a trivial query succeeds; failures are logged, not hidden."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        logging.getLogger(__name__).warning("Database readiness probe failed", exc_info=True)
        return False
