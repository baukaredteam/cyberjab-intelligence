"""Explicit development/test drain and reconciliation endpoint."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.core.config import AppEnv
from app.core.errors import ErrorEnvelope, ForbiddenError
from app.interfaces.operator_api.deps import IdentityDep, SessionDep, SettingsDep
from app.interfaces.operator_api.schemas import DrainResult
from app.operations.drain import drain_once

router = APIRouter(tags=["operator"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def ensure_drain_allowed(app_env: AppEnv) -> None:
    """The drain is a development/test tool, never a production surface."""
    if app_env is AppEnv.PRODUCTION:
        raise ForbiddenError("The ingestion drain is not available in production")


@router.post(
    "/ingestions/drain",
    response_model=DrainResult,
    responses=RESPONSES,
)
def drain(
    session: SessionDep,
    identity: IdentityDep,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> DrainResult:
    """Process PENDING events and reconcile marked jobs; never the adapter."""
    ensure_drain_allowed(settings.app_env)
    outcome = drain_once(session, identity=identity, limit=limit)
    return DrainResult(
        processed=outcome.processed,
        succeeded=outcome.succeeded,
        failed=outcome.failed,
        skipped=outcome.skipped,
    )
