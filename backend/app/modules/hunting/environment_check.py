"""Deterministic environment check: declared telemetry vs synthetic requirements.

`evaluate` is pure over the snapshot it was built with: it sorts gaps by
(kind, name), calls no model and no provider and opens no socket. `from_session`
builds that snapshot from two server-scoped projections only:
`m6.authorized_declarations` (the customer's head revision) and
`m6.authorized_requirements` (the shared synthetic catalog).

A digest that is not the head is stale and raises a conflict (409), matching the
declaration service. When the customer has no declaration at all nothing can be
compared: the check returns `BLOCKED_TELEMETRY` with a `STALE_DECLARATION` gap
and the caller must not generate a proposal.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.core.errors import ValidationError as AppValidationError
from app.modules.customers.environment import (
    DeclarationSummaryOut,
    latest_declaration,
)
from app.modules.hunting.technique_requirements import (
    TechniqueRequirement,
    load_requirements,
)

EnvironmentStatus = Literal["READY", "BLOCKED_TELEMETRY"]
EnvironmentGapKind = Literal[
    "MISSING_SOURCE",
    "MISSING_FIELD",
    "UNKNOWN_TECHNIQUE",
    "STALE_DECLARATION",
]

MAX_TECHNIQUE_ID = 64
MAX_GAP_NAME = 120
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


class EnvironmentGap(BaseModel):
    """One named shortfall; `name` is a declared name, never provider detail."""

    model_config = ConfigDict(extra="forbid")

    kind: EnvironmentGapKind
    name: str = Field(min_length=1, max_length=MAX_GAP_NAME)


class EnvironmentResult(BaseModel):
    """Frozen consumer contract for M6-R4-C; unknown keys are refused."""

    model_config = ConfigDict(extra="forbid")

    status: EnvironmentStatus
    gaps: list[EnvironmentGap]
    declarationDigest: str = Field(min_length=64, max_length=64)
    techniqueId: str = Field(min_length=1, max_length=MAX_TECHNIQUE_ID)


class EnvironmentResultPort(Protocol):
    """The frozen protocol C codes against; D wires the concrete class."""

    def evaluate(
        self, techniqueId: str, declarationDigest: str
    ) -> EnvironmentResult: ...


class EnvironmentCheck:
    """A read-only snapshot; construct it with `from_session` in production."""

    def __init__(
        self,
        *,
        requirements: Mapping[str, TechniqueRequirement],
        head: DeclarationSummaryOut | None,
    ) -> None:
        self._requirements = dict(requirements)
        self._head = head

    @classmethod
    def from_session(
        cls,
        session: Session,
        *,
        customer_id: uuid.UUID,
        allowed_customer_ids: Sequence[uuid.UUID],
    ) -> EnvironmentCheck:
        """Read the head declaration and the catalog through definer projections."""
        head = latest_declaration(
            session,
            customer_id=customer_id,
            allowed_customer_ids=allowed_customer_ids,
        )
        return cls(requirements=load_requirements(session), head=head)

    def evaluate(self, techniqueId: str, declarationDigest: str) -> EnvironmentResult:
        """Return READY or BLOCKED_TELEMETRY with gaps sorted by (kind, name)."""
        technique_id = _bounded_technique(techniqueId)
        digest = _bounded_digest(declarationDigest)
        head = self._head

        if head is None:
            return _result(
                "BLOCKED_TELEMETRY",
                [EnvironmentGap(kind="STALE_DECLARATION", name=digest)],
                digest,
                technique_id,
            )
        if head.declarationDigest != digest:
            raise ConflictError("Stale declaration: a newer revision exists")

        requirement = self._requirements.get(technique_id)
        if requirement is None:
            return _result(
                "BLOCKED_TELEMETRY",
                [EnvironmentGap(kind="UNKNOWN_TECHNIQUE", name=technique_id)],
                digest,
                technique_id,
            )

        missing_sources = sorted(
            set(requirement.requiredSources) - set(head.sourceNames)
        )
        missing_fields = sorted(set(requirement.requiredFields) - set(head.fieldNames))
        gaps = [
            EnvironmentGap(kind="MISSING_SOURCE", name=name)
            for name in missing_sources
        ] + [
            EnvironmentGap(kind="MISSING_FIELD", name=name) for name in missing_fields
        ]
        gaps.sort(key=lambda gap: (gap.kind, gap.name))
        status: EnvironmentStatus = "BLOCKED_TELEMETRY" if gaps else "READY"
        return _result(status, gaps, digest, technique_id)


def _bounded_technique(value: str) -> str:
    if not 1 <= len(value) <= MAX_TECHNIQUE_ID:
        raise AppValidationError("Technique id is out of bounds")
    return value


def _bounded_digest(value: str) -> str:
    if _SHA256_HEX.fullmatch(value) is None:
        raise AppValidationError("Declaration digest is not a sha256 hex digest")
    return value


def _result(
    status: EnvironmentStatus,
    gaps: list[EnvironmentGap],
    digest: str,
    technique_id: str,
) -> EnvironmentResult:
    return EnvironmentResult(
        status=status,
        gaps=gaps,
        declarationDigest=digest,
        techniqueId=technique_id,
    )
