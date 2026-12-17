"""Hidden analyst routes for the M10-06 hunt-hypothesis review queue.

Every route is registered with ``include_in_schema=False`` so the frozen
OpenAPI snapshot and ``generated.ts`` stay unchanged until M10-07. The
``/hypotheses/from-feed`` route is never called: the internal review service
checks customer access and the REVIEWER role itself.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.hunting.contracts import HuntHypothesisCard
from app.modules.hunting.review_service import (
    HuntDecisionRequest,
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
    response_model=list[HuntHypothesisCard],
    include_in_schema=False,
    responses=RESPONSES,
)
def list_hunt_queue(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[HuntHypothesisCard]:
    return queue_hypotheses(
        identity, customer_id=customer_id, store=SqlHuntReviewStore(session)
    )


@router.get(
    "/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}",
    response_model=HuntHypothesisCard,
    include_in_schema=False,
    responses=RESPONSES,
)
def read_hunt_hypothesis(
    customer_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> HuntHypothesisCard:
    return get_hunt_hypothesis(
        identity,
        customer_id=customer_id,
        hypothesis_id=hypothesis_id,
        store=SqlHuntReviewStore(session),
    )


@router.post(
    "/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}/decisions",
    response_model=HuntReviewOut,
    include_in_schema=False,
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
