"""Inventory revision read and commit routes (M2-04)."""

from __future__ import annotations

import uuid
from typing import cast

from fastapi import APIRouter, Request
from sqlalchemy.orm import Session

from app.interfaces.analyst_api.customer_routes import (
    RESPONSES,
    ensure_customer_access,
    revision_out,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.schemas import (
    FieldCatalogEntryOut,
    InventoryContentRequest,
    InventoryResponse,
    InventoryRevisionDetailOut,
    InventoryStatus,
    RevisionOut,
)
from app.modules.customers import inventory_service
from app.modules.customers.approval_service import RevisionState
from app.modules.customers.inventory_models import FieldCatalogEntry

router = APIRouter(tags=["customers"])


def _catalog_out(entry: FieldCatalogEntry) -> FieldCatalogEntryOut:
    return FieldCatalogEntryOut(
        id=entry.id,
        name=entry.name,
        scope=entry.scope,
        source=entry.source,
        status_code=cast(InventoryStatus, entry.status_code),
        gap_reason=entry.gap_reason,
        last_validated_at=entry.last_validated_at,
    )


def _detail(session: Session, state: RevisionState) -> InventoryRevisionDetailOut:
    return InventoryRevisionDetailOut(
        **revision_out(session, state, "inventory").model_dump(),
        content=state.revision.content,
        field_catalog=[
            _catalog_out(entry)
            for entry in inventory_service.list_field_catalog(session, state.revision.id)
        ],
    )


@router.get(
    "/customers/{customer_id}/inventory",
    response_model=InventoryResponse,
    responses=RESPONSES,
)
def get_inventory(
    request: Request,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> InventoryResponse:
    """Current (possibly proposed) and current approved inventory revisions."""
    ensure_customer_access(request, identity, customer_id)
    state = inventory_service.inventory_state(session, identity, customer_id)
    return InventoryResponse(
        customer_id=customer_id,
        current_revision=(
            _detail(session, state.current) if state.current is not None else None
        ),
        approved_revision=(
            _detail(session, state.approved) if state.approved is not None else None
        ),
    )


@router.post(
    "/customers/{customer_id}/inventory",
    response_model=RevisionOut,
    responses=RESPONSES,
)
def commit_inventory(
    request: Request,
    customer_id: uuid.UUID,
    body: InventoryContentRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> RevisionOut:
    """Append a full inventory revision; edits are never partial."""
    ensure_customer_access(request, identity, customer_id)
    state = inventory_service.commit_inventory(
        session,
        identity,
        customer_id=customer_id,
        content=body.content.model_dump(mode="json"),
        expected_revision=body.expected_revision,
    )
    out = revision_out(session, state, "inventory")
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/inventory-revisions",
    response_model=list[RevisionOut],
    responses=RESPONSES,
)
def list_inventory_revisions(
    request: Request,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[RevisionOut]:
    ensure_customer_access(request, identity, customer_id)
    states = inventory_service.list_inventory_revisions(session, identity, customer_id)
    return [revision_out(session, state, "inventory") for state in states]
