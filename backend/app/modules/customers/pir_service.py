"""PIR revision writes: strict content, canonical digest, CAS and audit (M2-03).

Every edit appends a new immutable revision under the same advisory lock that
approvals use. Re-committing the current digest is a no-op; an older digest
cannot be re-appended because the digest is unique per customer.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ValidationError
from app.core.parsing import BoundedParseError
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record
from app.modules.customers import approval_service
from app.modules.customers.approval_service import RevisionState, lock_revision_writes
from app.modules.customers.importing import (
    assert_safe_content,
    canonical_digest,
)
from app.modules.customers.pir_models import PirRevision

PIR_SCHEMA_MARKER = "pir/v1"
PIR_COMMIT_ACTION = "PIR_COMMIT"

MAX_REQUIREMENTS = 500
MAX_KEY_LENGTH = 200
MAX_QUESTION_LENGTH = 2000
ALLOWED_PRIORITIES = frozenset({"P0", "P1", "P2", "P3"})
ALLOWED_STATUSES = frozenset({"OPEN", "ANSWERED", "RETIRED"})
REQUIREMENT_KEYS = frozenset({"key", "question", "priority", "status"})


@dataclass(frozen=True)
class PirState:
    current: RevisionState | None
    approved: RevisionState | None


def normalize_content(content: dict[str, Any]) -> dict[str, Any]:
    """Allowlist the PIR payload; unknown keys or values are a 422, not data."""
    if set(content) != {"requirements"}:
        raise ValidationError("PIR content must contain exactly 'requirements'")
    requirements = content["requirements"]
    if not isinstance(requirements, list):
        raise ValidationError("PIR requirements must be a list")
    if len(requirements) > MAX_REQUIREMENTS:
        raise ValidationError(f"PIR supports at most {MAX_REQUIREMENTS} requirements")

    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(requirements):
        if not isinstance(item, dict) or set(item) != REQUIREMENT_KEYS:
            raise ValidationError(f"PIR requirement {index} has unexpected fields")
        key = item["key"]
        question = item["question"]
        priority = item["priority"]
        status = item["status"]
        if not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY_LENGTH:
            raise ValidationError(f"PIR requirement {index} has an invalid key")
        if key in seen:
            raise ValidationError(f"PIR requirement key is duplicated: {key}")
        seen.add(key)
        if (
            not isinstance(question, str)
            or not question.strip()
            or len(question) > MAX_QUESTION_LENGTH
        ):
            raise ValidationError(f"PIR requirement {index} has an invalid question")
        if not isinstance(priority, str) or priority not in ALLOWED_PRIORITIES:
            raise ValidationError(f"PIR requirement {index} has an invalid priority")
        if not isinstance(status, str) or status not in ALLOWED_STATUSES:
            raise ValidationError(f"PIR requirement {index} has an invalid status")
        normalized.append(
            {
                "key": key,
                "question": question,
                "priority": priority,
                "status": status,
            }
        )
    content_out = {"requirements": normalized}
    try:
        assert_safe_content(content_out)
    except BoundedParseError as exc:
        raise ValidationError(str(exc)) from exc
    return content_out


def _latest(session: Session, customer_id: uuid.UUID) -> PirRevision | None:
    return session.execute(
        select(PirRevision)
        .where(PirRevision.customer_id == customer_id)
        .order_by(PirRevision.revision_no.desc())
        .limit(1)
    ).scalar_one_or_none()


def pir_state(session: Session, identity: Identity, customer_id: uuid.UUID) -> PirState:
    """Current (possibly proposed) and current approved PIR revisions."""
    states = approval_service.list_revisions(session, identity, customer_id, "pir")
    current = states[0] if states else None
    approved = next((state for state in states if state.active), None)
    return PirState(current=current, approved=approved)


def list_pir_revisions(
    session: Session, identity: Identity, customer_id: uuid.UUID
) -> list[RevisionState]:
    return approval_service.list_revisions(session, identity, customer_id, "pir")


def commit_pir(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    content: dict[str, Any],
    expected_revision: int,
) -> RevisionState:
    """Append a PIR revision under CAS; the same digest at the head is a no-op."""
    require_customer_access(identity, customer_id)
    require_role(identity, "CUSTOMER_STEWARD")
    normalized = normalize_content(content)

    lock_revision_writes(session, customer_id, "pir")
    current = _latest(session, customer_id)
    current_no = current.revision_no if current is not None else 0
    if expected_revision != current_no:
        raise ConflictError("Stale revision: a newer revision exists")

    digest = canonical_digest(normalized, allow_nan=False)
    existing = session.execute(
        select(PirRevision).where(
            PirRevision.customer_id == customer_id,
            PirRevision.content_digest == digest,
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.revision_no != current_no:
            message = f"Content already exists as revision {existing.revision_no}"
            raise ConflictError(message.lower(), message=message)
        return approval_service.revision_state(
            session, identity, customer_id, "pir", existing.id
        )

    revision = PirRevision(
        id=uuid.uuid4(),
        customer_id=customer_id,
        revision_no=current_no + 1,
        content=normalized,
        content_digest=digest,
        schema_marker=PIR_SCHEMA_MARKER,
        created_by=identity.user_id,
    )
    session.add(revision)
    session.flush()

    record(
        session,
        actor_id=identity.user_id,
        action=PIR_COMMIT_ACTION,
        object_type="pir_revision",
        object_id=revision.id,
        customer_id=customer_id,
        revision_id=revision.id,
        payload={
            "revision_no": revision.revision_no,
            "content_digest": revision.content_digest,
            "schema_marker": revision.schema_marker,
        },
    )
    return approval_service.revision_state(
        session, identity, customer_id, "pir", revision.id
    )
