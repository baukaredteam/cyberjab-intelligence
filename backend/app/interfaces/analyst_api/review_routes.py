"""Review queue, review decisions and product draft routes (M1-06b)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from sqlalchemy import text

from app.core.errors import ErrorEnvelope
from app.core.policy import require_role
from app.interfaces.analyst_api.analysis_schemas import (
    ProductDraftRequest,
    ProductOut,
    ProductRevisionOut,
    ReviewDecisionRequest,
    ReviewQueueItem,
    SourceRefOut,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.products import service as products
from app.modules.review import service as review

router = APIRouter(prefix="/api/analyst/v1", tags=["review"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def _report_title(session: SessionDep, customer_id: uuid.UUID, report_id: uuid.UUID) -> str | None:
    return session.execute(
        text(
            "SELECT title FROM intelligence.authorized_report_feed() "
            "WHERE customer_id = :c AND report_id = :r"
        ),
        {"c": customer_id, "r": report_id},
    ).scalar_one_or_none()


@router.get("/reviews/queue", response_model=list[ReviewQueueItem], responses=RESPONSES)
def review_queue(identity: IdentityDep, session: SessionDep) -> list[ReviewQueueItem]:
    require_role(identity, "REVIEWER")
    return [
        ReviewQueueItem(
            **row,  # type: ignore[arg-type]
            report_title=_report_title(session, row["customer_id"], row["report_id"]),  # type: ignore[arg-type]
        )
        for row in review.queue(session)
    ]


@router.post(
    "/analyses/{analysis_id}/review-decisions",
    response_model=ReviewQueueItem | None,
    responses=RESPONSES,
)
def review_decision(
    analysis_id: uuid.UUID,
    body: ReviewDecisionRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> None:
    review.decide(
        session,
        identity,
        analysis_id=analysis_id,
        revision_id=body.revision_id,
        decision=body.decision,
        rationale=body.rationale,
    )
    return None


def _product_out(data: dict[str, Any]) -> ProductOut:
    product = data["product"]
    revision = data["revision"]
    return ProductOut(
        id=product.id,
        customer_id=product.customer_id,
        hypothesis_id=product.hypothesis_id,
        current_revision=ProductRevisionOut(
            id=revision.id,
            revision_no=revision.revision_no,
            title=revision.title,
            body=revision.body,
            source_refs=[SourceRefOut.model_validate(ref) for ref in revision.source_refs],
            content_digest=revision.content_digest,
            created_at=revision.created_at,
        ),
    )


@router.post("/products", response_model=ProductOut, responses=RESPONSES)
def create_product(
    body: ProductDraftRequest, identity: IdentityDep, session: SessionDep
) -> ProductOut:
    revision = products.create_draft(
        session, identity, analysis_id=body.analysis_id, title=body.title, body=body.body
    )
    return _product_out(products.get_product(session, identity, revision.product_id))


@router.get("/products", response_model=list[ProductOut], responses=RESPONSES)
def list_products(identity: IdentityDep, session: SessionDep) -> list[ProductOut]:
    return [
        _product_out(data)
        for data in products.list_products(session, identity)
        if data["revision"] is not None
    ]


@router.get("/products/{product_id}", response_model=ProductOut, responses=RESPONSES)
def get_product(
    product_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> ProductOut:
    return _product_out(products.get_product(session, identity, product_id))
