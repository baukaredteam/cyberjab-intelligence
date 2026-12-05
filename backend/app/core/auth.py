"""Dev-only identity adapter; OIDC arrives later. Fail-closed by configuration."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.core.errors import AppError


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
