"""Deterministic role/department/load routing for the M15 orchestrator (M15-05).

Routing is a pure function of ``(customer_id, report, inventory, PIR, active
load, profiles)``: the same pinned revisions, the same profiles and the same
active load always give the same ordered task plan, whatever order the profiles
arrive in. The model never chooses its own role (threat-model category 2); the
plan is computed here from ``role_specialty``, the department the PIR asks for,
the per-profile load cap and the remaining budget.

Two input guards are fail-closed: a profile that belongs to another tenant is
``404`` (a cross-tenant read must never even be routed), and a profile whose
definition version is not ``APPROVED`` is ``409``. Nothing here reads the
database or opens a network connection -- the caller passes plain closed DTOs.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import ConflictError, NotFoundError
from app.modules.agents.workers import BudgetLimits
from app.modules.multiagent.contracts import DIGEST_PATTERN, AgentSpecialty

DEFAULT_PER_PROFILE_CAP: Final[int] = 1
REASON_ROLE_MATCH: Final[str] = "ROLE_MATCH"
REASON_ROLE_DEPARTMENT_MATCH: Final[str] = "ROLE_DEPARTMENT_MATCH"


class RoutingCandidate(BaseModel):
    """One profile the store returned, before the routing checks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customerId: uuid.UUID
    profileId: uuid.UUID
    version: int = Field(ge=1)
    definitionVersion: int = Field(ge=1)
    roleSpecialty: AgentSpecialty
    definitionApproved: bool
    departments: tuple[str, ...] = ()


class RoutingRequest(BaseModel):
    """The pinned routing input for one candidate run."""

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
    requiredSpecialties: tuple[AgentSpecialty, ...] = Field(min_length=1, max_length=4)
    departments: tuple[str, ...] = ()
    activeTasks: Mapping[uuid.UUID, int] = Field(default_factory=dict)
    budget: BudgetLimits
    remainingCost: float = Field(ge=0)
    minTaskCost: float = Field(ge=0)
    perProfileCap: int = Field(default=DEFAULT_PER_PROFILE_CAP, ge=1, le=64)


class RoutingDecision(BaseModel):
    """One ordered task: the profile to run and the digest of its input."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profileId: uuid.UUID
    definitionVersion: int
    roleSpecialty: AgentSpecialty
    reasonCode: str
    inputDigest: str = Field(pattern=DIGEST_PATTERN)


def _canonical_digest(value: object) -> str:
    canonical = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate(profiles: Sequence[RoutingCandidate], customer_id: uuid.UUID) -> None:
    for profile in profiles:
        if profile.customerId != customer_id:
            raise NotFoundError("profile is outside the caller tenant")
        if not profile.definitionApproved:
            raise ConflictError(message="Agent definition is not approved")


def _decision_digest(request: RoutingRequest, profile: RoutingCandidate, reason: str) -> str:
    return _canonical_digest(
        {
            "customerId": str(request.customerId),
            "candidateRunId": str(request.candidateRunId),
            "reportDigest": request.reportDigest,
            "inventoryDigest": request.inventoryDigest,
            "pirDigest": request.pirDigest,
            "profileId": str(profile.profileId),
            "profileVersion": profile.version,
            "definitionVersion": profile.definitionVersion,
            "roleSpecialty": profile.roleSpecialty,
            "reasonCode": reason,
        }
    )


def plan_routes(
    *, request: RoutingRequest, profiles: Sequence[RoutingCandidate]
) -> tuple[RoutingDecision, ...]:
    """The deterministic ordered task plan; empty when nothing is affordable."""
    _validate(profiles, request.customerId)
    if request.remainingCost < request.minTaskCost:
        return ()
    required = list(request.requiredSpecialties)
    wanted_departments = set(request.departments)
    eligible = [
        profile
        for profile in profiles
        if profile.roleSpecialty in required
        and (not wanted_departments or wanted_departments & set(profile.departments))
        and request.activeTasks.get(profile.profileId, 0) < request.perProfileCap
    ]
    eligible.sort(
        key=lambda profile: (
            required.index(profile.roleSpecialty),
            request.activeTasks.get(profile.profileId, 0),
            str(profile.profileId),
            profile.version,
        )
    )
    decisions: list[RoutingDecision] = []
    for profile in eligible:
        department_match = bool(wanted_departments & set(profile.departments))
        reason = REASON_ROLE_DEPARTMENT_MATCH if department_match else REASON_ROLE_MATCH
        decisions.append(
            RoutingDecision(
                profileId=profile.profileId,
                definitionVersion=profile.definitionVersion,
                roleSpecialty=profile.roleSpecialty,
                reasonCode=reason,
                inputDigest=_decision_digest(request, profile, reason),
            )
        )
    return tuple(decisions)


def route_snapshot(decisions: Sequence[RoutingDecision]) -> dict[str, Any]:
    """The tenant-free snapshot written to ``candidate_runs.routing_snapshot``."""
    return {
        "decisions": [
            {
                "profileId": str(decision.profileId),
                "definitionVersion": decision.definitionVersion,
                "roleSpecialty": decision.roleSpecialty,
                "reasonCode": decision.reasonCode,
                "inputDigest": decision.inputDigest,
            }
            for decision in decisions
        ]
    }


__all__ = [
    "DEFAULT_PER_PROFILE_CAP",
    "REASON_ROLE_DEPARTMENT_MATCH",
    "REASON_ROLE_MATCH",
    "RoutingCandidate",
    "RoutingDecision",
    "RoutingRequest",
    "plan_routes",
    "route_snapshot",
]
