"""Assessment domain: versioned claims, evidence and Admiralty ratings.

Mirrors migration 0027. Every row is append-only and points at an exact
`intelligence.source_refs` row through an opaque UUID; a provider name is never
stored. The two Admiralty scales are independent string codes, not numbers.

`confirmed_by_other_sources` and `independent_lines` are server constants in M4:
one versioned source ref means a single origin, so the values are `False` and `1`
(M7 owns triangulation). They are exposed as properties rather than columns so a
client can never set them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class ClaimKind(StrEnum):
    FACT = "FACT"
    ASSESSMENT = "ASSESSMENT"
    MACHINE_CORRELATION = "MACHINE_CORRELATION"


class Provenance(StrEnum):
    CURATED = "CURATED"
    RESEARCHED_ASSESSMENT = "RESEARCHED_ASSESSMENT"
    MACHINE_DERIVED = "MACHINE_DERIVED"
    COMMUNITY = "COMMUNITY"
    UPSTREAM_AI_LABEL = "UPSTREAM_AI_LABEL"


class Confidence(StrEnum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"


class Relation(StrEnum):
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    NONDIAGNOSTIC = "NONDIAGNOSTIC"


class Claim(Base):
    """One immutable revision of a claim; versions share a `claim_key`."""

    __tablename__ = "claims"
    __table_args__ = (
        UniqueConstraint("claim_key", "revision_no", name="uq_claims_key_revision"),
        UniqueConstraint("claim_key", "content_digest", name="uq_claims_key_digest"),
        {"schema": "assessment"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    claim_key: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    claim_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    estimative_language: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[str | None] = mapped_column(String(10))
    severity: Mapped[str | None] = mapped_column(String(20))
    tlp: Mapped[str | None] = mapped_column(String(10))
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("identity.users.id", name="fk_claims_owner")
    )
    next_step: Mapped[str | None] = mapped_column(Text)
    provenance: Mapped[str] = mapped_column(String(30), nullable=False)
    pending_research: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    caveat: Mapped[str | None] = mapped_column(Text)
    truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    freshness_basis: Mapped[str | None] = mapped_column(Text)
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_ref_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("intelligence.source_refs.id", name="fk_claims_source_ref"),
        nullable=False,
    )
    source_revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    @property
    def confirmed_by_other_sources(self) -> bool:
        """M4 server constant: one source ref is one origin (waiver M7)."""
        return False

    @property
    def independent_lines(self) -> int:
        """M4 server constant: a claim has at most one independent line."""
        return 1


class Evidence(Base):
    """Immutable evidence attached to a claim revision."""

    __tablename__ = "evidence"
    __table_args__ = {"schema": "assessment"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    claim_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assessment.claims.id", name="fk_evidence_claim"),
        nullable=False,
    )
    source_ref_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("intelligence.source_refs.id", name="fk_evidence_source_ref"),
        nullable=False,
    )
    source_revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    locator: Mapped[str | None] = mapped_column(Text)
    relation: Mapped[str] = mapped_column(String(20), nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    provenance: Mapped[str] = mapped_column(String(30), nullable=False)
    pending_research: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    caveat: Mapped[str | None] = mapped_column(Text)
    truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    freshness_basis: Mapped[str | None] = mapped_column(Text)
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AdmiraltyRating(Base):
    """Independent human reliability and credibility codes for a claim."""

    __tablename__ = "admiralty_ratings"
    __table_args__ = (
        UniqueConstraint(
            "claim_id",
            "evidence_id",
            "content_digest",
            name="uq_ratings_claim_evidence_digest",
        ),
        {"schema": "assessment"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    claim_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assessment.claims.id", name="fk_ratings_claim"),
        nullable=False,
    )
    evidence_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assessment.evidence.id", name="fk_ratings_evidence"),
    )
    source_reliability: Mapped[str | None] = mapped_column(String(1))
    information_credibility: Mapped[str | None] = mapped_column(String(1))
    analyst_confidence: Mapped[str | None] = mapped_column(String(10))
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("identity.users.id", name="fk_ratings_author"),
        nullable=False,
    )
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
