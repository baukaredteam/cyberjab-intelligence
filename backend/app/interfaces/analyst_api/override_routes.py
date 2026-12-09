"""Human override of a match outcome (M2-06, D-05)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.match_presenter import match_detail
from app.interfaces.analyst_api.reassessment_routes import match_for_request
from app.interfaces.analyst_api.schemas import MatchDetail, OverrideRequest
from app.modules.relevance import override_service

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


@router.post(
    "/matches/{match_id}/override",
    response_model=MatchDetail,
    responses=RESPONSES,
)
def override_match(
    request: Request,
    match_id: uuid.UUID,
    body: OverrideRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> MatchDetail:
    match = match_for_request(request, identity, session, match_id)
    outcome = override_service.override(
        session,
        identity,
        match_id=match.id,
        expected_revision=body.expected_revision,
        outcome=body.outcome,
        rationale=body.rationale,
    )
    out = match_detail(
        session,
        customer_id=match.customer_id,
        report_id=match.report_id,
        revision_id=outcome.revision_id,
    )
    session.commit()
    return out
