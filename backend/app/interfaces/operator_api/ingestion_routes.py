"""Named ingestion operations only: submit or retry one document, read one job."""

from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.interfaces.operator_api.deps import IdentityDep, PortDep, SessionDep
from app.interfaces.operator_api.schemas import (
    ErrorCategory,
    IngestionJobView,
    IngestionRequest,
    JobStatus,
)
from app.operations.intake import IngestionView, load_job, retry, submit

router = APIRouter(tags=["operator"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def _dto(view: IngestionView) -> IngestionJobView:
    return IngestionJobView(
        job_id=view.job_id,
        status=cast(JobStatus, view.status),
        result_revision_id=view.result_revision_id,
        error_category=cast(ErrorCategory | None, view.error_category),
    )


@router.post(
    "/ingestions",
    response_model=IngestionJobView,
    status_code=202,
    responses=RESPONSES,
)
def create_ingestion(
    body: IngestionRequest,
    session: SessionDep,
    identity: IdentityDep,
    port: PortDep,
) -> IngestionJobView:
    """Reserve, fetch, commit. A repeat returns the same durable job."""
    view = submit(
        session, identity=identity, document_key=body.document_key, port=port
    )
    return _dto(view)


@router.post(
    "/ingestions/{job_id}/retry",
    response_model=IngestionJobView,
    status_code=202,
    responses=RESPONSES,
)
def retry_ingestion(
    job_id: uuid.UUID,
    session: SessionDep,
    identity: IdentityDep,
    port: PortDep,
) -> IngestionJobView:
    """Explicitly unlock one safe FAILED job; never a RESERVED attempt."""
    return _dto(retry(session, identity=identity, job_id=job_id, port=port))


@router.get(
    "/ingestions/{job_id}",
    response_model=IngestionJobView,
    responses=RESPONSES,
)
def get_ingestion(
    job_id: uuid.UUID,
    session: SessionDep,
    identity: IdentityDep,
) -> IngestionJobView:
    """Read job state; the operator never sees adapter or database details."""
    return _dto(load_job(session, job_id))
