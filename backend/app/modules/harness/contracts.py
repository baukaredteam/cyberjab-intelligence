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

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    create_model,
    field_validator,
    model_validator,
)

from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.hunting.contracts import (
    TECHNIQUE_ID_PATTERN,
    HuntAdmiralty,
    HuntEvidenceQuote,
    HuntFieldMapping,
    HuntHypothesisCard,
    HuntLinkedAsset,
)
from app.modules.hunting.hypothesis_assessment import (
    HypothesisAssessment,
    StarterHunt,
)

SCHEMA_VERSION = 1
STAGE_SET_VERSION = "harness-v1"
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
REPORT_DISCLAIMER = (
    "внешний отчёт ≠ локальная валидация: выводы охоты ограничены окном и "
    "подтверждённым покрытием; внешние данные не подтверждают компрометацию."
)
ESCALATION_HEADING = "ESCALATION — SUSPICIOUS_SECURITY_EVENT"

DigestStr = Annotated[str, Field(min_length=64, max_length=64, pattern=DIGEST_PATTERN)]
NonNegativeInt = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)]
BoundedText = Annotated[str, Field(min_length=1, max_length=200)]
StageText = Annotated[str, Field(min_length=1, max_length=2000)]
ReviewNoteStr = Annotated[str, Field(min_length=1, max_length=500)]
TechniqueIdStr = Annotated[str, Field(pattern=TECHNIQUE_ID_PATTERN)]
ConfidenceLabel = Literal["LOW", "MODERATE", "HIGH"]
TechniqueMode = Literal["OBSERVED", "INFERRED"]
IocLabel = Literal["CONFIRMED", "REPORTED", "INFERRED"]
TlpLabel = Literal["UNKNOWN", "CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED"]

TriggerKind = Literal["REPORT_REVISION", "ANALYST_QUESTION", "PRIOR_OUTCOME"]
RelevanceOutcome = Literal["MATCH", "UNKNOWN", "NO_MATCH"]
HuntVerdict = Literal["SUPPORTED", "REFUTED", "INCONCLUSIVE"]
HitDisposition = Literal["TP", "FP", "BENIGN", "UNDETERMINED"]
HuntOutcomeType = Literal[
    "VISIBILITY_GAP",
    "DETECTION_OPPORTUNITY",
    "SUSPICIOUS_SECURITY_EVENT",
    "HUNT_OPPORTUNITY",
]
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


class IntelSource(HarnessModel):
    reportRevisionId: uuid.UUID
    reportDigest: DigestStr
    eventDate: datetime | None = None
    publishedDate: datetime | None = None
    tlp: TlpLabel = "UNKNOWN"


class IntelJudgment(HarnessModel):
    text: StageText
    confidence: ConfidenceLabel
    quotes: tuple[Annotated[str, Field(min_length=1, max_length=2000)], ...] = Field(
        default=(), max_length=20
    )
    alternatives: tuple[Annotated[str, Field(min_length=1, max_length=500)], ...] = Field(
        default=(), max_length=10
    )
    whatWouldChangeIt: Annotated[str, Field(max_length=1000)] = ""


class IntelTechnique(HarnessModel):
    id: TechniqueIdStr
    mode: TechniqueMode
    quotes: tuple[Annotated[str, Field(min_length=1, max_length=2000)], ...] = Field(
        default=(), max_length=20
    )


class IntelIoc(HarnessModel):
    value: Annotated[str, Field(min_length=1, max_length=500)]
    type: Annotated[str, Field(min_length=1, max_length=64)]
    label: IocLabel
    seedOnly: Literal[True] = True


class IntelBrief(HarnessModel):
    """S1 artifact: deterministic, template-built, every quote verbatim."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    intelQuestion: StageText
    sources: tuple[IntelSource, ...] = Field(default=(), max_length=10)
    judgments: tuple[IntelJudgment, ...] = Field(default=(), max_length=20)
    techniques: tuple[IntelTechnique, ...] = Field(default=(), max_length=20)
    behaviors: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    observables: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    iocs: tuple[IntelIoc, ...] = Field(default=(), max_length=100)
    admiraltyProposal: HuntAdmiralty
    gaps: tuple[BoundedText, ...] = Field(default=(), max_length=50)


class RubricDimensions(HarnessModel):
    Specificity: Annotated[int, Field(strict=True, ge=0, le=3)]
    Testability: Annotated[int, Field(strict=True, ge=0, le=3)]
    Falsifiability: Annotated[int, Field(strict=True, ge=0, le=3)]
    Relevance: Annotated[int, Field(strict=True, ge=0, le=3)]
    PyramidLevel: Annotated[int, Field(strict=True, ge=0, le=3)]


class HypothesisRubric(HarnessModel):
    """Workflow convention, not a probability; G2 enforces the threshold."""

    score: Annotated[int, Field(strict=True, ge=0, le=15)]
    dimensions: RubricDimensions
    reasons: tuple[BoundedText, ...] = Field(default=(), max_length=20)
    convention: Literal["WORKFLOW_NOT_PROBABILITY"] = "WORKFLOW_NOT_PROBABILITY"


class HypothesisProposal(HarnessModel):
    """One hunt hypothesis proposal; G2 is authoritative for quality rules."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    reportId: uuid.UUID
    reportRevisionId: uuid.UUID
    reportDigest: DigestStr
    statement: StageText
    techniqueId: TechniqueIdStr
    logSourceType: BoundedText
    evidence: tuple[HuntEvidenceQuote, ...] = Field(default=(), max_length=10)
    alternatives: tuple[Annotated[str, Field(min_length=1, max_length=500)], ...] = Field(
        default=(), max_length=10
    )
    expectedMalicious: Annotated[str, Field(max_length=2000)] = ""
    expectedBenign: Annotated[str, Field(max_length=2000)] = ""
    disproofCriterion: Annotated[str, Field(max_length=2000)] = ""
    admiraltyProposal: HuntAdmiralty
    rubric: HypothesisRubric
    contentDigest: DigestStr

    @model_validator(mode="after")
    def _check_content_digest(self) -> Self:
        payload = self.model_dump(mode="json")
        payload.pop("contentDigest")
        payload.pop("runId")
        if self.contentDigest != digest_body(payload):
            raise ValueError("contentDigest does not match the proposal content")
        return self


class HypothesisProposalV2(HypothesisProposal):
    """One v2 hunt hypothesis proposal carrying its code-computed assessment.

    It extends the unchanged v1 proposal shape with a narrower statement,
    required evidence, related techniques and the assessment. The inherited
    content-digest validator covers every dumped field, so the v2 digest also
    binds the whole assessment while still excluding runId.
    """

    schemaVersion: Literal[2] = 2  # type: ignore[assignment]
    statement: Annotated[str, Field(min_length=40, max_length=600)]
    evidence: tuple[HuntEvidenceQuote, ...] = Field(min_length=1, max_length=5)
    relatedTechniqueIds: tuple[TechniqueIdStr, ...] = Field(default=(), max_length=3)
    assessment: HypothesisAssessment

    @model_validator(mode="after")
    def _check_related_techniques(self) -> Self:
        if len(set(self.relatedTechniqueIds)) != len(self.relatedTechniqueIds):
            raise ValueError("relatedTechniqueIds must be unique")
        if self.techniqueId in self.relatedTechniqueIds:
            raise ValueError("relatedTechniqueIds must not repeat the primary technique")
        return self


class HypothesisProposalBatch(HarnessModel):
    """S2 artifact body: one active artifact carries up to three proposals."""

    schemaVersion: Literal[1, 2] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    proposals: tuple[HypothesisProposal | HypothesisProposalV2, ...] = Field(
        default=(), max_length=10
    )
    reworkRound: NonNegativeInt = 0
    reviewNote: ReviewNoteStr | None = None

    @model_validator(mode="after")
    def _check_binding(self) -> Self:
        for proposal in self.proposals:
            if proposal.schemaVersion != self.schemaVersion:
                raise ValueError("proposal schemaVersion does not match its batch")
            if proposal.customerId != self.customerId or proposal.runId != self.runId:
                raise ValueError("proposal tenant/run does not match its batch")
        return self


class ArtifactRef(HarnessModel):
    """Address of one immutable artifact by id and canonical body digest."""

    artifactId: uuid.UUID
    digest: DigestStr


class PlanWindow(HarnessModel):
    """Hunting window with the retention bound inherited from the pinned inventory."""

    start: datetime
    end: datetime
    retentionBound: datetime


class PlanRequirement(HarnessModel):
    """One required data component compared with the pinned approved inventory."""

    dataComponent: BoundedText
    available: bool
    source: BoundedText


class PlanStory(HarnessModel):
    """One hunt story tied to a verified S2 proposal."""

    id: BoundedText
    techniqueId: TechniqueIdStr
    proposalContentDigest: DigestStr
    methodology: StageText
    expectedMalicious: Annotated[str, Field(max_length=2000)] = ""
    expectedBenign: Annotated[str, Field(max_length=2000)] = ""


class HuntPlan(HarnessModel):
    """S3 artifact: deterministic feasibility over the pinned approved inventory."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    hypothesisRef: ArtifactRef
    inventoryRevisionId: uuid.UUID
    scope: Scope
    window: PlanWindow
    requirements: tuple[PlanRequirement, ...] = Field(default=(), max_length=50)
    telemetryGaps: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    feasibility: Literal["GO", "CONDITIONAL", "NO-GO"]
    conditions: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    stories: tuple[PlanStory, ...] = Field(default=(), max_length=10)
    validationPlan: StageText
    intelQuestion: StageText
    reworkRound: NonNegativeInt = 0
    reviewNote: ReviewNoteStr | None = None


class PlanRequirementV2(HarnessModel):
    """One v2 plan requirement carrying its source-scoped field list."""

    dataComponent: BoundedText
    source: BoundedText
    available: bool
    fields: tuple[BoundedText, ...] = Field(max_length=20)


class HuntPlanV2(HarnessModel):
    """S3 v2 artifact: same plan shape with source-scoped field requirements."""

    schemaVersion: Literal[2] = 2
    customerId: uuid.UUID
    runId: uuid.UUID
    hypothesisRef: ArtifactRef
    inventoryRevisionId: uuid.UUID
    scope: Scope
    window: PlanWindow
    requirements: tuple[PlanRequirementV2, ...] = Field(default=(), max_length=50)
    telemetryGaps: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    feasibility: Literal["GO", "CONDITIONAL", "NO-GO"]
    conditions: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    stories: tuple[PlanStory, ...] = Field(default=(), max_length=10)
    validationPlan: StageText
    intelQuestion: StageText
    reworkRound: NonNegativeInt = 0
    reviewNote: ReviewNoteStr | None = None


class QueryDraft(HarnessModel):
    """S4 artifact item: one statically checked AQL draft for one story."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    storyId: BoundedText
    dialect: Literal["AQL"] = "AQL"
    query: Annotated[str, Field(min_length=1, max_length=20000)]
    mapping: tuple[HuntFieldMapping, ...] = Field(default=(), max_length=200)
    staticCheck: Literal["PASS", "FAIL"]
    checkDetails: tuple[Annotated[str, Field(max_length=500)], ...] = Field(
        default=(), max_length=50
    )
    inventoryRevisionId: uuid.UUID
    queryDigest: DigestStr


class QueryDraftBatch(HarnessModel):
    """S4 artifact body: all query drafts of the run for the active rework round."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    planRef: ArtifactRef
    drafts: tuple[QueryDraft, ...] = Field(default=(), max_length=20)
    reworkRound: NonNegativeInt = 0
    reviewNote: ReviewNoteStr | None = None


class HuntCardView(HarnessModel):
    """S4_VIEW artifact body wrapping the unchanged M10 card contract."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    card: HuntHypothesisCard
    planRef: ArtifactRef
    queryRef: ArtifactRef
    reworkRound: NonNegativeInt = 0
    reviewNote: ReviewNoteStr | None = None


class HuntCardViewV2(HarnessModel):
    """S4_VIEW v2 artifact body wrapping the unchanged M10 card and assessment."""

    schemaVersion: Literal[2] = 2
    customerId: uuid.UUID
    runId: uuid.UUID
    card: HuntHypothesisCard
    assessment: HypothesisAssessment
    starterHunt: StarterHunt
    planRef: ArtifactRef
    queryRef: ArtifactRef
    reworkRound: NonNegativeInt = 0
    reviewNote: ReviewNoteStr | None = None

    @model_validator(mode="after")
    def _check_card_tenant(self) -> Self:
        if self.card.customerId != self.customerId:
            raise ValueError("card.customerId does not match the card view customerId")
        return self


class OutcomeWindow(HarnessModel):
    """Hunt window actually covered by the manual hunt; timezone is mandatory."""

    start: datetime
    end: datetime

    @field_validator("start", "end", mode="after")
    @classmethod
    def _require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("outcome window must carry a timezone")
        return value


class OutcomeHitInput(HarnessModel):
    """One manual hit; an untriaged hit has no disposition and is normalized."""

    queryId: BoundedText
    disposition: HitDisposition | None = None
    note: Annotated[str, Field(max_length=2000)] | None = None


class OutcomeHit(HarnessModel):
    """Canonical hit stored inside HuntOutcome: disposition set, note digested."""

    queryId: BoundedText
    disposition: HitDisposition
    noteDigest: DigestStr | None = None


class DispositionCounts(HarnessModel):
    TP: NonNegativeInt
    FP: NonNegativeInt
    BENIGN: NonNegativeInt
    UNDETERMINED: NonNegativeInt


class ValidationReport(HarnessModel):
    """Nested, code-computed validation report of coverage and dispositions."""

    schemaVersion: Literal[1] = 1
    computedBy: Literal["CODE"] = "CODE"
    plannedStoryIds: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    executedStoryIds: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    allStoriesExecuted: bool
    plannedWindowCovered: bool
    windowWithinRetention: bool
    coverageConfirmed: bool
    hasTruePositive: bool
    hasUndetermined: bool
    untriagedHits: NonNegativeInt = 0
    dispositionCounts: DispositionCounts
    verdict: HuntVerdict
    escalate: bool
    reasonCodes: tuple[BoundedText, ...] = Field(default=(), max_length=20)


class HuntOutcomeIntake(HarnessModel):
    """Manual S6 input from an ANALYST; verdict and escalation are derived."""

    hypothesisRef: ArtifactRef
    cardDigest: DigestStr
    queriesRun: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    window: OutcomeWindow
    dataActuallyQueried: tuple[BoundedText, ...] = Field(default=(), max_length=100)
    coverageConfirmed: bool = False
    hits: tuple[OutcomeHitInput, ...] = Field(default=(), max_length=500)
    exclusions: tuple[BoundedText, ...] = Field(default=(), max_length=100)
    notes: Annotated[str, Field(max_length=4000)] | None = None
    typedOutcomes: tuple[HuntOutcomeType, ...] = Field(default=(), max_length=10)


class HuntOutcome(HarnessModel):
    """S6 immutable outcome: coverage-bounded verdict, escalation, typed outcomes."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    hypothesisRef: ArtifactRef
    cardDigest: DigestStr
    queriesRun: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    window: OutcomeWindow
    dataActuallyQueried: tuple[BoundedText, ...] = Field(default=(), max_length=100)
    coverageConfirmed: bool
    hits: tuple[OutcomeHit, ...] = Field(default=(), max_length=500)
    exclusions: tuple[BoundedText, ...] = Field(default=(), max_length=100)
    verdict: HuntVerdict
    escalate: bool
    typedOutcomes: tuple[HuntOutcomeType, ...] = Field(default=(), max_length=4)
    validation: ValidationReport
    notesDigest: DigestStr | None = None


def _jsonable(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def seal_hypothesis_proposal(values: Mapping[str, Any]) -> HypothesisProposal:
    """Validate a proposal after deriving its contentDigest from the content.

    The run id is deliberately outside the content digest so the same
    hypothesis can be deduplicated across runs by
    ``(customerId, reportId, techniqueId, contentDigest)``.
    """
    model_base = {
        key: _jsonable(item) for key, item in values.items() if key != "contentDigest"
    }
    digest_base = {key: item for key, item in model_base.items() if key != "runId"}
    content_digest = digest_body(digest_base)
    return HypothesisProposal.model_validate(
        {**model_base, "contentDigest": content_digest}
    )


# Same fields as HypothesisProposalV2 without contentDigest and its digest
# check: validates the payload once so model defaults are populated before the
# canonical digest is taken.
_V2_SEAL_FIELDS: dict[str, Any] = {
    name: (field.annotation, field)
    for name, field in HypothesisProposalV2.model_fields.items()
    if name != "contentDigest"
}
_V2_SEAL_DRAFT: type[BaseModel] = create_model(
    "_HypothesisProposalV2SealDraft", __base__=HarnessModel, **_V2_SEAL_FIELDS
)


def seal_hypothesis_proposal_v2(values: Mapping[str, Any]) -> HypothesisProposalV2:
    """Validate a v2 proposal after deriving its contentDigest from the content.

    The digest covers the v2 core and the whole assessment, including catalog
    versions, profile/inventory pins and rule versions, while keeping runId
    outside so the same hypothesis can be deduplicated across runs. Model
    defaults are populated before hashing, so a payload may omit any optional
    field and still seal to the same digest as its fully expanded form.
    """
    model_base = {
        key: _jsonable(item) for key, item in values.items() if key != "contentDigest"
    }
    model_base.setdefault("schemaVersion", 2)
    draft = _V2_SEAL_DRAFT.model_validate(model_base)
    digest_base = draft.model_dump(mode="json")
    digest_base.pop("runId")
    content_digest = digest_body(digest_base)
    return HypothesisProposalV2.model_validate(
        {**model_base, "contentDigest": content_digest}
    )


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


def rework_note_missing(decision: str, note: str | None) -> bool:
    """REQUEST_CHANGES requires a non-empty reviewer note; blank counts as missing."""
    return decision == "REQUEST_CHANGES" and (note is None or not note.strip())


class H1DecisionRequest(HarnessModel):
    """Reviewer decision bound to one card artifact and one hunt hypothesis revision."""

    artifactId: uuid.UUID
    expectedArtifactDigest: DigestStr
    hypothesisId: uuid.UUID
    expectedRevisionId: uuid.UUID
    decision: Literal["ACCEPT", "REJECT", "REQUEST_CHANGES"]
    note: Annotated[str, Field(max_length=4000)] | None = None
    linkedCustomerId: uuid.UUID | None = None
    linkedAsset: HuntLinkedAsset | None = None

    @field_validator("note", mode="after")
    @classmethod
    def _normalize_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @model_validator(mode="after")
    def _require_note_for_request_changes(self) -> Self:
        if rework_note_missing(self.decision, self.note):
            raise ValueError("note is required when decision is REQUEST_CHANGES")
        return self


class H1DecisionOut(HarnessModel):
    """Result of one H1 decision: run state, gate result and hypothesis binding."""

    run: RunView
    gateResult: GateResultView
    decision: Literal["ACCEPT", "REJECT", "REQUEST_CHANGES"]
    artifactId: uuid.UUID
    artifactDigest: DigestStr
    hypothesisId: uuid.UUID
    hypothesisStatus: Literal["ACCEPTED", "REJECTED", "PROPOSED"]
    hypothesisRevisionId: uuid.UUID
    feedbackId: uuid.UUID | None = None
    auditId: uuid.UUID | None = None
    round: NonNegativeInt


class OutcomeRecordOut(HarnessModel):
    """S6 intake result: run state, appended outcome artifact and G5 result."""

    run: RunView
    artifact: ArtifactView
    gateResult: GateResultView
    outcome: HuntOutcome


class H2DecisionRequest(HarnessModel):
    """Reviewer decision bound to one HuntOutcome artifact id and digest."""

    artifactId: uuid.UUID
    expectedArtifactDigest: DigestStr
    decision: Literal["ACCEPT", "REJECT", "REQUEST_CHANGES"]
    note: Annotated[str, Field(max_length=4000)] | None = None

    @field_validator("note", mode="after")
    @classmethod
    def _normalize_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None


class H2DecisionOut(HarnessModel):
    """Result of one H2 decision: run state, gate result and outcome verdict."""

    run: RunView
    gateResult: GateResultView
    decision: Literal["ACCEPT", "REJECT", "REQUEST_CHANGES"]
    artifactId: uuid.UUID
    artifactDigest: DigestStr
    verdict: HuntVerdict
    escalate: bool
    round: NonNegativeInt


class ReportCoverage(HarnessModel):
    """Coverage facts copied from the accepted HuntOutcome into the report."""

    windowStart: datetime
    windowEnd: datetime
    coverageConfirmed: bool
    plannedWindowCovered: bool
    allStoriesExecuted: bool
    dispositionCounts: DispositionCounts
    hits: NonNegativeInt = 0
    queriesRun: tuple[BoundedText, ...] = Field(default=(), max_length=50)
    reasonCodes: tuple[BoundedText, ...] = Field(default=(), max_length=20)


class ReportSection(HarnessModel):
    """One report thesis with at least one immutable artifact reference."""

    heading: Annotated[str, Field(min_length=1, max_length=300)]
    body: Annotated[str, Field(min_length=1, max_length=8000)]
    artifactRefs: tuple[ArtifactRef, ...] = Field(min_length=1, max_length=50)


class HuntReportDraft(HarnessModel):
    """S7 artifact: deterministic template report; DRAFT, never delivered."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    title: Annotated[str, Field(min_length=1, max_length=300)]
    sections: tuple[ReportSection, ...] = Field(min_length=1, max_length=20)
    verdict: HuntVerdict
    coverage: ReportCoverage
    typedOutcomes: tuple[HuntOutcomeType, ...] = Field(default=(), max_length=4)
    openQuestions: tuple[Annotated[str, Field(min_length=1, max_length=1000)], ...] = Field(
        default=(), max_length=20
    )
    escalation: bool
    disclaimer: str = REPORT_DISCLAIMER
    status: Literal["DRAFT"] = "DRAFT"

    @field_validator("disclaimer", mode="after")
    @classmethod
    def _exact_disclaimer(cls, value: str) -> str:
        if value != REPORT_DISCLAIMER:
            raise ValueError("report disclaimer must state external report != local validation")
        return value

    @model_validator(mode="after")
    def _check_escalation_and_outcomes(self) -> Self:
        if len(set(self.typedOutcomes)) != len(self.typedOutcomes):
            raise ValueError("typedOutcomes must be unique")
        if self.escalation:
            if not self.typedOutcomes or self.typedOutcomes[0] != "SUSPICIOUS_SECURITY_EVENT":
                raise ValueError(
                    "escalating report must list SUSPICIOUS_SECURITY_EVENT first"
                )
            first = self.sections[0]
            if not first.heading.startswith("ESCALATION") or not first.body.startswith(
                "ESCALATION:"
            ):
                raise ValueError("escalation must be the first line of the report")
        elif "SUSPICIOUS_SECURITY_EVENT" in self.typedOutcomes:
            raise ValueError("non-escalating report cannot carry a suspicious event")
        return self


class MemoryLinkCandidate(HarnessModel):
    """Candidate link to an existing memory record revision."""

    type: Literal["DERIVED_FROM", "SUPPORTS", "CONTRADICTS", "SUPERSEDES", "RELATES_TO"]
    toRecordId: uuid.UUID
    toRevisionId: uuid.UUID


class MemoryCandidate(HarnessModel):
    """S7 memory proposal: never writes memory.* by itself."""

    entityType: Literal["HYPOTHESIS", "CLAIM"]
    statement: Annotated[str, Field(min_length=1, max_length=2000)]
    uncertainty: Literal["LOW", "MODERATE", "HIGH"]
    epistemicClass: Literal["OBSERVATION", "DECISION"]
    sourceRefs: tuple[ArtifactRef, ...] = Field(min_length=1, max_length=50)
    linkCandidates: tuple[MemoryLinkCandidate, ...] = Field(default=(), max_length=20)
    retentionDays: Literal[1826] = 1826


class MemoryCandidateBatch(HarnessModel):
    """One MEMORY_CANDIDATE artifact body carrying the S7 candidate list."""

    schemaVersion: Literal[1] = 1
    customerId: uuid.UUID
    runId: uuid.UUID
    candidates: tuple[MemoryCandidate, ...] = Field(min_length=1, max_length=10)


class H3DecisionRequest(HarnessModel):
    """Reviewer H3 decision bound to one HuntReportDraft artifact digest."""

    artifactId: uuid.UUID
    expectedArtifactDigest: DigestStr
    decision: Literal["ACCEPT", "REJECT"]
    note: Annotated[str, Field(max_length=4000)] | None = None
    editedStatement: Annotated[str, Field(max_length=2000)] | None = None
    memoryRevisionId: uuid.UUID | None = None

    @field_validator("note", "editedStatement", mode="after")
    @classmethod
    def _normalize_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @model_validator(mode="after")
    def _check_edit(self) -> Self:
        if self.editedStatement is not None and self.decision != "ACCEPT":
            raise ValueError("editedStatement is only valid for an ACCEPT decision")
        return self


class H3DecisionOut(HarnessModel):
    """Result of one H3 decision: run state, gate result, product and memory ids."""

    run: RunView
    gateResult: GateResultView
    decision: Literal["ACCEPT", "REJECT"]
    artifactId: uuid.UUID
    artifactDigest: DigestStr
    verdict: HuntVerdict
    escalation: bool
    memoryRecordIds: tuple[uuid.UUID, ...] = ()
    memoryDeferred: bool
    productId: uuid.UUID | None = None
    productRevisionId: uuid.UUID | None = None
    feedbackIds: tuple[uuid.UUID, ...] = ()
    round: NonNegativeInt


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


class HarnessMemoryRevisionDenied(NotFoundError):
    audit_action = "HARNESS_ACCESS_DENIED"
    reason_code = "MEMORY_REVISION_SCOPE"

    def __init__(self, *, customer_id: uuid.UUID, run_id: uuid.UUID) -> None:
        super().__init__("Memory revision not found")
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


class HarnessSelfReviewDenied(ForbiddenError):
    """The author of an artifact may never review it (HTTP 403)."""

    audit_action = "HARNESS_SELF_REVIEW_DENIED"
    reason_code = "SELF_REVIEW"

    def __init__(
        self,
        *,
        customer_id: uuid.UUID | None = None,
        run_id: uuid.UUID | None = None,
    ) -> None:
        super().__init__("The author cannot review their own artifact")
        self.attempted_customer_id: uuid.UUID | None = None
        self.audit_customer_id: uuid.UUID | None = customer_id
        self.run_id: uuid.UUID | None = run_id


__all__ = [
    "DIGEST_PATTERN",
    "ESCALATION_HEADING",
    "REPORT_DISCLAIMER",
    "SCHEMA_VERSION",
    "STAGE_SET_VERSION",
    "ActorKind",
    "AdvanceArtifact",
    "AdvanceOut",
    "AdvanceRequest",
    "ArtifactRef",
    "ArtifactStage",
    "ArtifactStatus",
    "ArtifactType",
    "ArtifactView",
    "BoundedText",
    "BudgetSpec",
    "BudgetSpent",
    "CancelRunRequest",
    "ConfidenceLabel",
    "DigestStr",
    "DispositionCounts",
    "EventStage",
    "EventType",
    "GateName",
    "GateOutcome",
    "GateResultView",
    "H1DecisionOut",
    "H1DecisionRequest",
    "H2DecisionOut",
    "H2DecisionRequest",
    "H3DecisionOut",
    "H3DecisionRequest",
    "HarnessAdvanceBlocked",
    "HarnessArtifactForbidden",
    "HarnessMemoryRevisionDenied",
    "HarnessModel",
    "HarnessRoleDenied",
    "HarnessRunNotFound",
    "HarnessSelfReviewDenied",
    "HarnessTenantDenied",
    "HitDisposition",
    "HuntCardView",
    "HuntCardViewV2",
    "HuntOutcome",
    "HuntOutcomeIntake",
    "HuntOutcomeType",
    "HuntPlan",
    "HuntPlanV2",
    "HuntReportDraft",
    "HuntVerdict",
    "HypothesisProposal",
    "HypothesisProposalBatch",
    "HypothesisProposalV2",
    "HypothesisRubric",
    "IntelBrief",
    "IntelIoc",
    "IntelJudgment",
    "IntelSource",
    "IntelTechnique",
    "IocLabel",
    "MemoryCandidate",
    "MemoryCandidateBatch",
    "MemoryLinkCandidate",
    "OutcomeHit",
    "OutcomeHitInput",
    "OutcomeRecordOut",
    "OutcomeWindow",
    "PlanRequirement",
    "PlanRequirementV2",
    "PlanStory",
    "PlanWindow",
    "QueryDraft",
    "QueryDraftBatch",
    "RelevanceAssessment",
    "RelevanceOutcome",
    "ReportCoverage",
    "ReportSection",
    "RubricDimensions",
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
    "StageText",
    "TechniqueIdStr",
    "TechniqueMode",
    "TlpLabel",
    "TriggerKind",
    "TriggerRef",
    "ValidationReport",
    "assert_safe_value",
    "canonical_body",
    "digest_body",
    "rework_note_missing",
    "seal_hypothesis_proposal",
    "seal_hypothesis_proposal_v2",
    "sqlstate",
    "trigger_digest",
    "validate_trigger_pair",
]
