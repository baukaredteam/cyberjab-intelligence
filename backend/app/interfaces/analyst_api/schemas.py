"""Analyst API DTOs. Explicit allowlist models, never ORM objects."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict


class MeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    email: str
    display_name: str
    roles: list[str]
    customer_ids: list[uuid.UUID]


class CustomerSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    sector: str | None


class IntelligenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: uuid.UUID
    report_id: uuid.UUID
    title: str
    summary: str
    outcome: Literal["MATCH", "NO_MATCH", "UNKNOWN"]


class FactorOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    factor: str
    state: Literal["MATCH", "NO_MATCH", "UNKNOWN", "NOT_APPLICABLE"]
    evidence_field: str
    evidence_value: str
    explanation: str


class HypothesisBrief(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: str
    rationale: str
    alternatives: list[str]


class EvidencePointer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    field: str
    value: str


class PreparedCard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_version: str
    rule_version: str
    outcome: Literal["MATCH", "NO_MATCH", "UNKNOWN"]
    relevance_summary: list[FactorOut]
    hypothesis_brief: HypothesisBrief
    evidence_pointers: list[EvidencePointer]
    limitations: list[str]
    recommended_route: Literal["START_ANALYSIS", "NEEDS_CONTEXT", "ARCHIVE"]


class MatchDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_id: uuid.UUID
    revision_id: uuid.UUID
    revision_no: int
    rule_version: str
    outcome: Literal["MATCH", "NO_MATCH", "UNKNOWN"]
    rationale: str
    factors: list[FactorOut]
    prepared_card: PreparedCard
