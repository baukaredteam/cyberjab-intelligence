"""Database engine, session factories and runtime role checks.

The runtime connects as the unprivileged application role; migrations use a
separate migrator DSN. No connection is opened at import time.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

_ALLOWED_URL_PREFIX = "postgresql+psycopg://"


def create_db_engine(database_url: str) -> Engine:
    """Create an engine for a PostgreSQL runtime DSN."""
    if not database_url.startswith(_ALLOWED_URL_PREFIX):
        raise ValueError(f"DATABASE_URL must start with {_ALLOWED_URL_PREFIX!r}")
    return create_engine(database_url, pool_pre_ping=True, pool_size=5, max_overflow=5)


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
                "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).one()
        owned = connection.execute(
            text(
                "SELECT count(*) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname IN ('identity','customers','intelligence','relevance',"
                "'analysis','review','products','governance') "
                "AND pg_get_userbyid(c.relowner) = current_user"
            )
        ).scalar_one()
    if any(row):
        raise RuntimeError(
            "The runtime role must not be superuser, bypass RLS, create DBs or roles"
        )
    if owned:
        raise RuntimeError("The runtime role must not own application tables")


def database_is_reachable(engine: Engine) -> bool:
    """Return True when a trivial query succeeds."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
