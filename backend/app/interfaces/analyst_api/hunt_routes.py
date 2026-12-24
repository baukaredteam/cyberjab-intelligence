"""Analyst routes for the hunt-hypothesis review queue.

The queue/detail responses return ``HuntHypothesisView`` — the frozen
``HuntHypothesisCard`` plus its current ``revisionId`` CAS token. The
``/hypotheses/from-feed`` route is never called: the internal review service
checks customer access and the REVIEWER role itself.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ErrorEnvelope
from app.core.logging import get_correlation_id
from app.core.policy import require_customer_access
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.harness.human_gates import (
    ACTION_M10_ROUTE_DENIED,
    is_harness_origin_hypothesis,
)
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


def _record_harness_route_denial(
    request: Request,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
) -> None:
    engine = request.app.state.denial_engine
    if engine is None:
        return
    with Session(engine) as denial, denial.begin():
        denial.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(customer_id)},
        )
        denial.execute(
            text(
                "INSERT INTO governance.audit_events "
                "(id, actor_id, action, object_type, object_id, customer_id, "
                "correlation_id, payload) VALUES "
                "(:id, :actor_id, :action, 'hunt_hypothesis', :object_id, "
                ":customer_id, :correlation_id, CAST(:payload AS jsonb))"
            ),
            {
                "id": uuid.uuid4(),
                "actor_id": identity.user_id,
                "action": ACTION_M10_ROUTE_DENIED,
                "object_id": hypothesis_id,
                "customer_id": customer_id,
                "correlation_id": get_correlation_id() or "-",
                "payload": json.dumps(
                    {
                        "reason": "harness_h1_required",
                        "route": "m10_hypothesis_decisions",
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            },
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
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> HuntReviewOut:
    require_customer_access(identity, customer_id)
    if is_harness_origin_hypothesis(
        session, customer_id=customer_id, hypothesis_id=hypothesis_id
    ):
        _record_harness_route_denial(
            request,
            identity,
            customer_id=customer_id,
            hypothesis_id=hypothesis_id,
        )
        raise ConflictError(
            "This hypothesis is reviewed through the harness H1 gate"
        )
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
