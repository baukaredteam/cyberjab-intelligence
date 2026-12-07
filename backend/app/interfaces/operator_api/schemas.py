"""Operator DTOs. Every model forbids extra fields by construction."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict

ErrorCategory = Literal[
    "INVALID_PAYLOAD",
    "BUDGET_EXHAUSTED",
    "ADAPTER_UNAVAILABLE",
    "AMBIGUOUS_RESULT",
]
JobStatus = Literal["QUEUED", "NEEDS_RECONCILIATION", "SUCCEEDED", "FAILED"]
DocumentKey = Literal["R1", "R2", "with-unknown-keys"]


class IngestionRequest(BaseModel):
    """Only allowlisted document keys; there is no free-form path or tool call."""

    model_config = ConfigDict(extra="forbid")

    document_key: DocumentKey


class IngestionJobView(BaseModel):
    """What the operator sees: state and a category, never a raw error."""

    model_config = ConfigDict(extra="forbid")

    job_id: uuid.UUID
    status: JobStatus
    result_revision_id: uuid.UUID | None
    error_category: ErrorCategory | None
