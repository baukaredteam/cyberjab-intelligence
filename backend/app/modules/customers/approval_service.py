"""Customer knowledge revisions, derived approvals and structured diffs (M2-01).

Approval state is always derived from the current revision and never written
back to the immutable revision row.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, TypeAlias, cast

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.logging import get_correlation_id
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record
from app.modules.customers.models import ProfileRevision, RevisionApproval

EntityType: TypeAlias = Literal["profile", "pir", "inventory"]

ENTITY_MODELS: dict[str, type[ProfileRevision]] = {"profile": ProfileRevision}

PROFILE_KNOWN_KEYS = frozenset(
    {"schema", "company", "updated", "sector", "geo", "platforms", "siem"}
)

AUTHOR_ACTIONS: dict[str, tuple[str, ...]] = {
    "profile": ("PROFILE_IMPORT_COMMIT", "PROFILE_FORM_COMMIT"),
    "pir": ("PIR_COMMIT",),
    "inventory": ("INVENTORY_COMMIT",),
}


@dataclass(frozen=True)
class RevisionState:
    revision: ProfileRevision
    approval: RevisionApproval | None
    active: bool


@dataclass(frozen=True)
class ProfileState:
    current: RevisionState | None
    approved: RevisionState | None


@dataclass(frozen=True)
class DiffEntryData:
    field: str
    op: str
    before: str | None
    after: str | None


@dataclass(frozen=True)
class DiffData:
    from_revision_id: uuid.UUID
    to_revision_id: uuid.UUID
    from_digest: str
    to_digest: str
    entries: list[DiffEntryData]
    unknown_keys: list[str]


@dataclass(frozen=True)
class HistoryRecord:
    id: uuid.UUID
    kind: str
    entity_type: str | None
    revision_no: int | None
    content_digest: str | None
    actor_email: str | None
    occurred_at: datetime
    action: str | None
    approval: RevisionApproval | None
    active: bool


def _model(entity_type: str) -> type[ProfileRevision]:
    model = ENTITY_MODELS.get(entity_type)
    if model is None:
        raise NotFoundError("Revision entity is not registered")
    return model


def _get_revision(
    session: Session,
    customer_id: uuid.UUID,
    entity_type: str,
    revision_id: uuid.UUID,
) -> ProfileRevision:
    model = _model(entity_type)
    revision = session.execute(
        select(model).where(model.id == revision_id)
    ).scalar_one_or_none()
    if revision is None or revision.customer_id != customer_id:
        raise NotFoundError("Revision not found")
    return revision


def _states(session: Session, customer_id: uuid.UUID, entity_type: str) -> list[RevisionState]:
    model = _model(entity_type)
    revisions = list(
        session.execute(
            select(model)
            .where(model.customer_id == customer_id)
            .order_by(model.revision_no.desc())
        )
        .scalars()
        .all()
    )
    approvals = {
        approval.revision_id: approval
        for approval in session.execute(
            select(RevisionApproval).where(
                RevisionApproval.customer_id == customer_id,
                RevisionApproval.entity_type == entity_type,
            )
        )
        .scalars()
        .all()
    }
    current_no = revisions[0].revision_no if revisions else -1
    states: list[RevisionState] = []
    for revision in revisions:
        approval = approvals.get(revision.id)
        active = (
            approval is not None
            and approval.decision == "APPROVED"
            and revision.revision_no == current_no
        )
        states.append(RevisionState(revision, approval, active))
    return states


def profile_state(session: Session, identity: Identity, customer_id: uuid.UUID) -> ProfileState:
    """Current (possibly proposed) and current approved profile revisions."""
    require_customer_access(identity, customer_id)
    states = _states(session, customer_id, "profile")
    current = states[0] if states else None
    approved = next((state for state in states if state.active), None)
    return ProfileState(current=current, approved=approved)


def list_revisions(
    session: Session, identity: Identity, customer_id: uuid.UUID, entity_type: str
) -> list[RevisionState]:
    require_customer_access(identity, customer_id)
    _model(entity_type)
    return _states(session, customer_id, entity_type)


def revision_state(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    entity_type: str,
    revision_id: uuid.UUID,
) -> RevisionState:
    require_customer_access(identity, customer_id)
    revision = _get_revision(session, customer_id, entity_type, revision_id)
    states = _states(session, customer_id, entity_type)
    for state in states:
        if state.revision.id == revision.id:
            return state
    raise NotFoundError("Revision not found")


def _revision_author_id(
    session: Session, entity_type: str, revision_id: uuid.UUID
) -> uuid.UUID | None:
    """Revisions are immutable and carry no author column; the audit trail does."""
    actions = AUTHOR_ACTIONS.get(entity_type, ())
    if not actions:
        return None
    return cast(
        uuid.UUID | None,
        session.execute(
            text(
                "SELECT actor_id FROM governance.audit_events "
                "WHERE revision_id = :revision_id AND action = ANY(:actions) "
                "ORDER BY occurred_at DESC, id DESC LIMIT 1"
            ),
            {"revision_id": revision_id, "actions": list(actions)},
        ).scalar_one_or_none(),
    )


def revision_actor_email(
    session: Session, entity_type: str, revision_id: uuid.UUID
) -> str | None:
    actions = AUTHOR_ACTIONS.get(entity_type, ())
    if not actions:
        return None
    return cast(
        str | None,
        session.execute(
            text(
                "SELECT u.email FROM governance.audit_events e "
                "JOIN identity.users u ON u.id = e.actor_id "
                "WHERE e.revision_id = :revision_id AND e.action = ANY(:actions) "
                "ORDER BY e.occurred_at DESC, e.id DESC LIMIT 1"
            ),
            {"revision_id": revision_id, "actions": list(actions)},
        ).scalar_one_or_none(),
    )


def approver_email(session: Session, approval: RevisionApproval) -> str | None:
    return cast(
        str | None,
        session.execute(
            text("SELECT email FROM identity.users WHERE id = :user_id"),
            {"user_id": approval.approver_id},
        ).scalar_one_or_none(),
    )


def approve(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    entity_type: str,
    revision_id: uuid.UUID,
    rationale: str,
) -> RevisionState:
    """Approve the exact current revision; author and approver must differ."""
    require_customer_access(identity, customer_id)
    require_role(identity, "REVIEWER")

    # Serialize decisions per (customer, entity) without writing to the
    # append-only revision table. The lock is transaction-scoped.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"revision-approval:{customer_id}:{entity_type}"},
    )
    revision = _get_revision(session, customer_id, entity_type, revision_id)
    states = _states(session, customer_id, entity_type)
    current = states[0] if states else None
    if current is None or current.revision.revision_no != revision.revision_no:
        raise ConflictError("Stale revision: a newer revision exists")
    if _revision_author_id(session, entity_type, revision_id) == identity.user_id:
        raise ForbiddenError("The author cannot approve their own revision")

    existing = session.execute(
        select(RevisionApproval.id).where(
            RevisionApproval.customer_id == customer_id,
            RevisionApproval.entity_type == entity_type,
            RevisionApproval.revision_id == revision_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("This revision already has a decision")

    approval = RevisionApproval(
        id=uuid.uuid4(),
        customer_id=customer_id,
        entity_type=entity_type,
        revision_id=revision.id,
        revision_no=revision.revision_no,
        content_digest=revision.content_digest,
        decision="APPROVED",
        approver_id=identity.user_id,
        rationale=rationale,
        correlation_id=get_correlation_id() or "-",
    )
    try:
        with session.begin_nested():
            session.add(approval)
            session.flush()
    except IntegrityError as exc:
        raise ConflictError("This revision already has a decision") from exc

    record(
        session,
        actor_id=identity.user_id,
        action="REVISION_APPROVE",
        object_type=f"{entity_type}_revision",
        object_id=revision.id,
        customer_id=customer_id,
        revision_id=revision.id,
        payload={
            "entity_type": entity_type,
            "revision_no": revision.revision_no,
            "content_digest": revision.content_digest,
        },
    )
    return RevisionState(revision, approval, active=True)


def _render(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _flatten(value: Any, prefix: str, out: dict[str, str]) -> None:
    if isinstance(value, dict):
        if not value and prefix:
            out[prefix] = "{}"
        for key in sorted(value):
            child = f"{prefix}.{key}" if prefix else str(key)
            _flatten(value[key], child, out)
        return
    if prefix:
        out[prefix] = _render(value)


def _unknown_keys(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    unknown: set[str] = set()
    for document in (before, after):
        for key in document:
            if key not in PROFILE_KNOWN_KEYS:
                unknown.add(str(key))
    return sorted(unknown)


def compute_diff(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    entity_type: str,
    from_revision_id: uuid.UUID,
    to_revision_id: uuid.UUID | None,
) -> DiffData:
    require_customer_access(identity, customer_id)
    source = _get_revision(session, customer_id, entity_type, from_revision_id)
    if to_revision_id is None:
        target = _states(session, customer_id, entity_type)
        if not target:
            raise NotFoundError("No revision to compare with")
        target_revision = target[0].revision
    else:
        target_revision = _get_revision(session, customer_id, entity_type, to_revision_id)

    before: dict[str, str] = {}
    after: dict[str, str] = {}
    _flatten(source.content, "", before)
    _flatten(target_revision.content, "", after)

    entries: list[DiffEntryData] = []
    for field in sorted(set(before) | set(after)):
        old = before.get(field)
        new = after.get(field)
        if old is None:
            entries.append(DiffEntryData(field, "added", None, new))
        elif new is None:
            entries.append(DiffEntryData(field, "removed", old, None))
        elif old != new:
            entries.append(DiffEntryData(field, "changed", old, new))

    unknown: list[str] = []
    if entity_type == "profile":
        unknown = _unknown_keys(source.content, target_revision.content)

    return DiffData(
        from_revision_id=source.id,
        to_revision_id=target_revision.id,
        from_digest=source.content_digest,
        to_digest=target_revision.content_digest,
        entries=entries,
        unknown_keys=unknown,
    )


def history(
    session: Session, identity: Identity, customer_id: uuid.UUID
) -> list[HistoryRecord]:
    require_customer_access(identity, customer_id)
    states = _states(session, customer_id, "profile")

    audit_rows = list(
        session.execute(
            text(
                "SELECT e.id, e.occurred_at, e.action, e.revision_id, "
                "u.email AS actor_email "
                "FROM governance.audit_events e "
                "LEFT JOIN identity.users u ON u.id = e.actor_id "
                "WHERE e.customer_id = :customer_id "
                "ORDER BY e.occurred_at, e.id"
            ),
            {"customer_id": customer_id},
        ).mappings()
    )
    # Only commit actions identify the author. REVISION_APPROVE/REJECT rows
    # share the revision_id and must not overwrite the author in this lookup.
    author_actions = set(AUTHOR_ACTIONS["profile"])
    email_by_revision: dict[uuid.UUID, str] = {
        row["revision_id"]: row["actor_email"]
        for row in audit_rows
        if row["revision_id"] is not None
        and row["actor_email"] is not None
        and row["action"] in author_actions
    }

    records: list[HistoryRecord] = [
        HistoryRecord(
            id=state.revision.id,
            kind="revision",
            entity_type="profile",
            revision_no=state.revision.revision_no,
            content_digest=state.revision.content_digest,
            actor_email=email_by_revision.get(state.revision.id),
            occurred_at=state.revision.created_at,
            action=None,
            approval=state.approval,
            active=state.active,
        )
        for state in states
    ]
    records.extend(
        HistoryRecord(
            id=row["id"],
            kind="audit",
            entity_type=None,
            revision_no=None,
            content_digest=None,
            actor_email=row["actor_email"],
            occurred_at=row["occurred_at"],
            action=row["action"],
            approval=None,
            active=False,
        )
        for row in audit_rows
    )
    records.sort(key=lambda record: (record.occurred_at, str(record.id)))
    return records
