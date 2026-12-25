"""Approved export routes: create, list and download immutable artifacts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.analysis_schemas import (
    HarnessArtifactRefOut,
    SourceRefOut,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.products import release

router = APIRouter(prefix="/api/analyst/v1", tags=["exports"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


class ExportRequest(BaseModel):
    """`extra="forbid"`: provider, spend or error fields never reach the analyst."""

    model_config = ConfigDict(extra="forbid")

    revision_id: uuid.UUID
    expected_revision_id: uuid.UUID
    format: Literal["md", "json"]


class ExportOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    product_id: uuid.UUID
    revision_id: uuid.UUID
    content_digest: str
    source_refs: list[SourceRefOut | HarnessArtifactRefOut]
    format: Literal["md", "json"]
    actor_id: uuid.UUID
    created_at: datetime


def _export_out(row: dict[str, Any]) -> ExportOut:
    payload = row["payload"]
    return ExportOut(
        id=row["id"],
        product_id=row["product_id"],
        revision_id=row["revision_id"],
        content_digest=row["content_digest"],
        source_refs=[
            HarnessArtifactRefOut.model_validate(ref)
            if isinstance(ref, dict) and set(ref) == {"artifactId", "digest"}
            else SourceRefOut.model_validate(ref)
            for ref in payload["source_refs"]
        ],
        format=cast(Literal["md", "json"], row["format"]),
        actor_id=row["actor_id"],
        created_at=row["created_at"],
    )


@router.post(
    "/products/{product_id}/exports",
    response_model=ExportOut,
    responses=RESPONSES,
)
def create_export(
    product_id: uuid.UUID,
    body: ExportRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> ExportOut:
    row = release.create_export(
        session,
        identity,
        product_id=product_id,
        revision_id=body.revision_id,
        expected_revision_id=body.expected_revision_id,
        export_format=body.format,
    )
    out = _export_out(row)
    session.commit()
    return out


@router.get(
    "/products/{product_id}/exports",
    response_model=list[ExportOut],
    responses=RESPONSES,
)
def list_exports(
    product_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[ExportOut]:
    return [
        _export_out(row)
        for row in release.list_exports(session, identity, product_id)
    ]


@router.get(
    "/products/{product_id}/export",
    responses=RESPONSES,
    response_class=Response,
)
def download_export(
    product_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    export_id: Annotated[uuid.UUID | None, Query()] = None,
) -> Response:
    """Download the requested (default: latest) artifact as its stored bytes."""
    row = release.get_export(session, identity, product_id, export_id)
    payload = row["payload"]
    return Response(
        content=release.render_document(payload),
        media_type=release.document_media_type(payload),
        headers={
            "Content-Disposition": (
                f'attachment; filename="{release.document_filename(row)}"'
            )
        },
    )
