"""Pydantic DTOs for claims, evidence, Admiralty ratings and their reviews (M4-B).

The two Admiralty scales are independent string vocabularies, never numbers:
`source_reliability` is A-F and `information_credibility` is '1'-'6'. The DTOs
have no score, average, percentage or composite field. Every request forbids
unknown keys, so a client can never send `confirmed_by_other_sources` or any
other server constant. A NULL code means UNKNOWN; TLP 2.0 and severity are
closed vocabularies.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_TEXT = 20000
MAX_RATIONALE = 2000

ClaimKind = Literal["FACT", "ASSESSMENT", "MACHINE_CORRELATION"]
Provenance = Literal[
    "CURATED",
    "RESEARCHED_ASSESSMENT",
    "MACHINE_DERIVED",
    "COMMUNITY",
    "UPSTREAM_AI_LABEL",
]
Confidence = Literal["LOW", "MODERATE", "HIGH"]
Relation = Literal["SUPPORTS", "CONTRADICTS", "NONDIAGNOSTIC"]
Reliability = Literal["A", "B", "C", "D", "E", "F"]
Credibility = Literal["1", "2", "3", "4", "5", "6"]
AnalystConfidence = Literal["LOW", "MODERATE", "HIGH"]
Tlp = Literal["CLEAR", "GREEN", "AMBER", "AMBER+STRICT", "RED"]
Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]
ReviewDecision = Literal["ACCEPT", "REJECT", "REQUEST_EVIDENCE"]
ReviewState = Literal["PENDING", "ACCEPT", "REJECT", "REQUEST_EVIDENCE"]
AssessmentSubject = Literal["CLAIM", "RATING"]


class ClaimRequest(BaseModel):
    """One new revision of a claim; `claim_key` and digest are server-derived."""

    model_config = ConfigDict(extra="forbid")

    source_ref_id: uuid.UUID
    source_revision_no: int = Field(ge=1)
    claim_kind: ClaimKind
    statement: str = Field(min_length=1, max_length=MAX_TEXT)
    estimative_language: str | None = Field(default=None, max_length=MAX_TEXT)
    confidence: Confidence | None = None
    severity: Severity | None = None
    tlp: Tlp | None = None
    owner_id: uuid.UUID | None = None
    next_step: str | None = Field(default=None, max_length=MAX_TEXT)
    provenance: Provenance
    pending_research: bool = False
    caveat: str | None = Field(default=None, max_length=MAX_TEXT)
    truncated: bool = False
    freshness_basis: str | None = Field(default=None, max_length=MAX_TEXT)
    as_of: datetime | None = None


class EvidenceRequest(BaseModel):
    """One immutable evidence row attached to a claim revision."""

    model_config = ConfigDict(extra="forbid")

    claim_id: uuid.UUID
    source_ref_id: uuid.UUID
    source_revision_no: int = Field(ge=1)
    locator: str | None = Field(default=None, max_length=MAX_TEXT)
    relation: Relation
    provenance: Provenance
    pending_research: bool = False
    caveat: str | None = Field(default=None, max_length=MAX_TEXT)
    truncated: bool = False
    freshness_basis: str | None = Field(default=None, max_length=MAX_TEXT)
    as_of: datetime | None = None


class RatingRequest(BaseModel):
    """Two independent Admiralty codes plus a separate analyst confidence."""

    model_config = ConfigDict(extra="forbid")

    claim_id: uuid.UUID
    evidence_id: uuid.UUID | None = None
    source_reliability: Reliability | None = None
    information_credibility: Credibility | None = None
    analyst_confidence: AnalystConfidence | None = None
    rationale: str = Field(min_length=1, max_length=MAX_RATIONALE)


class ReviewDecisionRequest(BaseModel):
    """Append-only review decision on an exact claim or rating revision."""

    model_config = ConfigDict(extra="forbid")

    revision_id: uuid.UUID
    decision: ReviewDecision
    rationale: str = Field(min_length=1, max_length=MAX_TEXT)


class ClaimOut(BaseModel):
    """Headline state of a claim revision; `active` is derived, never stored."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    claim_key: uuid.UUID
    revision_no: int
    content_digest: str
    review_state: ReviewState
    active: bool


class EvidenceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    claim_id: uuid.UUID
    source_ref_id: uuid.UUID
    source_revision_no: int
    locator: str | None
    relation: Relation
    content_digest: str
    provenance: Provenance
    pending_research: bool
    caveat: str | None
    truncated: bool
    freshness_basis: str | None
    as_of: datetime | None
    created_at: datetime


class RatingOut(BaseModel):
    """Rating state; single origin and unreachable credibility are constants."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    claim_id: uuid.UUID
    evidence_id: uuid.UUID | None
    source_reliability: Reliability | None
    information_credibility: Credibility | None
    analyst_confidence: AnalystConfidence | None
    rationale: str
    review_state: ReviewState
    active: bool
    origin_backed: Literal[False] = False
    credibility_1_reachable: Literal[False] = False
    created_at: datetime


class ClaimDetail(ClaimOut):
    """A claim revision with its evidence, ratings and derived review state."""

    statement: str
    claim_kind: ClaimKind
    estimative_language: str | None
    confidence: Confidence | None
    severity: Severity | None
    tlp: Tlp | None
    provenance: Provenance
    pending_research: bool
    caveat: str | None
    truncated: bool
    freshness_basis: str | None
    as_of: datetime | None
    source_ref_id: uuid.UUID
    source_revision_no: int
    confirmed_by_other_sources: Literal[False]
    independent_lines: Literal[1]
    evidence: list[EvidenceOut]
    ratings: list[RatingOut]


class AssessmentReviewOut(BaseModel):
    """One append-only review decision; `active` is derived from the head row."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    subject_type: AssessmentSubject
    subject_id: uuid.UUID
    decision: ReviewDecision
    from_state: str | None
    reviewer_id: uuid.UUID
    rationale: str | None
    active: bool
    created_at: datetime
