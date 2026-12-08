"""ORM models for the 0023/0024 durable-intake and budget tables.

The runtime SQL in `intake.py`, `budget.py` and `drain.py` is explicit, but the
read surfaces (`GET /jobs`, `/adapter-calls`, `/budget`) use these mappers so the
column contract lives in one place and is exercised by the real process.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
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
    deferred_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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


class BudgetAccount(Base):
    __tablename__ = "budget_accounts"
    __table_args__ = {"schema": "operations"}  # noqa: RUF012 - SQLAlchemy table options

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    scope_key: Mapped[str] = mapped_column(Text, nullable=False)
    period_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    period_end: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    limit_units: Mapped[int] = mapped_column(Integer, nullable=False)
    used_units: Mapped[int] = mapped_column(Integer, nullable=False)
    reset_timezone: Mapped[str] = mapped_column(Text, nullable=False)
    reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cost_model: Mapped[str] = mapped_column(String(30), nullable=False)


class BudgetLedgerEntry(Base):
    __tablename__ = "budget_ledger_entries"
    __table_args__ = {"schema": "operations"}  # noqa: RUF012 - SQLAlchemy table options

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("operations.budget_accounts.id"),
        nullable=False,
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("operations.ingestion_jobs.id")
    )
    adapter_call_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("operations.adapter_calls.id")
    )
    delta_units: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    cost_code: Mapped[str | None] = mapped_column(String(40))
    tool_family: Mapped[str | None] = mapped_column(String(40))
    composite: Mapped[bool] = mapped_column(Boolean, nullable=False)
    terminal_error: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ProviderResetWindow(Base):
    __tablename__ = "provider_reset_windows"
    __table_args__ = {"schema": "operations"}  # noqa: RUF012 - SQLAlchemy table options

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    scope_key: Mapped[str] = mapped_column(Text, nullable=False)
    reset_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    timezone: Mapped[str] = mapped_column(Text, nullable=False)
    used_units: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
