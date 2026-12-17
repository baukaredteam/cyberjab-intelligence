"""Thin analyst routes for raw-log onboarding (M7-B).

The router carries absolute customer paths and no `/api/analyst/v1` prefix: the
join ticket registers it on the shared analyst router. All policy, redaction,
parsing, revision and human-gate logic lives in
`app.modules.customers.field_onboarding`; these handlers translate HTTP only.
The field-suggestion port is resolved lazily, so no shared `main.py` edit is
needed and an unconfigured deployment always gets the socket-free mock.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ErrorEnvelope, ForbiddenError
from app.core.logging import get_correlation_id
from app.integrations.field_suggestion_port.mock_adapter import (
    MockFieldSuggestionPort,
)
from app.integrations.field_suggestion_port.port import FieldSuggestionPort
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.customers import field_onboarding
from app.modules.hunting import log_onboarding as hunt_log_onboarding

router = APIRouter(tags=["onboarding"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def get_field_suggestion_port(request: Request) -> FieldSuggestionPort:
    configured = getattr(request.app.state, "field_suggestion_port", None)
    if configured is not None:
        return cast(FieldSuggestionPort, configured)
    return MockFieldSuggestionPort()


FieldSuggestionDep = Annotated[
    FieldSuggestionPort, Depends(get_field_suggestion_port)
]


def _record_self_review_denial(
    request: Request,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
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
                "(:id, :actor_id, :action, 'field_suggestion', :object_id, "
                ":customer_id, :correlation_id, CAST(:payload AS jsonb))"
            ),
            {
                "id": uuid.uuid4(),
                "actor_id": identity.user_id,
                "action": field_onboarding.DENIED_ACTION,
                "object_id": suggestion_id,
                "customer_id": customer_id,
                "correlation_id": get_correlation_id() or "-",
                "payload": '{"reason": "agent_or_author_review_denied"}',
            },
        )


@router.post(
    "/customers/{customer_id}/onboarding/threads",
    response_model=field_onboarding.ThreadOut,
    status_code=201,
    responses=RESPONSES,
)
def create_thread(
    customer_id: uuid.UUID,
    body: field_onboarding.ThreadCreateIn,
    identity: IdentityDep,
    session: SessionDep,
) -> field_onboarding.ThreadOut:
    out = field_onboarding.create_thread(
        session, identity, customer_id=customer_id, body=body
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/onboarding/threads",
    response_model=list[field_onboarding.ThreadOut],
    responses=RESPONSES,
)
def list_threads(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[field_onboarding.ThreadOut]:
    return field_onboarding.list_threads(session, identity, customer_id=customer_id)


@router.post(
    "/customers/{customer_id}/onboarding/threads/{thread_id}/messages",
    response_model=field_onboarding.MessageOut,
    status_code=201,
    responses=RESPONSES,
)
def append_message(
    customer_id: uuid.UUID,
    thread_id: uuid.UUID,
    body: field_onboarding.ChatMessageIn,
    identity: IdentityDep,
    session: SessionDep,
) -> field_onboarding.MessageOut:
    out = field_onboarding.append_message(
        session,
        identity,
        customer_id=customer_id,
        thread_id=thread_id,
        body=body,
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/onboarding/threads/{thread_id}/messages",
    response_model=list[field_onboarding.MessageOut],
    responses=RESPONSES,
)
def list_messages(
    customer_id: uuid.UUID,
    thread_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[field_onboarding.MessageOut]:
    return field_onboarding.list_messages(
        session, identity, customer_id=customer_id, thread_id=thread_id
    )


@router.post(
    "/customers/{customer_id}/onboarding/threads/{thread_id}/messages/{message_id}/uploads",
    response_model=field_onboarding.UploadedFileOut,
    status_code=201,
    responses=RESPONSES,
)
def store_upload(
    customer_id: uuid.UUID,
    thread_id: uuid.UUID,
    message_id: uuid.UUID,
    body: field_onboarding.UploadIn,
    identity: IdentityDep,
    session: SessionDep,
) -> field_onboarding.UploadedFileOut:
    out = field_onboarding.store_upload(
        session,
        identity,
        customer_id=customer_id,
        thread_id=thread_id,
        message_id=message_id,
        body=body,
    )
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/onboarding/threads/{thread_id}/uploads/{upload_id}/suggestions",
    response_model=field_onboarding.FieldSuggestionOut,
    status_code=201,
    responses=RESPONSES,
)
def analyze_upload(
    customer_id: uuid.UUID,
    thread_id: uuid.UUID,
    upload_id: uuid.UUID,
    body: field_onboarding.SuggestionRequest,
    identity: IdentityDep,
    session: SessionDep,
    port: FieldSuggestionDep,
) -> field_onboarding.FieldSuggestionOut:
    out = field_onboarding.analyze_upload(
        session,
        identity,
        customer_id=customer_id,
        thread_id=thread_id,
        upload_id=upload_id,
        request=body,
        port=port,
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/onboarding/suggestions/{suggestion_id}",
    response_model=field_onboarding.FieldSuggestionOut,
    responses=RESPONSES,
)
def get_suggestion(
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> field_onboarding.FieldSuggestionOut:
    return field_onboarding.get_suggestion(
        session, identity, customer_id=customer_id, suggestion_id=suggestion_id
    )


@router.get(
    "/customers/{customer_id}/onboarding/suggestions/{suggestion_id}/preview",
    response_model=field_onboarding.SuggestionPreviewOut,
    responses=RESPONSES,
)
def preview_suggestion(
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> field_onboarding.SuggestionPreviewOut:
    return field_onboarding.preview_suggestion(
        session, identity, customer_id=customer_id, suggestion_id=suggestion_id
    )


@router.post(
    "/customers/{customer_id}/onboarding/suggestions/{suggestion_id}/decisions",
    response_model=field_onboarding.OnboardingDecisionOut,
    responses=RESPONSES,
)
def decide_suggestion(
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    body: field_onboarding.RevisionProposalRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> field_onboarding.OnboardingDecisionOut:
    try:
        out = field_onboarding.decide_suggestion(
            session,
            identity,
            customer_id=customer_id,
            suggestion_id=suggestion_id,
            request=body,
        )
    except field_onboarding.SelfReviewDenied:
        _record_self_review_denial(
            request,
            identity,
            customer_id=customer_id,
            suggestion_id=suggestion_id,
        )
        raise
    except ForbiddenError:
        _record_self_review_denial(
            request,
            identity,
            customer_id=customer_id,
            suggestion_id=suggestion_id,
        )
        raise
    session.commit()
    return out


# --- M10-02: hunt log onboarding (additive; reuses M7-B storage and gate) ----


@router.post(
    "/customers/{customer_id}/hunting/log-onboarding/uploads",
    response_model=hunt_log_onboarding.HuntLogStructureOut,
    status_code=201,
    responses=RESPONSES,
)
def upload_hunt_log(
    customer_id: uuid.UUID,
    body: hunt_log_onboarding.HuntLogUploadIn,
    identity: IdentityDep,
    session: SessionDep,
) -> hunt_log_onboarding.HuntLogStructureOut:
    out = hunt_log_onboarding.upload_hunt_log(
        session, identity, customer_id=customer_id, body=body
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/structure",
    response_model=hunt_log_onboarding.HuntLogStructureOut,
    responses=RESPONSES,
)
def get_hunt_structure(
    customer_id: uuid.UUID,
    upload_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> hunt_log_onboarding.HuntLogStructureOut:
    return hunt_log_onboarding.get_hunt_structure(
        session, identity, customer_id=customer_id, upload_id=upload_id
    )


@router.post(
    "/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/redaction-confirmations",
    response_model=hunt_log_onboarding.HuntLogStructureOut,
    responses=RESPONSES,
)
def confirm_hunt_redaction(
    customer_id: uuid.UUID,
    upload_id: uuid.UUID,
    body: hunt_log_onboarding.RedactionConfirmIn,
    identity: IdentityDep,
    session: SessionDep,
) -> hunt_log_onboarding.HuntLogStructureOut:
    out = hunt_log_onboarding.confirm_redaction(
        session,
        identity,
        customer_id=customer_id,
        upload_id=upload_id,
        request=body,
    )
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/proposals",
    response_model=hunt_log_onboarding.HuntSuggestionOut,
    status_code=201,
    responses=RESPONSES,
)
def propose_hunt_fields(
    customer_id: uuid.UUID,
    upload_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    port: FieldSuggestionDep,
) -> hunt_log_onboarding.HuntSuggestionOut:
    out = hunt_log_onboarding.propose_hunt_fields(
        session,
        identity,
        customer_id=customer_id,
        upload_id=upload_id,
        port=port,
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}",
    response_model=hunt_log_onboarding.HuntSuggestionOut,
    responses=RESPONSES,
)
def get_hunt_suggestion(
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> hunt_log_onboarding.HuntSuggestionOut:
    return hunt_log_onboarding.get_hunt_suggestion(
        session, identity, customer_id=customer_id, suggestion_id=suggestion_id
    )


@router.get(
    "/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}/preview",
    response_model=hunt_log_onboarding.HuntSuggestionPreviewOut,
    responses=RESPONSES,
)
def preview_hunt_suggestion(
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> hunt_log_onboarding.HuntSuggestionPreviewOut:
    return hunt_log_onboarding.preview_hunt_suggestion(
        session, identity, customer_id=customer_id, suggestion_id=suggestion_id
    )


@router.post(
    "/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}/decisions",
    response_model=field_onboarding.OnboardingDecisionOut,
    responses=RESPONSES,
)
def decide_hunt_suggestion(
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    body: field_onboarding.RevisionProposalRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> field_onboarding.OnboardingDecisionOut:
    try:
        out = hunt_log_onboarding.decide_hunt_suggestion(
            session,
            identity,
            customer_id=customer_id,
            suggestion_id=suggestion_id,
            request=body,
        )
    except (field_onboarding.SelfReviewDenied, ForbiddenError):
        _record_self_review_denial(
            request,
            identity,
            customer_id=customer_id,
            suggestion_id=suggestion_id,
        )
        raise
    session.commit()
    return out
