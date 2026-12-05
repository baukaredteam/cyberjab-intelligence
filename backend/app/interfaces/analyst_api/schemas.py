"""Analyst API DTOs. Explicit allowlist models, never ORM objects."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict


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
