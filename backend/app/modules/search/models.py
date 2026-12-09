"""DTOs and closed vocabularies for scoped full-text search (M5-C).

The request forbids unknown keys, so a client cannot send provider, STIX/TAXII
or ranking controls. `scopeKey` is accepted as an alias of `scope_key` for the
locked contract; the server compares it with `identity.customer_ids` before any
query and returns 404, never 403, for an out-of-scope key.

A hit pins the exact `revision_id` and `content_digest` of the authorized text
it was indexed from. `position` is presentation order, not a quality score, and
`source_refs` carries the opaque lineage only.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_QUERY_LENGTH = 200
MAX_LIMIT = 50
DEFAULT_LIMIT = 20

EntityType = Literal["REPORT", "CLAIM", "PRODUCT", "MEMORY_RECORD"]
ENTITY_TYPES: tuple[EntityType, ...] = (
    "REPORT",
    "CLAIM",
    "PRODUCT",
    "MEMORY_RECORD",
)


class SearchRequest(BaseModel):
    """One bounded query; `scopeKey` is optional and never trusted by itself."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    query: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH)
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(default=0, ge=0)
    scope_key: uuid.UUID | None = Field(default=None, alias="scopeKey")


class SearchSourceRefOut(BaseModel):
    """Opaque lineage pointer; never a provider name or transport id."""

    model_config = ConfigDict(extra="forbid")

    entity: str
    revision_id: uuid.UUID
    digest: str


class SearchHit(BaseModel):
    """One authorized revision, resolved after the match."""

    model_config = ConfigDict(extra="forbid")

    entity_type: EntityType
    entity_id: uuid.UUID
    revision_id: uuid.UUID
    content_digest: str
    title: str
    snippet: str
    position: int
    source_refs: list[SearchSourceRefOut]


class SearchOut(BaseModel):
    """A bounded page plus a bounded total count of matching revisions."""

    model_config = ConfigDict(extra="forbid")

    hits: list[SearchHit]
    total: int
    limit: int
    offset: int
