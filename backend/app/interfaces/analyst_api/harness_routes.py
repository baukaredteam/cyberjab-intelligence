"""Thin analyst routes for the harness core.

The router carries customer-scoped paths without the `/api/analyst/v1` prefix
so the shared analyst router registers them once. Policy, contracts, gates and
audit live in `app.modules.harness`; handlers only translate HTTP.
"""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any, cast

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ErrorEnvelope, ValidationError
from app.core.logging import get_correlation_id
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.harness.contracts import (
    AdvanceOut,
    AdvanceRequest,
    CancelRunRequest,
    H1DecisionOut,
    H1DecisionRequest,
    H2DecisionOut,
    H2DecisionRequest,
    H3DecisionOut,
    H3DecisionRequest,
    HarnessAdvanceBlocked,
    HarnessArtifactForbidden,
    HarnessMemoryRevisionDenied,
    HarnessRoleDenied,
    HarnessRunNotFound,
    HarnessSelfReviewDenied,
    HarnessTenantDenied,
    HuntOutcomeIntake,
    OutcomeRecordOut,
    RunCreateRequest,
    RunTimelineView,
    RunView,
)
from app.modules.harness.human_gates import decide_h1, decide_h2, decide_h3, record_outcome
from app.modules.harness.orchestrator import Orchestrator
from app.modules.harness.run_service import (
    READ_ROLES,
    cancel_run,
    create_run,
    get_run,
    list_runs,
    require_role,
    require_tenant,
    timeline_for_run,
)

router = APIRouter(tags=["harness"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

_DENIED = (
    HarnessTenantDenied,
    HarnessRunNotFound,
    HarnessRoleDenied,
    HarnessArtifactForbidden,
    HarnessAdvanceBlocked,
    HarnessMemoryRevisionDenied,
    HarnessSelfReviewDenied,
)


def _record_denial(request: Request, identity: Identity, exc: Exception) -> None:
    """Persist the denial on its own connection; the request transaction rolls back."""
    engine = cast(Engine | None, request.app.state.denial_engine)
    if engine is None:
        return
    audit_action = str(getattr(exc, "audit_action", "HARNESS_ACCESS_DENIED"))
    reason = str(getattr(exc, "reason_code", type(exc).__name__))
    audit_customer_id = cast(uuid.UUID | None, getattr(exc, "audit_customer_id", None))
    attempted_customer_id = cast(
        uuid.UUID | None, getattr(exc, "attempted_customer_id", None)
    )
    run_id = cast(uuid.UUID | None, getattr(exc, "run_id", None))
    object_id = run_id or attempted_customer_id or audit_customer_id or identity.user_id
    object_type = "harness_run" if run_id is not None else "harness_runs"
    correlation = str(run_id) if run_id is not None else (get_correlation_id() or "-")
    payload = json.dumps(
        {
            "reason": reason,
            "endpoint": request.url.path,
            "method": request.method,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    with Session(engine) as denial, denial.begin():
        denial.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(identity.user_id)},
        )
        denial.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": ",".join(str(cid) for cid in identity.customer_ids)},
        )
        denial.execute(
            text(
                "INSERT INTO governance.audit_events "
                "(id, actor_id, action, object_type, object_id, customer_id, "
                "attempted_customer_id, correlation_id, payload) VALUES "
                "(:id, :actor, :action, :object_type, :object_id, :customer_id, "
                ":attempted, :corr, CAST(:payload AS jsonb))"
            ),
            {
                "id": uuid.uuid4(),
                "actor": identity.user_id,
                "action": audit_action,
                "object_type": object_type,
                "object_id": object_id,
                "customer_id": audit_customer_id,
                "attempted": attempted_customer_id,
                "corr": correlation,
                "payload": payload,
            },
        )


def enforce_harness_read_scope(
    request: Request, identity: Identity, customer_id: uuid.UUID
) -> None:
    """Tenant and read-role checks that persist their denial audit before raising."""
    try:
        require_tenant(identity, customer_id)
        require_role(identity, READ_ROLES, customer_id=customer_id)
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise


@router.post(
    "/customers/{customer_id}/harness/runs",
    response_model=RunView,
    status_code=201,
    responses=RESPONSES,
)
def create_run_route(
    customer_id: uuid.UUID,
    body: RunCreateRequest,
    response: Response,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> RunView:
    try:
        out = create_run(session, identity, customer_id=customer_id, request=body)
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise
    session.commit()
    if not out.created:
        response.status_code = 200
    return out.run


@router.get(
    "/customers/{customer_id}/harness/runs",
    response_model=list[RunView],
    responses=RESPONSES,
)
def list_runs_route(
    customer_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RunView]:
    try:
        return list_runs(
            session, identity, customer_id=customer_id, limit=limit, offset=offset
        )
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise


@router.get(
    "/customers/{customer_id}/harness/runs/{run_id}",
    response_model=RunView,
    responses=RESPONSES,
)
def get_run_route(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> RunView:
    try:
        return get_run(session, identity, customer_id=customer_id, run_id=run_id)
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise


@router.post(
    "/customers/{customer_id}/harness/runs/{run_id}/cancel",
    response_model=RunView,
    responses=RESPONSES,
)
def cancel_run_route(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
    body: CancelRunRequest | None = None,
) -> RunView:
    reason_code = body.reasonCode if body is not None else None
    try:
        out = cancel_run(
            session,
            identity,
            customer_id=customer_id,
            run_id=run_id,
            reason_code=reason_code,
        )
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/harness/runs/{run_id}/advance",
    response_model=AdvanceOut,
    responses=RESPONSES,
)
def advance_run_route(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    body: AdvanceRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> AdvanceOut:
    # M15-09 opt-in: read the raw query parameter so the frozen OpenAPI path is
    # unchanged (declaring a Query parameter would change the snapshot).
    raw_candidate = request.query_params.get("candidateRunId")
    try:
        candidate_run_id = uuid.UUID(raw_candidate) if raw_candidate else None
    except ValueError as exc:
        raise ValidationError("candidateRunId must be a UUID") from exc
    try:
        out = Orchestrator(session).advance(
            identity,
            customer_id=customer_id,
            run_id=run_id,
            request=body,
            candidate_run_id=candidate_run_id,
        )
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/harness/runs/{run_id}/h1/decisions",
    response_model=H1DecisionOut,
    responses=RESPONSES,
)
def decide_h1_route(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    body: H1DecisionRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> H1DecisionOut:
    try:
        out = decide_h1(
            session,
            identity,
            customer_id=customer_id,
            run_id=run_id,
            request=body,
        )
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/harness/runs/{run_id}/outcome",
    response_model=OutcomeRecordOut,
    responses=RESPONSES,
)
def record_outcome_route(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    body: HuntOutcomeIntake,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> OutcomeRecordOut:
    try:
        out = record_outcome(
            session,
            identity,
            customer_id=customer_id,
            run_id=run_id,
            intake=body,
        )
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/harness/runs/{run_id}/h2/decisions",
    response_model=H2DecisionOut,
    responses=RESPONSES,
)
def decide_h2_route(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    body: H2DecisionRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> H2DecisionOut:
    try:
        out = decide_h2(
            session,
            identity,
            customer_id=customer_id,
            run_id=run_id,
            request=body,
        )
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/harness/runs/{run_id}/h3/decisions",
    response_model=H3DecisionOut,
    responses=RESPONSES,
)
def decide_h3_route(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    body: H3DecisionRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> H3DecisionOut:
    try:
        out = decide_h3(
            session,
            identity,
            customer_id=customer_id,
            run_id=run_id,
            request=body,
        )
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/harness/runs/{run_id}/timeline",
    response_model=RunTimelineView,
    responses=RESPONSES,
)
def timeline_route(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> RunTimelineView:
    try:
        return timeline_for_run(
            session, identity, customer_id=customer_id, run_id=run_id
        )
    except _DENIED as exc:
        _record_denial(request, identity, exc)
        raise
