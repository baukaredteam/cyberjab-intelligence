"""Bounded operator surfaces: recent jobs and adapter-call ledger rows."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.core.errors import ErrorEnvelope
from app.interfaces.operator_api.deps import IdentityDep, SessionDep
from app.interfaces.operator_api.schemas import (
    AdapterCallStatus,
    AdapterCallView,
    ErrorCategory,
    IngestionJobView,
    JobStatus,
)
from app.operations.intake import set_operator_scope
from app.operations.models import AdapterCall, IngestionJob

router = APIRouter(tags=["operator"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


@router.get(
    "/jobs",
    response_model=list[IngestionJobView],
    responses=RESPONSES,
)
def list_jobs(
    session: SessionDep,
    identity: IdentityDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IngestionJobView]:
    """Newest jobs first; the contract bounds the page to 50."""
    with session.begin():
        set_operator_scope(session)
        rows = (
            session.execute(
                select(IngestionJob)
                .order_by(IngestionJob.created_at.desc(), IngestionJob.id)
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
    return [
        IngestionJobView(
            job_id=row.id,
            status=cast(JobStatus, row.status),
            result_revision_id=row.result_revision_id,
            error_category=cast(ErrorCategory | None, row.error_category),
        )
        for row in rows
    ]


@router.get(
    "/adapter-calls",
    response_model=list[AdapterCallView],
    responses=RESPONSES,
)
def list_adapter_calls(
    session: SessionDep,
    identity: IdentityDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AdapterCallView]:
    """Adapter state without provider name/protocol/internal ids."""
    with session.begin():
        set_operator_scope(session)
        rows = session.execute(
            select(AdapterCall, IngestionJob.error_category)
            .join(IngestionJob, IngestionJob.id == AdapterCall.job_id)
            .order_by(IngestionJob.created_at.desc(), AdapterCall.id)
            .offset(offset)
            .limit(limit)
        ).all()
    return [
        AdapterCallView(
            status=cast(AdapterCallStatus, call.status),
            invoke_count=call.invoke_count,
            error_category=cast(ErrorCategory | None, category),
        )
        for call, category in rows
    ]
