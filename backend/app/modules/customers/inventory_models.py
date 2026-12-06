"""Inventory revision and field catalog models. Rows are immutable."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class InventoryRevision(Base):
    __tablename__ = "inventory_revisions"
    __table_args__ = (
        UniqueConstraint("customer_id", "revision_no", name="uq_inventory_revisions_no"),
        UniqueConstraint(
            "customer_id", "content_digest", name="uq_inventory_revisions_digest"
        ),
        {"schema": "customers"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "customers.organizations.id", name="fk_inventory_revisions_customer"
        ),
        nullable=False,
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_marker: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("identity.users.id", name="fk_inventory_revisions_creator"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FieldCatalogEntry(Base):
    __tablename__ = "field_catalog_entries"
    __table_args__ = (
        CheckConstraint(
            "status_code IN ('declared','source_sampled','verified')",
            name="ck_field_catalog_entries_status",
        ),
        UniqueConstraint(
            "inventory_revision_id",
            "name",
            "scope",
            name="uq_field_catalog_entries_key",
        ),
        {"schema": "customers"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "customers.organizations.id", name="fk_field_catalog_entries_customer"
        ),
        nullable=False,
    )
    inventory_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "customers.inventory_revisions.id", name="fk_field_catalog_entries_revision"
        ),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    scope: Mapped[str] = mapped_column(String(200), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    status_code: Mapped[str] = mapped_column(String(20), nullable=False)
    gap_reason: Mapped[str | None] = mapped_column(String(500))
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
