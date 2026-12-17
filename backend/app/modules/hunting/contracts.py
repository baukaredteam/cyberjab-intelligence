"""Frozen Pydantic contracts for M10 hunt hypothesis cards.

Mirrors the TypeScript card contract in M10-tickets section 2.3. Every model
forbids extra keys, bounds the free-text and digest lengths, requires
``verified: Literal[True]`` on evidence quotes, and normalizes its lists:
mapping rows and card evidence are sorted and deduplicated before use.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AdmiraltyRel = Literal["A", "B", "C", "D", "E", "F"]
AdmiraltyCred = Literal["1", "2", "3", "4", "5", "6"]
HuntStatus = Literal["PROPOSED", "IN_REVIEW", "ACCEPTED", "REJECTED"]
AqlStaticCheck = Literal["PASS", "FAIL"]
AqlMappingSource = Literal["DETERMINISTIC", "LLM_PROPOSED"]
Confidence = Literal["LOW", "MODERATE", "HIGH"]

TECHNIQUE_ID_PATTERN = r"^T[0-9]{4}([.][0-9]{3})?$"
DIGEST_PATTERN = r"^[0-9a-f]{64}$"


class HuntEvidenceQuote(BaseModel):
    """One verbatim report quote; unverified quotes are unrepresentable."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    quote: str = Field(min_length=1, max_length=2000)
    reportRevisionId: uuid.UUID
    reportDigest: str = Field(
        min_length=64, max_length=64, pattern=DIGEST_PATTERN
    )
    verified: Literal[True]

    @field_validator("quote")
    @classmethod
    def _quote_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("quote must not be blank")
        return value


class HuntFieldMapping(BaseModel):
    """One Sigma-to-QRadar field mapping with its provenance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sigmaField: str = Field(min_length=1, max_length=200)
    qradarField: str = Field(min_length=1, max_length=200)
    source: AqlMappingSource


class HuntAqlDraft(BaseModel):
    """Draft AQL query, sorted mapping rows and static-check result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str = Field(min_length=1, max_length=20000)
    mapping: list[HuntFieldMapping] = Field(default_factory=list, max_length=200)
    staticCheck: AqlStaticCheck
    note: str = Field(max_length=4000)

    @model_validator(mode="after")
    def _normalize_mapping(self) -> Self:
        unique: dict[tuple[str, str, str], HuntFieldMapping] = {}
        for row in self.mapping:
            unique.setdefault((row.sigmaField, row.qradarField, row.source), row)
        ordered = [unique[key] for key in sorted(unique)]
        object.__setattr__(self, "mapping", ordered)
        return self


class HuntAdmiralty(BaseModel):
    """Two independent Admiralty codes plus a bounded confidence label."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sourceReliability: AdmiraltyRel | None
    informationCredibility: AdmiraltyCred | None
    confidence: Confidence


class HuntLinkedAsset(BaseModel):
    """Inventory asset an analyst attached to an accepted hypothesis."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=200)
    scope: str = Field(min_length=1, max_length=300)


class HuntHypothesisCard(BaseModel):
    """The full review card returned for one hunt hypothesis."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    customerId: uuid.UUID
    reportId: uuid.UUID
    reportDigest: str = Field(
        min_length=64, max_length=64, pattern=DIGEST_PATTERN
    )
    techniqueId: str = Field(pattern=TECHNIQUE_ID_PATTERN)
    logSourceType: str = Field(min_length=1, max_length=200)
    statement: str = Field(min_length=1, max_length=2000)
    evidence: list[HuntEvidenceQuote] = Field(min_length=1)
    admiralty: HuntAdmiralty
    aqlDraft: HuntAqlDraft
    status: HuntStatus
    note: str | None = Field(default=None, max_length=4000)
    linkedCustomerId: uuid.UUID | None = None
    linkedAsset: HuntLinkedAsset | None = None
    contentDigest: str = Field(
        min_length=64, max_length=64, pattern=DIGEST_PATTERN
    )
    createdAt: datetime

    @model_validator(mode="after")
    def _normalize_evidence(self) -> Self:
        unique: dict[tuple[str, str, str, bool], HuntEvidenceQuote] = {}
        for quote in self.evidence:
            key = (
                str(quote.reportDigest),
                str(quote.reportRevisionId),
                quote.quote,
                quote.verified,
            )
            unique.setdefault(key, quote)
        ordered = [unique[key] for key in sorted(unique)]
        object.__setattr__(self, "evidence", ordered)
        return self


__all__ = [
    "AdmiraltyCred",
    "AdmiraltyRel",
    "AqlMappingSource",
    "AqlStaticCheck",
    "Confidence",
    "HuntAdmiralty",
    "HuntAqlDraft",
    "HuntEvidenceQuote",
    "HuntFieldMapping",
    "HuntHypothesisCard",
    "HuntLinkedAsset",
    "HuntStatus",
]
