"""Intelligence models: shared reports with immutable revisions."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Report(Base):
    """A shared intelligence report. Customer isolation happens through matches."""

    __tablename__ = "reports"
    __table_args__ = {"schema": "intelligence"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(300), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReportRevision(Base):
    __tablename__ = "report_revisions"
    __table_args__ = (
        UniqueConstraint("report_id", "revision_no", name="uq_report_revisions_no"),
        UniqueConstraint("report_id", "content_digest", name="uq_report_revisions_digest"),
        {"schema": "intelligence"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("intelligence.reports.id"), nullable=False
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    affected_platforms: Mapped[list[str]] = mapped_column(
        ARRAY(String(100)), nullable=False
    )
    applicability: Mapped[str] = mapped_column(String(20), nullable=False)
    sectors: Mapped[list[str]] = mapped_column(ARRAY(String(100)), nullable=False)
    geography: Mapped[list[str]] = mapped_column(ARRAY(String(100)), nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SourceRef(Base):
    __tablename__ = "source_refs"
    __table_args__ = (
        UniqueConstraint("report_revision_id", "source_key", name="uq_source_refs_key"),
        {"schema": "intelligence"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    report_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("intelligence.report_revisions.id"),
        nullable=False,
    )
    source_kind: Mapped[str] = mapped_column(String(50), nullable=False)
    source_key: Mapped[str] = mapped_column(String(300), nullable=False)
