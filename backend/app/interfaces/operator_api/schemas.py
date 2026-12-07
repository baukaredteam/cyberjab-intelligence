"""Operator DTOs. Every model forbids extra fields by construction."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

ErrorCategory = Literal[
    "INVALID_PAYLOAD",
    "BUDGET_EXHAUSTED",
    "ADAPTER_UNAVAILABLE",
    "AMBIGUOUS_RESULT",
    "CONFIGURATION_ERROR",
]
JobStatus = Literal["QUEUED", "NEEDS_RECONCILIATION", "SUCCEEDED", "FAILED"]
DocumentKey = Literal["R1", "R2", "with-unknown-keys"]
AdapterCallStatus = Literal["RESERVED", "SUCCEEDED", "FAILED"]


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


class BudgetView(BaseModel):
    """Abstract units for one UTC period; no currency, price or spend field."""

    model_config = ConfigDict(extra="forbid")

    period_start: datetime
    period_end: datetime
    limit_units: int
    used_units: int


class AdapterCallView(BaseModel):
    """One adapter call as the operator may see it: state, count, category."""

    model_config = ConfigDict(extra="forbid")

    status: AdapterCallStatus
    invoke_count: int
    error_category: ErrorCategory | None


class DrainResult(BaseModel):
    """Counters from one explicit drain/reconciliation pass."""

    model_config = ConfigDict(extra="forbid")

    processed: int
    succeeded: int
    failed: int
    skipped: int
