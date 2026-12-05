"""Analyst API routes (M1 subset). Thin routes; policy lives in services."""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.schemas import CustomerSummary, MeResponse
from app.modules.customers.models import Organization

router = APIRouter(prefix="/api/analyst/v1", tags=["analyst"])


@router.get(
    "/me",
    response_model=MeResponse,
    responses={401: {"model": ErrorEnvelope}, 500: {"model": ErrorEnvelope}},
)
def me(identity: IdentityDep) -> MeResponse:
    return MeResponse(
        id=identity.user_id,
        email=identity.email,
        display_name=identity.display_name,
        roles=list(identity.roles),
        customer_ids=list(identity.customer_ids),
    )


@router.get(
    "/customers",
    response_model=list[CustomerSummary],
    responses={401: {"model": ErrorEnvelope}, 500: {"model": ErrorEnvelope}},
)
def customers(identity: IdentityDep, session: SessionDep) -> list[CustomerSummary]:
    """Authorized organizations only; RLS filters again as defense in depth."""
    rows = session.execute(
        select(Organization)
        .where(Organization.id.in_(identity.customer_ids))
        .order_by(Organization.name)
    ).scalars()
    return [
        CustomerSummary(id=row.id, name=row.name, sector=row.sector) for row in rows
    ]
