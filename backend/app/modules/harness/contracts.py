"""Immutable harness contracts, canonical digests and bounded API DTOs.

Every artifact body is a frozen Pydantic model (`extra="forbid"`), validated
before it reaches `harness.artifacts`, and addressed by
`sha256(canonical JSON body)`. No contract carries raw logs, credentials or
`vault://` references; forbidden keys are refused recursively.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError

SCHEMA_VERSION = 1
STAGE_SET_VERSION = "harness-v1"
DIGEST_PATTERN = r"^[0-9a-f]{64}$"

DigestStr = Annotated[str, Field(min_length=64, max_length=64, pattern=DIGEST_PATTERN)]
NonNegativeInt = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)]
BoundedText = Annotated[str, Field(min_length=1, max_length=200)]

TriggerKind = Literal["REPORT_REVISION", "ANALYST_QUESTION", "PRIOR_OUTCOME"]
RelevanceOutcome = Literal["MATCH", "UNKNOWN", "NO_MATCH"]
RunStatus = Literal[
    "RUNNING", "WAITING_HUMAN", "COMPLETED", "CANCELLED", "FAILED", "NO_GO"
]
RunStage = Literal["S0", "S1", "S2", "S3", "S4", "H1", "S6", "H2", "S7", "H3", "DONE"]
EventStage = Literal[
    "S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2", "H3", "POLICY", "ORCH"
]
EventType = Literal[
    "RUN_CREATED",
    "STAGE_STARTED",
    "ARTIFACT_APPENDED",
    "GATE_RESULT",
    "TOOL_DECISION",
    "HUMAN_DECISION",
    "STAGE_FAILED",
    "RUN_FINISHED",
    "KILLED",
    "CANCELLED",
]
ActorKind = Literal["USER", "AGENT", "SYSTEM"]
ArtifactStage = Literal["S0", "S1", "S2", "S3", "S4", "S4_VIEW", "S6", "S7"]
ArtifactType = Literal[
    "RUN_CONTEXT",
    "INTEL_BRIEF",
    "HYPOTHESIS_PROPOSAL",
    "HUNT_PLAN",
    "QUERY_DRAFT",
    "HUNT_HYPOTHESIS_CARD_VIEW",
    "HUNT_OUTCOME",
    "HUNT_REPORT_DRAFT",
    "MEMORY_CANDIDATE",
]
ArtifactStatus = Literal["PROPOSED", "ACCEPTED", "REJECTED", "SUPERSEDED"]
GateName = Literal["G0", "G1", "G2", "G3", "G4", "G5", "H1", "H2", "H3"]
GateOutcome = Literal[
    "PASS",
    "FAIL",
    "NEEDS_CONTEXT",
    "SKIP",
    "GO",
    "CONDITIONAL",
    "NO_GO",
    "INCONCLUSIVE",
    "ESCALATE",
    "ACCEPT",
    "REJECT",
    "REQUEST_CHANGES",
]

_FORBIDDEN_KEYS = frozenset(
    {
        "provider",
        "providername",
        "provider_name",
        "protocol",
        "spend",
        "rawerror",
        "raw_error",
        "credential",
        "credentials",
        "password",
        "secret",
        "apikey",
        "api_key",
        "token",
    }
)


class HarnessModel(BaseModel):
    """Frozen base for every harness contract and DTO."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def canonical_body(value: BaseModel | Mapping[str, Any]) -> str:
    """Canonical JSON (sorted keys, compact separators, UTF-8) of an object body."""
    payload: object = (
        value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    )
    if not isinstance(payload, Mapping):
        raise ValidationError("canonical body must be a JSON object")
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def digest_body(value: BaseModel | Mapping[str, Any]) -> str:
    """SHA-256 hex digest of the canonical JSON body."""
    return hashlib.sha256(canonical_body(value).encode("utf-8")).hexdigest()


def assert_safe_value(value: object) -> None:
    """Refuse forbidden keys and vault references anywhere in a JSON value."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValidationError("payload keys must be strings")
            if key.lower() in _FORBIDDEN_KEYS:
                raise ValidationError("payload contains a forbidden key")
            assert_safe_value(item)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            assert_safe_value(item)
        return
    if isinstance(value, str):
        if "vault://" in value:
            raise ValidationError("payload cannot carry a vault reference")
        return
    if isinstance(value, (int, float, bool)) or value is None:
        return
    raise ValidationError("payload must contain JSON values only")


def sqlstate(exc: BaseException) -> str | None:
    """Return the PostgreSQL SQLSTATE of a wrapped DBAPI error when present."""
    orig = getattr(exc, "orig", None)
    state = getattr(orig, "sqlstate", None)
    return str(state) if state is not None else None


class TriggerRef(HarnessModel):
    """Trigger pins: ids and digests only, no free text."""

    reportId: uuid.UUID | None = None
    reportRevisionId: uuid.UUID | None = None
    reportDigest: DigestStr | None = None
    analystQuestionDigest: DigestStr | None = None
    priorOutcomeId: uuid.UUID | None = None
    priorOutcomeDigest: DigestStr | None = None

    def present(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


_TRIGGER_FIELDS: dict[str, frozenset[str]] = {
    "REPORT_REVISION": frozenset(
        {"reportId", "reportRevisionId", "reportDigest"}
    ),
    "ANALYST_QUESTION": frozenset({"analystQuestionDigest"}),
    "PRIOR_OUTCOME": frozenset({"priorOutcomeId", "priorOutcomeDigest"}),
}


def validate_trigger_pair(kind: TriggerKind, ref: TriggerRef) -> None:
    expected = _TRIGGER_FIELDS[kind]
    if frozenset(ref.present()) != expected:
        raise ValueError(f"triggerRef must pin exactly {sorted(expected)} for {kind}")


def trigger_digest(ref: TriggerRef) -> str:
    return digest_body(ref.present())


class RunContextTrigger(HarnessModel):
    kind: TriggerKind
    ref: TriggerRef
    triggerDigest: DigestStr

    @model_validator(mode="after")
    def _check(self) -> Self:
        validate_trigger_pair(self.kind, self.ref)
        if self.triggerDigest != trigger_digest(self.ref):
            raise ValueError("triggerDigest does not match triggerRef")
        return self


class RelevanceAssessment(HarnessModel):
    outcome: RelevanceOutcome
    ruleVersion: str = Field(
        min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$"
    )
    factors: tuple[BoundedText, ...] = ()

    @field_validator("factors", mode="after")
    @classmethod
    def _normalize_factors(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        ordered = tuple(sorted(set(value)))
        if len(ordered) > 32:
            raise ValueError("too many relevance factors")
        return ordered


class Scope(HarnessModel):
    assets: tuple[BoundedText, ...] = ()
    segments: tuple[BoundedText, ...] = ()
    exclusions: tuple[BoundedText, ...] = ()

    @field_validator("assets", "segments", "exclusions", mode="after")
    @classmethod
    def _normalize_list(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        ordered = tuple(sorted(set(value)))
        if len(ordered) > 100:
            raise ValueError("scope list is too long")
        return ordered


class BudgetSpec(HarnessModel):
    maxTokens: NonNegativeInt
    maxCost: Annotated[float, Field(ge=0, le=1_000_000_000, allow_inf_nan=False)]
    maxToolCalls: NonNegativeInt
    maxStages: NonNegativeInt


class BudgetSpent(HarnessModel):
    maxTokens: int = 0
    maxCost: float = 0.0
    maxToolCalls: int = 0
    maxStages: int = 0


class RunContext(HarnessModel):
    """S0 artifact: pins the run to one tenant, report revision and budget."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    trigger: RunContextTrigger
    reportId: uuid.UUID | None = None
    reportRevisionId: uuid.UUID | None = None
    reportDigest: DigestStr | None = None
    profileRevisionId: uuid.UUID
    profileDigest: DigestStr
    inventoryRevisionId: uuid.UUID
    inventoryDigest: DigestStr
    relevance: RelevanceAssessment
    scope: Scope
    budget: BudgetSpec
    stageSetVersion: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _check_pins(self) -> Self:
        report_pins = (self.reportId, self.reportRevisionId, self.reportDigest)
        if any(pin is None for pin in report_pins) and not all(
            pin is None for pin in report_pins
        ):
            raise ValueError("report pins must be all set or all null")
        if self.trigger.kind == "REPORT_REVISION":
            ref = self.trigger.ref
            if report_pins != (ref.reportId, ref.reportRevisionId, ref.reportDigest):
                raise ValueError("report pins must match the report trigger")
        return self


class RunCreateRequest(HarnessModel):
    triggerKind: TriggerKind
    triggerRef: TriggerRef
    budgetLimits: BudgetSpec = Field(
        default_factory=lambda: BudgetSpec(
            maxTokens=0, maxCost=0.0, maxToolCalls=8, maxStages=12
        )
    )

    @model_validator(mode="after")
    def _check_trigger(self) -> Self:
        validate_trigger_pair(self.triggerKind, self.triggerRef)
        return self


class AdvanceArtifact(HarnessModel):
    stage: ArtifactStage
    artifactType: ArtifactType
    schemaVersion: Literal[1] = 1
    parentArtifactId: uuid.UUID | None = None
    body: dict[str, Any]


class AdvanceRequest(HarnessModel):
    expectedRevisionId: uuid.UUID
    idempotencyKey: (
        Annotated[
            str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
        ]
        | None
    ) = None
    artifact: AdvanceArtifact | None = None


class CancelRunRequest(HarnessModel):
    reasonCode: Annotated[str, Field(pattern=r"^[A-Z0-9_]{1,64}$")] | None = None


class RunView(HarnessModel):
    id: uuid.UUID
    customerId: uuid.UUID
    triggerKind: TriggerKind
    triggerRef: TriggerRef
    requestedBy: uuid.UUID
    status: RunStatus
    currentStage: RunStage
    revisionId: uuid.UUID
    idempotencyKey: DigestStr
    budgetLimits: BudgetSpec
    budgetSpent: BudgetSpent
    createdAt: datetime
    updatedAt: datetime


class RunEventView(HarnessModel):
    id: uuid.UUID
    customerId: uuid.UUID
    runId: uuid.UUID
    seq: int
    stage: EventStage | None
    eventType: EventType
    artifactId: uuid.UUID | None
    actorId: uuid.UUID | None
    actorKind: ActorKind
    payload: dict[str, Any]
    occurredAt: datetime


class ArtifactView(HarnessModel):
    id: uuid.UUID
    revisionId: uuid.UUID
    customerId: uuid.UUID
    runId: uuid.UUID
    stage: ArtifactStage
    artifactType: ArtifactType
    schemaVersion: int
    parentArtifactId: uuid.UUID | None
    body: dict[str, Any]
    digest: DigestStr
    reportId: uuid.UUID | None
    reportRevisionId: uuid.UUID | None
    reportDigest: DigestStr | None
    profileRevisionId: uuid.UUID | None
    inventoryRevisionId: uuid.UUID | None
    status: ArtifactStatus
    createdBy: uuid.UUID | None
    createdAt: datetime
    updatedAt: datetime


class GateResultView(HarnessModel):
    id: uuid.UUID
    customerId: uuid.UUID
    runId: uuid.UUID
    artifactId: uuid.UUID | None
    gate: GateName
    outcome: GateOutcome
    reasonCode: str | None
    details: dict[str, Any]
    decidedBy: uuid.UUID | None
    decidedAt: datetime


class RunTimelineView(HarnessModel):
    run: RunView
    events: tuple[RunEventView, ...]
    artifacts: tuple[ArtifactView, ...]
    gateResults: tuple[GateResultView, ...]


class AdvanceOut(HarnessModel):
    run: RunView
    replayed: bool
    artifact: ArtifactView | None = None
    gateResult: GateResultView | None = None


class HarnessTenantDenied(NotFoundError):
    """Foreign tenant: 404 before reading anything; denial audit is separate."""

    audit_action = "HARNESS_ACCESS_DENIED"
    reason_code = "TENANT_SCOPE"

    def __init__(self, attempted_customer_id: uuid.UUID) -> None:
        super().__init__("Harness resource not found")
        self.attempted_customer_id: uuid.UUID | None = attempted_customer_id
        self.audit_customer_id: uuid.UUID | None = None
        self.run_id: uuid.UUID | None = None


class HarnessRunNotFound(NotFoundError):
    audit_action = "HARNESS_ACCESS_DENIED"
    reason_code = "RUN_NOT_FOUND"

    def __init__(self, *, customer_id: uuid.UUID, run_id: uuid.UUID) -> None:
        super().__init__("Harness run not found")
        self.attempted_customer_id: uuid.UUID | None = None
        self.audit_customer_id: uuid.UUID | None = customer_id
        self.run_id: uuid.UUID | None = run_id


class HarnessRoleDenied(ForbiddenError):
    audit_action = "HARNESS_ACCESS_DENIED"
    reason_code = "ROLE_DENIED"

    def __init__(
        self, *, customer_id: uuid.UUID, run_id: uuid.UUID | None = None
    ) -> None:
        super().__init__("Role check failed")
        self.attempted_customer_id: uuid.UUID | None = None
        self.audit_customer_id: uuid.UUID | None = customer_id
        self.run_id: uuid.UUID | None = run_id


class HarnessArtifactForbidden(ForbiddenError):
    audit_action = "HARNESS_ADVANCE_BLOCKED"
    reason_code = "ARTIFACT_PIN_FORBIDDEN"

    def __init__(self, *, customer_id: uuid.UUID, run_id: uuid.UUID) -> None:
        super().__init__("Artifact pins are outside the tenant scope")
        self.attempted_customer_id: uuid.UUID | None = None
        self.audit_customer_id: uuid.UUID | None = customer_id
        self.run_id: uuid.UUID | None = run_id


class HarnessAdvanceBlocked(ConflictError):
    audit_action = "HARNESS_ADVANCE_BLOCKED"

    def __init__(
        self,
        reason_code: str,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        audit_action: str | None = None,
        detail: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.reason_code = reason_code
        if audit_action is not None:
            self.audit_action = audit_action
        self.attempted_customer_id: uuid.UUID | None = None
        self.audit_customer_id: uuid.UUID | None = customer_id
        self.run_id: uuid.UUID | None = run_id


class StageArtifactInvalid(ValidationError):
    """A stage artifact does not satisfy its gate contract."""


__all__ = [
    "DIGEST_PATTERN",
    "SCHEMA_VERSION",
    "STAGE_SET_VERSION",
    "ActorKind",
    "AdvanceArtifact",
    "AdvanceOut",
    "AdvanceRequest",
    "ArtifactStage",
    "ArtifactStatus",
    "ArtifactType",
    "ArtifactView",
    "BoundedText",
    "BudgetSpec",
    "BudgetSpent",
    "CancelRunRequest",
    "DigestStr",
    "EventStage",
    "EventType",
    "GateName",
    "GateOutcome",
    "GateResultView",
    "HarnessAdvanceBlocked",
    "HarnessArtifactForbidden",
    "HarnessModel",
    "HarnessRoleDenied",
    "HarnessRunNotFound",
    "HarnessTenantDenied",
    "RelevanceAssessment",
    "RelevanceOutcome",
    "RunContext",
    "RunContextTrigger",
    "RunCreateRequest",
    "RunEventView",
    "RunStage",
    "RunStatus",
    "RunTimelineView",
    "RunView",
    "Scope",
    "StageArtifactInvalid",
    "TriggerKind",
    "TriggerRef",
    "assert_safe_value",
    "canonical_body",
    "digest_body",
    "sqlstate",
    "trigger_digest",
    "validate_trigger_pair",
]
