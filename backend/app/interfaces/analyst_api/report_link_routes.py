"""Thin analyst routes for the M8-C feed/report link and its audit.

The router carries absolute customer paths but no ``/api/analyst/v1`` prefix:
the M8-E join ticket registers it on the shared analyst router. Resolution,
scope and refusal semantics live in ``app.modules.intel.report_link``.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.intel import report_link
from app.modules.intel.report_link import FeedReportLinkEventOut, FeedReportLinkOut

router = APIRouter(tags=["feed"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


@router.get(
    "/customers/{customer_id}/feed-items/{item_id}/report-link",
    response_model=FeedReportLinkOut,
    responses=RESPONSES,
)
def get_feed_item_report_link(
    customer_id: uuid.UUID,
    item_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> FeedReportLinkOut:
    return report_link.get_link(
        session, identity, customer_id=customer_id, item_id=item_id
    )


@router.get(
    "/customers/{customer_id}/feed-report-link-events",
    response_model=list[FeedReportLinkEventOut],
    responses=RESPONSES,
)
def list_feed_report_link_events(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    limit: int = 100,
) -> list[FeedReportLinkEventOut]:
    return report_link.list_events(
        session, identity, customer_id=customer_id, limit=limit
    )
