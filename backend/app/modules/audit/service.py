"""Audit domain: append-only governance events."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.logging import get_correlation_id
from app.modules.audit.models import AuditEvent


def record(
    session: Session,
    *,
    actor_id: uuid.UUID,
    action: str,
    object_type: str,
    object_id: uuid.UUID,
    customer_id: uuid.UUID | None,
    revision_id: uuid.UUID | None = None,
    attempted_customer_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> AuditEvent:
    """Append one audit event inside the caller's transaction."""
    event = AuditEvent(
        id=uuid.uuid4(),
        actor_id=actor_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        revision_id=revision_id,
        customer_id=customer_id,
        attempted_customer_id=attempted_customer_id,
        correlation_id=get_correlation_id() or "-",
        payload=payload,
    )
    session.add(event)
    session.flush()
    return event


def record_denial(
    session: Session,
    *,
    actor_id: uuid.UUID,
    attempted_customer_id: uuid.UUID,
    endpoint: str,
    method: str,
) -> None:
    """Persist a cross-tenant denial without RETURNING.

    The row carries no customer id, so the tenant SELECT policy intentionally
    cannot see it; a plain INSERT (no RETURNING) still passes the INSERT check.
    """
    session.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, actor_id, action, object_type, object_id, customer_id, "
            "attempted_customer_id, correlation_id, payload) "
            "VALUES (:id, :actor_id, 'CUSTOMER_ACCESS_DENIED', 'customer', "
            ":object_id, NULL, :attempted_customer_id, :correlation_id, "
            "CAST(:payload AS jsonb))"
        ),
        {
            "id": uuid.uuid4(),
            "actor_id": actor_id,
            "object_id": attempted_customer_id,
            "attempted_customer_id": attempted_customer_id,
            "correlation_id": get_correlation_id() or "-",
            "payload": json.dumps({"endpoint": endpoint, "method": method}),
        },
    )
