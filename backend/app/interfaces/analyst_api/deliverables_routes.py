"""Unified deliverables route: read-only list for the analyst reports page."""

from __future__ import annotations

from typing import Any, Literal, cast

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.analysis_schemas import (
    DeliverableOut,
    DeliverableRevisionOut,
    HarnessArtifactRefOut,
    SourceRefOut,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.products import deliverables

router = APIRouter(prefix="/api/analyst/v1", tags=["deliverables"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

DeliverableType = Literal["ANALYSIS_BRIEF", "HUNT_REPORT", "INTEL_NOTIFICATION"]


def _source_refs_out(refs: Any) -> list[SourceRefOut | HarnessArtifactRefOut]:
    if not isinstance(refs, list):
        raise ValueError("Deliverable source_refs must be a list")
    mapped: list[SourceRefOut | HarnessArtifactRefOut] = []
    for ref in refs:
        if isinstance(ref, dict) and set(ref) == {"entity", "revision_id", "digest"}:
            mapped.append(SourceRefOut.model_validate(ref))
        elif isinstance(ref, dict) and set(ref) == {"artifactId", "digest"}:
            mapped.append(HarnessArtifactRefOut.model_validate(ref))
        else:
            raise ValueError("Unsupported deliverable source_ref shape")
    return mapped


def _deliverable_out(row: dict[str, Any]) -> DeliverableOut:
    revision = row["current_revision"]
    return DeliverableOut(
        id=row["id"],
        customer_id=row["customer_id"],
        product_type=cast(DeliverableType, row["product_type"]),
        hypothesis_id=row["hypothesis_id"],
        match_revision_id=row["match_revision_id"],
        harness_run_id=row["harness_run_id"],
        current_revision=DeliverableRevisionOut(
            id=revision["id"],
            revision_no=revision["revision_no"],
            title=revision["title"],
            body=revision["body"],
            source_refs=_source_refs_out(revision["source_refs"]),
            content_digest=revision["content_digest"],
            created_at=revision["created_at"],
        ),
    )


@router.get(
    "/deliverables",
    response_model=list[DeliverableOut],
    responses=RESPONSES,
)
def list_deliverables(
    identity: IdentityDep, session: SessionDep
) -> list[DeliverableOut]:
    return [
        _deliverable_out(row)
        for row in deliverables.list_deliverables(session, identity)
    ]
