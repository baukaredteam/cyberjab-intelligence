"""Identity resolution and customer scope, owned by the identity module."""

from __future__ import annotations

from fastapi import Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.auth import Identity, UnauthorizedError
from app.core.config import AppEnv, Settings
from app.modules.identity.models import CustomerAccess, Role, User, UserRole

DEV_IDENTITY_HEADER = "X-Dev-User"


def _set_scope(session: Session, key: str, value: str) -> None:
    session.execute(text("SELECT set_config(:key, :value, true)"), {"key": key, "value": value})


def apply_identity_scope(session: Session, identity: Identity) -> None:
    """Set the caller's RLS scope on a session that has no request of its own.

    Values come from the resolved identity, never from a path or a body, so a
    pool worker thread reads exactly what the caller is allowed to read.
    """
    _set_scope(session, "app.user_id", str(identity.user_id))
    _set_scope(
        session,
        "app.customer_ids",
        ",".join(str(customer_id) for customer_id in identity.customer_ids),
    )


def resolve_identity(request: Request, session: Session, settings: Settings) -> Identity:
    """Resolve the caller from the dev header (development only) or refuse.

    Scope is read from `identity.customer_access` under RLS, after
    `app.user_id` is set; `app.customer_ids` is then set for every later query.
    All settings are transaction-local.
    """
    if (
        not settings.enable_dev_identity
        or settings.app_env is not AppEnv.DEVELOPMENT
        or settings.auth_mode.value != "mock"
    ):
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
