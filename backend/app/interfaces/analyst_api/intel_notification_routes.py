"""Intel notification routes: create, list and read drafts derived from matches."""

from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.analysis_schemas import (
    IntelNotificationOut,
    IntelNotificationRequest,
    ProductRevisionOut,
    SourceRefOut,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.products import intel_notifications
from app.modules.products.models import Product, ProductRevision

router = APIRouter(prefix="/api/analyst/v1", tags=["intel-notifications"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def _revision_out(revision: ProductRevision) -> ProductRevisionOut:
    return ProductRevisionOut(
        id=revision.id,
        revision_no=revision.revision_no,
        title=revision.title,
        body=revision.body,
        source_refs=[SourceRefOut.model_validate(ref) for ref in revision.source_refs],
        content_digest=revision.content_digest,
        created_at=revision.created_at,
    )


def _notification_out(
    product: Product, revision: ProductRevision
) -> IntelNotificationOut:
    return IntelNotificationOut(
        id=product.id,
        customer_id=product.customer_id,
        match_revision_id=cast(uuid.UUID, product.match_revision_id),
        product_type="INTEL_NOTIFICATION",
        current_revision=_revision_out(revision),
    )


@router.post(
    "/customers/{customer_id}/intel-notifications",
    response_model=IntelNotificationOut,
    responses=RESPONSES,
)
def create_notification(
    customer_id: uuid.UUID,
    body: IntelNotificationRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> IntelNotificationOut:
    product, revision = intel_notifications.create_intel_notification(
        session,
        identity,
        customer_id=customer_id,
        match_revision_id=body.match_revision_id,
        title=body.title,
        body=body.body,
    )
    out = _notification_out(product, revision)
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/intel-notifications",
    response_model=list[IntelNotificationOut],
    responses=RESPONSES,
)
def list_notifications(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[IntelNotificationOut]:
    return [
        _notification_out(product, revision)
        for product, revision in intel_notifications.list_intel_notifications(
            session, identity, customer_id=customer_id
        )
    ]


@router.get(
    "/customers/{customer_id}/intel-notifications/{notification_id}",
    response_model=IntelNotificationOut,
    responses=RESPONSES,
)
def get_notification(
    customer_id: uuid.UUID,
    notification_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> IntelNotificationOut:
    product, revision = intel_notifications.get_intel_notification(
        session,
        identity,
        customer_id=customer_id,
        notification_id=notification_id,
    )
    return _notification_out(product, revision)
