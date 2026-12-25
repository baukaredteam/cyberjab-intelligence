"""Copilot suggestion decisions: role matrix, CAS, target adapters, audits (H-05).

Apply and Discard run in the caller's request transaction. The suggestion row
is locked by the existing 0047 definer; a CAS miss or repeat returns 409 and the
transaction rolls back every target write made by the adapter.
"""

from __future__ import annotations

import hmac
import json
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ForbiddenError, NotFoundError
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record as record_audit
from app.modules.copilot import adapters, policy
from app.modules.copilot import contracts as c
from app.modules.copilot import service as copilot_service
from app.modules.copilot.errors import (
    CopilotRoleDenied,
    CopilotSessionNotFound,
    CopilotSuggestionConflict,
    CopilotSuggestionNotFound,
)
from app.modules.identity.scope import apply_identity_scope

APPLY_ROLES = policy.APPLY_ROLES
can_apply = policy.can_apply
available_actions = policy.available_actions


def _sqlstate(exc: DBAPIError) -> str | None:
    state = getattr(getattr(exc, "orig", None), "sqlstate", None)
    return str(state) if state is not None else None


def _lock_suggestion(
    session: Session, suggestion_id: uuid.UUID, customer_id: uuid.UUID
) -> dict[str, Any] | None:
    row = (
        session.execute(
            text(
                "SELECT * FROM copilot.lock_suggestion("
                "CAST(:suggestion_id AS uuid), CAST(:customer_id AS uuid))"
            ),
            {"suggestion_id": suggestion_id, "customer_id": customer_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def _record_apply_denied(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    target_kind: str,
) -> None:
    """Persist the denial so it survives the 403 rollback of the request."""
    payload = {
        "suggestionId": str(suggestion_id),
        "targetKind": target_kind,
        "reason": "role_denied",
    }
    bind = session.get_bind()
    if isinstance(bind, Engine):
        with Session(bind) as denial, denial.begin():
            denial.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(customer_id)},
            )
            record_audit(
                denial,
                actor_id=identity.user_id,
                action="COPILOT_APPLY_DENIED",
                object_type="copilot_suggestion",
                object_id=suggestion_id,
                customer_id=customer_id,
                payload=payload,
            )
        return
    record_audit(
        session,
        actor_id=identity.user_id,
        action="COPILOT_APPLY_DENIED",
        object_type="copilot_suggestion",
        object_id=suggestion_id,
        customer_id=customer_id,
        payload=payload,
    )


def _finalize_apply(
    session: Session,
    *,
    suggestion_id: uuid.UUID,
    expected_digest: str,
    result_ref: Mapping[str, Any],
) -> dict[str, Any]:
    try:
        row = (
            session.execute(
                text(
                    "SELECT * FROM copilot.apply_suggestion("
                    "CAST(:suggestion_id AS uuid), :expected_digest, "
                    "CAST(:result_ref AS jsonb))"
                ),
                {
                    "suggestion_id": suggestion_id,
                    "expected_digest": expected_digest,
                    "result_ref": json.dumps(dict(result_ref)),
                },
            )
            .mappings()
            .one()
        )
    except DBAPIError as exc:
        if _sqlstate(exc) == "40001":
            raise CopilotSuggestionConflict() from exc
        raise
    return dict(row)


def _finalize_discard(
    session: Session, *, suggestion_id: uuid.UUID, expected_digest: str
) -> dict[str, Any]:
    try:
        row = (
            session.execute(
                text(
                    "SELECT * FROM copilot.discard_suggestion("
                    "CAST(:suggestion_id AS uuid), :expected_digest)"
                ),
                {"suggestion_id": suggestion_id, "expected_digest": expected_digest},
            )
            .mappings()
            .one()
        )
    except DBAPIError as exc:
        if _sqlstate(exc) == "40001":
            raise CopilotSuggestionConflict() from exc
        raise
    return dict(row)


def _scoped(session: Session, identity: Identity, customer_id: uuid.UUID) -> None:
    apply_identity_scope(session, identity)
    try:
        require_customer_access(identity, customer_id)
    except NotFoundError as exc:
        raise CopilotSessionNotFound() from exc


def _cas_mismatch(row: Mapping[str, Any], expected_digest: str) -> bool:
    return str(row["status"]) != "PROPOSED" or not hmac.compare_digest(
        str(row["content_digest"]), expected_digest
    )


def apply_suggestion(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    expected_digest: str,
    env: Mapping[str, str] | None = None,
    port: adapters.FieldSuggestionPortLike | None = None,
) -> c.CopilotSuggestionOut:
    _scoped(session, identity, customer_id)
    row = _lock_suggestion(session, suggestion_id, customer_id)
    if row is None:
        raise CopilotSuggestionNotFound()
    target_kind = str(row["target_kind"])
    if _cas_mismatch(row, expected_digest):
        raise CopilotSuggestionConflict()
    if not can_apply(identity.roles, target_kind):
        _record_apply_denied(
            session,
            identity,
            customer_id=customer_id,
            suggestion_id=suggestion_id,
            target_kind=target_kind,
        )
        raise CopilotRoleDenied()
    result_ref = adapters.apply_for_kind(
        session,
        identity,
        customer_id=customer_id,
        row=row,
        port=port,
        env=env,
    )
    updated = _finalize_apply(
        session,
        suggestion_id=suggestion_id,
        expected_digest=expected_digest,
        result_ref=result_ref,
    )
    record_audit(
        session,
        actor_id=identity.user_id,
        action="COPILOT_SUGGESTION_APPLIED",
        object_type="copilot_suggestion",
        object_id=suggestion_id,
        customer_id=customer_id,
        payload={
            "suggestionId": str(suggestion_id),
            "targetKind": target_kind,
            "resultRef": result_ref,
            "agentKey": str(row["agent_key"]),
            "contentDigest": str(row["content_digest"]),
        },
    )
    return copilot_service.suggestion_out(updated, identity, is_owner=True)


def discard_suggestion(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    expected_digest: str,
) -> c.CopilotSuggestionOut:
    _scoped(session, identity, customer_id)
    row = _lock_suggestion(session, suggestion_id, customer_id)
    if row is None:
        raise CopilotSuggestionNotFound()
    target_kind = str(row["target_kind"])
    if _cas_mismatch(row, expected_digest):
        raise CopilotSuggestionConflict()
    try:
        require_role(identity, *policy.COPILOT_CHAT_ROLES)
    except ForbiddenError as exc:
        raise CopilotRoleDenied() from exc
    updated = _finalize_discard(
        session, suggestion_id=suggestion_id, expected_digest=expected_digest
    )
    record_audit(
        session,
        actor_id=identity.user_id,
        action="COPILOT_SUGGESTION_DISCARDED",
        object_type="copilot_suggestion",
        object_id=suggestion_id,
        customer_id=customer_id,
        payload={
            "suggestionId": str(suggestion_id),
            "targetKind": target_kind,
            "contentDigest": str(row["content_digest"]),
            "agentKey": str(row["agent_key"]),
        },
    )
    return copilot_service.suggestion_out(updated, identity, is_owner=True)


__all__ = [
    "APPLY_ROLES",
    "apply_suggestion",
    "available_actions",
    "can_apply",
    "discard_suggestion",
]
