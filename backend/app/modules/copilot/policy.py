"""Pure Copilot policy: tool classes, roles, kill-switches and message budget.

Default-deny: an unknown tool/class/role or an out-of-scope actor is ``DENY``.
``HUMAN_ONLY``, ``EXTERNAL_EXECUTE``, ``PUBLISH`` and ``DELIVER`` are always
``DENY`` and have no execution branch. A decision carries only digests and
scalars — never raw tool arguments or results.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterable, Mapping
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import Identity
from app.integrations.model_port.cloud_model_config import kill_switch_enabled
from app.modules.copilot.contracts import Digest64, ToolClass, Verdict

COPILOT_CHAT_ROLES: tuple[str, ...] = (
    "ANALYST",
    "REVIEWER",
    "CUSTOMER_STEWARD",
    "SECURITY_ADMIN",
)

_TRUTHY: frozenset[str] = frozenset({"1", "true", "yes", "on"})

READ_TOOLS: frozenset[str] = frozenset({"explain_relevance", "object_status", "recommend_fields"})
PROPOSE_TOOLS: frozenset[str] = frozenset(
    {
        "generate_hypothesis",
        "simplify_aql",
        "surface_run_artifact",
        "draft_field_mapping",
        "draft_note",
    }
)
HUMAN_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "decide_h1",
        "decide_h2",
        "decide_h3",
        "approve_field_suggestion",
        "accept_memory",
        "approve_definition",
        "reject",
        "decide",
    }
)
EXTERNAL_EXECUTE_TOOLS: frozenset[str] = frozenset(
    {"siem_execute", "siem_query", "qradar_execute", "qradar_aql", "run_query"}
)
PUBLISH_TOOLS: frozenset[str] = frozenset({"publish_report"})
DELIVER_TOOLS: frozenset[str] = frozenset({"deliver_report", "notify"})

TOOL_CLASSES: dict[str, ToolClass] = {
    **dict.fromkeys(READ_TOOLS, "READ"),
    **dict.fromkeys(PROPOSE_TOOLS, "PROPOSE"),
    **dict.fromkeys(HUMAN_ONLY_TOOLS, "HUMAN_ONLY"),
    **dict.fromkeys(EXTERNAL_EXECUTE_TOOLS, "EXTERNAL_EXECUTE"),
    **dict.fromkeys(PUBLISH_TOOLS, "PUBLISH"),
    **dict.fromkeys(DELIVER_TOOLS, "DELIVER"),
}
FORBIDDEN_CLASSES: frozenset[str] = frozenset(
    {"HUMAN_ONLY", "EXTERNAL_EXECUTE", "PUBLISH", "DELIVER"}
)

COPILOT_TOOL_ROLES: dict[str, frozenset[str]] = {
    **dict.fromkeys(READ_TOOLS, frozenset(COPILOT_CHAT_ROLES)),
    "generate_hypothesis": frozenset({"ANALYST"}),
    "simplify_aql": frozenset({"ANALYST"}),
    "surface_run_artifact": frozenset({"ANALYST"}),
    "draft_field_mapping": frozenset({"CUSTOMER_STEWARD"}),
    "draft_note": frozenset(COPILOT_CHAT_ROLES),
}

APPLY_ROLES: dict[str, frozenset[str]] = {
    "HUNT_HYPOTHESIS": frozenset({"ANALYST"}),
    "HUNT_PLAN": frozenset({"ANALYST"}),
    "QUERY_DRAFT": frozenset({"ANALYST"}),
    "FIELD_MAPPING": frozenset({"CUSTOMER_STEWARD"}),
    "REPORT_DRAFT": frozenset({"REVIEWER"}),
    "MEMORY_CANDIDATE": frozenset({"REVIEWER"}),
    "NOTE": frozenset(COPILOT_CHAT_ROLES),
}

BUILTIN_TOOL_ALLOWLIST: frozenset[str] = READ_TOOLS | PROPOSE_TOOLS

MAX_TOOL_CALLS = 4
MAX_DURATION_SECONDS = 10
MAX_SUGGESTIONS = 4


class CopilotToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: Annotated[str, Field(min_length=1, max_length=64)]
    toolClass: ToolClass
    actorRole: Annotated[str, Field(min_length=1, max_length=64)]
    actorId: uuid.UUID
    customerId: uuid.UUID
    argDigest: Digest64
    intent: Annotated[str, Field(min_length=1, max_length=64)]
    sessionId: uuid.UUID
    agentRole: Annotated[str, Field(min_length=1, max_length=64)] | None = None


class CopilotMessageBudget(BaseModel):
    """Per-message tool budget (COPILOT_MESSAGE_BUDGET_V1) and its usage."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    maxToolCalls: int = Field(default=MAX_TOOL_CALLS, ge=0, le=MAX_TOOL_CALLS)
    maxDurationSeconds: int = Field(default=MAX_DURATION_SECONDS, ge=0, le=MAX_DURATION_SECONDS)
    maxSuggestions: int = Field(default=MAX_SUGGESTIONS, ge=0, le=MAX_SUGGESTIONS)
    usedToolCalls: int = Field(default=0, ge=0, le=10_000)
    elapsedMs: int = Field(default=0, ge=0, le=600_000)

    def spent(self, duration_ms: int) -> CopilotMessageBudget:
        used_calls = min(self.usedToolCalls + 1, 10_000)
        elapsed_ms = min(self.elapsedMs + max(0, duration_ms), 600_000)
        return self.model_copy(
            update={"usedToolCalls": used_calls, "elapsedMs": elapsed_ms}
        )


COPILOT_MESSAGE_BUDGET_V1 = CopilotMessageBudget()


class CopilotPolicyDecision(BaseModel):
    """A policy verdict with digests only: no raw arguments or results."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    verdict: Verdict
    reason: Annotated[str, Field(min_length=1, max_length=64)]
    tool: Annotated[str, Field(min_length=1, max_length=64)]
    toolClass: ToolClass
    argsDigest: Digest64
    durationMs: int = Field(ge=0, le=60_000)


def _truthy(value: str | None) -> bool:
    return value is not None and value.strip().lower() in _TRUTHY


def _decision(
    request: CopilotToolRequest,
    verdict: Verdict,
    reason: str,
    duration_ms: int,
) -> CopilotPolicyDecision:
    return CopilotPolicyDecision(
        verdict=verdict,
        reason=reason,
        tool=request.tool,
        toolClass=request.toolClass,
        argsDigest=request.argDigest,
        durationMs=max(0, min(60_000, duration_ms)),
    )


def _roles(value: Iterable[str] | Identity) -> frozenset[str]:
    if isinstance(value, Identity):
        return frozenset(value.roles)
    return frozenset(value)


class CopilotPolicy:
    """Stateless fail-closed authorization and role matrix."""

    @staticmethod
    def authorize(
        session: object | None = None,
        identity: Identity | None = None,
        request: CopilotToolRequest | None = None,
        budget: CopilotMessageBudget | None = None,
        env: Mapping[str, str] | None = None,
    ) -> CopilotPolicyDecision:
        if identity is None or request is None:
            raise ValueError("identity and request are required")
        active_budget = budget if budget is not None else COPILOT_MESSAGE_BUDGET_V1
        source_env: Mapping[str, str] = os.environ if env is None else env
        duration_ms = active_budget.elapsedMs

        if _truthy(source_env.get("COPILOT_KILL_SWITCH")):
            return _decision(request, "STOP", "kill_switch", duration_ms)
        if request.tool == "generate_hypothesis" and kill_switch_enabled(source_env):
            return _decision(request, "STOP", "egress_kill_switch", duration_ms)

        canonical = TOOL_CLASSES.get(request.tool)
        if canonical is None:
            return _decision(request, "DENY", "unknown_tool", duration_ms)
        if request.toolClass != canonical:
            return _decision(request, "DENY", "class_mismatch", duration_ms)
        if canonical in FORBIDDEN_CLASSES:
            return _decision(request, "DENY", "forbidden_class", duration_ms)

        if request.actorRole not in identity.roles:
            return _decision(request, "DENY", "role_denied", duration_ms)
        if request.actorRole not in COPILOT_TOOL_ROLES.get(request.tool, frozenset()):
            return _decision(request, "DENY", "role_denied", duration_ms)
        if request.agentRole is not None and request.agentRole != "copilot":
            from app.modules.copilot.agents import COPILOT_ROLE_TOOLSETS

            toolset = COPILOT_ROLE_TOOLSETS.get(request.agentRole)
            if toolset is None or request.tool not in toolset:
                return _decision(request, "DENY", "role_denied", duration_ms)

        if request.actorId != identity.user_id:
            return _decision(request, "DENY", "out_of_scope", duration_ms)
        if request.customerId not in identity.customer_ids:
            return _decision(request, "DENY", "out_of_scope", duration_ms)

        if (
            active_budget.usedToolCalls >= active_budget.maxToolCalls
            or active_budget.elapsedMs >= active_budget.maxDurationSeconds * 1000
        ):
            return _decision(request, "STOP", "message_budget_exhausted", duration_ms)
        return _decision(request, "ALLOW", "allowed", duration_ms)

    @staticmethod
    def available_actions(
        roles: Iterable[str] | Identity,
        target_kind: str,
        status: str,
        *,
        is_owner: bool = True,
    ) -> list[str]:
        role_set = _roles(roles)
        if not is_owner or status != "PROPOSED":
            return []
        if not (role_set & set(COPILOT_CHAT_ROLES)):
            return []
        actions: list[str] = []
        if role_set & APPLY_ROLES.get(target_kind, frozenset()):
            actions.append("APPLY")
        actions.append("DISCARD")
        return actions


authorize = CopilotPolicy.authorize
available_actions = CopilotPolicy.available_actions


def can_apply(roles: Iterable[str] | Identity, target_kind: str) -> bool:
    role_set = _roles(roles)
    return bool(
        (role_set & set(COPILOT_CHAT_ROLES))
        and (role_set & APPLY_ROLES.get(target_kind, frozenset()))
    )


def decision_payload(decision: CopilotPolicyDecision) -> dict[str, Any]:
    """Only the six contract fields, safe for tool_calls and audit."""
    return decision.model_dump(mode="json")


__all__ = [
    "APPLY_ROLES",
    "BUILTIN_TOOL_ALLOWLIST",
    "COPILOT_CHAT_ROLES",
    "COPILOT_MESSAGE_BUDGET_V1",
    "COPILOT_TOOL_ROLES",
    "DELIVER_TOOLS",
    "EXTERNAL_EXECUTE_TOOLS",
    "FORBIDDEN_CLASSES",
    "HUMAN_ONLY_TOOLS",
    "PROPOSE_TOOLS",
    "PUBLISH_TOOLS",
    "READ_TOOLS",
    "TOOL_CLASSES",
    "CopilotMessageBudget",
    "CopilotPolicy",
    "CopilotPolicyDecision",
    "CopilotToolRequest",
    "authorize",
    "available_actions",
    "can_apply",
    "decision_payload",
]
