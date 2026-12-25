"""Closed Pydantic v2 contracts for Copilot DTOs (H-01 §2.2, §5.1).

Every input and JSONB payload model is frozen with ``extra="forbid"``. Bounds
that cap what can reach a JSONB column:

* ``title`` 1..120, user content 1..4000, assistant content 1..8000,
  suggestion text 1..2000, tool name/error code 1..64;
* ``toolCalls`` max 32 per message, ``suggestions`` max 16 per message/out,
  message list max 500, agent list max 64;
* ``resultRef`` is a plain JSON object of at most 4096 serialized bytes,
  nesting depth 8, 128 keys/items per container, 256 nodes total, strings
  at most 2000 characters;
* ``targetRef``/``body`` are validated against the closed schema of their
  ``target_kind`` (ids, digests and bounded lists only).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.customers.importing import canonical_digest
from app.modules.hunting.contracts import TECHNIQUE_ID_PATTERN

MAX_TITLE = 120
MAX_USER_CONTENT = 4000
MAX_ASSISTANT_CONTENT = 8000
MAX_SUGGESTION_TEXT = 2000
MAX_TOOL_CALLS_PER_MESSAGE = 32
MAX_SUGGESTIONS_PER_MESSAGE = 16
MAX_MESSAGE_LIST_ITEMS = 500
MAX_AGENT_LIST_ITEMS = 64
MAX_RESULT_REF_BYTES = 4096
MAX_RESULT_REF_DEPTH = 8
MAX_RESULT_REF_NODES = 256
MAX_RESULT_REF_CONTAINER = 128
MAX_RESULT_REF_STRING = 2000
MAX_TARGET_REF_BYTES = 4096
MAX_BODY_BYTES = 65536

Digest64 = Annotated[str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
ContextKind = Literal[
    "CLIENT", "REPORT", "HUNT_HYPOTHESIS", "HARNESS_RUN", "FIELD_ONBOARDING"
]
TargetKind = Literal[
    "HUNT_HYPOTHESIS",
    "HUNT_PLAN",
    "QUERY_DRAFT",
    "FIELD_MAPPING",
    "REPORT_DRAFT",
    "MEMORY_CANDIDATE",
    "NOTE",
]
ToolClass = Literal[
    "READ",
    "GENERATE",
    "PROPOSE",
    "HUMAN_ONLY",
    "EXTERNAL_EXECUTE",
    "PUBLISH",
    "DELIVER",
]
Verdict = Literal["ALLOW", "DENY", "STOP"]
SuggestionStatus = Literal["PROPOSED", "APPLIED", "DISCARDED", "SUPERSEDED"]
Action = Literal["APPLY", "DISCARD"]

AgentKey = Annotated[str, Field(min_length=2, max_length=64, pattern=r"^[a-z][a-z0-9_]{1,63}$")]
ShortText = Annotated[str, Field(min_length=1, max_length=64)]
LabelText = Annotated[str, Field(min_length=1, max_length=200)]
StatementText = Annotated[str, Field(min_length=1, max_length=2000)]
TitleText = Annotated[str, Field(min_length=1, max_length=MAX_TITLE)]
TechniqueIdText = Annotated[str, Field(pattern=TECHNIQUE_ID_PATTERN)]


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _OutModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _bounded_result_ref(value: Any) -> Any:
    """Validate that a resultRef stays a small plain JSON object."""

    def walk(node: Any, depth: int, counter: list[int]) -> None:
        counter[0] += 1
        if counter[0] > MAX_RESULT_REF_NODES:
            raise ValueError("resultRef is too large")
        if depth > MAX_RESULT_REF_DEPTH:
            raise ValueError("resultRef nesting is too deep")
        if isinstance(node, dict):
            if len(node) > MAX_RESULT_REF_CONTAINER:
                raise ValueError("resultRef object is too wide")
            for key, item in node.items():
                if not isinstance(key, str) or len(key) > MAX_RESULT_REF_CONTAINER:
                    raise ValueError("resultRef keys must be short strings")
                walk(item, depth + 1, counter)
        elif isinstance(node, list):
            if len(node) > MAX_RESULT_REF_CONTAINER:
                raise ValueError("resultRef array is too long")
            for item in node:
                walk(item, depth + 1, counter)
        elif isinstance(node, str):
            if len(node) > MAX_RESULT_REF_STRING:
                raise ValueError("resultRef string is too long")
        elif node is not None and not isinstance(node, (bool, int, float)):
            raise ValueError("resultRef must be plain JSON")
        if counter[0] > MAX_RESULT_REF_NODES:
            raise ValueError("resultRef is too large")

    if not isinstance(value, dict):
        raise ValueError("resultRef must be a JSON object")
    walk(value, 0, [0])
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(encoded.encode("utf-8")) > MAX_RESULT_REF_BYTES:
        raise ValueError("resultRef exceeds the size limit")
    return value


# ---------------------------------------------------------------------------
# Context ref
# ---------------------------------------------------------------------------

BUILD_CONTEXT_FIELDS: tuple[str, ...] = (
    "kind",
    "reportId",
    "reportRevisionId",
    "reportDigest",
    "huntHypothesisId",
    "harnessRunId",
    "onboardingThreadId",
    "digest",
)


class CopilotContextRef(_FrozenModel):
    """A snapshot of the object a Copilot message is attached to."""

    kind: ContextKind
    reportId: uuid.UUID | None = None
    reportRevisionId: uuid.UUID | None = None
    reportDigest: Digest64 | None = None
    huntHypothesisId: uuid.UUID | None = None
    harnessRunId: uuid.UUID | None = None
    onboardingThreadId: uuid.UUID | None = None
    digest: Digest64 | None = None

    def _payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True, exclude={"digest"})

    def expected_digest(self) -> str:
        return canonical_digest(self._payload())

    @model_validator(mode="after")
    def _validate_kind_columns_and_digest(self) -> Self:
        ids = {
            "reportId": self.reportId,
            "reportRevisionId": self.reportRevisionId,
            "reportDigest": self.reportDigest,
            "huntHypothesisId": self.huntHypothesisId,
            "harnessRunId": self.harnessRunId,
            "onboardingThreadId": self.onboardingThreadId,
        }
        if self.kind == "CLIENT":
            if any(value is not None for value in ids.values()):
                raise ValueError("CLIENT context must not carry object ids")
        elif self.kind == "REPORT":
            if not (self.reportId and self.reportRevisionId and self.reportDigest):
                raise ValueError(
                    "REPORT context requires reportId, reportRevisionId and reportDigest"
                )
            if any(
                ids[key] is not None
                for key in ("huntHypothesisId", "harnessRunId", "onboardingThreadId")
            ):
                raise ValueError("REPORT context carries only report ids")
        elif self.kind == "HUNT_HYPOTHESIS":
            if self.huntHypothesisId is None:
                raise ValueError("HUNT_HYPOTHESIS context requires huntHypothesisId")
            if any(ids[key] is not None for key in ids if key != "huntHypothesisId"):
                raise ValueError("HUNT_HYPOTHESIS context carries only huntHypothesisId")
        elif self.kind == "HARNESS_RUN":
            if self.harnessRunId is None:
                raise ValueError("HARNESS_RUN context requires harnessRunId")
            if any(ids[key] is not None for key in ids if key != "harnessRunId"):
                raise ValueError("HARNESS_RUN context carries only harnessRunId")
        elif self.kind == "FIELD_ONBOARDING":
            if self.onboardingThreadId is None:
                raise ValueError("FIELD_ONBOARDING context requires onboardingThreadId")
            if any(ids[key] is not None for key in ids if key != "onboardingThreadId"):
                raise ValueError("FIELD_ONBOARDING context carries only onboardingThreadId")
        expected = self.expected_digest()
        if self.kind == "CLIENT":
            if self.digest is not None and self.digest != expected:
                raise ValueError("digest does not match the context ref")
        elif self.digest is None:
            raise ValueError("digest is required for a non-CLIENT context ref")
        elif self.digest != expected:
            raise ValueError("digest does not match the context ref")
        return self


def build_context_ref(
    *,
    kind: ContextKind,
    reportId: uuid.UUID | None = None,
    reportRevisionId: uuid.UUID | None = None,
    reportDigest: Digest64 | None = None,
    huntHypothesisId: uuid.UUID | None = None,
    harnessRunId: uuid.UUID | None = None,
    onboardingThreadId: uuid.UUID | None = None,
) -> CopilotContextRef:
    """Build a context ref and attach its canonical digest."""
    payload: dict[str, Any] = {"kind": kind}
    optional: dict[str, Any] = {
        "reportId": reportId,
        "reportRevisionId": reportRevisionId,
        "reportDigest": reportDigest,
        "huntHypothesisId": huntHypothesisId,
        "harnessRunId": harnessRunId,
        "onboardingThreadId": onboardingThreadId,
    }
    for key, value in optional.items():
        if value is None:
            continue
        if key == "reportDigest":
            payload[key] = str(value)
        else:
            payload[key] = str(uuid.UUID(str(value)))
    digest = canonical_digest(payload)
    return CopilotContextRef.model_validate({**payload, "digest": digest})


# ---------------------------------------------------------------------------
# Request DTOs
# ---------------------------------------------------------------------------


class CopilotSessionCreateIn(_FrozenModel):
    context: CopilotContextRef = Field(default_factory=lambda: CopilotContextRef(kind="CLIENT"))
    title: TitleText | None = None


class CopilotSessionPatchIn(_FrozenModel):
    title: TitleText | None = None
    status: Literal["ARCHIVED"] | None = None
    context: CopilotContextRef | None = None

    @model_validator(mode="after")
    def _one_field_class(self) -> Self:
        provided = [
            self.title is not None,
            self.status is not None,
            self.context is not None,
        ]
        if sum(provided) != 1:
            raise ValueError("exactly one of title, status or context is required")
        return self


class CopilotMessageIn(_FrozenModel):
    content: Annotated[str, Field(min_length=1, max_length=MAX_USER_CONTENT)]
    agentKey: AgentKey = "copilot"
    context: CopilotContextRef | None = None
    clientMessageId: uuid.UUID | None = None


class CopilotSuggestionDecisionIn(_FrozenModel):
    expectedDigest: Digest64


# ---------------------------------------------------------------------------
# Response DTOs
# ---------------------------------------------------------------------------


class CopilotToolCallOut(_OutModel):
    tool: AgentKey
    toolClass: ToolClass
    verdict: Verdict
    argsDigest: Digest64
    resultDigest: Digest64 | None = None
    durationMs: int = Field(ge=0, le=60_000)
    errorCode: ShortText | None = None

    @model_validator(mode="after")
    def _forbidden_class_is_never_allowed(self) -> Self:
        if self.verdict == "ALLOW" and self.toolClass in {
            "HUMAN_ONLY",
            "EXTERNAL_EXECUTE",
            "PUBLISH",
            "DELIVER",
        }:
            raise ValueError("a forbidden tool class can never be ALLOW")
        return self


class CopilotSuggestionOut(_OutModel):
    id: uuid.UUID
    sessionId: uuid.UUID
    messageId: uuid.UUID
    targetKind: TargetKind
    targetRef: dict[str, Any]
    body: dict[str, Any]
    contentDigest: Digest64
    status: SuggestionStatus
    agentKey: AgentKey
    createdAt: datetime
    appliedBy: uuid.UUID | None = None
    appliedAt: datetime | None = None
    discardedBy: uuid.UUID | None = None
    discardedAt: datetime | None = None
    resultRef: dict[str, Any] | None = None
    availableActions: list[Action] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def _closed_payload_and_result_ref(self) -> Self:
        ref = validate_target_ref(self.targetKind, self.targetRef)
        body = validate_body(self.targetKind, self.body)
        object.__setattr__(self, "targetRef", ref.model_dump(mode="json"))
        object.__setattr__(self, "body", body.model_dump(mode="json"))
        if self.resultRef is not None:
            object.__setattr__(self, "resultRef", _bounded_result_ref(self.resultRef))
        return self


class CopilotMessageOut(_OutModel):
    id: uuid.UUID
    sessionId: uuid.UUID
    seq: int = Field(ge=1)
    role: Literal["user", "assistant"]
    authorKind: Literal["human", "agent", "system"]
    authorUserId: uuid.UUID | None = None
    agentKey: AgentKey | None = None
    agentDefinitionId: uuid.UUID | None = None
    agentDefinitionVersion: int | None = Field(default=None, ge=1)
    content: Annotated[str, Field(min_length=1, max_length=MAX_ASSISTANT_CONTENT)]
    contextRef: CopilotContextRef
    toolCalls: list[CopilotToolCallOut] = Field(
        default_factory=list, max_length=MAX_TOOL_CALLS_PER_MESSAGE
    )
    suggestions: list[CopilotSuggestionOut] = Field(
        default_factory=list, max_length=MAX_SUGGESTIONS_PER_MESSAGE
    )
    createdAt: datetime


class CopilotTurnOut(_OutModel):
    userMessage: CopilotMessageOut
    assistantMessage: CopilotMessageOut
    suggestions: list[CopilotSuggestionOut] = Field(
        default_factory=list, max_length=MAX_SUGGESTIONS_PER_MESSAGE
    )
    toolCalls: list[CopilotToolCallOut] = Field(
        default_factory=list, max_length=MAX_TOOL_CALLS_PER_MESSAGE
    )


class CopilotMessageListOut(_OutModel):
    items: list[CopilotMessageOut] = Field(
        default_factory=list, max_length=MAX_MESSAGE_LIST_ITEMS
    )


class CopilotSessionOut(_OutModel):
    id: uuid.UUID
    customerId: uuid.UUID
    userId: uuid.UUID
    title: TitleText
    context: CopilotContextRef
    status: Literal["OPEN", "ARCHIVED"]
    createdAt: datetime
    updatedAt: datetime
    lastMessageAt: datetime
    archivedAt: datetime | None = None
    messageCount: int = Field(ge=0)
    suggestionCount: int = Field(ge=0)
    retentionDays: Literal[180] = 180
    expiresAt: datetime


class CopilotSessionListOut(_OutModel):
    items: list[CopilotSessionOut] = Field(
        default_factory=list, max_length=MAX_MESSAGE_LIST_ITEMS
    )


class CopilotAgentOut(_OutModel):
    agentKey: AgentKey
    kind: Literal["BUILTIN", "DEFINITION"]
    role: ShortText
    displayName: Annotated[str, Field(min_length=1, max_length=120)]
    definitionId: uuid.UUID | None = None
    definitionVersion: int | None = Field(default=None, ge=1)
    enabled: bool
    chatCapable: bool
    summary: Annotated[str, Field(min_length=1, max_length=500)] | None = None


class CopilotAgentListOut(_OutModel):
    agents: list[CopilotAgentOut] = Field(
        default_factory=list, max_length=MAX_AGENT_LIST_ITEMS
    )


class CopilotRelevanceFactorOut(_OutModel):
    factor: ShortText
    state: Literal["MATCH", "NO_MATCH", "UNKNOWN", "NOT_APPLICABLE"]
    evidenceField: LabelText | None = None
    evidenceValue: Annotated[str, Field(min_length=1, max_length=300)] | None = None
    explanation: Annotated[str, Field(min_length=1, max_length=1000)]


class CopilotRelevanceExplainOut(_OutModel):
    reportRevisionId: uuid.UUID
    ruleVersion: ShortText
    outcome: Literal["MATCH", "NO_MATCH", "UNKNOWN"]
    source: Literal["RUN_G0", "PROFILE_EVALUATION"]
    factors: list[CopilotRelevanceFactorOut] = Field(default_factory=list, max_length=32)
    rationale: Annotated[str, Field(min_length=1, max_length=2000)]
    harnessRunId: uuid.UUID | None = None


# ---------------------------------------------------------------------------
# Closed target_ref / body schemas for the 7 target_kind values
# ---------------------------------------------------------------------------


class CopilotArtifactRef(_FrozenModel):
    artifactId: uuid.UUID
    digest: Digest64


class CopilotDispositionCounts(_FrozenModel):
    TP: int = Field(ge=0, le=1_000_000_000)
    FP: int = Field(ge=0, le=1_000_000_000)
    BENIGN: int = Field(ge=0, le=1_000_000_000)
    UNDETERMINED: int = Field(ge=0, le=1_000_000_000)


class CopilotReportCoverage(_FrozenModel):
    windowStart: datetime
    windowEnd: datetime
    coverageConfirmed: bool
    plannedWindowCovered: bool
    allStoriesExecuted: bool
    dispositionCounts: CopilotDispositionCounts
    hits: int = Field(default=0, ge=0, le=1_000_000_000)
    queriesRun: tuple[LabelText, ...] = Field(default=(), max_length=50)
    reasonCodes: tuple[LabelText, ...] = Field(default=(), max_length=20)


class CopilotAdmiraltyPreview(_FrozenModel):
    reliability: Literal["A", "B", "C", "D", "E", "F"]
    credibility: int = Field(ge=1, le=6)


class CopilotAqlDraftPreview(_FrozenModel):
    query: Annotated[str, Field(min_length=1, max_length=4000)]
    staticCheck: Literal["PASS", "FAIL"]


class CopilotHuntHypothesisPreview(_FrozenModel):
    techniqueId: TechniqueIdText
    logSourceType: LabelText
    statement: StatementText
    admiralty: CopilotAdmiraltyPreview
    aqlDraft: CopilotAqlDraftPreview | None = None


class CopilotHuntHypothesisTargetRef(_FrozenModel):
    reportId: uuid.UUID
    reportRevisionId: uuid.UUID
    reportDigest: Digest64
    runId: uuid.UUID
    hypothesisId: uuid.UUID | None = None
    hypothesisRevisionId: uuid.UUID | None = None
    queue: Literal["H1"]


class CopilotHuntHypothesisBody(_FrozenModel):
    schemaVersion: Literal[1]
    runId: uuid.UUID
    queue: Literal["H1"]
    hypothesisId: uuid.UUID | None = None
    hypothesisRevisionId: uuid.UUID | None = None
    cardDigest: Digest64 | None = None
    preview: CopilotHuntHypothesisPreview


class CopilotHuntPlanWindow(_FrozenModel):
    start: datetime
    end: datetime
    retentionBound: datetime


class CopilotHuntPlanRequirement(_FrozenModel):
    code: ShortText
    statement: StatementText
    status: LabelText


class CopilotHuntPlanPayload(_FrozenModel):
    feasibility: Literal["GO", "CONDITIONAL", "NO-GO"]
    window: CopilotHuntPlanWindow
    requirements: tuple[CopilotHuntPlanRequirement, ...] = Field(default=(), max_length=50)
    telemetryGaps: tuple[Annotated[str, Field(min_length=1, max_length=300)], ...] = Field(
        default=(), max_length=50
    )


class CopilotHuntPlanTargetRef(_FrozenModel):
    runId: uuid.UUID
    artifactId: uuid.UUID
    artifactDigest: Digest64
    hypothesisRef: CopilotArtifactRef


class CopilotHuntPlanBody(_FrozenModel):
    schemaVersion: Literal[1]
    runId: uuid.UUID
    parentArtifactId: uuid.UUID
    parentArtifactDigest: Digest64
    plan: CopilotHuntPlanPayload


class CopilotQueryDraftMapping(_FrozenModel):
    field: LabelText
    source: Literal["DETERMINISTIC"]


class CopilotQueryDraftPayload(_FrozenModel):
    draftId: ShortText
    hypothesisRef: CopilotArtifactRef
    query: Annotated[str, Field(min_length=1, max_length=4000)]
    queryHash: Digest64
    mapping: tuple[CopilotQueryDraftMapping, ...] = Field(default=(), max_length=200)
    staticCheck: Literal["PASS"]
    staticCheckDigest: Digest64


class CopilotQueryDraftTargetRef(_FrozenModel):
    runId: uuid.UUID
    sourceArtifactId: uuid.UUID
    sourceArtifactDigest: Digest64
    inventoryRevisionId: uuid.UUID
    inventoryDigest: Digest64


class CopilotQueryDraftBody(_FrozenModel):
    schemaVersion: Literal[1]
    runId: uuid.UUID
    parentArtifactId: uuid.UUID
    planRef: CopilotArtifactRef
    draft: CopilotQueryDraftPayload
    reworkRound: int = Field(ge=0, le=1_000_000_000)


class CopilotFieldMappingItem(_FrozenModel):
    name: LabelText
    type: ShortText
    pii: bool
    example: Literal["***"] = "***"


class CopilotFieldMappingTargetRef(_FrozenModel):
    uploadId: uuid.UUID
    logSourceType: LabelText
    inventoryRevisionId: uuid.UUID
    inventoryDigest: Digest64
    onboardingThreadId: uuid.UUID | None = None


class CopilotFieldMappingBody(_FrozenModel):
    schemaVersion: Literal[1]
    uploadId: uuid.UUID
    inventoryRevisionId: uuid.UUID
    logSourceType: LabelText
    fields: tuple[CopilotFieldMappingItem, ...] = Field(default=(), max_length=500)
    previewDigest: Digest64


class CopilotReportDraftTargetRef(_FrozenModel):
    runId: uuid.UUID
    artifactId: uuid.UUID
    artifactDigest: Digest64
    reportId: uuid.UUID | None = None
    reportRevisionId: uuid.UUID | None = None
    queue: Literal["H3"]


class CopilotReportDraftBody(_FrozenModel):
    schemaVersion: Literal[1]
    runId: uuid.UUID
    title: Annotated[str, Field(min_length=1, max_length=300)]
    verdict: Literal["SUPPORTED", "REFUTED", "INCONCLUSIVE"]
    coverage: CopilotReportCoverage
    sectionCount: int = Field(ge=1, le=20)
    disclaimer: Annotated[str, Field(min_length=1, max_length=200)] = "DRAFT · 0 доставок"


class CopilotMemoryCandidateTargetRef(_FrozenModel):
    runId: uuid.UUID
    artifactId: uuid.UUID
    artifactDigest: Digest64
    reportId: uuid.UUID | None = None
    reportRevisionId: uuid.UUID | None = None
    candidateIndex: int = Field(ge=0, le=100)
    queue: Literal["H3"]


class CopilotMemoryCandidateBody(_FrozenModel):
    schemaVersion: Literal[1]
    runId: uuid.UUID
    candidateIndex: int = Field(ge=0, le=100)
    candidateKind: Literal["HYPOTHESIS", "CLAIM", "OBSERVATION", "DECISION"]
    statement: StatementText
    statementDigest: Digest64
    retentionDays: Literal[1826]


class CopilotNoteTargetRef(_FrozenModel):
    targetKind: ContextKind
    targetId: uuid.UUID
    targetDigest: Digest64 | None = None


class CopilotNoteBody(_FrozenModel):
    schemaVersion: Literal[1]
    targetKind: ContextKind
    targetId: uuid.UUID
    text: Annotated[str, Field(min_length=1, max_length=MAX_SUGGESTION_TEXT)]


SUGGESTION_TARGET_REF_MODELS: dict[str, type[_FrozenModel]] = {
    "HUNT_HYPOTHESIS": CopilotHuntHypothesisTargetRef,
    "HUNT_PLAN": CopilotHuntPlanTargetRef,
    "QUERY_DRAFT": CopilotQueryDraftTargetRef,
    "FIELD_MAPPING": CopilotFieldMappingTargetRef,
    "REPORT_DRAFT": CopilotReportDraftTargetRef,
    "MEMORY_CANDIDATE": CopilotMemoryCandidateTargetRef,
    "NOTE": CopilotNoteTargetRef,
}
SUGGESTION_BODY_MODELS: dict[str, type[_FrozenModel]] = {
    "HUNT_HYPOTHESIS": CopilotHuntHypothesisBody,
    "HUNT_PLAN": CopilotHuntPlanBody,
    "QUERY_DRAFT": CopilotQueryDraftBody,
    "FIELD_MAPPING": CopilotFieldMappingBody,
    "REPORT_DRAFT": CopilotReportDraftBody,
    "MEMORY_CANDIDATE": CopilotMemoryCandidateBody,
    "NOTE": CopilotNoteBody,
}


def _closed_payload(
    registry: Mapping[str, type[_FrozenModel]],
    target_kind: str,
    payload: Mapping[str, Any] | BaseModel,
    *,
    max_bytes: int,
) -> _FrozenModel:
    model = registry.get(target_kind)
    if model is None:
        raise ValueError(f"unknown target kind: {target_kind}")
    data: Mapping[str, Any] = (
        payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    )
    validated = model.model_validate(data)
    encoded = json.dumps(
        validated.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > max_bytes:
        raise ValueError(f"closed payload exceeds {max_bytes} bytes")
    return validated


def validate_target_ref(
    target_kind: str, payload: Mapping[str, Any] | BaseModel
) -> _FrozenModel:
    return _closed_payload(
        SUGGESTION_TARGET_REF_MODELS,
        target_kind,
        payload,
        max_bytes=MAX_TARGET_REF_BYTES,
    )


def validate_body(
    target_kind: str, payload: Mapping[str, Any] | BaseModel
) -> _FrozenModel:
    return _closed_payload(
        SUGGESTION_BODY_MODELS,
        target_kind,
        payload,
        max_bytes=MAX_BODY_BYTES,
    )


def suggestion_content_digest(
    target_kind: str,
    target_ref: Mapping[str, Any] | BaseModel,
    body: Mapping[str, Any] | BaseModel,
) -> str:
    """sha256 of canonical JSON {targetKind, targetRef, body}."""
    ref = validate_target_ref(target_kind, target_ref).model_dump(mode="json")
    body_data = validate_body(target_kind, body).model_dump(mode="json")
    return canonical_digest(
        {"targetKind": target_kind, "targetRef": ref, "body": body_data}
    )


__all__ = [
    "BUILD_CONTEXT_FIELDS",
    "MAX_AGENT_LIST_ITEMS",
    "MAX_ASSISTANT_CONTENT",
    "MAX_BODY_BYTES",
    "MAX_MESSAGE_LIST_ITEMS",
    "MAX_RESULT_REF_BYTES",
    "MAX_SUGGESTIONS_PER_MESSAGE",
    "MAX_SUGGESTION_TEXT",
    "MAX_TARGET_REF_BYTES",
    "MAX_TITLE",
    "MAX_TOOL_CALLS_PER_MESSAGE",
    "MAX_USER_CONTENT",
    "SUGGESTION_BODY_MODELS",
    "SUGGESTION_TARGET_REF_MODELS",
    "Action",
    "AgentKey",
    "ContextKind",
    "CopilotAdmiraltyPreview",
    "CopilotAgentListOut",
    "CopilotAgentOut",
    "CopilotAqlDraftPreview",
    "CopilotArtifactRef",
    "CopilotContextRef",
    "CopilotDispositionCounts",
    "CopilotFieldMappingBody",
    "CopilotFieldMappingItem",
    "CopilotFieldMappingTargetRef",
    "CopilotHuntHypothesisBody",
    "CopilotHuntHypothesisPreview",
    "CopilotHuntHypothesisTargetRef",
    "CopilotHuntPlanBody",
    "CopilotHuntPlanPayload",
    "CopilotHuntPlanRequirement",
    "CopilotHuntPlanTargetRef",
    "CopilotHuntPlanWindow",
    "CopilotMemoryCandidateBody",
    "CopilotMemoryCandidateTargetRef",
    "CopilotMessageIn",
    "CopilotMessageListOut",
    "CopilotMessageOut",
    "CopilotNoteBody",
    "CopilotNoteTargetRef",
    "CopilotQueryDraftBody",
    "CopilotQueryDraftMapping",
    "CopilotQueryDraftPayload",
    "CopilotQueryDraftTargetRef",
    "CopilotRelevanceExplainOut",
    "CopilotRelevanceFactorOut",
    "CopilotReportCoverage",
    "CopilotReportDraftBody",
    "CopilotReportDraftTargetRef",
    "CopilotSessionCreateIn",
    "CopilotSessionListOut",
    "CopilotSessionOut",
    "CopilotSessionPatchIn",
    "CopilotSuggestionDecisionIn",
    "CopilotSuggestionOut",
    "CopilotToolCallOut",
    "CopilotTurnOut",
    "Digest64",
    "SuggestionStatus",
    "TargetKind",
    "ToolClass",
    "Verdict",
    "build_context_ref",
    "suggestion_content_digest",
    "validate_body",
    "validate_target_ref",
]
