"""PIR revision read and commit routes (M2-03)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request
from sqlalchemy.orm import Session

from app.interfaces.analyst_api.customer_routes import (
    RESPONSES,
    ensure_customer_access,
    revision_out,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.schemas import (
    PirContentRequest,
    PirResponse,
    RevisionDetailOut,
    RevisionOut,
)
from app.modules.customers import pir_service
from app.modules.customers.approval_service import RevisionState

router = APIRouter(tags=["customers"])


def _detail(session: Session, state: RevisionState) -> RevisionDetailOut:
    return RevisionDetailOut(
        **revision_out(session, state, "pir").model_dump(),
        content=state.revision.content,
    )


@router.get(
    "/customers/{customer_id}/pir",
    response_model=PirResponse,
    responses=RESPONSES,
)
def get_pir(
    request: Request,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> PirResponse:
    """Current (possibly proposed) and current approved PIR revisions."""
    ensure_customer_access(request, identity, customer_id)
    state = pir_service.pir_state(session, identity, customer_id)
    return PirResponse(
        customer_id=customer_id,
        current_revision=(
            _detail(session, state.current) if state.current is not None else None
        ),
        approved_revision=(
            _detail(session, state.approved) if state.approved is not None else None
        ),
    )


@router.post(
    "/customers/{customer_id}/pir",
    response_model=RevisionOut,
    responses=RESPONSES,
)
def commit_pir(
    request: Request,
    customer_id: uuid.UUID,
    body: PirContentRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> RevisionOut:
    """Append a full PIR revision; edits are never partial."""
    ensure_customer_access(request, identity, customer_id)
    state = pir_service.commit_pir(
        session,
        identity,
        customer_id=customer_id,
        content=body.content.model_dump(),
        expected_revision=body.expected_revision,
    )
    out = revision_out(session, state, "pir")
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/pir-revisions",
    response_model=list[RevisionOut],
    responses=RESPONSES,
)
def list_pir_revisions(
    request: Request,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[RevisionOut]:
    ensure_customer_access(request, identity, customer_id)
    states = pir_service.list_pir_revisions(session, identity, customer_id)
    return [revision_out(session, state, "pir") for state in states]
