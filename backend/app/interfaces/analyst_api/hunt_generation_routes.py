"""Additive analyst route for hunt-hypothesis generation.

The handler only translates HTTP to ``generate_hunt_hypothesis``. Policy,
the relevance gate, redaction confirmation and generation live in the service;
``/hypotheses/from-feed`` is never used.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request, Response

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.cloud_deps import build_analyst_hypothesis_model
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.agents import analyst_keys
from app.modules.hunting.generation_service import (
    HuntGenerateRequest,
    RelevanceGateNotApproved,
    generate_hunt_hypothesis,
)
from app.modules.hunting.review_service import HuntHypothesisView

router = APIRouter(tags=["hunt-generation"])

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
    "/customers/{customer_id}/hunting/hypotheses/generate",
    response_model=HuntHypothesisView,
    status_code=201,
    responses=RESPONSES,
)
def generate_hunt_hypothesis_route(
    customer_id: uuid.UUID,
    body: HuntGenerateRequest,
    response: Response,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> HuntHypothesisView:
    api_key_ref = analyst_keys.key_ref_for_run(
        session, identity, customer_id=customer_id
    )
    model = build_analyst_hypothesis_model(
        request, identity, session, api_key_ref=api_key_ref
    )
    try:
        view, created = generate_hunt_hypothesis(
            session,
            identity,
            customer_id=customer_id,
            request=body,
            model=model,
        )
    except RelevanceGateNotApproved:
        # A NO_MATCH gate appended an idempotent SKIP audit row; keep it.
        session.commit()
        raise
    session.commit()
    if not created:
        response.status_code = 200
    return view
