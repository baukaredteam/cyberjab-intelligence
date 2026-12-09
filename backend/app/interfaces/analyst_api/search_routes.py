"""Scoped full-text search routes (M5-C).

The router is not mounted by `analyst_api/router.py` on this branch: M5-E owns
that additive line and the OpenAPI regeneration. It keeps the same prefix pattern
as the other analyst routers, so the join is one `include_router` call.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.search import models
from app.modules.search import service as search_service

router = APIRouter(prefix="/search", tags=["search"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


@router.post("", response_model=models.SearchOut, responses=RESPONSES)
def search(
    body: models.SearchRequest, identity: IdentityDep, session: SessionDep
) -> models.SearchOut:
    """Match authorized revision text and resolve each hit again by scope."""
    return search_service.search(session, identity, body)
