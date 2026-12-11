"""Thin analyst routes for M8-A egress status, query preview and audit.

The router carries absolute customer paths but no ``/api/analyst/v1`` prefix:
the M8-E join ticket registers it on the shared analyst router. Policy, scope
and refusal semantics live in ``app.modules.intel.egress_policy``.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.intel import egress_policy
from app.modules.intel.egress_policy import (
    EgressAuditOut,
    EgressPolicyOut,
    QueryPreviewIn,
    QueryPreviewOut,
    TransportFactory,
)

router = APIRouter(tags=["egress"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def get_egress_transport(request: Request) -> TransportFactory | None:
    """Lazy DI: nothing is configured until M8-E registers a live adapter."""
    return cast(
        TransportFactory | None,
        getattr(request.app.state, "egress_transport_factory", None),
    )


EgressTransportDep = Annotated[
    TransportFactory | None, Depends(get_egress_transport)
]


@router.get(
    "/customers/{customer_id}/egress/sources/{source_id}",
    response_model=EgressPolicyOut,
    responses=RESPONSES,
)
def egress_status(
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> EgressPolicyOut:
    return egress_policy.egress_status(
        session, identity, customer_id=customer_id, source_id=source_id
    )


@router.post(
    "/customers/{customer_id}/egress/sources/{source_id}/preview",
    response_model=QueryPreviewOut,
    responses=RESPONSES,
)
def preview_query(
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    body: QueryPreviewIn,
    identity: IdentityDep,
    session: SessionDep,
) -> QueryPreviewOut:
    return egress_policy.preview_query(
        session,
        identity,
        customer_id=customer_id,
        source_id=source_id,
        body=body,
    )


@router.get(
    "/customers/{customer_id}/egress/audit",
    response_model=list[EgressAuditOut],
    responses=RESPONSES,
)
def list_audit(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[EgressAuditOut]:
    return egress_policy.list_audit(session, identity, customer_id=customer_id)
