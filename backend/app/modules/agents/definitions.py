"""Immutable agent definitions and their append-only human approval (M7-C).

A definition version is one row. A new version is a new row; nothing rewrites
an old one. The row is written only as `PROPOSED`; the effective `APPROVED`
status and `approvedBy` are derived from append-only `governance.audit_events`
decisions, so an agent cannot approve itself and the author cannot review their
own definition.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.locking import lock_decision
from app.core.policy import require_customer_access, require_role
from app.modules.agents import guardrails
from app.modules.agents.guardrails import (
    MAX_NAME,
    MAX_SKILLS,
    MAX_SYSTEM_PROMPT,
    MAX_TOOLS,
)
from app.modules.agents.skills import SkillRef, require_approved_skill
from app.modules.audit.service import record as record_audit

AgentRole = Literal[
    "intel_ingest_triager",
    "field_onboarding",
    "hypothesis_generator",
    "hunt_planner",
    "log_parser",
    "field_mapper",
]
DefinitionStatus = Literal["PROPOSED", "APPROVED"]
Decision = Literal["ACCEPT", "REJECT"]

# The M7-C fixed tuple keeps its four rows: the shared fixture and its contract
# test bind these names and their order. `AGENT_ROLE_NAMES` is the full set the
# 0043 database CHECK accepts; every new definition is validated against it.
AGENT_ROLES: tuple[str, ...] = (
    "intel_ingest_triager",
    "field_onboarding",
    "hypothesis_generator",
    "hunt_planner",
)
AGENT_ROLE_NAMES: tuple[str, ...] = (*AGENT_ROLES, "log_parser", "field_mapper")
PROPOSED_ACTION = "AGENT_DEFINITION_PROPOSED"
APPROVED_ACTION = "AGENT_DEFINITION_APPROVED"
REJECTED_ACTION = "AGENT_DEFINITION_REJECTED"
DENIED_ACTION = "AGENT_DEFINITION_REVIEW_DENIED"
ENABLED_ACTION = "AGENT_DEFINITION_ENABLED"
MAX_RATIONALE = 2000

_ACTION_STATUS: dict[str, DefinitionStatus] = {
    APPROVED_ACTION: "APPROVED",
    REJECTED_ACTION: "PROPOSED",
}


class SelfReviewDenied(ForbiddenError):
    """The author tried to review their own definition; audited separately."""


class AgentDefinitionIn(BaseModel):
    """A bounded definition body; provider/protocol/spend keys are refused."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME)
    role: AgentRole
    systemPrompt: str = Field(min_length=1, max_length=MAX_SYSTEM_PROMPT)
    skills: list[SkillRef] = Field(default_factory=list, max_length=MAX_SKILLS)
    model: str = Field(min_length=1, max_length=guardrails.MAX_MODEL)
    toolAllowlist: list[str] = Field(min_length=1, max_length=MAX_TOOLS)
    customerScope: str = Field(min_length=36, max_length=36)
    guardrails: dict[str, Any]
    outputSchema: dict[str, Any]

    @field_validator("skills")
    @classmethod
    def _unique_skills(cls, values: list[SkillRef]) -> list[SkillRef]:
        keys = [(str(item.skillId), item.version) for item in values]
        if len(keys) != len(set(keys)):
            raise ValueError("skill references must be unique")
        return values

    def validated(self) -> AgentDefinitionIn:
        guardrails.validate_name(self.name)
        guardrails.validate_system_prompt(self.systemPrompt)
        guardrails.validate_model(self.model)
        guardrails.validate_tool_allowlist(self.toolAllowlist, self.role)
        guardrails.validate_guardrails(self.guardrails)
        guardrails.validate_closed_schema(self.outputSchema)
        return self


class AgentDefinitionOut(AgentDefinitionIn):
    """`id` is the stable logical definition id; `version` picks the row."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    version: int = Field(ge=1)
    status: DefinitionStatus
    approvedBy: uuid.UUID | None = None
    createdAt: datetime


class DefinitionDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedVersion: int = Field(ge=1)
    decision: Decision
    rationale: str = Field(default="", max_length=MAX_RATIONALE)


class AgentEnabledIn(BaseModel):
    """The only mutable part of an agent: a separate toggle row."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


class AgentEnabledOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definitionId: uuid.UUID
    enabled: bool
    updatedAt: datetime | None = None


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _require_scope(
    identity: Identity, customer_id: uuid.UUID, customer_scope: str
) -> None:
    """A definition may only target the tenant it is created under (404)."""
    try:
        scope = uuid.UUID(customer_scope)
    except ValueError as exc:
        raise ValidationError("customerScope must be a UUID") from exc
    if scope != customer_id:
        raise NotFoundError("Customer scope not found")


def _rows(
    session: Session,
    customer_id: uuid.UUID,
    *,
    definition_id: uuid.UUID | None = None,
) -> Sequence[Mapping[Any, Any]]:
    return (
        session.execute(
            text(
                "SELECT revision_id, customer_id, definition_id, version, name, "
                "role, system_prompt, skills, model, tool_allowlist, "
                "customer_scope, guardrails, output_schema, status, created_by, "
                "created_at FROM agents.authorized_definitions("
                "CAST(:ids AS uuid[])) "
                "WHERE (CAST(:definition_id AS uuid) IS NULL "
                "OR definition_id = CAST(:definition_id AS uuid)) "
                "ORDER BY definition_id, version DESC"
            ),
            {"ids": [customer_id], "definition_id": definition_id},
        )
        .mappings()
        .all()
    )


def _row(
    session: Session,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    version: int | None = None,
) -> Mapping[Any, Any] | None:
    rows = _rows(session, customer_id, definition_id=definition_id)
    if version is None:
        return rows[0] if rows else None
    for row in rows:
        if int(row["version"]) == version:
            return row
    return None


def _decisions(
    session: Session, customer_id: uuid.UUID, definition_id: uuid.UUID
) -> dict[int, tuple[DefinitionStatus, uuid.UUID | None]]:
    result = session.execute(
        text(
            "SELECT action, actor_id, payload->>'version' AS version "
            "FROM governance.audit_events "
            "WHERE customer_id = :customer_id "
            "AND object_type = 'agent_definition' AND object_id = :object_id "
            "AND action IN (:approved, :rejected) "
            "ORDER BY occurred_at, id"
        ),
        {
            "customer_id": customer_id,
            "object_id": definition_id,
            "approved": APPROVED_ACTION,
            "rejected": REJECTED_ACTION,
        },
    ).mappings().all()
    latest: dict[int, tuple[DefinitionStatus, uuid.UUID | None]] = {}
    for row in result:
        raw_version = row["version"]
        if raw_version is None:
            continue
        status = _ACTION_STATUS.get(str(row["action"]))
        if status is None:
            continue
        latest[int(raw_version)] = (status, cast(uuid.UUID, row["actor_id"]))
    return latest


def _out(
    row: Mapping[Any, Any],
    decisions: Mapping[int, tuple[DefinitionStatus, uuid.UUID | None]],
) -> AgentDefinitionOut:
    version = int(row["version"])
    status, approved_by = decisions.get(version, ("PROPOSED", None))
    role = cast(AgentRole, row["role"])
    tools = list(cast(Sequence[str], row["tool_allowlist"]))
    # A row written before this ticket, or by any other path, is re-checked
    # against its role on read: a foreign tool is a 403, never a quiet pass.
    guardrails.validate_tool_allowlist(tools, role)
    return AgentDefinitionOut(
        id=cast(uuid.UUID, row["definition_id"]),
        version=version,
        name=str(row["name"]),
        role=role,
        systemPrompt=str(row["system_prompt"]),
        skills=[
            SkillRef(skillId=uuid.UUID(str(item["skillId"])), version=int(item["version"]))
            for item in cast(Sequence[Mapping[Any, Any]], row["skills"])
        ],
        model=str(row["model"]),
        toolAllowlist=tools,
        customerScope=str(row["customer_scope"]),
        guardrails=cast(dict[str, Any], row["guardrails"]),
        outputSchema=cast(dict[str, Any], row["output_schema"]),
        status=status,
        approvedBy=approved_by,
        createdAt=cast(datetime, row["created_at"]),
    )


def _insert(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    version: int,
    body: AgentDefinitionIn,
) -> AgentDefinitionOut:
    for ref in body.skills:
        require_approved_skill(session, customer_id=customer_id, ref=ref)
    session.execute(
        text(
            "INSERT INTO agents.agent_definitions ("
            "customer_id, definition_id, version, name, role, system_prompt, "
            "skills, model, tool_allowlist, customer_scope, guardrails, "
            "output_schema, status, created_by) VALUES ("
            ":customer_id, :definition_id, :version, :name, :role, :prompt, "
            "CAST(:skills AS jsonb), :model, :tools, :scope, "
            "CAST(:guardrails AS jsonb), CAST(:output_schema AS jsonb), "
            "'PROPOSED', :created_by)"
        ),
        {
            "customer_id": customer_id,
            "definition_id": definition_id,
            "version": version,
            "name": body.name,
            "role": body.role,
            "prompt": body.systemPrompt,
            "skills": json.dumps(
                [
                    {"skillId": str(ref.skillId), "version": ref.version}
                    for ref in body.skills
                ],
                sort_keys=True,
                separators=(",", ":"),
            ),
            "model": body.model,
            "tools": body.toolAllowlist,
            "scope": uuid.UUID(body.customerScope),
            "guardrails": json.dumps(
                body.guardrails, sort_keys=True, separators=(",", ":")
            ),
            "output_schema": json.dumps(
                body.outputSchema, sort_keys=True, separators=(",", ":")
            ),
            "created_by": identity.user_id,
        },
    )
    row = _row(session, customer_id, definition_id, version)
    if row is None:
        raise RuntimeError("the definition was not readable after insert")
    record_audit(
        session,
        actor_id=identity.user_id,
        action=PROPOSED_ACTION,
        object_type="agent_definition",
        object_id=definition_id,
        customer_id=customer_id,
        payload={
            "version": version,
            "role": body.role,
            "model": body.model,
            "promptDigest": guardrails.prompt_digest(body.systemPrompt),
        },
    )
    return _out(row, {})


def create_definition(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    body: AgentDefinitionIn,
) -> AgentDefinitionOut:
    """Create version 1 of a definition; it is `PROPOSED` until a human decides."""
    _ids(identity, customer_id)
    body.validated()
    _require_scope(identity, customer_id, body.customerScope)
    return _insert(
        session,
        identity,
        customer_id=customer_id,
        definition_id=uuid.uuid4(),
        version=1,
        body=body,
    )


def create_version(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    body: AgentDefinitionIn,
) -> AgentDefinitionOut:
    """Append the next immutable version; the previous row is never touched."""
    _ids(identity, customer_id)
    body.validated()
    _require_scope(identity, customer_id, body.customerScope)
    latest = _row(session, customer_id, definition_id)
    if latest is None:
        raise NotFoundError("Agent definition not found")
    return _insert(
        session,
        identity,
        customer_id=customer_id,
        definition_id=definition_id,
        version=int(latest["version"]) + 1,
        body=body,
    )


def get_definition(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    version: int | None = None,
) -> AgentDefinitionOut:
    _ids(identity, customer_id)
    row = _row(session, customer_id, definition_id, version)
    if row is None:
        raise NotFoundError("Agent definition not found")
    return _out(row, _decisions(session, customer_id, definition_id))


def list_definitions(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[AgentDefinitionOut]:
    _ids(identity, customer_id)
    latest: dict[uuid.UUID, Mapping[Any, Any]] = {}
    for row in _rows(session, customer_id):
        latest.setdefault(cast(uuid.UUID, row["definition_id"]), row)
    return [
        _out(row, _decisions(session, customer_id, definition_id))
        for definition_id, row in latest.items()
    ]


def _enabled_row(
    session: Session, customer_id: uuid.UUID, definition_id: uuid.UUID
) -> Mapping[Any, Any] | None:
    return (
        session.execute(
            text(
                "SELECT definition_id, enabled, updated_at "
                "FROM agents.authorized_agent_enabled(CAST(:ids AS uuid[])) "
                "WHERE definition_id = CAST(:definition_id AS uuid)"
            ),
            {"ids": [customer_id], "definition_id": definition_id},
        )
        .mappings()
        .first()
    )


def _enabled_out(
    row: Mapping[Any, Any] | None, definition_id: uuid.UUID
) -> AgentEnabledOut:
    # No row means the definition has never been toggled: the default is on.
    if row is None:
        return AgentEnabledOut(definitionId=definition_id, enabled=True)
    return AgentEnabledOut(
        definitionId=cast(uuid.UUID, row["definition_id"]),
        enabled=bool(row["enabled"]),
        updatedAt=cast(datetime | None, row["updated_at"]),
    )


def definition_enabled(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
) -> AgentEnabledOut:
    """Read the toggle through the 0043 projection; absent means enabled."""
    _ids(identity, customer_id)
    if _row(session, customer_id, definition_id) is None:
        raise NotFoundError("Agent definition not found")
    return _enabled_out(
        _enabled_row(session, customer_id, definition_id), definition_id
    )


def set_definition_enabled(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    body: AgentEnabledIn,
) -> AgentEnabledOut:
    """Toggle an agent without touching any immutable definition version."""
    _ids(identity, customer_id)
    require_role(identity, "REVIEWER")
    if _row(session, customer_id, definition_id) is None:
        raise NotFoundError("Agent definition not found")
    session.execute(
        text(
            "SELECT agents.set_agent_enabled("
            "CAST(:customer_id AS uuid), CAST(:definition_id AS uuid), :enabled)"
        ),
        {
            "customer_id": customer_id,
            "definition_id": definition_id,
            "enabled": body.enabled,
        },
    )
    record_audit(
        session,
        actor_id=identity.user_id,
        action=ENABLED_ACTION,
        object_type="agent_definition",
        object_id=definition_id,
        customer_id=customer_id,
        payload={"enabled": body.enabled},
    )
    return _enabled_out(
        _enabled_row(session, customer_id, definition_id), definition_id
    )


def decide_definition(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    request: DefinitionDecisionRequest,
) -> AgentDefinitionOut:
    """Append one human decision under CAS; the immutable row is untouched."""
    _ids(identity, customer_id)
    require_role(identity, "REVIEWER")
    lock_decision(
        session,
        customer_id=customer_id,
        kind="agent_definition",
        object_id=definition_id,
    )
    row = _row(session, customer_id, definition_id, request.expectedVersion)
    if row is None:
        raise NotFoundError("Agent definition not found")
    if int(row["version"]) != request.expectedVersion:
        raise ConflictError(message="Stale definition version")
    author = cast(uuid.UUID, row["created_by"])
    if author == identity.user_id:
        raise SelfReviewDenied("The author cannot review their own definition")
    decisions = _decisions(session, customer_id, definition_id)
    if request.expectedVersion in decisions:
        raise ConflictError(message="This definition version already has a decision")
    action = (
        APPROVED_ACTION if request.decision == "ACCEPT" else REJECTED_ACTION
    )
    record_audit(
        session,
        actor_id=identity.user_id,
        action=action,
        object_type="agent_definition",
        object_id=definition_id,
        customer_id=customer_id,
        payload={
            "version": request.expectedVersion,
            "decision": request.decision,
            "rationale": request.rationale,
            "authorId": str(author),
        },
    )
    updated = _decisions(session, customer_id, definition_id)
    return _out(row, updated)


def assert_definition_approved(
    session: Session,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    version: int,
) -> AgentDefinitionOut:
    """A worker or a run may only use a version a human approved (409)."""
    row = _row(session, customer_id, definition_id, version)
    if row is None:
        raise NotFoundError("Agent definition not found")
    out = _out(row, _decisions(session, customer_id, definition_id))
    if out.status != "APPROVED":
        raise ConflictError(message="Agent definition is not approved")
    return out


__all__ = [
    "AGENT_ROLES",
    "AGENT_ROLE_NAMES",
    "APPROVED_ACTION",
    "DENIED_ACTION",
    "ENABLED_ACTION",
    "PROPOSED_ACTION",
    "REJECTED_ACTION",
    "AgentDefinitionIn",
    "AgentDefinitionOut",
    "AgentEnabledIn",
    "AgentEnabledOut",
    "AgentRole",
    "DefinitionDecisionRequest",
    "DefinitionStatus",
    "SelfReviewDenied",
    "assert_definition_approved",
    "create_definition",
    "create_version",
    "decide_definition",
    "definition_enabled",
    "get_definition",
    "list_definitions",
    "set_definition_enabled",
]
