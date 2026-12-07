"""Operator dependencies: one explicit transaction per phase, OPERATOR role."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import Settings
from app.core.errors import ForbiddenError, ServiceUnavailableError
from app.integrations.intelligence_port.port import PrivateIntelligencePort
from app.modules.identity.scope import resolve_identity

OPERATOR_ROLE = "OPERATOR"


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session(request: Request) -> Iterator[Session]:
    """Yield an idle session; the intake service owns each transaction boundary."""
    factory = request.app.state.session_factory
    if factory is None:
        raise ServiceUnavailableError("DATABASE_URL is not configured")
    session: Session = factory()
    try:
        yield session
    finally:
        session.close()


def get_intelligence_port(request: Request) -> PrivateIntelligencePort:
    return cast(PrivateIntelligencePort, request.app.state.intelligence_port)


def get_identity(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Identity:
    """Resolve the dev identity, require OPERATOR, then end the scope transaction."""
    identity = resolve_identity(request, session, settings)
    if OPERATOR_ROLE not in identity.roles:
        raise ForbiddenError("The OPERATOR role is required")
    # Identity reads are done; TX1 must start with a clean, operator-scoped tx.
    session.commit()
    return identity


SessionDep = Annotated[Session, Depends(get_session)]
IdentityDep = Annotated[Identity, Depends(get_identity)]
PortDep = Annotated[PrivateIntelligencePort, Depends(get_intelligence_port)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
