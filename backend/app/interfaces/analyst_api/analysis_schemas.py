"""Analysis workflow DTOs (M1-06a)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_TEXT = 4000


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
    status: Literal["DRAFT", "UNDER_REVIEW", "APPROVED", "REJECTED"]
    validation_outcome: str | None
    current_revision: HypothesisRevisionOut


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
