"""Server-side authorization helpers. Deny by default, never hint at existence."""

from __future__ import annotations

import uuid

from app.core.auth import Identity
from app.core.errors import AppError


class NotFoundNoDataError(AppError):
    status_code = 404
    code = "NOT_FOUND"
    message = "Not found"


def require_customer_access(identity: Identity, customer_id: uuid.UUID) -> None:
    """Return 404-equivalent when the customer is out of the caller's scope."""
    if customer_id not in identity.customer_ids:
        raise NotFoundNoDataError("Customer access denied")


def require_role(identity: Identity, *roles: str) -> None:
    if not set(roles) & set(identity.roles):
        raise AppError("Role check failed")
