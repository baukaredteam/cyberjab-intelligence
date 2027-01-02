"""The M15 orchestrator: route, run bounded workers, keep per-agent memory (M15-05).

The orchestrator is a thin, deterministic coordinator over the existing
``AgentPool`` (imported, never modified) and the closed contracts of M15-02/03/
04. ``route`` delegates to the pure ``routing.plan_routes``; ``run`` submits one
worker per decision through the pool, checks the ``BudgetLimits`` ceiling
*before* the next call so a task can only ever be ``BUDGET_STOPPED`` and never
overrun it, records the idempotent ``worker_tasks`` row and appends a closed
routing fact to per-agent memory. Repeating a submit with the same
``(customer_id, candidate_run_id, profile_id, version, input_digest)`` returns
the existing task and calls nothing.

The executor is injected (the in-contour gateway in production, a fake in
tests), so this module opens no network connection and runs no code from a
model answer. ``execution_events`` returns the ordered, text-free UI stream.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.agents.agent_pool import AgentPool
from app.modules.agents.workers import BudgetLimits
from app.modules.multiagent.contracts import DIGEST_PATTERN
from app.modules.multiagent.memory import (
    MEMORY_RETENTION_DAYS,
    AgentMemoryStore,
    MemoryWrite,
    build_memory_entry,
)
from app.modules.multiagent.routing import (
    RoutingDecision,
    RoutingRequest,
    plan_routes,
)
from app.modules.multiagent.store import (
    ExecutionEvent,
    OrchestratorStore,
    WorkerTaskRecord,
    WorkerTaskStatus,
    order_execution_events,
)

BUDGET_STOPPED: Final = "BUDGET_STOPPED"
EXECUTOR_ERROR: Final[str] = "EXECUTOR_ERROR"
ExecutorStatus = Literal["COMPLETED", "FAILED", "DENIED"]


class TaskContext(BaseModel):
    """The pinned, tenant-free context handed to one worker executor."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customerId: uuid.UUID
    analystId: uuid.UUID
    candidateRunId: uuid.UUID
    reportRevisionId: uuid.UUID
    reportDigest: str = Field(pattern=DIGEST_PATTERN)
    inventoryRevisionId: uuid.UUID
    inventoryDigest: str = Field(pattern=DIGEST_PATTERN)
    pirRevisionId: uuid.UUID
    pirDigest: str = Field(pattern=DIGEST_PATTERN)


class WorkerTaskResult(BaseModel):
    """What an executor returns: a terminal status, counters and a digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ExecutorStatus
    tokens: int = Field(default=0, ge=0)
    cost: float = Field(default=0.0, ge=0)
    toolCalls: int = Field(default=0, ge=0)
    resultDigest: str | None = Field(default=None, pattern=DIGEST_PATTERN)
    reasonCode: str | None = Field(default=None, max_length=128)


class OrchestrationResult(BaseModel):
    """The outcome of one run: the plan, the tasks and the stop reason."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidateRunId: uuid.UUID
    decisions: tuple[RoutingDecision, ...]
    tasks: tuple[WorkerTaskRecord, ...]
    stoppedReasonCode: str | None = None
    tokens: int = Field(default=0, ge=0)
    cost: float = Field(default=0.0, ge=0)


WorkerExecutor = Callable[[RoutingDecision, TaskContext], WorkerTaskResult]


def _utcnow() -> datetime:
    return datetime.now(UTC)


class BudgetState:
    """The running counters against one ``BudgetLimits`` ceiling."""

    def __init__(self, limits: BudgetLimits, *, clock: Callable[[], datetime]) -> None:
        self._limits = limits
        self._clock = clock
        self._started = clock()
        self.tokens = 0
        self.cost = 0.0
        self.tool_calls = 0

    @property
    def elapsed_seconds(self) -> float:
        return (self._clock() - self._started).total_seconds()

    def remaining_cost(self) -> float:
        return max(0.0, self._limits.maxCost - self.cost)

    def can_afford(self, min_cost: float) -> bool:
        """True only when a task of ``min_cost`` still fits under every ceiling."""
        return (
            self.tokens < self._limits.maxTokens
            and self.cost + min_cost <= self._limits.maxCost
            and self.tool_calls < self._limits.maxToolCalls
            and self.elapsed_seconds < self._limits.maxDurationSeconds
        )

    def charge(self, result: WorkerTaskResult) -> None:
        self.tokens += result.tokens
        self.cost += result.cost
        self.tool_calls += result.toolCalls

    def exceeded(self) -> bool:
        return (
            self.tokens > self._limits.maxTokens
            or self.cost > self._limits.maxCost
            or self.tool_calls > self._limits.maxToolCalls
            or self.elapsed_seconds > self._limits.maxDurationSeconds
        )


class Orchestrator:
    """Route, run bounded workers through the pool and keep per-agent memory."""

    def __init__(
        self,
        *,
        pool: AgentPool,
        store: OrchestratorStore,
        memory: AgentMemoryStore,
        executor: WorkerExecutor,
        clock: Callable[[], datetime] = _utcnow,
        memory_retention_days: int = MEMORY_RETENTION_DAYS,
    ) -> None:
        self._pool = pool
        self._store = store
        self._memory = memory
        self._executor = executor
        self._clock = clock
        self._memory_retention_days = memory_retention_days

    def route(self, *, request: RoutingRequest) -> tuple[RoutingDecision, ...]:
        profiles = self._store.list_profiles(customer_id=request.customerId)
        return plan_routes(request=request, profiles=profiles)

    async def run(self, *, request: RoutingRequest) -> OrchestrationResult:
        profiles = self._store.list_profiles(customer_id=request.customerId)
        decisions = plan_routes(request=request, profiles=profiles)
        versions = {profile.profileId: profile.version for profile in profiles}
        budget = BudgetState(request.budget, clock=self._clock)
        records: list[WorkerTaskRecord] = []
        stopped: str | None = None
        for decision in decisions:
            existing = self._store.find_worker_task(
                customer_id=request.customerId,
                candidate_run_id=request.candidateRunId,
                agent_profile_id=decision.profileId,
                profile_version=versions[decision.profileId],
                input_digest=decision.inputDigest,
            )
            if existing is not None:
                records.append(existing)
                continue
            if not budget.can_afford(request.minTaskCost):
                stored, _ = self._store.record_worker_task(
                    self._record(
                        request,
                        decision,
                        versions,
                        status=BUDGET_STOPPED,
                        reason_code=BUDGET_STOPPED,
                    )
                )
                records.append(stored)
                stopped = BUDGET_STOPPED
                continue
            result = await self._execute(request, decision)
            budget.charge(result)
            stored, created = self._store.record_worker_task(
                self._record(
                    request,
                    decision,
                    versions,
                    status=result.status,
                    tokens=result.tokens,
                    cost=result.cost,
                    result_digest=result.resultDigest,
                    reason_code=result.reasonCode,
                    attempts=1,
                )
            )
            records.append(stored)
            if created:
                self._append_routing_fact(request, stored)
            if budget.exceeded():
                stopped = BUDGET_STOPPED
        return OrchestrationResult(
            candidateRunId=request.candidateRunId,
            decisions=decisions,
            tasks=tuple(records),
            stoppedReasonCode=stopped,
            tokens=budget.tokens,
            cost=budget.cost,
        )

    def execution_events(
        self, *, customer_id: uuid.UUID, candidate_run_id: uuid.UUID
    ) -> tuple[ExecutionEvent, ...]:
        task_events = self._store.list_task_events(
            customer_id=customer_id, candidate_run_id=candidate_run_id
        )
        memory_events = tuple(
            ExecutionEvent(
                id=entry.id,
                candidateRunId=candidate_run_id,
                eventType="MEMORY",
                status=entry.entryType,
                reasonCode=None,
                digest=entry.contentDigest,
                createdAt=entry.createdAt,
            )
            for entry in self._memory.list_for_run(
                customer_id=customer_id, candidate_run_id=candidate_run_id
            )
        )
        return order_execution_events((*task_events, *memory_events))

    async def _execute(
        self, request: RoutingRequest, decision: RoutingDecision
    ) -> WorkerTaskResult:
        context = self._context(request)
        try:
            return await self._pool.submit(lambda: self._executor(decision, context))
        except Exception:  # the executor failed; the task is recorded as FAILED
            return WorkerTaskResult(status="FAILED", reasonCode=EXECUTOR_ERROR)

    def _context(self, request: RoutingRequest) -> TaskContext:
        return TaskContext(
            customerId=request.customerId,
            analystId=request.analystId,
            candidateRunId=request.candidateRunId,
            reportRevisionId=request.reportRevisionId,
            reportDigest=request.reportDigest,
            inventoryRevisionId=request.inventoryRevisionId,
            inventoryDigest=request.inventoryDigest,
            pirRevisionId=request.pirRevisionId,
            pirDigest=request.pirDigest,
        )

    def _record(
        self,
        request: RoutingRequest,
        decision: RoutingDecision,
        versions: dict[uuid.UUID, int],
        *,
        status: WorkerTaskStatus,
        tokens: int = 0,
        cost: float = 0.0,
        result_digest: str | None = None,
        reason_code: str | None = None,
        attempts: int = 0,
    ) -> WorkerTaskRecord:
        return WorkerTaskRecord(
            id=uuid.uuid4(),
            customerId=request.customerId,
            candidateRunId=request.candidateRunId,
            agentProfileId=decision.profileId,
            profileVersion=versions[decision.profileId],
            roleSpecialty=decision.roleSpecialty,
            inputDigest=decision.inputDigest,
            status=status,
            resultDigest=result_digest,
            tokens=tokens,
            cost=cost,
            reasonCode=reason_code,
            attempts=attempts,
            createdAt=self._clock(),
        )

    def _append_routing_fact(
        self, request: RoutingRequest, record: WorkerTaskRecord
    ) -> None:
        write = MemoryWrite(
            customerId=record.customerId,
            agentProfileId=record.agentProfileId,
            profileVersion=record.profileVersion,
            candidateRunId=record.candidateRunId,
            entryType="ROUTING_DECISION",
            payload={
                "profileId": str(record.agentProfileId),
                "reasonCode": record.reasonCode or "ROLE_MATCH",
                "inputDigest": record.inputDigest,
            },
            createdBy=request.analystId,
        )
        self._memory.append(
            build_memory_entry(write, entry_id=uuid.uuid4(), created_at=self._clock())
        )


__all__ = [
    "BUDGET_STOPPED",
    "EXECUTOR_ERROR",
    "BudgetState",
    "OrchestrationResult",
    "Orchestrator",
    "TaskContext",
    "WorkerExecutor",
    "WorkerTaskResult",
]
