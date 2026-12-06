"""Relevance models: one current match per customer/report, immutable revisions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (
        UniqueConstraint("customer_id", "report_id", name="uq_matches_customer_report"),
        {"schema": "relevance"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.organizations.id", name="fk_matches_customer_organization"),
        nullable=False,
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("intelligence.reports.id", name="fk_matches_report"),
        nullable=False,
    )
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("relevance.match_revisions.id", name="fk_matches_current_revision"),
        nullable=True,
    )
    effective_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "relevance.match_revisions.id", name="fk_matches_effective_revision"
        ),
        nullable=True,
    )


class MatchRevision(Base):
    __tablename__ = "match_revisions"
    __table_args__ = (
        UniqueConstraint("match_id", "revision_no", name="uq_match_revisions_no"),
        UniqueConstraint("match_id", "content_digest", name="uq_match_revisions_digest"),
        {"schema": "relevance"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("relevance.matches.id", name="fk_match_revisions_match"),
        nullable=False,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.organizations.id", name="fk_match_revisions_customer"),
        nullable=False,
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("intelligence.reports.id", name="fk_match_revisions_report"),
        nullable=False,
    )
    report_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "intelligence.report_revisions.id", name="fk_match_revisions_report_revision"
        ),
        nullable=False,
    )
    profile_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "customers.profile_revisions.id", name="fk_match_revisions_profile_revision"
        ),
        nullable=True,
    )
    pir_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "customers.pir_revisions.id", name="fk_match_revisions_pir_revision"
        ),
        nullable=True,
    )
    inventory_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "customers.inventory_revisions.id",
            name="fk_match_revisions_inventory_revision",
        ),
        nullable=True,
    )
    overrides_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "relevance.match_revisions.id",
            name="fk_match_revisions_overrides_revision",
        ),
        nullable=True,
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(50), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    factors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(20), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MatchReason(Base):
    __tablename__ = "match_reasons"
    __table_args__ = {"schema": "relevance"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    match_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "relevance.match_revisions.id", name="fk_match_reasons_revision"
        ),
        nullable=False,
    )
    factor: Mapped[str] = mapped_column(String(50), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    evidence_field: Mapped[str] = mapped_column(String(100), nullable=False)
    evidence_value: Mapped[str] = mapped_column(String(300), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
