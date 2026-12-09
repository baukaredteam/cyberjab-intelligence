"""Customer profile read, revision history, approve and diff routes (M2-01)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, cast

from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ErrorEnvelope, NotFoundError
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.schemas import (
    ApprovalDecision,
    ApprovalOut,
    ApproveRequest,
    CustomerHistoryEntry,
    DiffEntry,
    DiffRequest,
    DiffResponse,
    EntityType,
    ProfileResponse,
    RevisionDetailOut,
    RevisionOut,
)
from app.modules.audit.service import record_denial
from app.modules.customers import approval_service
from app.modules.customers.approval_service import RevisionState

router = APIRouter(tags=["customers"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def ensure_customer_access(
    request: Request, identity: Identity, customer_id: uuid.UUID
) -> None:
    """404-equivalent for a foreign customer; the denial survives the rollback."""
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
    raise NotFoundError("Customer access denied")


def _approval_out(session: Session, state: RevisionState) -> ApprovalOut | None:
    approval = state.approval
    if approval is None:
        return None
    return ApprovalOut(
        decision=cast(ApprovalDecision, approval.decision),
        approver_email=approval_service.approver_email(session, approval),
        active=state.active,
    )


def revision_out(session: Session, state: RevisionState, entity_type: str) -> RevisionOut:
    return RevisionOut(
        id=state.revision.id,
        customer_id=state.revision.customer_id,
        entity_type=cast(EntityType, entity_type),
        revision_no=state.revision.revision_no,
        content_digest=state.revision.content_digest,
        created_at=state.revision.created_at,
        actor_email=approval_service.revision_actor_email(
            session, entity_type, state.revision.id
        ),
        approval=_approval_out(session, state),
    )


def _revision_detail(
    session: Session, state: RevisionState, entity_type: str
) -> RevisionDetailOut:
    base = revision_out(session, state, entity_type)
    return RevisionDetailOut(**base.model_dump(), content=state.revision.content)


@router.get(
    "/customers/{customer_id}/profile",
    response_model=ProfileResponse,
    responses=RESPONSES,
)
def get_profile(
    request: Request,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> ProfileResponse:
    """Current (possibly proposed) and current approved profile revisions."""
    ensure_customer_access(request, identity, customer_id)
    state = approval_service.profile_state(session, identity, customer_id)
    return ProfileResponse(
        customer_id=customer_id,
        current_revision=(
            _revision_detail(session, state.current, "profile")
            if state.current is not None
            else None
        ),
        approved_revision=(
            _revision_detail(session, state.approved, "profile")
            if state.approved is not None
            else None
        ),
    )


@router.get(
    "/customers/{customer_id}/profile-revisions",
    response_model=list[RevisionOut],
    responses=RESPONSES,
)
def list_profile_revisions(
    request: Request,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[RevisionOut]:
    ensure_customer_access(request, identity, customer_id)
    states = approval_service.list_revisions(session, identity, customer_id, "profile")
    return [revision_out(session, state, "profile") for state in states]


@router.get(
    "/customers/{customer_id}/history",
    response_model=list[CustomerHistoryEntry],
    responses=RESPONSES,
)
def customer_history(
    request: Request,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = approval_service.HISTORY_DEFAULT_LIMIT,
) -> list[CustomerHistoryEntry]:
    ensure_customer_access(request, identity, customer_id)
    entries: list[CustomerHistoryEntry] = []
    for history_record in approval_service.history(
        session, identity, customer_id, limit=limit
    ):
        entries.append(
            CustomerHistoryEntry(
                id=history_record.id,
                kind=cast(Any, history_record.kind),
                entity_type=cast(EntityType | None, history_record.entity_type),
                revision_no=history_record.revision_no,
                content_digest=history_record.content_digest,
                actor_email=history_record.actor_email,
                occurred_at=history_record.occurred_at,
                action=history_record.action,
                approval=(
                    ApprovalOut(
                        decision=cast(ApprovalDecision, history_record.approval.decision),
                        approver_email=approval_service.approver_email(
                            session, history_record.approval
                        ),
                        active=history_record.active,
                    )
                    if history_record.approval is not None
                    else None
                ),
            )
        )
    return entries


@router.get(
    "/customers/{customer_id}/revisions/{entity_type}/{revision_id}",
    response_model=RevisionDetailOut,
    responses=RESPONSES,
)
def get_revision(
    request: Request,
    customer_id: uuid.UUID,
    entity_type: EntityType,
    revision_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> RevisionDetailOut:
    ensure_customer_access(request, identity, customer_id)
    state = approval_service.revision_state(
        session, identity, customer_id, entity_type, revision_id
    )
    return _revision_detail(session, state, entity_type)


@router.post(
    "/customers/{customer_id}/revisions/{entity_type}:approve",
    response_model=RevisionOut,
    responses=RESPONSES,
)
def approve_revision(
    request: Request,
    customer_id: uuid.UUID,
    entity_type: EntityType,
    body: ApproveRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> RevisionOut:
    ensure_customer_access(request, identity, customer_id)
    state = approval_service.approve(
        session,
        identity,
        customer_id=customer_id,
        entity_type=entity_type,
        revision_id=body.revision_id,
        rationale=body.rationale,
    )
    out = revision_out(session, state, entity_type)
    # Commit before the response body leaves: the client's immediate refetch
    # must see the approval, not the pre-commit snapshot (M6-R4 e2e race).
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/revisions/{entity_type}:reject",
    response_model=RevisionOut,
    responses=RESPONSES,
)
def reject_revision(
    request: Request,
    customer_id: uuid.UUID,
    entity_type: EntityType,
    body: ApproveRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> RevisionOut:
    ensure_customer_access(request, identity, customer_id)
    state = approval_service.reject(
        session,
        identity,
        customer_id=customer_id,
        entity_type=entity_type,
        revision_id=body.revision_id,
        rationale=body.rationale,
    )
    out = revision_out(session, state, entity_type)
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/revisions/{entity_type}:diff",
    response_model=DiffResponse,
    responses=RESPONSES,
)
def diff_revisions(
    request: Request,
    customer_id: uuid.UUID,
    entity_type: EntityType,
    body: DiffRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> DiffResponse:
    ensure_customer_access(request, identity, customer_id)
    diff = approval_service.compute_diff(
        session,
        identity,
        customer_id=customer_id,
        entity_type=entity_type,
        from_revision_id=body.from_revision_id,
        to_revision_id=body.to_revision_id,
    )
    return DiffResponse(
        customer_id=customer_id,
        entity_type=entity_type,
        from_revision_id=diff.from_revision_id,
        to_revision_id=diff.to_revision_id,
        from_digest=diff.from_digest,
        to_digest=diff.to_digest,
        entries=[
            DiffEntry(
                field=entry.field,
                op=cast(Any, entry.op),
                before=entry.before,
                after=entry.after,
            )
            for entry in diff.entries
        ],
        unknown_keys=diff.unknown_keys,
    )
