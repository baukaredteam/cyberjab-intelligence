"""Explicit match reassessment and match revision history (M2-05)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ErrorEnvelope, NotFoundError
from app.interfaces.analyst_api.customer_routes import ensure_customer_access
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.match_presenter import match_detail, revision_out
from app.interfaces.analyst_api.schemas import MatchDetail, MatchRevisionOut, ReassessRequest
from app.modules.relevance import reassessment_service
from app.modules.relevance.models import Match

router = APIRouter(tags=["intelligence"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def match_for_request(
    request: Request,
    identity: Identity,
    session: Session,
    match_id: uuid.UUID,
) -> Match:
    """A foreign match is hidden by RLS; the denial is still recorded."""
    match = session.execute(select(Match).where(Match.id == match_id)).scalar_one_or_none()
    if match is not None:
        ensure_customer_access(request, identity, match.customer_id)
        return match

    tenant = session.execute(
        text("SELECT relevance.match_tenant(:match_id)"), {"match_id": match_id}
    ).scalar_one_or_none()
    if tenant is not None:
        # Raises 404 and writes CUSTOMER_ACCESS_DENIED for a foreign tenant.
        ensure_customer_access(request, identity, tenant)
    raise NotFoundError("Match not found")


@router.post(
    "/matches/{match_id}/reassess",
    response_model=MatchDetail,
    responses=RESPONSES,
)
def reassess_match(
    request: Request,
    match_id: uuid.UUID,
    body: ReassessRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> MatchDetail:
    match = match_for_request(request, identity, session, match_id)
    reassessment_service.reassess(
        session,
        identity,
        match_id=match.id,
        expected_revision=body.expected_revision,
    )
    # The effective revision may still be an earlier human decision.
    out = match_detail(
        session,
        customer_id=match.customer_id,
        report_id=match.report_id,
    )
    session.commit()
    return out


@router.get(
    "/matches/{match_id}/revisions",
    response_model=list[MatchRevisionOut],
    responses=RESPONSES,
)
def match_revisions(
    request: Request,
    match_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[MatchRevisionOut]:
    match = match_for_request(request, identity, session, match_id)
    revisions = reassessment_service.list_match_revisions(session, identity, match_id)
    current_id = match.effective_revision_id or match.current_revision_id
    return [revision_out(revision, current_id=current_id) for revision in revisions]
