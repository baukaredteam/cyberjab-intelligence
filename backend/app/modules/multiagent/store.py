"""Durable orchestrator state: idempotent worker tasks, memory and the event stream.

Two implementations share one ``OrchestratorStore`` protocol.
``InMemoryOrchestratorStore`` is the pure-test double. ``SqlOrchestratorStore``
writes ``0049``: a ``multiagent.worker_tasks`` row is inserted once per
``(customer_id, candidate_run_id, agent_profile_id, profile_version,
input_digest)`` and a repeat submit returns the existing row (0 duplicates),
because the append-only table has no update path. Reads go through the definer
projections (``authorized_profiles``, ``authorized_worker_tasks``), so the
tenant fence is the database's, not the caller's.

``ExecutionEvent`` is the UI read model: an append-only snapshot assembled from
the immutable rows, ordered by ``(created_at, id)`` and carrying only a status,
a reason code and a digest -- never report text.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final, Literal, Protocol, cast, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.multiagent.contracts import DIGEST_PATTERN, AgentSpecialty
from app.modules.multiagent.memory import MemoryEntry, MemoryEntryType
from app.modules.multiagent.routing import RoutingCandidate

WorkerTaskStatus = Literal[
    "QUEUED", "RUNNING", "COMPLETED", "BUDGET_STOPPED", "FAILED", "DENIED"
]
EventType = Literal["TASK", "MEMORY"]

_SPECIALTIES: Final[frozenset[str]] = frozenset(
    {"cti_analyst", "threat_hunter", "detection_engineer", "soc_lead"}
)
_APPROVED_ACTION: Final[str] = "AGENT_DEFINITION_APPROVED"
_REJECTED_ACTION: Final[str] = "AGENT_DEFINITION_REJECTED"


class WorkerTaskOut(BaseModel):
    """The closed public shape of one worker task (the M15-05 contract)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    candidateRunId: uuid.UUID
    roleSpecialty: AgentSpecialty
    status: WorkerTaskStatus
    tokens: int = Field(ge=0)
    cost: float = Field(ge=0)
    resultDigest: str | None = Field(default=None, pattern=DIGEST_PATTERN)
    reasonCode: str | None = Field(default=None, max_length=128)


class WorkerTaskRecord(BaseModel):
    """One ``multiagent.worker_tasks`` row, including its idempotency key parts."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    customerId: uuid.UUID
    candidateRunId: uuid.UUID
    agentProfileId: uuid.UUID
    profileVersion: int = Field(ge=1)
    roleSpecialty: AgentSpecialty
    inputDigest: str = Field(pattern=DIGEST_PATTERN)
    status: WorkerTaskStatus
    resultDigest: str | None = Field(default=None, pattern=DIGEST_PATTERN)
    tokens: int = Field(ge=0)
    cost: float = Field(ge=0)
    reasonCode: str | None = Field(default=None, max_length=128)
    attempts: int = Field(default=0, ge=0)
    createdAt: datetime

    def idempotency_key(self) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, int, str]:
        return (
            self.customerId,
            self.candidateRunId,
            self.agentProfileId,
            self.profileVersion,
            self.inputDigest,
        )

    def out(self) -> WorkerTaskOut:
        return WorkerTaskOut(
            id=self.id,
            candidateRunId=self.candidateRunId,
            roleSpecialty=self.roleSpecialty,
            status=self.status,
            tokens=self.tokens,
            cost=self.cost,
            resultDigest=self.resultDigest,
            reasonCode=self.reasonCode,
        )


class ExecutionEvent(BaseModel):
    """One ordered stream item: a status, a reason code and a digest, no text."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    candidateRunId: uuid.UUID
    eventType: EventType
    status: str = Field(min_length=1, max_length=64)
    reasonCode: str | None = Field(default=None, max_length=128)
    digest: str | None = Field(default=None, pattern=DIGEST_PATTERN)
    createdAt: datetime


def order_execution_events(
    events: Sequence[ExecutionEvent],
) -> tuple[ExecutionEvent, ...]:
    """The append-only stream order: ``(created_at, id)``, always."""
    return tuple(sorted(events, key=lambda event: (event.createdAt, str(event.id))))


@runtime_checkable
class OrchestratorStore(Protocol):
    """The store port: profiles, idempotent tasks and the task event stream."""

    def list_profiles(self, *, customer_id: uuid.UUID) -> tuple[RoutingCandidate, ...]: ...

    def find_worker_task(
        self,
        *,
        customer_id: uuid.UUID,
        candidate_run_id: uuid.UUID,
        agent_profile_id: uuid.UUID,
        profile_version: int,
        input_digest: str,
    ) -> WorkerTaskRecord | None: ...

    def record_worker_task(
        self, record: WorkerTaskRecord
    ) -> tuple[WorkerTaskRecord, bool]: ...

    def list_task_events(
        self, *, customer_id: uuid.UUID, candidate_run_id: uuid.UUID
    ) -> tuple[ExecutionEvent, ...]: ...


class InMemoryOrchestratorStore:
    """A process-local store for pure tests; never persists anything."""

    def __init__(self, profiles: Sequence[RoutingCandidate] = ()) -> None:
        self._profiles: list[RoutingCandidate] = list(profiles)
        self._tasks: dict[tuple[uuid.UUID, uuid.UUID, uuid.UUID, int, str], WorkerTaskRecord] = {}

    def task_count(self) -> int:
        return len(self._tasks)

    def list_profiles(self, *, customer_id: uuid.UUID) -> tuple[RoutingCandidate, ...]:
        return tuple(
            profile for profile in self._profiles if profile.customerId == customer_id
        )

    def find_worker_task(
        self,
        *,
        customer_id: uuid.UUID,
        candidate_run_id: uuid.UUID,
        agent_profile_id: uuid.UUID,
        profile_version: int,
        input_digest: str,
    ) -> WorkerTaskRecord | None:
        return self._tasks.get(
            (customer_id, candidate_run_id, agent_profile_id, profile_version, input_digest)
        )

    def record_worker_task(
        self, record: WorkerTaskRecord
    ) -> tuple[WorkerTaskRecord, bool]:
        key = record.idempotency_key()
        existing = self._tasks.get(key)
        if existing is not None:
            return existing, False
        self._tasks[key] = record
        return record, True

    def list_task_events(
        self, *, customer_id: uuid.UUID, candidate_run_id: uuid.UUID
    ) -> tuple[ExecutionEvent, ...]:
        return tuple(
            ExecutionEvent(
                id=record.id,
                candidateRunId=record.candidateRunId,
                eventType="TASK",
                status=record.status,
                reasonCode=record.reasonCode,
                digest=record.resultDigest,
                createdAt=record.createdAt,
            )
            for record in self._tasks.values()
            if record.customerId == customer_id
            and record.candidateRunId == candidate_run_id
        )


def _bind_customer(session: Session, customer_id: uuid.UUID) -> None:
    session.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer_id)},
    )


class SqlOrchestratorStore:
    """The ``0049``-backed store used at runtime."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def list_profiles(self, *, customer_id: uuid.UUID) -> tuple[RoutingCandidate, ...]:
        _bind_customer(self._session, customer_id)
        rows = (
            self._session.execute(
                text(
                    "SELECT profile_id, version, definition_id, definition_version, "
                    "role_specialty FROM multiagent.authorized_profiles("
                    "CAST(:ids AS uuid[])) ORDER BY profile_id, version"
                ),
                {"ids": [customer_id]},
            )
            .mappings()
            .all()
        )
        approvals = self._approvals(customer_id)
        candidates: list[RoutingCandidate] = []
        for row in rows:
            specialty = str(row["role_specialty"])
            if specialty not in _SPECIALTIES:
                continue
            definition_id = cast(uuid.UUID, row["definition_id"])
            definition_version = int(row["definition_version"])
            candidates.append(
                RoutingCandidate(
                    customerId=customer_id,
                    profileId=cast(uuid.UUID, row["profile_id"]),
                    version=int(row["version"]),
                    definitionVersion=definition_version,
                    roleSpecialty=cast(AgentSpecialty, specialty),
                    definitionApproved=approvals.get(
                        (definition_id, definition_version), False
                    ),
                )
            )
        return tuple(candidates)

    def _approvals(self, customer_id: uuid.UUID) -> dict[tuple[uuid.UUID, int], bool]:
        rows = (
            self._session.execute(
                text(
                    "SELECT object_id, payload->>'version' AS version, action "
                    "FROM governance.audit_events "
                    "WHERE customer_id = :customer_id "
                    "AND object_type = 'agent_definition' "
                    "AND action IN (:approved, :rejected) "
                    "ORDER BY occurred_at, id"
                ),
                {
                    "customer_id": customer_id,
                    "approved": _APPROVED_ACTION,
                    "rejected": _REJECTED_ACTION,
                },
            )
            .mappings()
            .all()
        )
        latest: dict[tuple[uuid.UUID, int], bool] = {}
        for row in rows:
            raw_version = row["version"]
            if raw_version is None:
                continue
            latest[(cast(uuid.UUID, row["object_id"]), int(raw_version))] = (
                str(row["action"]) == _APPROVED_ACTION
            )
        return latest

    def find_worker_task(
        self,
        *,
        customer_id: uuid.UUID,
        candidate_run_id: uuid.UUID,
        agent_profile_id: uuid.UUID,
        profile_version: int,
        input_digest: str,
    ) -> WorkerTaskRecord | None:
        _bind_customer(self._session, customer_id)
        row = (
            self._session.execute(
                text(
                    "SELECT id, customer_id, candidate_run_id, agent_profile_id, "
                    "profile_version, role_specialty, input_digest, status, result_digest, "
                    "tokens, cost, reason_code, attempts, created_at "
                    "FROM multiagent.authorized_worker_tasks(CAST(:ids AS uuid[])) "
                    "WHERE candidate_run_id = CAST(:run AS uuid) "
                    "AND agent_profile_id = CAST(:profile AS uuid) "
                    "AND profile_version = :version AND input_digest = :digest"
                ),
                {
                    "ids": [customer_id],
                    "run": candidate_run_id,
                    "profile": agent_profile_id,
                    "version": profile_version,
                    "digest": input_digest,
                },
            )
            .mappings()
            .first()
        )
        return _task_from_row(row) if row is not None else None

    def record_worker_task(
        self, record: WorkerTaskRecord
    ) -> tuple[WorkerTaskRecord, bool]:
        _bind_customer(self._session, record.customerId)
        inserted = self._session.execute(
            text(
                "INSERT INTO multiagent.worker_tasks ("
                "id, customer_id, candidate_run_id, agent_profile_id, profile_version, "
                "role_specialty, input_digest, status, result_digest, tokens, cost, "
                "reason_code, attempts, created_at) VALUES ("
                "CAST(:id AS uuid), CAST(:customer_id AS uuid), "
                "CAST(:candidate_run_id AS uuid), CAST(:agent_profile_id AS uuid), "
                ":profile_version, :role_specialty, :input_digest, :status, "
                ":result_digest, :tokens, :cost, :reason_code, :attempts, :created_at) "
                "ON CONFLICT (customer_id, candidate_run_id, agent_profile_id, "
                "profile_version, input_digest) DO NOTHING RETURNING id"
            ),
            {
                "id": record.id,
                "customer_id": record.customerId,
                "candidate_run_id": record.candidateRunId,
                "agent_profile_id": record.agentProfileId,
                "profile_version": record.profileVersion,
                "role_specialty": record.roleSpecialty,
                "input_digest": record.inputDigest,
                "status": record.status,
                "result_digest": record.resultDigest,
                "tokens": record.tokens,
                "cost": record.cost,
                "reason_code": record.reasonCode,
                "attempts": record.attempts,
                "created_at": record.createdAt,
            },
        ).scalar_one_or_none()
        if inserted is not None:
            return record, True
        existing = self.find_worker_task(
            customer_id=record.customerId,
            candidate_run_id=record.candidateRunId,
            agent_profile_id=record.agentProfileId,
            profile_version=record.profileVersion,
            input_digest=record.inputDigest,
        )
        if existing is None:
            raise RuntimeError("a conflicting worker task row was not found")
        return existing, False

    def list_task_events(
        self, *, customer_id: uuid.UUID, candidate_run_id: uuid.UUID
    ) -> tuple[ExecutionEvent, ...]:
        _bind_customer(self._session, customer_id)
        rows = (
            self._session.execute(
                text(
                    "SELECT id, candidate_run_id, status, result_digest, reason_code, "
                    "created_at FROM multiagent.authorized_worker_tasks("
                    "CAST(:ids AS uuid[])) WHERE candidate_run_id = CAST(:run AS uuid) "
                    "ORDER BY created_at, id"
                ),
                {"ids": [customer_id], "run": candidate_run_id},
            )
            .mappings()
            .all()
        )
        return tuple(
            ExecutionEvent(
                id=cast(uuid.UUID, row["id"]),
                candidateRunId=cast(uuid.UUID, row["candidate_run_id"]),
                eventType="TASK",
                status=str(row["status"]),
                reasonCode=None if row["reason_code"] is None else str(row["reason_code"]),
                digest=None if row["result_digest"] is None else str(row["result_digest"]),
                createdAt=cast(datetime, row["created_at"]),
            )
            for row in rows
        )


class SqlAgentMemoryStore:
    """Append a memory fact; read one profile's window through the definer view."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(self, entry: MemoryEntry) -> MemoryEntry:
        _bind_customer(self._session, entry.customerId)
        self._session.execute(
            text(
                "INSERT INTO multiagent.agent_memory ("
                "id, customer_id, agent_profile_id, profile_version, candidate_run_id, "
                "report_revision_id, entry_type, content_digest, payload, created_by, "
                "created_at) VALUES ("
                "CAST(:id AS uuid), CAST(:customer_id AS uuid), "
                "CAST(:agent_profile_id AS uuid), :profile_version, "
                "CAST(:candidate_run_id AS uuid), CAST(:report_revision_id AS uuid), "
                ":entry_type, :content_digest, CAST(:payload AS jsonb), "
                "CAST(:created_by AS uuid), :created_at)"
            ),
            {
                "id": entry.id,
                "customer_id": entry.customerId,
                "agent_profile_id": entry.agentProfileId,
                "profile_version": entry.profileVersion,
                "candidate_run_id": entry.candidateRunId,
                "report_revision_id": entry.reportRevisionId,
                "entry_type": entry.entryType,
                "content_digest": entry.contentDigest,
                "payload": _json_dumps(entry.payload),
                "created_by": entry.createdBy,
                "created_at": entry.createdAt,
            },
        )
        return entry

    def list_for_profile(
        self,
        *,
        customer_id: uuid.UUID,
        agent_profile_id: uuid.UUID,
        profile_version: int,
        since: datetime,
    ) -> tuple[MemoryEntry, ...]:
        return self._read(
            customer_id=customer_id,
            where=(
                "agent_profile_id = CAST(:profile AS uuid) "
                "AND profile_version = :version AND created_at >= :since"
            ),
            params={"profile": agent_profile_id, "version": profile_version, "since": since},
        )

    def list_for_run(
        self, *, customer_id: uuid.UUID, candidate_run_id: uuid.UUID
    ) -> tuple[MemoryEntry, ...]:
        return self._read(
            customer_id=customer_id,
            where="candidate_run_id = CAST(:run AS uuid)",
            params={"run": candidate_run_id},
        )

    def _read(
        self, *, customer_id: uuid.UUID, where: str, params: dict[str, Any]
    ) -> tuple[MemoryEntry, ...]:
        _bind_customer(self._session, customer_id)
        rows = (
            self._session.execute(
                text(
                    "SELECT id, customer_id, agent_profile_id, profile_version, "
                    "candidate_run_id, report_revision_id, entry_type, content_digest, "
                    "payload, created_by, created_at FROM multiagent.authorized_memory("
                    f"CAST(:ids AS uuid[])) WHERE {where} ORDER BY created_at, id"
                ),
                {"ids": [customer_id], **params},
            )
            .mappings()
            .all()
        )
        return tuple(_memory_from_row(row) for row in rows)


def _task_from_row(row: Any) -> WorkerTaskRecord:
    return WorkerTaskRecord(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        candidateRunId=cast(uuid.UUID, row["candidate_run_id"]),
        agentProfileId=cast(uuid.UUID, row["agent_profile_id"]),
        profileVersion=int(row["profile_version"]),
        roleSpecialty=cast(AgentSpecialty, str(row["role_specialty"])),
        inputDigest=str(row["input_digest"]),
        status=cast(WorkerTaskStatus, str(row["status"])),
        resultDigest=None if row["result_digest"] is None else str(row["result_digest"]),
        tokens=int(row["tokens"]),
        cost=float(row["cost"]),
        reasonCode=None if row["reason_code"] is None else str(row["reason_code"]),
        attempts=int(row["attempts"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def _memory_from_row(row: Any) -> MemoryEntry:
    return MemoryEntry(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        agentProfileId=cast(uuid.UUID, row["agent_profile_id"]),
        profileVersion=int(row["profile_version"]),
        candidateRunId=None
        if row["candidate_run_id"] is None
        else cast(uuid.UUID, row["candidate_run_id"]),
        reportRevisionId=None
        if row["report_revision_id"] is None
        else cast(uuid.UUID, row["report_revision_id"]),
        entryType=cast(MemoryEntryType, str(row["entry_type"])),
        contentDigest=str(row["content_digest"]),
        payload=dict(row["payload"]),
        createdBy=cast(uuid.UUID, row["created_by"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def _json_dumps(payload: Any) -> str:
    return json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


__all__ = [
    "EventType",
    "ExecutionEvent",
    "InMemoryOrchestratorStore",
    "OrchestratorStore",
    "SqlAgentMemoryStore",
    "SqlOrchestratorStore",
    "WorkerTaskOut",
    "WorkerTaskRecord",
    "WorkerTaskStatus",
    "order_execution_events",
]
