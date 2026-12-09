"""Thin analyst routes for environment-aware hypothesis generation (M6-R4-C).

The router carries the absolute customer paths but no `/api/analyst/v1` prefix:
the join ticket registers it on the shared analyst router. Policy, validation,
dedup, cap and the human gate live in `app.modules.hunting.generator`; these
handlers only translate HTTP to that service.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ErrorEnvelope
from app.core.logging import get_correlation_id
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.hunting import generator
from app.modules.hunting.environment_check import EnvironmentCheck

router = APIRouter(tags=["hunting"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

# A generation can answer 200 without creating a row: an idempotent repeat
# returns the stored proposal, and BLOCKED_TELEMETRY/failed returns a journalled
# run with no proposal. Both are part of the contract, not just runtime.
GENERATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **RESPONSES,
    200: {"model": generator.GenerationOut},
}


def get_environment_port(
    request: Request,
    session: SessionDep,
    identity: IdentityDep,
    customer_id: uuid.UUID,
) -> generator.EnvironmentResultPort:
    """The frozen M6-R4-B port for this request.

    A configured port (the M6-R4-C slice tests and explicit fixtures) wins.
    Otherwise the B implementation is built from the request session and the
    authorized customer, so one globally shared snapshot can never answer for
    the wrong tenant.
    """
    configured = getattr(request.app.state, "environment_port", None)
    if configured is not None:
        return cast(generator.EnvironmentResultPort, configured)
    return cast(
        generator.EnvironmentResultPort,
        EnvironmentCheck.from_session(
            session,
            customer_id=customer_id,
            allowed_customer_ids=list(identity.customer_ids),
        ),
    )


EnvironmentPortDep = Annotated[
    generator.EnvironmentResultPort, Depends(get_environment_port)
]


def _record_self_review_denial(
    request: Request,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    proposal_id: uuid.UUID,
) -> None:
    """Persist the denial on its own connection; the request transaction rolls back."""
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
                "(:id, :actor_id, :action, 'hypothesis_proposal', :object_id, "
                ":customer_id, :correlation_id, CAST(:payload AS jsonb))"
            ),
            {
                "id": uuid.uuid4(),
                "actor_id": identity.user_id,
                "action": generator.DENIED_ACTION,
                "object_id": proposal_id,
                "customer_id": customer_id,
                "correlation_id": get_correlation_id() or "-",
                "payload": '{"reason": "author_is_reviewer"}',
            },
        )


@router.post(
    "/customers/{customer_id}/hypothesis-generations",
    response_model=generator.GenerationOut,
    status_code=201,
    responses=GENERATE_RESPONSES,
)
def generate_hypothesis(
    customer_id: uuid.UUID,
    body: generator.HypothesisDraftIn,
    response: Response,
    identity: IdentityDep,
    session: SessionDep,
    environment: EnvironmentPortDep,
) -> generator.GenerationOut:
    outcome = generator.generate(
        session,
        identity,
        customer_id=customer_id,
        draft=body,
        environment=environment,
    )
    out = generator.GenerationOut(run=outcome.run, proposals=outcome.proposals)
    session.commit()
    if not outcome.created:
        response.status_code = 200
    return out


@router.get(
    "/customers/{customer_id}/hypothesis-proposals",
    response_model=list[generator.HypothesisDraftOut],
    responses=RESPONSES,
)
def list_hypothesis_proposals(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[generator.HypothesisDraftOut]:
    return generator.list_proposals(session, identity, customer_id=customer_id)


@router.post(
    "/customers/{customer_id}/hypothesis-proposals/{proposal_id}/decisions",
    response_model=generator.DecisionOut,
    responses=RESPONSES,
)
def decide_hypothesis_proposal(
    customer_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: generator.DecisionRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> generator.DecisionOut:
    try:
        out = generator.decide(
            session,
            identity,
            customer_id=customer_id,
            proposal_id=proposal_id,
            request=body,
        )
    except generator.SelfReviewDenied:
        _record_self_review_denial(
            request,
            identity,
            customer_id=customer_id,
            proposal_id=proposal_id,
        )
        raise
    session.commit()
    return out
