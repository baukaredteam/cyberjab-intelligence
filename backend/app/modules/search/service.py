"""Scoped full-text search service (M5-C).

Order of operations, in one request transaction:

1. authorize the requested scope against `identity.customer_ids` before any
   retrieval (`scopeKey` is a filter, never proof);
2. match the fixed `simple` tsvector through the definer projection;
3. resolve the returned rows again through `search.authorized_hit_ids`, so a
   revoked or out-of-scope revision that appears between the two statements is
   dropped instead of returned;
4. apply the bounded `limit`/`offset` and re-number `position`.

The runtime role holds INSERT only on the index and reads nothing directly; a
direct SELECT is rejected by grants (42501). No provider call, socket or egress
happens in this module.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError, ValidationError
from app.modules.search import models

_CANDIDATE_SQL = text(
    "SELECT id, customer_id, entity_type, entity_id, revision_id, "
    "content_digest, title, snippet, source_refs, rank_position AS position "
    "FROM search.authorized_search(:query, string_to_array(:ids, ',')::uuid[]) "
    "ORDER BY position LIMIT :limit OFFSET :offset"
)
_TOTAL_SQL = text(
    "SELECT count(*) FROM search.authorized_search("
    ":query, string_to_array(:ids, ',')::uuid[])"
)
_RESOLVE_SQL = text(
    "SELECT id FROM search.authorized_hit_ids("
    "string_to_array(:hit_ids, ',')::uuid[], "
    "string_to_array(:ids, ',')::uuid[])"
)


def _scope(identity: Identity, scope_key: uuid.UUID | None) -> tuple[uuid.UUID, ...]:
    """Server-side scope; an unknown key is 404, never an existence hint."""
    if scope_key is None:
        customer_ids = identity.customer_ids
    else:
        if scope_key not in identity.customer_ids:
            raise NotFoundError("Search scope is not authorized")
        customer_ids = (scope_key,)
    if not customer_ids:
        raise NotFoundError("Search scope is empty")
    return customer_ids


def _clean_query(value: str) -> str:
    """Reject a query that is only whitespace or control characters."""
    cleaned = " ".join(value.replace("\x00", " ").split())
    if not cleaned:
        raise ValidationError("Search query is empty")
    return cleaned


def _source_refs(raw: str) -> list[models.SearchSourceRefOut]:
    """Parse the opaque lineage array; a malformed entry is not fabricated."""
    parsed = cast(object, json.loads(raw))
    if not isinstance(parsed, list):
        return []
    refs: list[models.SearchSourceRefOut] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        entry = cast(dict[str, Any], item)
        try:
            refs.append(
                models.SearchSourceRefOut(
                    entity=str(entry["entity"]),
                    revision_id=uuid.UUID(str(entry["revision_id"])),
                    digest=str(entry["digest"]),
                )
            )
        except (KeyError, ValueError):
            continue
    return refs


def _hit(row: Any, position: int) -> models.SearchHit:
    return models.SearchHit(
        entity_type=cast(models.EntityType, str(row["entity_type"])),
        entity_id=cast(uuid.UUID, row["entity_id"]),
        revision_id=cast(uuid.UUID, row["revision_id"]),
        content_digest=str(row["content_digest"]),
        title=str(row["title"]),
        snippet=str(row["snippet"]),
        position=position,
        source_refs=_source_refs(str(row["source_refs"])),
    )


def search(
    session: Session,
    identity: Identity,
    request: models.SearchRequest,
) -> models.SearchOut:
    """Return one bounded page of authorized revisions for the query."""
    customer_ids = _scope(identity, request.scope_key)
    query = _clean_query(request.query)
    params = {"query": query, "ids": ",".join(str(cid) for cid in customer_ids)}

    total = int(
        session.execute(_TOTAL_SQL, params).scalar_one()
    )
    candidates = list(
        session.execute(
            _CANDIDATE_SQL,
            {**params, "limit": request.limit, "offset": request.offset},
        ).mappings()
    )
    if not candidates:
        return models.SearchOut(
            hits=[], total=total, limit=request.limit, offset=request.offset
        )

    allowed = set(
        session.execute(
            _RESOLVE_SQL,
            {
                **params,
                "hit_ids": ",".join(str(row["id"]) for row in candidates),
            },
        )
        .scalars()
        .all()
    )
    hits = [
        _hit(row, request.offset + index + 1)
        for index, row in enumerate(candidates)
        if row["id"] in allowed
    ]
    return models.SearchOut(
        hits=hits,
        total=total,
        limit=request.limit,
        offset=request.offset,
    )
