"""Database engine and session factories.

The runtime connects as the unprivileged application role; migrations use a
separate migrator DSN. No connection is opened at import time.
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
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


def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Yield a session and always close it."""
    session = factory()
    try:
        yield session
    finally:
        session.close()
