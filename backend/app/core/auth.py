"""Dev-only identity adapter; OIDC arrives later. Fail-closed by configuration."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.modules.identity.models import CustomerAccess, Role, User, UserRole

DEV_IDENTITY_HEADER = "X-Dev-User"


class UnauthorizedError(AppError):
    status_code = 401
    code = "UNAUTHORIZED"
    message = "Unauthorized"


@dataclass(frozen=True)
class Identity:
    """The authenticated workforce identity and its resolved scope."""

    user_id: uuid.UUID
    email: str
    display_name: str
    roles: tuple[str, ...]
    customer_ids: tuple[uuid.UUID, ...]


def _set_scope(session: Session, key: str, value: str) -> None:
    session.execute(text("SELECT set_config(:key, :value, true)"), {"key": key, "value": value})


def resolve_identity(request: Request, session: Session, settings: Settings) -> Identity:
    """Resolve the caller from the dev header (development only) or refuse.

    Scope is read from `identity.customer_access` under RLS, after
    `app.user_id` is set; `app.customer_ids` is then set for every later query.
    All settings are transaction-local.
    """
    if not settings.enable_dev_identity:
        raise UnauthorizedError("No authentication adapter is configured for this mode")

    email = request.headers.get(DEV_IDENTITY_HEADER)
    if not email:
        raise UnauthorizedError(f"Missing {DEV_IDENTITY_HEADER}")

    user = session.execute(
        select(User).where(func.lower(User.email) == email.strip().lower())
    ).scalar_one_or_none()
    if user is None:
        raise UnauthorizedError("Unknown identity")

    _set_scope(session, "app.user_id", str(user.id))
    customer_ids = tuple(
        session.execute(
            select(CustomerAccess.customer_id)
            .where(CustomerAccess.user_id == user.id)
            .order_by(CustomerAccess.customer_id)
        )
        .scalars()
        .all()
    )
    _set_scope(session, "app.customer_ids", ",".join(str(cid) for cid in customer_ids))

    roles = tuple(
        session.execute(
            select(Role.name)
            .join(UserRole, UserRole.role_name == Role.name)
            .where(UserRole.user_id == user.id)
            .order_by(Role.name)
        )
        .scalars()
        .all()
    )
    return Identity(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        roles=roles,
        customer_ids=customer_ids,
    )
