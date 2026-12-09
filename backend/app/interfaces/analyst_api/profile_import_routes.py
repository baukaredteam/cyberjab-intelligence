"""Profile YAML import, form commit and preview routes (M2-02)."""

from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter, Request

from app.interfaces.analyst_api.customer_routes import (
    RESPONSES,
    ensure_customer_access,
    revision_out,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.schemas import (
    DiffEntry,
    DiffResponse,
    ImportIssue,
    ImportPreview,
    ProfileContentRequest,
    ProfileImportPreviewRequest,
    ProfileImportRequest,
    RevisionOut,
)
from app.modules.customers import import_service
from app.modules.customers.import_service import PreviewResult

router = APIRouter(tags=["customers"])


def _diff_out(customer_id: uuid.UUID, preview: PreviewResult) -> DiffResponse:
    return DiffResponse(
        customer_id=customer_id,
        entity_type="profile",
        from_revision_id=preview.from_revision_id,
        to_revision_id=None,
        from_digest=preview.from_digest,
        to_digest=preview.to_digest,
        entries=[
            DiffEntry(
                field=entry.field,
                op=cast(Any, entry.op),
                before=entry.before,
                after=entry.after,
            )
            for entry in preview.entries
        ],
        unknown_keys=preview.unknown_keys,
    )


@router.post(
    "/customers/{customer_id}/profile-imports:preview",
    response_model=ImportPreview,
    responses=RESPONSES,
)
def preview_profile_import(
    request: Request,
    customer_id: uuid.UUID,
    body: ProfileImportPreviewRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> ImportPreview:
    """Parse, validate and diff without writing a revision or audit event.

    Semantic validation problems return 200 with ``accepted: false`` so the
    dialog can show normalized content and the diff; parse-limit violations and
    unsafe content return 422 with the standard error envelope.
    """
    ensure_customer_access(request, identity, customer_id)
    preview = import_service.preview_profile(
        session, identity, customer_id=customer_id, document=body.yaml
    )
    return ImportPreview(
        normalized=preview.normalized,
        diff=_diff_out(customer_id, preview),
        issues=[
            ImportIssue(field=issue.field, code=issue.code, message=issue.message)
            for issue in preview.issues
        ],
        accepted=preview.accepted,
    )


@router.post(
    "/customers/{customer_id}/profile-imports",
    response_model=RevisionOut,
    responses=RESPONSES,
)
def commit_profile_import(
    request: Request,
    customer_id: uuid.UUID,
    body: ProfileImportRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> RevisionOut:
    ensure_customer_access(request, identity, customer_id)
    state = import_service.commit_document(
        session,
        identity,
        customer_id=customer_id,
        document=body.yaml,
        expected_revision=body.expected_revision,
    )
    out = revision_out(session, state, "profile")
    session.commit()
    return out


@router.patch(
    "/customers/{customer_id}/profile",
    response_model=RevisionOut,
    responses=RESPONSES,
)
def update_profile_content(
    request: Request,
    customer_id: uuid.UUID,
    body: ProfileContentRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> RevisionOut:
    """The form projection commits the same canonical content as the YAML one."""
    ensure_customer_access(request, identity, customer_id)
    state = import_service.commit_content(
        session,
        identity,
        customer_id=customer_id,
        content=body.content,
        expected_revision=body.expected_revision,
    )
    out = revision_out(session, state, "profile")
    session.commit()
    return out
