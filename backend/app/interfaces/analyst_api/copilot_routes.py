"""Thin analyst routes for the deterministic Copilot (M12 H-04).

Paths live under `/customers/{customer_id}/copilot`; the shared analyst router
adds `/api/analyst/v1`. All domain work stays in `modules/copilot/service.py`.
Cross-tenant denials are persisted before the 404 envelope leaves the request.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ErrorEnvelope
from app.integrations.field_suggestion_port.mock_adapter import MockFieldSuggestionPort
from app.integrations.field_suggestion_port.port import FieldSuggestionPort
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.audit.service import record_denial
from app.modules.copilot import contracts, service, suggestions
from app.modules.copilot.errors import CopilotSessionNotFound

router = APIRouter(prefix="/customers/{customer_id}/copilot", tags=["copilot"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def _ensure_customer_access(
    request: Request, identity: Identity, customer_id: uuid.UUID
) -> None:
    """Persist a cross-tenant denial on its own connection and hide the tenant."""
    if customer_id in identity.customer_ids:
        return
    engine = request.app.state.denial_engine
    if engine is not None:
        with Session(engine) as denial, denial.begin():
            record_denial(
                denial,
                actor_id=identity.user_id,
                attempted_customer_id=customer_id,
                endpoint=request.url.path,
                method=request.method,
            )
    raise CopilotSessionNotFound()


@router.get(
    "/agents",
    response_model=contracts.CopilotAgentListOut,
    responses=RESPONSES,
)
def list_agents(
    customer_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> contracts.CopilotAgentListOut:
    _ensure_customer_access(request, identity, customer_id)
    return service.list_agents(session, identity, customer_id=customer_id)


@router.post(
    "/sessions",
    response_model=contracts.CopilotSessionOut,
    status_code=201,
    responses=RESPONSES,
)
def create_session(
    customer_id: uuid.UUID,
    body: contracts.CopilotSessionCreateIn,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> contracts.CopilotSessionOut:
    _ensure_customer_access(request, identity, customer_id)
    return service.create_session(
        session, identity, customer_id=customer_id, body=body
    )


@router.get(
    "/sessions",
    response_model=contracts.CopilotSessionListOut,
    responses=RESPONSES,
)
def list_sessions(
    customer_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
    status: Literal["OPEN", "ARCHIVED", "ALL"] = "ALL",
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> contracts.CopilotSessionListOut:
    _ensure_customer_access(request, identity, customer_id)
    return service.list_sessions(
        session,
        identity,
        customer_id=customer_id,
        status=status,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/sessions/{session_id}",
    response_model=contracts.CopilotSessionOut,
    responses=RESPONSES,
)
def get_session(
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> contracts.CopilotSessionOut:
    _ensure_customer_access(request, identity, customer_id)
    return service.get_session(
        session, identity, customer_id=customer_id, session_id=session_id
    )


@router.patch(
    "/sessions/{session_id}",
    response_model=contracts.CopilotSessionOut,
    responses=RESPONSES,
)
def patch_session(
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    body: contracts.CopilotSessionPatchIn,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> contracts.CopilotSessionOut:
    _ensure_customer_access(request, identity, customer_id)
    return service.patch_session(
        session,
        identity,
        customer_id=customer_id,
        session_id=session_id,
        body=body,
    )


@router.get(
    "/sessions/{session_id}/messages",
    response_model=contracts.CopilotMessageListOut,
    responses=RESPONSES,
)
def list_messages(
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
    after_seq: Annotated[int, Query(ge=0, alias="afterSeq")] = 0,
) -> contracts.CopilotMessageListOut:
    _ensure_customer_access(request, identity, customer_id)
    return service.list_messages(
        session,
        identity,
        customer_id=customer_id,
        session_id=session_id,
        after_seq=after_seq,
    )


@router.post(
    "/sessions/{session_id}/messages",
    response_model=contracts.CopilotTurnOut,
    status_code=201,
    responses=RESPONSES,
)
def post_message(
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    body: contracts.CopilotMessageIn,
    request: Request,
    response: Response,
    identity: IdentityDep,
    session: SessionDep,
) -> contracts.CopilotTurnOut:
    _ensure_customer_access(request, identity, customer_id)
    out = service.post_message(
        session,
        identity,
        customer_id=customer_id,
        session_id=session_id,
        body=body,
    )
    if not out.created:
        response.status_code = 200
    return out.turn


def _field_suggestion_port(request: Request) -> FieldSuggestionPort:
    configured = getattr(request.app.state, "field_suggestion_port", None)
    if configured is not None:
        return cast(FieldSuggestionPort, configured)
    return MockFieldSuggestionPort()


@router.post(
    "/suggestions/{suggestion_id}/apply",
    response_model=contracts.CopilotSuggestionOut,
    responses=RESPONSES,
)
def apply_suggestion(
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    body: contracts.CopilotSuggestionDecisionIn,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> contracts.CopilotSuggestionOut:
    _ensure_customer_access(request, identity, customer_id)
    return suggestions.apply_suggestion(
        session,
        identity,
        customer_id=customer_id,
        suggestion_id=suggestion_id,
        expected_digest=body.expectedDigest,
        port=_field_suggestion_port(request),
    )


@router.post(
    "/suggestions/{suggestion_id}/discard",
    response_model=contracts.CopilotSuggestionOut,
    responses=RESPONSES,
)
def discard_suggestion(
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    body: contracts.CopilotSuggestionDecisionIn,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> contracts.CopilotSuggestionOut:
    _ensure_customer_access(request, identity, customer_id)
    return suggestions.discard_suggestion(
        session,
        identity,
        customer_id=customer_id,
        suggestion_id=suggestion_id,
        expected_digest=body.expectedDigest,
    )


@router.get(
    "/relevance/{report_id}/{report_revision_id}/explain",
    response_model=contracts.CopilotRelevanceExplainOut,
    responses=RESPONSES,
)
def explain_relevance(
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    report_revision_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> contracts.CopilotRelevanceExplainOut:
    _ensure_customer_access(request, identity, customer_id)
    return service.explain_relevance(
        session,
        identity,
        customer_id=customer_id,
        report_id=report_id,
        report_revision_id=report_revision_id,
    )
