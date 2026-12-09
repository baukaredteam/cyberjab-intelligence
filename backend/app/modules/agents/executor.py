"""Agent executor port with an in-process MVP and a prod queue stub (M7-C).

Both implementations are behind `AgentExecutorPort`. The in-process runner is
pure: it holds a plan of digests, calls the mock model port and returns a run
record. It has no session, no file handle and no socket, so an agent cannot
write SQL or files. The queue runner is a stub that pauses a run instead of
pretending to execute it; no provider is configured in this slice.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from app.integrations.model_port.mock_adapter import MockModelPort
from app.integrations.model_port.port import ModelPort
from app.modules.agents.guardrails import digest_text, require_tool
from app.modules.agents.runs import AgentRunOut, RunRequest, RunStatus, ToolCallRecord
from app.modules.agents.workers import BudgetLimits

TOKENS_PER_TOOL_CALL = 32
MOCK_COST_PER_TOKEN = 0.000002
SECONDS_PER_TOOL_CALL = 5
DEFAULT_TOOLS = ("read_feed_item", "propose_hypothesis")
QUEUE_STUB_REASON = "queue executor is not configured (prod stub)"


@dataclass(frozen=True)
class AgentPlan:
    """Everything the runner may see: digests and configuration, never text."""

    definition_id: uuid.UUID
    definition_version: int
    prompt_digest: str
    model: str
    tool_allowlist: tuple[str, ...]
    skills: tuple[tuple[uuid.UUID, int], ...]
    output_schema: Mapping[str, object]


class AgentExecutorPort(Protocol):
    def run(self, request: RunRequest, budget: BudgetLimits) -> AgentRunOut: ...


class InProcessAgentExecutor:
    """Deterministic MVP runner; the model port is a mock by default."""

    def __init__(
        self,
        *,
        customer_id: uuid.UUID,
        plan: AgentPlan,
        model: ModelPort | None = None,
        tools: Sequence[str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.customer_id = customer_id
        self.plan = plan
        self.model: ModelPort = model or MockModelPort()
        if tools is None:
            self.tools = tuple(
                tool for tool in DEFAULT_TOOLS if tool in plan.tool_allowlist
            )
        else:
            self.tools = tuple(tools)
        self._clock = clock or (lambda: datetime.now(UTC))

    def run(self, request: RunRequest, budget: BudgetLimits) -> AgentRunOut:
        tokens = 0
        cost = 0.0
        calls: list[ToolCallRecord] = []
        run_id = uuid.uuid4()
        created_at = self._clock()

        def _out(
            *, status: RunStatus, reason: str, result_digest: str | None
        ) -> AgentRunOut:
            return AgentRunOut(
                id=run_id,
                customerId=self.customer_id,
                workerId=request.workerId,
                inputDigest=request.inputDigest,
                promptVersion=self.plan.definition_version,
                model=self.plan.model,
                toolCalls=calls,
                tokens=tokens,
                cost=cost,
                status=status,
                reason=reason,
                resultDigest=result_digest,
                createdAt=created_at,
            )

        for tool in self.tools:
            # 403 before any step, even when the budget is already exhausted.
            require_tool(self.plan.tool_allowlist, tool)
            stop = self._stop_reason(tokens, cost, len(calls), budget)
            if stop is not None:
                return _out(
                    status="budget_stopped",
                    reason=f"budget exceeded: {stop}",
                    result_digest=None,
                )
            completion = self.model.complete(self.plan.prompt_digest, budget)
            tokens += TOKENS_PER_TOOL_CALL
            cost = round(tokens * MOCK_COST_PER_TOKEN, 6)
            calls.append(
                ToolCallRecord(
                    tool=tool,
                    argsDigest=digest_text(
                        f"{tool}:{self.plan.definition_id}:{self.plan.prompt_digest}"
                    ),
                    resultDigest=digest_text(completion),
                    at=self._clock(),
                )
            )

        result = digest_text(
            json.dumps(
                {
                    "promptDigest": self.plan.prompt_digest,
                    "tools": [call.model_dump(mode="json") for call in calls],
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return _out(
            status="completed",
            reason=f"completed {len(calls)} tool call(s)",
            result_digest=result,
        )

    @staticmethod
    def _stop_reason(
        tokens: int, cost: float, tool_calls: int, budget: BudgetLimits
    ) -> str | None:
        if tool_calls >= budget.maxToolCalls:
            return "maxToolCalls"
        if tokens + TOKENS_PER_TOOL_CALL > budget.maxTokens:
            return "maxTokens"
        if cost + TOKENS_PER_TOOL_CALL * MOCK_COST_PER_TOKEN > budget.maxCost:
            return "maxCost"
        if (tool_calls + 1) * SECONDS_PER_TOOL_CALL > budget.maxDurationSeconds:
            return "maxDurationSeconds"
        return None


class QueueAgentExecutor:
    """Prod runner stub: it never executes and never egresses."""

    def __init__(self, *, customer_id: uuid.UUID, plan: AgentPlan) -> None:
        self.customer_id = customer_id
        self.plan = plan

    def run(self, request: RunRequest, budget: BudgetLimits) -> AgentRunOut:
        return AgentRunOut(
            id=uuid.uuid4(),
            customerId=self.customer_id,
            workerId=request.workerId,
            inputDigest=request.inputDigest,
            promptVersion=self.plan.definition_version,
            model=self.plan.model,
            toolCalls=[],
            tokens=0,
            cost=0.0,
            status="paused",
            reason=QUEUE_STUB_REASON,
            resultDigest=None,
            createdAt=datetime.now(UTC),
        )


__all__ = [
    "DEFAULT_TOOLS",
    "QUEUE_STUB_REASON",
    "AgentExecutorPort",
    "AgentPlan",
    "InProcessAgentExecutor",
    "QueueAgentExecutor",
]
