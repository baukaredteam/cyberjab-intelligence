"""Profile import orchestration: preview, YAML commit and form commit (M2-02).

Preview is read-only (INV-22): it parses, validates and diffs without writing
a revision or an audit event. Every write uses the shared revision lock and a
CAS on `expected_revision`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ValidationError
from app.core.parsing import BoundedParseError
from app.core.policy import require_customer_access, require_role
from app.modules.customers import approval_service, importing
from app.modules.customers.approval_service import DiffEntryData, RevisionState
from app.modules.customers.importing import CommitOutcome, ParsedProfile, ProfileIssue


@dataclass(frozen=True)
class PreviewResult:
    normalized: dict[str, Any]
    from_revision_id: uuid.UUID | None
    from_digest: str | None
    to_digest: str
    entries: list[DiffEntryData]
    unknown_keys: list[str]
    issues: list[ProfileIssue]
    accepted: bool


def _require_steward(identity: Identity, customer_id: uuid.UUID) -> None:
    require_customer_access(identity, customer_id)
    require_role(identity, "CUSTOMER_STEWARD")


def _parse_document(document: str) -> ParsedProfile:
    try:
        return importing.parse_profile_document(importing.decode_yaml_text(document))
    except BoundedParseError as exc:
        raise ValidationError(str(exc)) from exc


def preview_profile(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    document: str,
) -> PreviewResult:
    """Normalize, validate and diff against the approved (else current) revision."""
    _require_steward(identity, customer_id)
    parsed = _parse_document(document)
    profile = parsed.content
    issues = importing.validate_profile(
        profile, timestamp_fields=parsed.timestamp_fields
    )

    state = approval_service.profile_state(session, identity, customer_id)
    baseline = state.approved or state.current
    before = baseline.revision.content if baseline is not None else {}
    entries, unknown = approval_service.diff_entries(before, profile)

    return PreviewResult(
        normalized=profile,
        from_revision_id=baseline.revision.id if baseline is not None else None,
        from_digest=baseline.revision.content_digest if baseline is not None else None,
        to_digest=importing.canonical_digest(profile, allow_nan=False),
        entries=entries,
        unknown_keys=unknown,
        issues=issues,
        accepted=not issues,
    )


def _commit(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    profile: dict[str, Any],
    expected_revision: int,
    action: str,
) -> RevisionState:
    outcome: CommitOutcome = importing.commit_profile_revision(
        session,
        customer_id=customer_id,
        profile=profile,
        expected_revision=expected_revision,
        actor_id=identity.user_id,
        action=action,
    )
    return approval_service.revision_state(
        session, identity, customer_id, "profile", outcome.revision.id
    )


def commit_document(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    document: str,
    expected_revision: int,
) -> RevisionState:
    """Commit YAML as an immutable profile revision; stale CAS is a 409."""
    _require_steward(identity, customer_id)
    parsed = _parse_document(document)
    profile = parsed.content
    issues = importing.validate_profile(
        profile, timestamp_fields=parsed.timestamp_fields
    )
    if issues:
        codes = ", ".join(issue.code for issue in issues)
        raise ValidationError(f"Profile failed validation: {codes}")
    return _commit(
        session,
        identity,
        customer_id=customer_id,
        profile=profile,
        expected_revision=expected_revision,
        action=importing.PROFILE_IMPORT_ACTION,
    )


def commit_content(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    content: dict[str, Any],
    expected_revision: int,
) -> RevisionState:
    """Commit the form projection; the payload is the same canonical content."""
    _require_steward(identity, customer_id)
    try:
        normalized = importing.normalize_profile_content(content)
        importing.assert_safe_content(normalized)
    except BoundedParseError as exc:
        raise ValidationError(str(exc)) from exc
    issues = importing.validate_profile(normalized)
    if issues:
        codes = ", ".join(issue.code for issue in issues)
        raise ValidationError(f"Profile failed validation: {codes}")
    return _commit(
        session,
        identity,
        customer_id=customer_id,
        profile=normalized,
        expected_revision=expected_revision,
        action=importing.PROFILE_FORM_ACTION,
    )
