"""Assessment routes: claims, evidence, Admiralty ratings and reviews (M4-B).

The router is included by the shared analyst router under `/api/analyst/v1`
and the application factory mounts that router. A self-review or missing author
is a 403 and writes a denial audit on a separate connection, so the event
survives the request transaction rollback. No provider name, spend or raw error
crosses this layer.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ErrorEnvelope, ForbiddenError
from app.core.logging import get_correlation_id
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.assessment import service as assessment
from app.modules.assessment.schemas import (
    AssessmentReviewOut,
    AssessmentReviewRequest,
    ClaimDetail,
    ClaimOut,
    ClaimRequest,
    EvidenceOut,
    EvidenceRequest,
    RatingOut,
    RatingRequest,
)
from app.modules.review import service as review

router = APIRouter(prefix="/assessment", tags=["assessment"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def _record_denial(
    request: Request,
    identity: Identity,
    subject_type: str,
    subject_id: uuid.UUID,
) -> None:
    """Persist a review denial on its own connection (survives the rollback)."""
    engine = request.app.state.denial_engine
    if engine is None:
        return
    with Session(engine) as denial, denial.begin():
        denial.execute(
            text(
                "INSERT INTO governance.audit_events "
                "(id, actor_id, action, object_type, object_id, customer_id, "
                "correlation_id, payload) VALUES "
                "(:id, :actor_id, 'ASSESSMENT_REVIEW_DENIED', :object_type, "
                ":object_id, NULL, :correlation_id, CAST(:payload AS jsonb))"
            ),
            {
                "id": uuid.uuid4(),
                "actor_id": identity.user_id,
                "object_type": subject_type.lower(),
                "object_id": subject_id,
                "correlation_id": get_correlation_id() or "-",
                "payload": json.dumps(
                    {"subject_type": subject_type, "reason": "denied"}
                ),
            },
        )


@router.post(
    "/claims", response_model=ClaimOut, status_code=201, responses=RESPONSES
)
def create_claim(
    body: ClaimRequest, identity: IdentityDep, session: SessionDep
) -> ClaimOut:
    out = assessment.create_claim(session, identity, body)
    session.commit()
    return out


@router.post(
    "/claims/{claim_id}:review",
    response_model=AssessmentReviewOut,
    status_code=201,
    responses=RESPONSES,
)
def review_claim(
    claim_id: uuid.UUID,
    body: AssessmentReviewRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> AssessmentReviewOut:
    if body.revision_id != claim_id:
        raise ConflictError("Stale revision: the body revision does not match")
    try:
        out = review.decide_assessment(
            session,
            identity,
            subject_type="CLAIM",
            subject_id=claim_id,
            decision=body.decision,
            rationale=body.rationale,
        )
    except ForbiddenError:
        _record_denial(request, identity, "CLAIM", claim_id)
        raise
    session.commit()
    return out


@router.post(
    "/evidence",
    response_model=EvidenceOut,
    status_code=201,
    responses=RESPONSES,
)
def create_evidence(
    body: EvidenceRequest, identity: IdentityDep, session: SessionDep
) -> EvidenceOut:
    out = assessment.create_evidence(session, identity, body)
    session.commit()
    return out


@router.post(
    "/admiralty-ratings",
    response_model=RatingOut,
    status_code=201,
    responses=RESPONSES,
)
def create_rating(
    body: RatingRequest, identity: IdentityDep, session: SessionDep
) -> RatingOut:
    out = assessment.create_rating(session, identity, body)
    session.commit()
    return out


@router.get(
    "/claims/{claim_id}", response_model=ClaimDetail, responses=RESPONSES
)
def get_claim(
    claim_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> ClaimDetail:
    return assessment.get_claim(session, claim_id)
