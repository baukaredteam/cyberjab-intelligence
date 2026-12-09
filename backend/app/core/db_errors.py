"""Map PostgreSQL integrity failures to the safe application error envelope."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from app.core.errors import AppError, ConflictError, NotFoundError

FOREIGN_KEY_VIOLATION = "23503"


def integrity_error(
    exc: IntegrityError, *, conflict: str, missing: str = "Not found"
) -> AppError:
    """A concurrent duplicate is a 409; a vanished parent row is a 404."""
    code = getattr(getattr(exc, "orig", None), "pgcode", None)
    if code == FOREIGN_KEY_VIOLATION:
        return NotFoundError(missing)
    return ConflictError(conflict)


__all__ = ["FOREIGN_KEY_VIOLATION", "integrity_error"]
