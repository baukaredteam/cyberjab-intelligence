"""Append-only agent sessions: exactly one per run, same transaction (M9-04).

`agents.agent_sessions` is a companion of the immutable `agent_runs` row. The
insert goes through `agents.insert_session_for_run`, a SECURITY DEFINER that
re-checks the run tuple, the tenant and the caller; the row's status is terminal
only (``queued``/``running`` stay in the in-process pool).

The projection `agents.authorized_sessions` intersects the caller-supplied
tenant ids with `app.current_customer_ids()` and filters on
`app.current_user_id()`, so another analyst — or another tenant — reads zero
rows and the API answers ``404`` without a direct table privilege.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError
from app.core.policy import require_customer_access
from app.modules.agents.analyst_keys import validate_ref
from app.modules.agents.runs import AgentRunOut, RunStatus

SessionStatus = Literal["completed", "failed", "budget_stopped", "cancelled"]
DIGEST_PATTERN = "^[0-9a-f]{64}$"

# A run's terminal status is the session status; the queue stub is paused, which
# is terminal for this process, and is recorded as cancelled rather than
# pretending the agent completed.
_TERMINAL: dict[RunStatus, SessionStatus] = {
    "completed": "completed",
    "failed": "failed",
    "budget_stopped": "budget_stopped",
    "paused": "cancelled",
}


class AgentSessionOut(BaseModel):
    """The frozen session projection; the reference is presence, never a value."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    agentId: uuid.UUID
    definitionVersion: int = Field(ge=1)
    workerId: uuid.UUID
    runId: uuid.UUID
    userId: uuid.UUID
    apiKeyRefPresent: bool
    inputDigest: str = Field(min_length=64, max_length=64, pattern=DIGEST_PATTERN)
    outputDigest: str | None = Field(
        default=None, min_length=64, max_length=64, pattern=DIGEST_PATTERN
    )
    status: SessionStatus
    costTokens: int = Field(ge=0)
    createdAt: datetime


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _rows(
    session: Session,
    customer_id: uuid.UUID,
    *,
    session_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
) -> Sequence[Mapping[Any, Any]]:
    return (
        session.execute(
            text(
                "SELECT id, customer_id, agent_id, definition_version, worker_id, "
                "run_id, user_id, api_key_ref_present, input_digest::text AS "
                "input_digest, output_digest, status, cost_tokens, created_at "
                "FROM agents.authorized_sessions(CAST(:ids AS uuid[])) "
                "WHERE (CAST(:session_id AS uuid) IS NULL "
                "       OR id = CAST(:session_id AS uuid)) "
                "AND (CAST(:run_id AS uuid) IS NULL "
                "     OR run_id = CAST(:run_id AS uuid)) "
                "ORDER BY created_at DESC, id"
            ),
            {
                "ids": [customer_id],
                "session_id": session_id,
                "run_id": run_id,
            },
        )
        .mappings()
        .all()
    )


def _out(row: Mapping[Any, Any]) -> AgentSessionOut:
    return AgentSessionOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        agentId=cast(uuid.UUID, row["agent_id"]),
        definitionVersion=int(row["definition_version"]),
        workerId=cast(uuid.UUID, row["worker_id"]),
        runId=cast(uuid.UUID, row["run_id"]),
        userId=cast(uuid.UUID, row["user_id"]),
        apiKeyRefPresent=bool(row["api_key_ref_present"]),
        inputDigest=str(row["input_digest"]),
        outputDigest=(
            str(row["output_digest"]) if row["output_digest"] is not None else None
        ),
        status=cast(SessionStatus, row["status"]),
        costTokens=int(row["cost_tokens"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def _run_tie(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> Mapping[Any, Any] | None:
    """The run's own agent/version/digest tuple, from the authorized projection."""
    return (
        session.execute(
            text(
                "SELECT id, customer_id, worker_id, definition_id, "
                "definition_version, input_digest FROM agents.authorized_runs("
                "CAST(:ids AS uuid[])) WHERE id = CAST(:run_id AS uuid)"
            ),
            {"ids": [customer_id], "run_id": run_id},
        )
        .mappings()
        .first()
    )


def record_run_session(
    session: Session,
    identity: Identity,
    run: AgentRunOut,
    *,
    api_key_ref: str,
) -> uuid.UUID:
    """Insert the session in the caller's transaction, right after the run."""
    _ids(identity, run.customerId)
    validate_ref(api_key_ref)
    status = _TERMINAL.get(run.status)
    if status is None:
        raise RuntimeError("a session row needs a terminal run status")
    tie = _run_tie(session, run.customerId, run.id)
    if tie is None:
        raise RuntimeError("the run is not readable in the session transaction")
    session_id = uuid.uuid4()
    return cast(
        uuid.UUID,
        session.execute(
            text(
                "SELECT agents.insert_session_for_run("
                "CAST(:id AS uuid), CAST(:customer_id AS uuid), "
                "CAST(:agent_id AS uuid), CAST(:definition_version AS integer), "
                "CAST(:worker_id AS uuid), CAST(:run_id AS uuid), "
                "CAST(:user_id AS uuid), CAST(:api_key_ref AS text), "
                "CAST(:input_digest AS text), CAST(:output_digest AS text), "
                "CAST(:status AS text), CAST(:cost_tokens AS integer))"
            ),
            {
                "id": session_id,
                "customer_id": run.customerId,
                "agent_id": tie["definition_id"],
                "definition_version": tie["definition_version"],
                "worker_id": run.workerId,
                "run_id": run.id,
                "user_id": identity.user_id,
                "api_key_ref": api_key_ref,
                "input_digest": run.inputDigest,
                "output_digest": run.resultDigest,
                "status": status,
                "cost_tokens": run.tokens,
            },
        ).scalar_one(),
    )


def session_for_run(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
) -> AgentSessionOut | None:
    _ids(identity, customer_id)
    rows = _rows(session, customer_id, run_id=run_id)
    return _out(rows[0]) if rows else None


def get_session(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
) -> AgentSessionOut:
    _ids(identity, customer_id)
    rows = _rows(session, customer_id, session_id=session_id)
    if not rows:
        # Another user's row and a missing row are indistinguishable.
        raise NotFoundError("Agent session not found")
    return _out(rows[0])


def list_sessions(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[AgentSessionOut]:
    _ids(identity, customer_id)
    return [_out(row) for row in _rows(session, customer_id)]


__all__ = [
    "AgentSessionOut",
    "SessionStatus",
    "get_session",
    "list_sessions",
    "record_run_session",
    "session_for_run",
]
