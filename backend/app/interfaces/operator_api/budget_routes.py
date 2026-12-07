"""The single budget read surface. Abstract units, never a currency."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.interfaces.operator_api.deps import IdentityDep, SessionDep
from app.interfaces.operator_api.schemas import BudgetView
from app.operations.budget import load_budget

router = APIRouter(tags=["operator"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


@router.get("/budget", response_model=BudgetView, responses=RESPONSES)
def get_budget(session: SessionDep, identity: IdentityDep) -> BudgetView:
    """Read the current account; the period is UTC and the unit is abstract."""
    snapshot = load_budget(session)
    return BudgetView(
        period_start=snapshot.period_start,
        period_end=snapshot.period_end,
        limit_units=snapshot.limit_units,
        used_units=snapshot.used_units,
    )
