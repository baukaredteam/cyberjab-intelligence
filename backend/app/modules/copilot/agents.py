"""Copilot agent selector: built-in router plus APPROVED+enabled definitions."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.policy import require_customer_access
from app.modules.agents.definitions import (
    AgentDefinitionOut,
    definition_enabled,
    list_definitions,
)
from app.modules.copilot.contracts import CopilotAgentOut
from app.modules.copilot.policy import BUILTIN_TOOL_ALLOWLIST

COPILOT_CAPABLE_ROLES: tuple[str, ...] = (
    "hypothesis_generator",
    "hunt_planner",
    "field_onboarding",
    "field_mapper",
)

COPILOT_ROLE_TOOLSETS: dict[str, frozenset[str]] = {
    "hypothesis_generator": frozenset(
        {
            "explain_relevance",
            "object_status",
            "recommend_fields",
            "surface_run_artifact",
            "generate_hypothesis",
            "draft_note",
        }
    ),
    "hunt_planner": frozenset(
        {
            "explain_relevance",
            "object_status",
            "recommend_fields",
            "surface_run_artifact",
            "draft_note",
        }
    ),
    "field_onboarding": frozenset(
        {"object_status", "recommend_fields", "draft_field_mapping", "draft_note"}
    ),
    "field_mapper": frozenset({"object_status", "draft_field_mapping"}),
}

BUILTIN_AGENT_KEY = "copilot"

BUILTIN_AGENT = CopilotAgentOut(
    agentKey=BUILTIN_AGENT_KEY,
    kind="BUILTIN",
    role=BUILTIN_AGENT_KEY,
    displayName="Copilot",
    enabled=True,
    chatCapable=True,
)


def _selection_key(definition: AgentDefinitionOut) -> tuple[int, datetime, str]:
    return (definition.version, definition.createdAt, str(definition.id))


def _builtin_agent() -> CopilotAgentOut:
    return CopilotAgentOut(
        agentKey=BUILTIN_AGENT_KEY,
        kind="BUILTIN",
        role=BUILTIN_AGENT_KEY,
        displayName="Copilot",
        enabled=True,
        chatCapable=True,
    )


def list_copilot_agents(
    session: Session, identity: Identity, customer_id: uuid.UUID
) -> list[CopilotAgentOut]:
    """Built-in copilot first, then APPROVED+enabled definitions of 4 roles."""
    require_customer_access(identity, customer_id)
    definitions = list_definitions(session, identity, customer_id=customer_id)
    best: dict[str, AgentDefinitionOut] = {}
    for definition in definitions:
        role = str(definition.role)
        if definition.status != "APPROVED" or role not in COPILOT_CAPABLE_ROLES:
            continue
        enabled = definition_enabled(
            session, identity, customer_id=customer_id, definition_id=definition.id
        )
        if not enabled.enabled:
            continue
        current = best.get(role)
        if current is None or _selection_key(definition) > _selection_key(current):
            best[role] = definition
    result = [_builtin_agent()]
    for role in COPILOT_CAPABLE_ROLES:
        selected = best.get(role)
        if selected is None:
            continue
        result.append(
            CopilotAgentOut(
                agentKey=role,
                kind="DEFINITION",
                role=role,
                displayName=selected.name,
                definitionId=selected.id,
                definitionVersion=selected.version,
                enabled=True,
                chatCapable=True,
            )
        )
    return result


def find_copilot_agent(
    items: Sequence[CopilotAgentOut], agent_key: str
) -> CopilotAgentOut | None:
    return next((item for item in items if item.agentKey == agent_key), None)


def agent_tool_allowed(agent_key: str, tool: str) -> bool:
    if agent_key == BUILTIN_AGENT_KEY:
        return tool in BUILTIN_TOOL_ALLOWLIST
    return tool in COPILOT_ROLE_TOOLSETS.get(agent_key, frozenset())


__all__ = [
    "BUILTIN_AGENT",
    "BUILTIN_AGENT_KEY",
    "BUILTIN_TOOL_ALLOWLIST",
    "COPILOT_CAPABLE_ROLES",
    "COPILOT_ROLE_TOOLSETS",
    "agent_tool_allowed",
    "find_copilot_agent",
    "list_copilot_agents",
]
