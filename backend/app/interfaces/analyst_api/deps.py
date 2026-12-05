"""FastAPI dependencies: one transaction per request with a scoped identity."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.modules.identity.scope import resolve_identity


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session(request: Request) -> Iterator[Session]:
    """Open one transaction per request; scope settings are transaction-local."""
    factory = request.app.state.session_factory
    if factory is None:
        raise ServiceUnavailableError("DATABASE_URL is not configured")
    session: Session = factory()
    try:
        with session.begin():
            yield session
    finally:
        session.close()


def get_identity(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Identity:
    return resolve_identity(request, session, settings)


SessionDep = Annotated[Session, Depends(get_session)]
IdentityDep = Annotated[Identity, Depends(get_identity)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
