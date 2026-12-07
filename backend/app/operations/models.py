"""ORM models for the 0023 durable-intake tables (RLS via `app.operator`)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = {"schema": "operations"}  # noqa: RUF012 - SQLAlchemy table options

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    result_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    error_category: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdapterCall(Base):
    __tablename__ = "adapter_calls"
    __table_args__ = {"schema": "operations"}  # noqa: RUF012 - SQLAlchemy table options

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    adapter_key: Mapped[str] = mapped_column(String, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("operations.ingestion_jobs.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    invoke_count: Mapped[int] = mapped_column(Integer, nullable=False)
    result_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = {"schema": "operations"}  # noqa: RUF012 - SQLAlchemy table options

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("operations.ingestion_jobs.id"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_error_category: Mapped[str | None] = mapped_column(Text)
