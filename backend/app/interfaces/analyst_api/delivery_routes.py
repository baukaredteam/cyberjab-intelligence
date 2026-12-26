"""Delivery history routes: human-recorded facts and their DRAFT feedback task."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Path
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.products import delivery, feedback

router = APIRouter(prefix="/api/analyst/v1", tags=["deliveries"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

ProductId = Annotated[uuid.UUID, Path()]


class DeliveryRequest(BaseModel):
    """`extra="forbid"`: transport, spend or provider fields never reach analyst."""

    model_config = ConfigDict(extra="forbid")

    revision_id: uuid.UUID
    export_id: uuid.UUID
    actor_id: uuid.UUID
    expected_revision_id: uuid.UUID
    note: str | None = Field(default=None, max_length=2000)


class FeedbackOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    delivery_id: uuid.UUID
    status: Literal["DRAFT", "TRIAGED"]
    due_at: datetime
    occurred_at: datetime
    verdict: Literal["USEFUL", "NOT_USEFUL", "NEEDS_FOLLOWUP"] | None = None
    triaged_at: datetime | None = None
    triaged_by: uuid.UUID | None = None


class FeedbackTriageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["USEFUL", "NOT_USEFUL", "NEEDS_FOLLOWUP"]
    note: str | None = Field(default=None, max_length=2000)


class DeliveryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customer_id: uuid.UUID
    product_id: uuid.UUID
    export_id: uuid.UUID
    revision_id: uuid.UUID
    actor_id: uuid.UUID
    channel_code: Literal["HUMAN_RECORDED"]
    occurred_at: datetime
    note: str | None
    feedback: FeedbackOut


def _feedback_out(row: dict[str, Any]) -> FeedbackOut:
    return FeedbackOut.model_validate(row)


def _delivery_out(row: dict[str, Any]) -> DeliveryOut:
    return DeliveryOut(
        id=row["id"],
        customer_id=row["customer_id"],
        product_id=row["product_id"],
        export_id=row["export_id"],
        revision_id=row["revision_id"],
        actor_id=row["actor_id"],
        channel_code=cast(Literal["HUMAN_RECORDED"], row["channel_code"]),
        occurred_at=row["occurred_at"],
        note=row["note"],
        feedback=_feedback_out(row["feedback"]),
    )


@router.post(
    "/products/{product_id}/deliveries",
    status_code=201,
    response_model=DeliveryOut,
    responses=RESPONSES,
)
def create_delivery(
    product_id: ProductId,
    body: DeliveryRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> DeliveryOut:
    row = delivery.record_human_delivery(
        session,
        identity,
        product_id=product_id,
        revision_id=body.revision_id,
        export_id=body.export_id,
        actor_id=body.actor_id,
        expected_revision_id=body.expected_revision_id,
        note=body.note,
    )
    out = _delivery_out(row)
    session.commit()
    return out


@router.get(
    "/products/{product_id}/deliveries",
    response_model=list[DeliveryOut],
    responses=RESPONSES,
)
def list_deliveries(
    product_id: ProductId, identity: IdentityDep, session: SessionDep
) -> list[DeliveryOut]:
    return [
        _delivery_out(row)
        for row in delivery.list_deliveries(session, identity, product_id)
    ]


@router.post(
    "/feedback/{feedback_id}/triage",
    status_code=200,
    response_model=FeedbackOut,
    responses=RESPONSES,
)
def triage_feedback(
    feedback_id: uuid.UUID,
    body: FeedbackTriageRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> FeedbackOut:
    row = feedback.triage_feedback(
        session,
        identity,
        feedback_id=feedback_id,
        verdict=body.verdict,
        note=body.note,
    )
    out = _feedback_out(row)
    session.commit()
    return out
