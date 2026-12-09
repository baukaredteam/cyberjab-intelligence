"""Workers: an approved definition version plus trigger and budgets (M7-C).

A worker is immutable configuration. It may only bind a definition version a
human approved, and its budgets are the ceiling the in-process executor checks
before every step. There is no update path, so a worker cannot be silently
widened after approval.
"""

from __future__ import annotations

import json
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
from app.modules.agents.definitions import assert_definition_approved
from app.modules.audit.service import record as record_audit

WorkerTrigger = Literal["schedule", "event", "manual"]
WorkerStatus = Literal["ACTIVE", "PAUSED"]

WORKER_CREATED_ACTION = "AGENT_WORKER_CREATED"


class BudgetLimits(BaseModel):
    """Per-run ceilings; the executor stops before it can exceed one."""

    model_config = ConfigDict(extra="forbid")

    maxTokens: int = Field(ge=1, le=1_000_000)
    maxCost: float = Field(ge=0, le=1000)
    maxToolCalls: int = Field(ge=0, le=64)
    maxDurationSeconds: int = Field(ge=1, le=3600)


class WorkerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definitionId: uuid.UUID
    definitionVersion: int = Field(ge=1)
    trigger: WorkerTrigger
    limits: BudgetLimits


class WorkerOut(WorkerIn):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    status: WorkerStatus
    createdAt: datetime


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _rows(
    session: Session,
    customer_id: uuid.UUID,
    *,
    worker_id: uuid.UUID | None = None,
) -> Sequence[Mapping[Any, Any]]:
    return (
        session.execute(
            text(
                "SELECT id, customer_id, definition_id, definition_version, "
                "trigger, limits, status, created_by, created_at "
                "FROM agents.authorized_workers(CAST(:ids AS uuid[])) "
                "WHERE (CAST(:worker_id AS uuid) IS NULL "
                "OR id = CAST(:worker_id AS uuid)) "
                "ORDER BY created_at DESC, id"
            ),
            {"ids": [customer_id], "worker_id": worker_id},
        )
        .mappings()
        .all()
    )


def _out(row: Mapping[Any, Any]) -> WorkerOut:
    limits = cast(Mapping[Any, Any], row["limits"])
    return WorkerOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        definitionId=cast(uuid.UUID, row["definition_id"]),
        definitionVersion=int(row["definition_version"]),
        trigger=cast(WorkerTrigger, row["trigger"]),
        limits=BudgetLimits.model_validate(dict(limits)),
        status=cast(WorkerStatus, row["status"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def create_worker(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    body: WorkerIn,
) -> WorkerOut:
    """Bind an approved definition version; an unapproved one is a 409."""
    _ids(identity, customer_id)
    assert_definition_approved(
        session,
        customer_id=customer_id,
        definition_id=body.definitionId,
        version=body.definitionVersion,
    )
    worker_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO agents.workers ("
            "id, customer_id, definition_id, definition_version, trigger, "
            "limits, status, created_by) VALUES ("
            ":id, :customer_id, :definition_id, :definition_version, :trigger, "
            "CAST(:limits AS jsonb), 'ACTIVE', :created_by)"
        ),
        {
            "id": worker_id,
            "customer_id": customer_id,
            "definition_id": body.definitionId,
            "definition_version": body.definitionVersion,
            "trigger": body.trigger,
            "limits": json.dumps(
                body.limits.model_dump(), sort_keys=True, separators=(",", ":")
            ),
            "created_by": identity.user_id,
        },
    )
    row = session.execute(
        text(
            "SELECT id, customer_id, definition_id, definition_version, trigger, "
            "limits, status, created_by, created_at "
            "FROM agents.authorized_workers(CAST(:ids AS uuid[])) "
            "WHERE id = :id"
        ),
        {"ids": [customer_id], "id": worker_id},
    ).mappings().one_or_none()
    if row is None:
        raise RuntimeError("the worker was not readable after insert")
    record_audit(
        session,
        actor_id=identity.user_id,
        action=WORKER_CREATED_ACTION,
        object_type="agent_worker",
        object_id=worker_id,
        customer_id=customer_id,
        payload={
            "definitionId": str(body.definitionId),
            "definitionVersion": body.definitionVersion,
            "trigger": body.trigger,
        },
    )
    return _out(row)


def get_worker(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, worker_id: uuid.UUID
) -> WorkerOut:
    _ids(identity, customer_id)
    rows = _rows(session, customer_id, worker_id=worker_id)
    if not rows:
        raise NotFoundError("Worker not found")
    return _out(rows[0])


def list_workers(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[WorkerOut]:
    _ids(identity, customer_id)
    return [_out(row) for row in _rows(session, customer_id)]


def worker_row(
    session: Session, customer_id: uuid.UUID, worker_id: uuid.UUID
) -> Mapping[Any, Any] | None:
    """Internal scoped read used by the run service (no identity re-check)."""
    rows = _rows(session, customer_id, worker_id=worker_id)
    return rows[0] if rows else None


__all__ = [
    "WORKER_CREATED_ACTION",
    "BudgetLimits",
    "WorkerIn",
    "WorkerOut",
    "WorkerStatus",
    "WorkerTrigger",
    "create_worker",
    "get_worker",
    "list_workers",
    "worker_row",
]
