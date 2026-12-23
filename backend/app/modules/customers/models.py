"""Customer (organization) models. Customers are analytical entities, not users."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

MAX_WEBSITE_LENGTH = 2048
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def validate_website(value: str) -> str:
    """Validate a customer website URL (http/https with a real host name)."""
    if not isinstance(value, str):
        raise ValueError("website must be a string")
    if not value or value != value.strip() or len(value) > MAX_WEBSITE_LENGTH:
        raise ValueError(
            f"website must be a URL between 1 and {MAX_WEBSITE_LENGTH} characters"
        )
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("website must not contain whitespace or control characters")
    parsed = urlsplit(value)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("website must use http or https")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("website must not contain credentials")
    host = parsed.hostname
    if not host or "." not in host:
        raise ValueError("website must include a valid host name")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("website port is invalid") from exc
    labels = host.split(".")
    top_level = labels[-1]
    if len(top_level) < 2 or not top_level.isalpha():
        raise ValueError("website must include a valid top-level domain")
    if any(not _HOST_LABEL.fullmatch(label) for label in labels):
        raise ValueError("website host name is invalid")
    return value


class ProfileContent(BaseModel):
    """Typed view of the known profile fields kept in revision content JSONB."""

    model_config = ConfigDict(extra="allow")

    sector: str | None = None
    geo: list[str] = Field(default_factory=list)
    platforms: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)
    website: str | None = None
    siem: str | None = None

    @field_validator("geo", "platforms", "technologies", mode="before")
    @classmethod
    def _absent_list_is_empty(cls, value: Any) -> Any:
        return [] if value is None else value

    @field_validator("website")
    @classmethod
    def _valid_website(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_website(value)


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = {"schema": "customers"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    sector: Mapped[str | None] = mapped_column(String(100))
    geo: Mapped[list[str]] = mapped_column(ARRAY(String(100)), nullable=False, default=list)
    platforms: Mapped[list[str]] = mapped_column(
        ARRAY(String(100)), nullable=False, default=list
    )
    siem: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProfileRevision(Base):
    """Immutable version of an organization's declared context."""

    __tablename__ = "profile_revisions"
    __table_args__ = (
        UniqueConstraint("customer_id", "revision_no", name="uq_profile_revisions_no"),
        UniqueConstraint("customer_id", "content_digest", name="uq_profile_revisions_digest"),
        {"schema": "customers"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.organizations.id", name="fk_profile_revisions_customer"),
        nullable=False,
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RevisionApproval(Base):
    """Append-only decision on one exact immutable revision."""

    __tablename__ = "revision_approvals"
    __table_args__ = {"schema": "customers"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.organizations.id", name="fk_revision_approvals_customer"),
        nullable=False,
    )
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    approver_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("identity.users.id", name="fk_revision_approvals_approver"),
        nullable=False,
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
