"""Analysis workflow DTOs (M1-06a)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_TEXT = 4000

HypothesisStatus = Literal[
    "DRAFT",
    "UNDER_REVIEW",
    "APPROVED",
    "OBSERVATION_SUPPORTED",
    "REJECTED",
    "INSUFFICIENT_DATA",
]
ObservationResult = Literal["OBSERVED", "NOT_OBSERVED", "INCONCLUSIVE"]


class StartAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_revision_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    statement: str = Field(min_length=1, max_length=MAX_TEXT)
    rationale: str = Field(min_length=1, max_length=MAX_TEXT)


class EditHypothesisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    statement: str = Field(min_length=1, max_length=MAX_TEXT)
    rationale: str = Field(min_length=1, max_length=MAX_TEXT)
    alternatives: str = Field(default="", max_length=MAX_TEXT)
    criteria: str = Field(default="", max_length=MAX_TEXT)


class SubmitHypothesisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class HypothesisRevisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    revision_no: int
    statement: str
    rationale: str
    alternatives: str
    criteria: str
    content_digest: str
    author_id: uuid.UUID
    created_at: datetime


class HypothesisOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    status: HypothesisStatus
    validation_outcome: ObservationResult | None
    current_revision: HypothesisRevisionOut


class ObservationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hypothesis_revision_id: uuid.UUID
    customer_id: uuid.UUID | None = None
    claim_id: uuid.UUID | None = None
    scope: str = Field(min_length=1, max_length=500)
    period_start: date
    period_end: date
    method: str = Field(min_length=1, max_length=MAX_TEXT)
    result: ObservationResult
    limitations: str | None = Field(default=None, max_length=MAX_TEXT)
    verifier_id: uuid.UUID

    @model_validator(mode="after")
    def _period_is_ordered(self) -> ObservationRequest:
        if self.period_end < self.period_start:
            raise ValueError("period_end must not precede period_start")
        return self


class ObservationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    hypothesis_revision_id: uuid.UUID
    customer_id: uuid.UUID
    claim_id: uuid.UUID | None
    scope: str
    period_start: date
    period_end: date
    method: str
    result: ObservationResult
    limitations: str | None
    verifier_id: uuid.UUID
    created_at: datetime


class ValidationOutcomeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hypothesis_revision_id: uuid.UUID
    customer_id: uuid.UUID | None = None
    observation_id: uuid.UUID | None = None
    outcome: ObservationResult
    rationale: str = Field(min_length=1, max_length=MAX_TEXT)


class AnalysisStepOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_no: int
    title: str
    status: str


class AnalysisResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customer_id: uuid.UUID
    report_id: uuid.UUID
    title: str
    match_revision_id: uuid.UUID
    profile_revision_id: uuid.UUID
    created_at: datetime
    hypothesis: HypothesisOut
    steps: list[AnalysisStepOut]


class HistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    occurred_at: datetime
    action: str
    object_type: str
    object_id: uuid.UUID
    revision_id: uuid.UUID | None
    correlation_id: str
    actor_email: str | None


class ReviewQueueItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_id: uuid.UUID
    hypothesis_id: uuid.UUID
    revision_id: uuid.UUID
    revision_no: int
    statement: str
    rationale: str
    content_digest: str
    customer_id: uuid.UUID
    report_id: uuid.UUID
    report_title: str | None
    author_id: uuid.UUID
    submitted_at: datetime


class ReviewDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision_id: uuid.UUID
    decision: Literal["APPROVE", "REJECT", "REQUEST_CHANGES"]
    rationale: str = Field(min_length=1, max_length=MAX_TEXT)


class ProductDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20000)


class SourceRefOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity: Literal["report", "profile", "match", "hypothesis"]
    revision_id: str
    digest: str


class ProductRevisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    revision_no: int
    title: str
    body: str
    source_refs: list[SourceRefOut]
    content_digest: str
    created_at: datetime


class ProductOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customer_id: uuid.UUID
    hypothesis_id: uuid.UUID
    current_revision: ProductRevisionOut


class IntelNotificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_revision_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20000)


class IntelNotificationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customer_id: uuid.UUID
    match_revision_id: uuid.UUID
    product_type: Literal["INTEL_NOTIFICATION"]
    current_revision: ProductRevisionOut


class HarnessArtifactRefOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifactId: str
    digest: str


class DeliverableRevisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    revision_no: int
    title: str
    body: str
    source_refs: list[SourceRefOut | HarnessArtifactRefOut]
    content_digest: str
    created_at: datetime


class DeliverableOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customer_id: uuid.UUID
    product_type: Literal["ANALYSIS_BRIEF", "HUNT_REPORT", "INTEL_NOTIFICATION"]
    hypothesis_id: uuid.UUID | None
    match_revision_id: uuid.UUID | None
    harness_run_id: uuid.UUID | None
    current_revision: DeliverableRevisionOut
