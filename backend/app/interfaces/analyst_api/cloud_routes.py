"""Read-only analyst routes for the metadata-only cloud model (M8-E E6).

Only the neutral projection is exposed: provider alias, neutral modelRef and the
two server-side flags. The endpoint, the key reference and the organization
literal never enter a response (G-2). The audit list is the append-only
``CLOUD_MODEL_EGRESS_AUDIT`` projection.

The router carries absolute customer paths but no ``/api/analyst/v1`` prefix:
the shared analyst router applies it once.
"""

from __future__ import annotations

import os
import uuid
from typing import Any, cast

from fastapi import APIRouter
from sqlalchemy import text

from app.core.errors import ErrorEnvelope, NotFoundError
from app.core.policy import require_customer_access
from app.integrations.model_port.cloud_model_adapter import CloudModelAuditOut
from app.integrations.model_port.cloud_model_config import (
    CloudModelProviderConfigOut,
    load_cloud_model_config,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.agents.hypothesis_bridge import (
    HypothesisProposalOut,
    ReportContextRef,
    SqlHypothesisStore,
    proposal_context_ref,
)

router = APIRouter(tags=["cloud"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

MAX_AUDIT_ROWS = 100


@router.get(
    "/customers/{customer_id}/cloud/model",
    response_model=CloudModelProviderConfigOut,
    responses=RESPONSES,
)
def cloud_model_config(
    customer_id: uuid.UUID,
    identity: IdentityDep,
) -> CloudModelProviderConfigOut:
    require_customer_access(identity, customer_id)
    config = load_cloud_model_config(os.environ)
    if config is None:
        raise NotFoundError("Cloud model is not configured")
    return CloudModelProviderConfigOut(
        alias=config.alias,
        modelRef=config.modelRef,
        enabled=config.enabled,
        egressEnabled=config.egressEnabled,
    )


@router.get(
    "/customers/{customer_id}/cloud/audit",
    response_model=list[CloudModelAuditOut],
    responses=RESPONSES,
)
def cloud_audit(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[CloudModelAuditOut]:
    require_customer_access(identity, customer_id)
    rows = (
        session.execute(
            text(
                "SELECT payload FROM governance.audit_events "
                "WHERE customer_id = :customer AND action = "
                "'CLOUD_MODEL_EGRESS_AUDIT' "
                "ORDER BY occurred_at DESC, id LIMIT :limit"
            ),
            {"customer": customer_id, "limit": MAX_AUDIT_ROWS},
        )
        .mappings()
        .all()
    )
    return [
        CloudModelAuditOut.model_validate(cast(Any, row["payload"])) for row in rows
    ]


@router.get(
    "/customers/{customer_id}/cloud/hypotheses/{proposal_id}",
    response_model=HypothesisProposalOut,
    responses=RESPONSES,
)
def cloud_hypothesis(
    customer_id: uuid.UUID,
    proposal_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> HypothesisProposalOut:
    require_customer_access(identity, customer_id)
    proposal = SqlHypothesisStore(session).get(
        customer_id=customer_id, proposal_id=proposal_id
    )
    if proposal is None:
        raise NotFoundError("Hypothesis proposal not found")
    return HypothesisProposalOut(
        id=proposal.id,
        customerId=proposal.customer_id,
        feedItemId=proposal.feed_item_id,
        reportId=proposal.report_id,
        promptVersion=proposal.prompt_version,
        model=proposal.model,
        status="PROPOSED",
        createdAt=proposal.created_at,
    )


@router.get(
    "/customers/{customer_id}/cloud/hypotheses/{proposal_id}/context",
    response_model=ReportContextRef,
    responses=RESPONSES,
)
def cloud_hypothesis_context(
    customer_id: uuid.UUID,
    proposal_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> ReportContextRef:
    require_customer_access(identity, customer_id)
    proposal = SqlHypothesisStore(session).get(
        customer_id=customer_id, proposal_id=proposal_id
    )
    if proposal is None or not proposal.content_digest or not proposal.link_digest:
        raise NotFoundError("Hypothesis proposal context not found")
    return proposal_context_ref(proposal)


__all__ = ["router"]
