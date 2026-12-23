"""Analyst API DTOs. Explicit allowlist models, never ORM objects."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.customers.models import ProfileContent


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
    report_revision_id: uuid.UUID
    profile_revision_id: uuid.UUID | None
    pir_revision_id: uuid.UUID | None
    inventory_revision_id: uuid.UUID | None
    content_digest: str
    actor: str
    created_at: datetime
    reassessment_required: bool
    override_stale: bool
    head_revision_no: int
    effective_revision_no: int


class MatchRevisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    match_id: uuid.UUID
    customer_id: uuid.UUID
    report_id: uuid.UUID
    report_revision_id: uuid.UUID
    profile_revision_id: uuid.UUID | None
    pir_revision_id: uuid.UUID | None
    inventory_revision_id: uuid.UUID | None
    overrides_revision_id: uuid.UUID | None
    revision_no: int
    rule_version: str
    outcome: Literal["MATCH", "NO_MATCH", "UNKNOWN"]
    rationale: str
    factors: list[FactorOut]
    content_digest: str
    actor: str
    created_at: datetime
    current: bool


class ReassessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)


class OverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    outcome: Literal["MATCH", "NO_MATCH", "UNKNOWN"]
    rationale: str = Field(min_length=1, max_length=2000)

    @field_validator("rationale")
    @classmethod
    def _require_visible_rationale(cls, value: str) -> str:
        rationale = value.strip()
        if not rationale:
            raise ValueError("rationale must not be blank")
        return rationale


EntityType = Literal["profile", "pir", "inventory"]
ApprovalDecision = Literal["APPROVED", "REJECTED"]


class ApprovalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ApprovalDecision
    approver_email: str | None
    active: bool


class RevisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customer_id: uuid.UUID
    entity_type: EntityType
    revision_no: int
    content_digest: str
    created_at: datetime
    actor_email: str | None
    approval: ApprovalOut | None


class RevisionDetailOut(RevisionOut):
    content: dict[str, Any]


class ProfileResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: uuid.UUID
    current_revision: RevisionDetailOut | None
    approved_revision: RevisionDetailOut | None


class PirRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=2000)
    priority: Literal["P0", "P1", "P2", "P3"]
    status: Literal["OPEN", "ANSWERED", "RETIRED"]


class PirContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirements: list[PirRequirement] = Field(max_length=500)

    @model_validator(mode="after")
    def _unique_keys(self) -> PirContent:
        keys = [requirement.key for requirement in self.requirements]
        if len(keys) != len(set(keys)):
            raise ValueError("PIR requirement keys must be unique")
        return self


class PirContentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: PirContent
    expected_revision: int = Field(ge=0)


class PirResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: uuid.UUID
    current_revision: RevisionDetailOut | None
    approved_revision: RevisionDetailOut | None


InventoryStatus = Literal["declared", "source_sampled", "verified"]


class InventoryAsset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=300)
    scope: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=100)
    status_code: InventoryStatus


class InventoryField(InventoryAsset):
    gap_reason: str | None = Field(default=None, max_length=500)
    last_validated_at: datetime | None = None


class InventoryContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    siem: list[InventoryAsset] = Field(max_length=100)
    log_sources: list[InventoryAsset] = Field(max_length=500)
    fields: list[InventoryField] = Field(max_length=2000)

    @model_validator(mode="after")
    def _unique_catalog_keys(self) -> InventoryContent:
        for label, assets in (
            ("siem", self.siem),
            ("log_sources", self.log_sources),
            ("fields", self.fields),
        ):
            keys = [(asset.name, asset.scope) for asset in assets]
            if len(keys) != len(set(keys)):
                raise ValueError(f"{label} entries must be unique per (name, scope)")
        return self


class InventoryContentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: InventoryContent
    expected_revision: int = Field(ge=0)


class FieldCatalogEntryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    scope: str
    source: str
    status_code: InventoryStatus
    gap_reason: str | None
    last_validated_at: datetime | None


class InventoryRevisionDetailOut(RevisionDetailOut):
    field_catalog: list[FieldCatalogEntryOut]


class InventoryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: uuid.UUID
    current_revision: InventoryRevisionDetailOut | None
    approved_revision: InventoryRevisionDetailOut | None


class DiffEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    op: Literal["added", "removed", "changed"]
    before: str | None
    after: str | None


class DiffResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: uuid.UUID
    entity_type: EntityType
    from_revision_id: uuid.UUID | None
    to_revision_id: uuid.UUID | None
    from_digest: str | None
    to_digest: str
    entries: list[DiffEntry]
    unknown_keys: list[str]


class DiffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_revision_id: uuid.UUID
    to_revision_id: uuid.UUID | None = None


class ImportIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str | None
    code: str
    message: str


class ProfileImportPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    yaml: str


class ProfileImportRequest(ProfileImportPreviewRequest):
    expected_revision: int = Field(ge=0)


class ProfileContentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: dict[str, Any]
    expected_revision: int = Field(ge=0)

    @field_validator("content")
    @classmethod
    def _validated_profile_fields(cls, value: dict[str, Any]) -> dict[str, Any]:
        ProfileContent.model_validate(value)
        return value


class ImportPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    normalized: dict[str, Any]
    diff: DiffResponse
    issues: list[ImportIssue]
    accepted: bool


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision_id: uuid.UUID
    rationale: str = Field(min_length=1, max_length=2000)


class CustomerHistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    kind: Literal["revision", "audit"]
    entity_type: EntityType | None
    revision_no: int | None
    content_digest: str | None
    actor_email: str | None
    occurred_at: datetime
    action: str | None
    approval: ApprovalOut | None
