"""Transaction-scoped advisory locks for human decision gates."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session


def lock_decision(
    session: Session,
    *,
    customer_id: uuid.UUID,
    kind: str,
    object_id: uuid.UUID,
) -> None:
    """Serialize one check-then-append decision on `object_id`.

    The two reviewers of the same object would otherwise read "no decision" at
    the same time and append two rows. The lock is released by the request
    transaction, so the second caller re-reads the committed decision after the
    first one finishes and returns a conflict.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"decision:{kind}:{customer_id}:{object_id}"},
    )


__all__ = ["lock_decision"]
