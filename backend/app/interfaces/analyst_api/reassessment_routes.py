"""Explicit match reassessment and match revision history (M2-05)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ErrorEnvelope, NotFoundError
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


def _match(
    identity: Identity,
    session: Session,
    match_id: uuid.UUID,
) -> Match:
    """RLS already hides another tenant's match, so a miss is the same 404."""
    match = session.execute(select(Match).where(Match.id == match_id)).scalar_one_or_none()
    if match is None or match.customer_id not in identity.customer_ids:
        raise NotFoundError("Match not found")
    return match


@router.post(
    "/matches/{match_id}/reassess",
    response_model=MatchDetail,
    responses=RESPONSES,
)
def reassess_match(
    match_id: uuid.UUID,
    body: ReassessRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> MatchDetail:
    match = _match(identity, session, match_id)
    outcome = reassessment_service.reassess(
        session,
        identity,
        match_id=match.id,
        expected_revision=body.expected_revision,
    )
    return match_detail(
        session,
        customer_id=match.customer_id,
        report_id=match.report_id,
        revision_id=outcome.revision_id,
    )


@router.get(
    "/matches/{match_id}/revisions",
    response_model=list[MatchRevisionOut],
    responses=RESPONSES,
)
def match_revisions(
    match_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[MatchRevisionOut]:
    match = _match(identity, session, match_id)
    revisions = reassessment_service.list_match_revisions(session, identity, match_id)
    current_id = match.effective_revision_id or match.current_revision_id
    return [revision_out(revision, current_id=current_id) for revision in revisions]
