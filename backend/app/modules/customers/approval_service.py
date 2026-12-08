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
from sqlalchemy.orm import Session, load_only

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.logging import get_correlation_id
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record
from app.modules.customers.inventory_models import InventoryRevision
from app.modules.customers.models import ProfileRevision, RevisionApproval
from app.modules.customers.pir_models import PirRevision

EntityType: TypeAlias = Literal["profile", "pir", "inventory"]
Decision: TypeAlias = Literal["APPROVED", "REJECTED"]
RevisionRow: TypeAlias = ProfileRevision | PirRevision | InventoryRevision
RevisionModel: TypeAlias = (
    type[ProfileRevision] | type[PirRevision] | type[InventoryRevision]
)

ENTITY_MODELS: dict[str, RevisionModel] = {
    "profile": ProfileRevision,
    "pir": PirRevision,
    "inventory": InventoryRevision,
}

REVISION_LOCK_PREFIX = "revision-approval"
HISTORY_DEFAULT_LIMIT = 100


def revision_lock_key(customer_id: uuid.UUID, entity_type: str) -> str:
    """One advisory-lock key shared by every writer of an entity's revisions."""
    return f"{REVISION_LOCK_PREFIX}:{customer_id}:{entity_type}"


def lock_revision_writes(session: Session, customer_id: uuid.UUID, entity_type: str) -> None:
    """Serialize revision writes and approvals per (customer, entity).

    Transaction-scoped, so a rolled-back request releases it without cleanup.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": revision_lock_key(customer_id, entity_type)},
    )


PROFILE_KNOWN_KEYS = frozenset(
    {"schema", "company", "updated", "sector", "geo", "platforms", "siem"}
)

AUTHOR_ACTIONS: dict[str, tuple[str, ...]] = {
    "profile": ("PROFILE_IMPORT_COMMIT", "PROFILE_FORM_COMMIT"),
    "pir": ("PIR_COMMIT",),
    "inventory": ("INVENTORY_COMMIT",),
}

DECISION_AUDIT_ACTION: dict[Decision, str] = {
    "APPROVED": "REVISION_APPROVE",
    "REJECTED": "REVISION_REJECT",
}


@dataclass(frozen=True)
class RevisionState:
    revision: RevisionRow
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


def _model(entity_type: str) -> RevisionModel:
    model = ENTITY_MODELS.get(entity_type)
    if model is None:
        raise NotFoundError("Revision entity is not registered")
    return model


def _get_revision(
    session: Session,
    customer_id: uuid.UUID,
    entity_type: str,
    revision_id: uuid.UUID,
) -> RevisionRow:
    model = _model(entity_type)
    revision = cast(
        RevisionRow | None,
        session.execute(
            select(model).where(model.id == revision_id)
        ).scalar_one_or_none(),
    )
    if revision is None or revision.customer_id != customer_id:
        raise NotFoundError("Revision not found")
    return revision


def _states(
    session: Session,
    customer_id: uuid.UUID,
    entity_type: str,
    *,
    include_content: bool = True,
) -> list[RevisionState]:
    model = _model(entity_type)
    statement = select(model).where(model.customer_id == customer_id)
    if not include_content:
        statement = statement.options(
            load_only(
                model.id,
                model.customer_id,
                model.revision_no,
                model.content_digest,
                model.created_at,
            )
        )
    revisions = [
        cast(RevisionRow, revision)
        for revision in session.execute(
            statement.order_by(model.revision_no.desc())
        )
        .scalars()
        .all()
    ]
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


def _materialize(
    session: Session,
    customer_id: uuid.UUID,
    entity_type: str,
    state: RevisionState,
) -> RevisionState:
    """Load the content only for the one or two revisions a detail view shows."""
    revision = _get_revision(session, customer_id, entity_type, state.revision.id)
    return RevisionState(revision, state.approval, state.active)


def approved_revision(
    session: Session, customer_id: uuid.UUID, entity_type: str
) -> RevisionRow | None:
    """The approved revision that is still at the head of its entity."""
    states = _states(session, customer_id, entity_type, include_content=False)
    active = next((state for state in states if state.active), None)
    if active is None:
        return None
    return _materialize(session, customer_id, entity_type, active).revision


def approved_revision_id(
    session: Session, customer_id: uuid.UUID, entity_type: str
) -> uuid.UUID | None:
    states = _states(session, customer_id, entity_type, include_content=False)
    active = next((state for state in states if state.active), None)
    return active.revision.id if active is not None else None


def profile_state(session: Session, identity: Identity, customer_id: uuid.UUID) -> ProfileState:
    """Current (possibly proposed) and current approved profile revisions."""
    require_customer_access(identity, customer_id)
    states = _states(session, customer_id, "profile", include_content=False)
    current = (
        _materialize(session, customer_id, "profile", states[0]) if states else None
    )
    approved_state = next((state for state in states if state.active), None)
    approved = (
        _materialize(session, customer_id, "profile", approved_state)
        if approved_state is not None
        else None
    )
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
    model = _model(entity_type)
    current_no = session.execute(
        select(model.revision_no)
        .where(model.customer_id == customer_id)
        .order_by(model.revision_no.desc())
        .limit(1)
    ).scalar_one_or_none()
    approval = session.execute(
        select(RevisionApproval).where(
            RevisionApproval.customer_id == customer_id,
            RevisionApproval.entity_type == entity_type,
            RevisionApproval.revision_id == revision.id,
        )
    ).scalar_one_or_none()
    active = (
        approval is not None
        and approval.decision == "APPROVED"
        and revision.revision_no == current_no
    )
    return RevisionState(revision, approval, active)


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
    return _decide(
        session,
        identity,
        customer_id=customer_id,
        entity_type=entity_type,
        revision_id=revision_id,
        rationale=rationale,
        decision="APPROVED",
    )


def reject(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    entity_type: str,
    revision_id: uuid.UUID,
    rationale: str,
) -> RevisionState:
    """Reject the exact current revision; author and approver must differ."""
    return _decide(
        session,
        identity,
        customer_id=customer_id,
        entity_type=entity_type,
        revision_id=revision_id,
        rationale=rationale,
        decision="REJECTED",
    )


def _decide(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    entity_type: str,
    revision_id: uuid.UUID,
    rationale: str,
    decision: Decision,
) -> RevisionState:
    """Shared approve/reject path; the decision only changes the row and audit."""
    require_customer_access(identity, customer_id)
    require_role(identity, "REVIEWER")

    # Serialize decisions per (customer, entity) without writing to the
    # append-only revision table.
    lock_revision_writes(session, customer_id, entity_type)
    revision = _get_revision(session, customer_id, entity_type, revision_id)
    states = _states(session, customer_id, entity_type)
    current = states[0] if states else None
    if current is None or current.revision.revision_no != revision.revision_no:
        raise ConflictError("Stale revision: a newer revision exists")

    author = _revision_author_id(session, entity_type, revision_id)
    if author is None:
        # The 0026 policy would also refuse the INSERT, but the API must say
        # why with a safe 403 instead of surfacing a 500 RLS error.
        raise ForbiddenError("The revision has no recorded author")
    if author == identity.user_id:
        raise ForbiddenError("The author cannot decide their own revision")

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
        decision=decision,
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
        action=DECISION_AUDIT_ACTION[decision],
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
    return RevisionState(revision, approval, active=decision == "APPROVED")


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


def _flatten(
    value: Any, prefix: str, out: dict[str, str], *, expand_lists: bool = False
) -> None:
    if isinstance(value, dict):
        if not value and prefix:
            out[prefix] = "{}"
        for key in sorted(value):
            child = f"{prefix}.{key}" if prefix else str(key)
            _flatten(value[key], child, out, expand_lists=expand_lists)
        return
    if isinstance(value, list) and expand_lists:
        if not value and prefix:
            out[prefix] = "[]"
        for index, item in enumerate(value):
            _flatten(item, f"{prefix}[{index}]", out, expand_lists=expand_lists)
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


def diff_entries(
    before_content: dict[str, Any],
    after_content: dict[str, Any],
    *,
    expand_lists: bool = False,
) -> tuple[list[DiffEntryData], list[str]]:
    """Deterministic path diff plus the unknown profile keys found on both sides."""
    before: dict[str, str] = {}
    after: dict[str, str] = {}
    _flatten(before_content, "", before, expand_lists=expand_lists)
    _flatten(after_content, "", after, expand_lists=expand_lists)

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

    return entries, _unknown_keys(before_content, after_content)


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

    entries, unknown = diff_entries(
        source.content,
        target_revision.content,
        expand_lists=entity_type == "inventory",
    )
    if entity_type != "profile":
        unknown = []

    return DiffData(
        from_revision_id=source.id,
        to_revision_id=target_revision.id,
        from_digest=source.content_digest,
        to_digest=target_revision.content_digest,
        entries=entries,
        unknown_keys=unknown,
    )


def _audit_entity_type(row: Any) -> str | None:
    """Audit payloads are the source; the object type is the fallback."""
    payload = row["payload"]
    if isinstance(payload, dict):
        value = payload.get("entity_type")
        if isinstance(value, str) and value in ENTITY_MODELS:
            return value
    object_type = row["object_type"]
    if isinstance(object_type, str):
        candidate = object_type.removesuffix("_revision")
        if candidate in ENTITY_MODELS:
            return candidate
    return None


def _audit_revision_no(row: Any) -> int | None:
    payload = row["payload"]
    if isinstance(payload, dict):
        value = payload.get("revision_no")
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def _audit_digest(row: Any) -> str | None:
    payload = row["payload"]
    if isinstance(payload, dict):
        value = payload.get("content_digest")
        if isinstance(value, str):
            return value
    return None


def history(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    limit: int = HISTORY_DEFAULT_LIMIT,
) -> list[HistoryRecord]:
    require_customer_access(identity, customer_id)

    # Newest-first scan bounded by the index on (customer_id, occurred_at, id);
    # the merged result is returned oldest-first for a stable timeline.
    audit_rows = list(
        session.execute(
            text(
                "SELECT e.id, e.occurred_at, e.action, e.revision_id, "
                "e.object_type, e.payload, u.email AS actor_email "
                "FROM governance.audit_events e "
                "LEFT JOIN identity.users u ON u.id = e.actor_id "
                "WHERE e.customer_id = :customer_id "
                "ORDER BY e.occurred_at DESC, e.id DESC LIMIT :limit"
            ),
            {"customer_id": customer_id, "limit": limit},
        ).mappings()
    )
    # Only commit actions identify the author. REVISION_APPROVE/REJECT rows
    # share the revision_id and must not overwrite the author in this lookup.
    author_actions = {
        action for entity_actions in AUTHOR_ACTIONS.values() for action in entity_actions
    }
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
            entity_type=entity_type,
            revision_no=state.revision.revision_no,
            content_digest=state.revision.content_digest,
            actor_email=email_by_revision.get(state.revision.id),
            occurred_at=state.revision.created_at,
            action=None,
            approval=state.approval,
            active=state.active,
        )
        for entity_type in ENTITY_MODELS
        for state in _states(session, customer_id, entity_type, include_content=False)
    ]
    records.extend(
        HistoryRecord(
            id=row["id"],
            kind="audit",
            entity_type=_audit_entity_type(row),
            revision_no=_audit_revision_no(row),
            content_digest=_audit_digest(row),
            actor_email=row["actor_email"],
            occurred_at=row["occurred_at"],
            action=row["action"],
            approval=None,
            active=False,
        )
        for row in audit_rows
    )
    records.sort(key=lambda record: (record.occurred_at, str(record.id)))
    return records[-limit:]
