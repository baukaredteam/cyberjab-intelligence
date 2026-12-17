"""Analyst routes for the M10 hunt-hypothesis review queue (published in M10-07).

The queue/detail responses return ``HuntHypothesisView`` — the frozen
``HuntHypothesisCard`` plus its current ``revisionId`` CAS token. The
``/hypotheses/from-feed`` route is never called: the internal review service
checks customer access and the REVIEWER role itself.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.hunting.review_service import (
    HuntDecisionRequest,
    HuntHypothesisView,
    HuntReviewOut,
    SqlHuntReviewStore,
    decide_hunt_hypothesis,
    get_hunt_hypothesis,
    queue_hypotheses,
)

router = APIRouter(tags=["hunt-review"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


@router.get(
    "/customers/{customer_id}/hunting/hypotheses/queue",
    response_model=list[HuntHypothesisView],
    responses=RESPONSES,
)
def list_hunt_queue(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[HuntHypothesisView]:
    return queue_hypotheses(
        identity, customer_id=customer_id, store=SqlHuntReviewStore(session)
    )


@router.get(
    "/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}",
    response_model=HuntHypothesisView,
    responses=RESPONSES,
)
def read_hunt_hypothesis(
    customer_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> HuntHypothesisView:
    return get_hunt_hypothesis(
        identity,
        customer_id=customer_id,
        hypothesis_id=hypothesis_id,
        store=SqlHuntReviewStore(session),
    )


@router.post(
    "/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}/decisions",
    response_model=HuntReviewOut,
    responses=RESPONSES,
)
def decide_hunt_hypothesis_route(
    customer_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    body: HuntDecisionRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> HuntReviewOut:
    store = SqlHuntReviewStore(session)
    out = decide_hunt_hypothesis(
        identity,
        customer_id=customer_id,
        hypothesis_id=hypothesis_id,
        request=body,
        store=store,
        sector=store.customer_sector(customer_id),
    )
    session.commit()
    return out
