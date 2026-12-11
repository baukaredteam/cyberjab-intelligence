"""Append-only agent runs: idempotent, budget-bounded and reproducible (M7-C).

A run stores the input digest, prompt version, model, tool calls, tokens, cost,
status and a mandatory reason. A replay of `(customer_id, worker_id,
input_digest, definition_version)` returns the existing row instead of a second
one. The executor has no session and no socket: the service writes exactly one
row after the in-process runner returns.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.policy import require_customer_access
from app.modules.agents import workers
from app.modules.agents.definitions import (
    AgentDefinitionOut,
    assert_definition_approved,
)
from app.modules.agents.guardrails import prompt_digest
from app.modules.agents.workers import BudgetLimits

if TYPE_CHECKING:
    from app.modules.agents.executor import AgentExecutorPort, AgentPlan

RunStatus = Literal[
    "requested", "running", "completed", "paused", "failed", "budget_stopped"
]
DIGEST_PATTERN = "^[0-9a-f]{64}$"
API_KEY_REF_PATTERN = r"^vault://[A-Za-z0-9._/-]{1,200}$"

ExecutorFactory = Callable[[uuid.UUID, "AgentPlan"], "AgentExecutorPort"]
# M9-04: an additive, keyword-only hook that runs inside the run's savepoint.
PersistHook = Callable[[Session, "AgentRunOut"], None]


class ToolCallRecord(BaseModel):
    """One allowlisted tool call; only digests, never arguments or results."""

    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=64)
    argsDigest: str = Field(min_length=64, max_length=64, pattern=DIGEST_PATTERN)
    resultDigest: str = Field(min_length=64, max_length=64, pattern=DIGEST_PATTERN)
    at: datetime


class RunRequest(BaseModel):
    """A client request; `customerId`, `status` and approval keys are refused."""

    model_config = ConfigDict(extra="forbid")

    workerId: uuid.UUID
    inputDigest: str = Field(min_length=64, max_length=64, pattern=DIGEST_PATTERN)
    expectedDefinitionVersion: int = Field(ge=1)


class AgentRunOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    workerId: uuid.UUID
    inputDigest: str = Field(min_length=64, max_length=64, pattern=DIGEST_PATTERN)
    promptVersion: int = Field(ge=1)
    model: str
    toolCalls: list[ToolCallRecord]
    tokens: int = Field(ge=0)
    cost: float = Field(ge=0)
    status: RunStatus
    reason: str = Field(min_length=1, max_length=2000)
    resultDigest: str | None = Field(
        default=None, min_length=64, max_length=64, pattern=DIGEST_PATTERN
    )
    createdAt: datetime


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _rows(
    session: Session,
    customer_id: uuid.UUID,
    *,
    worker_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    input_digest: str | None = None,
    definition_version: int | None = None,
) -> Sequence[Mapping[Any, Any]]:
    return (
        session.execute(
            text(
                "SELECT id, customer_id, worker_id, definition_id, "
                "definition_version, input_digest, prompt_version, model, "
                "tool_calls, tokens, cost, status, reason, result_digest, "
                "created_at FROM agents.authorized_runs("
                "CAST(:ids AS uuid[])) "
                "WHERE (CAST(:worker_id AS uuid) IS NULL "
                "       OR worker_id = CAST(:worker_id AS uuid)) "
                "AND (CAST(:run_id AS uuid) IS NULL "
                "     OR id = CAST(:run_id AS uuid)) "
                "AND (CAST(:input_digest AS text) IS NULL "
                "     OR input_digest = CAST(:input_digest AS text)) "
                "AND (CAST(:definition_version AS integer) IS NULL "
                "     OR definition_version = CAST(:definition_version AS integer)) "
                "ORDER BY created_at DESC, id"
            ),
            {
                "ids": [customer_id],
                "worker_id": worker_id,
                "run_id": run_id,
                "input_digest": input_digest,
                "definition_version": definition_version,
            },
        )
        .mappings()
        .all()
    )


def _out(row: Mapping[Any, Any]) -> AgentRunOut:
    calls = [
        ToolCallRecord.model_validate(dict(item))
        for item in cast(Sequence[Mapping[Any, Any]], row["tool_calls"])
    ]
    return AgentRunOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        workerId=cast(uuid.UUID, row["worker_id"]),
        inputDigest=str(row["input_digest"]),
        promptVersion=int(row["prompt_version"]),
        model=str(row["model"]),
        toolCalls=calls,
        tokens=int(row["tokens"]),
        cost=float(row["cost"]),
        status=cast(RunStatus, row["status"]),
        reason=str(row["reason"]),
        resultDigest=(
            str(row["result_digest"]) if row["result_digest"] is not None else None
        ),
        createdAt=cast(datetime, row["created_at"]),
    )


def _existing(
    session: Session,
    customer_id: uuid.UUID,
    *,
    worker_id: uuid.UUID,
    input_digest: str,
    definition_version: int,
) -> AgentRunOut | None:
    rows = _rows(
        session,
        customer_id,
        worker_id=worker_id,
        input_digest=input_digest,
        definition_version=definition_version,
    )
    return _out(rows[0]) if rows else None


def _default_factory(customer_id: uuid.UUID, plan: AgentPlan) -> AgentExecutorPort:
    from app.integrations.model_port.mock_adapter import MockModelPort
    from app.modules.agents.executor import InProcessAgentExecutor

    return InProcessAgentExecutor(
        customer_id=customer_id, plan=plan, model=MockModelPort()
    )


def _plan(definition: AgentDefinitionOut) -> AgentPlan:
    from app.modules.agents.executor import AgentPlan

    return AgentPlan(
        definition_id=definition.id,
        definition_version=definition.version,
        prompt_digest=prompt_digest(definition.systemPrompt),
        model=definition.model,
        tool_allowlist=tuple(definition.toolAllowlist),
        skills=tuple(
            (ref.skillId, ref.version) for ref in definition.skills
        ),
        output_schema=definition.outputSchema,
    )


def request_run(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    body: RunRequest,
    executor_factory: ExecutorFactory | None = None,
    persist: bool = True,
    api_key_ref: str | None = None,
    on_persisted: PersistHook | None = None,
) -> AgentRunOut:
    """Execute one in-process run; a replay returns the first stored row.

    M9-04 adds two keyword-only arguments. With ``on_persisted`` set, a
    per-analyst ``vault://`` reference is mandatory: a missing key fails closed
    with ``403`` before any executor or row exists, and the hook runs inside the
    same savepoint as the run insert so a failed session rolls the run back too.
    Every legacy call omits both and keeps its old behaviour.
    """
    _ids(identity, customer_id)
    if on_persisted is not None:
        if not api_key_ref:
            raise ForbiddenError("Analyst API key is not configured")
        if re.fullmatch(API_KEY_REF_PATTERN, api_key_ref) is None:
            raise ValidationError("analyst key reference must be a vault:// path")
    worker = workers.worker_row(session, customer_id, body.workerId)
    if worker is None:
        raise NotFoundError("Worker not found")
    if int(worker["definition_version"]) != body.expectedDefinitionVersion:
        raise ConflictError(message="Stale definition version")
    definition = assert_definition_approved(
        session,
        customer_id=customer_id,
        definition_id=cast(uuid.UUID, worker["definition_id"]),
        version=int(worker["definition_version"]),
    )
    if persist:
        existing = _existing(
            session,
            customer_id,
            worker_id=body.workerId,
            input_digest=body.inputDigest,
            definition_version=body.expectedDefinitionVersion,
        )
        if existing is not None:
            return existing

    limits = BudgetLimits.model_validate(dict(cast(Mapping[Any, Any], worker["limits"])))
    factory = executor_factory or _default_factory
    executor = factory(customer_id, _plan(definition))
    out = executor.run(body, limits)
    if not out.reason:
        raise RuntimeError("an agent run must record a reason")
    if not persist:
        return out

    try:
        with session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO agents.agent_runs ("
                    "id, customer_id, worker_id, definition_id, "
                    "definition_version, input_digest, prompt_version, model, "
                    "tool_calls, tokens, cost, status, reason, result_digest) "
                    "VALUES ("
                    ":id, :customer_id, :worker_id, :definition_id, "
                    ":definition_version, :input_digest, :prompt_version, "
                    ":model, CAST(:tool_calls AS jsonb), :tokens, :cost, "
                    ":status, :reason, :result_digest)"
                ),
                {
                    "id": out.id,
                    "customer_id": customer_id,
                    "worker_id": body.workerId,
                    "definition_id": definition.id,
                    "definition_version": body.expectedDefinitionVersion,
                    "input_digest": body.inputDigest,
                    "prompt_version": definition.version,
                    "model": out.model,
                    "tool_calls": json.dumps(
                        [call.model_dump(mode="json") for call in out.toolCalls],
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    "tokens": out.tokens,
                    "cost": out.cost,
                    "status": out.status,
                    "reason": out.reason,
                    "result_digest": out.resultDigest,
                },
            )
            if on_persisted is not None:
                # Same savepoint as the run: the session is exactly one row and
                # a failure here rolls the run back with it.
                on_persisted(session, out)
    except IntegrityError:
        # The unique key is the last barrier; a concurrent replay wins.
        existing = _existing(
            session,
            customer_id,
            worker_id=body.workerId,
            input_digest=body.inputDigest,
            definition_version=body.expectedDefinitionVersion,
        )
        if existing is not None:
            return existing
        raise
    row = session.execute(
        text(
            "SELECT id, customer_id, worker_id, definition_id, "
            "definition_version, input_digest, prompt_version, model, "
            "tool_calls, tokens, cost, status, reason, result_digest, "
            "created_at FROM agents.authorized_runs("
            "CAST(:ids AS uuid[])) WHERE id = :id"
        ),
        {"ids": [customer_id], "id": out.id},
    ).mappings().one_or_none()
    if row is None:
        raise RuntimeError("the agent run was not readable after insert")
    return _out(row)


def get_run(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, run_id: uuid.UUID
) -> AgentRunOut:
    _ids(identity, customer_id)
    rows = _rows(session, customer_id, run_id=run_id)
    if not rows:
        raise NotFoundError("Agent run not found")
    return _out(rows[0])


def list_runs(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[AgentRunOut]:
    _ids(identity, customer_id)
    return [_out(row) for row in _rows(session, customer_id)]


__all__ = [
    "API_KEY_REF_PATTERN",
    "AgentRunOut",
    "ExecutorFactory",
    "PersistHook",
    "RunRequest",
    "RunStatus",
    "ToolCallRecord",
    "get_run",
    "list_runs",
    "request_run",
]
