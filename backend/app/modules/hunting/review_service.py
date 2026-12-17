"""Human review gate for M10 hunt hypotheses (M10-06).

The queue lists only ``PROPOSED``/``IN_REVIEW`` cards. A ``REVIEWER`` other
than the recorded author decides ``ACCEPT``/``REJECT`` under a CAS on
``expectedRevisionId``; review fields change only through the 0044 definer
``hunting.cas_hunt_hypothesis``. One append-only row is appended to
``hunting.hunt_hypothesis_feedback`` per decision and one append-only audit
event is written; raw vault refs, keys and report content never enter the
audit payload. Accepted statements become in-contour few-shot examples for
``(sector, techniqueId)``. The ``/hypotheses/from-feed`` route is never used.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.locking import lock_decision
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record as record_audit
from app.modules.hunting.contracts import HuntHypothesisCard, HuntLinkedAsset
from app.modules.hunting.few_shot import FewShotExample, build_few_shot_example

OBJECT_TYPE = "hunt_hypothesis"
HUNT_REVIEW_OBJECT_TYPE = OBJECT_TYPE
ACTION_PROPOSED = "HUNT_HYPOTHESIS_PROPOSED"
ACTION_ACCEPTED = "HUNT_HYPOTHESIS_ACCEPTED"
ACTION_REJECTED = "HUNT_HYPOTHESIS_REJECTED"
ACTION_REVIEW_DENIED = "HUNT_HYPOTHESIS_REVIEW_DENIED"
QUEUE_STATUSES: tuple[str, ...] = ("PROPOSED", "IN_REVIEW")
VIEW_ROLES: tuple[str, ...] = (
    "ANALYST",
    "REVIEWER",
    "CUSTOMER_STEWARD",
    "SECURITY_ADMIN",
)
REVIEW_ROLES: tuple[str, ...] = ("REVIEWER",)
MAX_NOTE = 4000
MAX_SECTOR = 100

_SECRET_PATTERNS = (
    re.compile(r"vault://", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?i)\b(?:api[_-]?key|secret|password|passwd|token)\s*[:=]\s*\S+"),
)

_CARD_COLUMNS = (
    "id, revision_id, customer_id, report_id, report_digest, technique_id, "
    "log_source_type, statement, admiralty, aql, status, note, "
    "linked_customer_id, linked_asset, feedback_ref, content_digest, "
    "created_at, updated_at"
)


class HuntDecisionRequest(BaseModel):
    """Strict human decision; only the four contract keys are accepted."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    expectedRevisionId: uuid.UUID
    decision: Literal["ACCEPT", "REJECT"]
    note: str | None = Field(default=None, max_length=MAX_NOTE)
    linkedCustomerId: uuid.UUID | None = None
    linkedAsset: HuntLinkedAsset | None = None

    @field_validator("note")
    @classmethod
    def _normalize_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None


class HuntReviewOut(BaseModel):
    """Decision result: updated card, audit/feedback ids and few-shot example."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    hypothesisId: uuid.UUID
    status: Literal["ACCEPTED", "REJECTED"]
    decision: Literal["ACCEPT", "REJECT"]
    reviewerId: uuid.UUID
    auditId: uuid.UUID
    feedbackId: uuid.UUID
    revisionId: uuid.UUID
    card: HuntHypothesisCard
    fewShotExample: FewShotExample | None = None
    decidedAt: datetime


class HuntHypothesisView(HuntHypothesisCard):
    """Queue/detail projection: the frozen card plus its CAS revision token.

    ``HuntHypothesisCard`` itself stays unchanged (no extra keys); the UI needs
    the current ``revision_id`` to echo it as ``expectedRevisionId`` on a
    decision, so the published queue/detail endpoints return this superset.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    revisionId: uuid.UUID


@dataclass(frozen=True)
class StoredHuntHypothesis:
    card: HuntHypothesisCard
    revision_id: uuid.UUID
    feedback_ref: uuid.UUID | None = None


def _hypothesis_view(stored: StoredHuntHypothesis) -> HuntHypothesisView:
    payload = stored.card.model_dump(mode="json")
    payload["revisionId"] = str(stored.revision_id)
    return HuntHypothesisView.model_validate(payload)


@dataclass(frozen=True)
class HuntFeedbackRecord:
    id: uuid.UUID
    customer_id: uuid.UUID
    hypothesis_id: uuid.UUID
    kind: Literal["ACCEPT", "REJECT", "EDIT", "NOTE"]
    sector: str | None
    technique_id: str
    accepted_statement: str | None
    reviewer_id: uuid.UUID
    created_at: datetime


def contains_secret_material(value: object) -> bool:
    """True when a string carries a vault ref, key-like token or secret pair."""
    if isinstance(value, str):
        return any(pattern.search(value) for pattern in _SECRET_PATTERNS)
    if isinstance(value, Mapping):
        return any(contains_secret_material(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(contains_secret_material(item) for item in value)
    return False


def assert_audit_safe(payload: Mapping[str, Any]) -> None:
    """Refuse an audit payload that would carry raw refs, keys or secrets."""
    if contains_secret_material(payload):
        raise ValidationError(
            "audit payload must not contain secret material or vault refs"
        )


class HuntReviewStore(Protocol):
    def lock(self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID) -> None: ...

    def get(
        self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID
    ) -> StoredHuntHypothesis | None: ...

    def list_queue(
        self, *, customer_id: uuid.UUID
    ) -> Sequence[StoredHuntHypothesis]: ...

    def author_id(
        self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID
    ) -> uuid.UUID | None: ...

    def append_denial(
        self,
        *,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        reviewer_id: uuid.UUID,
    ) -> uuid.UUID: ...

    def append_feedback(self, record: HuntFeedbackRecord) -> uuid.UUID: ...

    def apply_decision(
        self,
        *,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        expected_revision_id: uuid.UUID,
        status: Literal["ACCEPTED", "REJECTED"],
        note: str | None,
        linked_customer_id: uuid.UUID | None,
        linked_asset: HuntLinkedAsset | None,
        feedback_ref: uuid.UUID,
    ) -> uuid.UUID: ...

    def append_audit(
        self,
        *,
        actor_id: uuid.UUID,
        action: str,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        revision_id: uuid.UUID | None,
        payload: Mapping[str, Any],
    ) -> uuid.UUID: ...


class InMemoryHuntReviewStore:
    """Test store with the same CAS, feedback and audit shape as the SQL store."""

    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, uuid.UUID], StoredHuntHypothesis] = {}
        self.authors: dict[tuple[uuid.UUID, uuid.UUID], uuid.UUID] = {}
        self.feedback: list[HuntFeedbackRecord] = []
        self.audit: list[dict[str, Any]] = []
        self.denials: list[dict[str, Any]] = []
        self._lock = threading.RLock()

    def add(
        self,
        card: HuntHypothesisCard,
        *,
        revision_id: uuid.UUID | None = None,
        author_id: uuid.UUID | None = None,
    ) -> StoredHuntHypothesis:
        key = (card.customerId, card.id)
        stored = StoredHuntHypothesis(
            card=card, revision_id=revision_id or uuid.uuid4()
        )
        self.rows[key] = stored
        if author_id is not None:
            self.authors[key] = author_id
        return stored

    def lock(self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID) -> None:
        del customer_id, hypothesis_id

    def get(
        self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID
    ) -> StoredHuntHypothesis | None:
        return self.rows.get((customer_id, hypothesis_id))

    def list_queue(
        self, *, customer_id: uuid.UUID
    ) -> Sequence[StoredHuntHypothesis]:
        rows = [
            stored
            for (row_customer, _), stored in self.rows.items()
            if row_customer == customer_id
        ]
        return sorted(rows, key=lambda row: (row.card.createdAt, str(row.card.id)))

    def author_id(
        self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID
    ) -> uuid.UUID | None:
        return self.authors.get((customer_id, hypothesis_id))

    def append_denial(
        self,
        *,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        reviewer_id: uuid.UUID,
    ) -> uuid.UUID:
        event_id = uuid.uuid4()
        self.denials.append(
            {
                "id": event_id,
                "customer_id": customer_id,
                "hypothesis_id": hypothesis_id,
                "reviewer_id": reviewer_id,
            }
        )
        self.audit.append(
            {
                "id": event_id,
                "actor_id": reviewer_id,
                "action": ACTION_REVIEW_DENIED,
                "object_type": OBJECT_TYPE,
                "object_id": hypothesis_id,
                "customer_id": customer_id,
                "revision_id": None,
                "payload": {"reason": "author cannot review their own hypothesis"},
            }
        )
        return event_id

    def append_feedback(self, record: HuntFeedbackRecord) -> uuid.UUID:
        if (record.customer_id, record.hypothesis_id) not in self.rows:
            raise NotFoundError("Hunt hypothesis not found")
        self.feedback.append(record)
        return record.id

    def apply_decision(
        self,
        *,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        expected_revision_id: uuid.UUID,
        status: Literal["ACCEPTED", "REJECTED"],
        note: str | None,
        linked_customer_id: uuid.UUID | None,
        linked_asset: HuntLinkedAsset | None,
        feedback_ref: uuid.UUID,
    ) -> uuid.UUID:
        with self._lock:
            key = (customer_id, hypothesis_id)
            stored = self.rows.get(key)
            if stored is None:
                raise NotFoundError("Hunt hypothesis not found")
            if stored.revision_id != expected_revision_id:
                raise ConflictError("Stale hunt hypothesis revision")
            updated = stored.card.model_copy(
                update={
                    "status": status,
                    "note": note,
                    "linkedCustomerId": linked_customer_id,
                    "linkedAsset": linked_asset,
                }
            )
            new_revision = uuid.uuid4()
            self.rows[key] = StoredHuntHypothesis(
                card=updated, revision_id=new_revision, feedback_ref=feedback_ref
            )
            return new_revision

    def append_audit(
        self,
        *,
        actor_id: uuid.UUID,
        action: str,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        revision_id: uuid.UUID | None,
        payload: Mapping[str, Any],
    ) -> uuid.UUID:
        event_id = uuid.uuid4()
        self.audit.append(
            {
                "id": event_id,
                "actor_id": actor_id,
                "action": action,
                "object_type": OBJECT_TYPE,
                "object_id": hypothesis_id,
                "customer_id": customer_id,
                "revision_id": revision_id,
                "payload": dict(payload),
            }
        )
        return event_id


def _json_object(value: object) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _sqlstate(exc: DBAPIError) -> str | None:
    orig = exc.orig
    state = getattr(orig, "sqlstate", None)
    return str(state) if state is not None else None


class SqlHuntReviewStore:
    """Review queue and decisions through the tenant-scoped 0044 definers."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _evidence_rows(
        self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID
    ) -> Sequence[Mapping[str, Any]]:
        rows = (
            self.session.execute(
                text(
                    "SELECT quote, report_revision_id, ordinal "
                    "FROM hunting.authorized_hunt_hypothesis_evidence("
                    "CAST(:ids AS uuid[]), CAST(:hypothesis AS uuid)) "
                    "ORDER BY ordinal"
                ),
                {"ids": [str(customer_id)], "hypothesis": hypothesis_id},
            )
            .mappings()
            .all()
        )
        return [cast(Mapping[str, Any], row) for row in rows]

    def _stored(self, row: Mapping[str, Any]) -> StoredHuntHypothesis:
        customer_id = cast(uuid.UUID, row["customer_id"])
        hypothesis_id = cast(uuid.UUID, row["id"])
        report_digest = str(row["report_digest"])
        evidence = [
            {
                "quote": str(item["quote"]),
                "reportRevisionId": item["report_revision_id"],
                "reportDigest": report_digest,
                "verified": True,
            }
            for item in self._evidence_rows(
                customer_id=customer_id, hypothesis_id=hypothesis_id
            )
        ]
        card = HuntHypothesisCard.model_validate(
            {
                "id": hypothesis_id,
                "customerId": customer_id,
                "reportId": row["report_id"],
                "reportDigest": report_digest,
                "techniqueId": str(row["technique_id"]),
                "logSourceType": str(row["log_source_type"]),
                "statement": str(row["statement"]),
                "evidence": evidence,
                "admiralty": _json_object(row["admiralty"]),
                "aqlDraft": _json_object(row["aql"]),
                "status": str(row["status"]),
                "note": row["note"],
                "linkedCustomerId": row["linked_customer_id"],
                "linkedAsset": _json_object(row["linked_asset"]),
                "contentDigest": str(row["content_digest"]),
                "createdAt": row["created_at"],
            }
        )
        return StoredHuntHypothesis(
            card=card,
            revision_id=cast(uuid.UUID, row["revision_id"]),
            feedback_ref=cast(uuid.UUID | None, row["feedback_ref"]),
        )

    def lock(self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID) -> None:
        lock_decision(
            self.session,
            customer_id=customer_id,
            kind=OBJECT_TYPE,
            object_id=hypothesis_id,
        )

    def get(
        self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID
    ) -> StoredHuntHypothesis | None:
        row = (
            self.session.execute(
                text(
                    f"SELECT {_CARD_COLUMNS} FROM hunting.authorized_hunt_hypothesis("
                    "CAST(:hypothesis AS uuid), CAST(:ids AS uuid[]))"
                ),
                {"hypothesis": hypothesis_id, "ids": [str(customer_id)]},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        return self._stored(cast(Mapping[str, Any], row))

    def list_queue(
        self, *, customer_id: uuid.UUID
    ) -> Sequence[StoredHuntHypothesis]:
        rows = (
            self.session.execute(
                text(
                    f"SELECT {_CARD_COLUMNS} FROM hunting.authorized_hunt_hypotheses("
                    "CAST(:ids AS uuid[])) "
                    "WHERE status IN ('PROPOSED', 'IN_REVIEW') "
                    "ORDER BY created_at, id"
                ),
                {"ids": [str(customer_id)]},
            )
            .mappings()
            .all()
        )
        return [self._stored(cast(Mapping[str, Any], row)) for row in rows]

    def author_id(
        self, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID
    ) -> uuid.UUID | None:
        value = self.session.execute(
            text(
                "SELECT actor_id FROM governance.audit_events "
                "WHERE customer_id = :customer AND object_type = :object_type "
                "AND object_id = :hypothesis AND action = :action "
                "ORDER BY occurred_at, id LIMIT 1"
            ),
            {
                "customer": customer_id,
                "object_type": OBJECT_TYPE,
                "hypothesis": hypothesis_id,
                "action": ACTION_PROPOSED,
            },
        ).scalar_one_or_none()
        if value is None:
            return None
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))

    def append_denial(
        self,
        *,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        reviewer_id: uuid.UUID,
    ) -> uuid.UUID:
        """Commit the denial on its own connection; the 403 rolls back the rest."""
        payload = {"reason": "author cannot review their own hypothesis"}
        bind = self.session.get_bind()
        if isinstance(bind, Engine):
            with Session(bind) as denial, denial.begin():
                denial.execute(
                    text("SELECT set_config('app.customer_ids', :ids, true)"),
                    {"ids": str(customer_id)},
                )
                event = record_audit(
                    denial,
                    actor_id=reviewer_id,
                    action=ACTION_REVIEW_DENIED,
                    object_type=OBJECT_TYPE,
                    object_id=hypothesis_id,
                    customer_id=customer_id,
                    payload=payload,
                )
                return event.id
        event = record_audit(
            self.session,
            actor_id=reviewer_id,
            action=ACTION_REVIEW_DENIED,
            object_type=OBJECT_TYPE,
            object_id=hypothesis_id,
            customer_id=customer_id,
            payload=payload,
        )
        return event.id

    def append_feedback(self, record: HuntFeedbackRecord) -> uuid.UUID:
        try:
            returned = self.session.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_feedback("
                    "CAST(:id AS uuid), CAST(:customer AS uuid), "
                    "CAST(:hypothesis AS uuid), :kind, :sector, :technique, "
                    ":statement, CAST(:reviewer AS uuid))"
                ),
                {
                    "id": record.id,
                    "customer": record.customer_id,
                    "hypothesis": record.hypothesis_id,
                    "kind": record.kind,
                    "sector": record.sector,
                    "technique": record.technique_id,
                    "statement": record.accepted_statement,
                    "reviewer": record.reviewer_id,
                },
            ).scalar_one()
        except DBAPIError as exc:
            if _sqlstate(exc) == "42501":
                raise NotFoundError("Hunt hypothesis not found") from exc
            raise
        return returned if isinstance(returned, uuid.UUID) else uuid.UUID(str(returned))

    def apply_decision(
        self,
        *,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        expected_revision_id: uuid.UUID,
        status: Literal["ACCEPTED", "REJECTED"],
        note: str | None,
        linked_customer_id: uuid.UUID | None,
        linked_asset: HuntLinkedAsset | None,
        feedback_ref: uuid.UUID,
    ) -> uuid.UUID:
        linked_asset_json = (
            json.dumps(linked_asset.model_dump(mode="json"))
            if linked_asset is not None
            else None
        )
        try:
            returned = self.session.execute(
                text(
                    "SELECT hunting.cas_hunt_hypothesis("
                    "CAST(:id AS uuid), CAST(:customer AS uuid), "
                    "CAST(:expected AS uuid), :status, :note, "
                    "CAST(:linked_customer AS uuid), CAST(:linked_asset AS jsonb), "
                    "CAST(:feedback_ref AS uuid))"
                ),
                {
                    "id": hypothesis_id,
                    "customer": customer_id,
                    "expected": expected_revision_id,
                    "status": status,
                    "note": note,
                    "linked_customer": linked_customer_id,
                    "linked_asset": linked_asset_json,
                    "feedback_ref": feedback_ref,
                },
            ).scalar_one()
        except DBAPIError as exc:
            if _sqlstate(exc) == "40001" or "stale hunt hypothesis revision" in str(exc):
                raise ConflictError("Stale hunt hypothesis revision") from exc
            raise
        return returned if isinstance(returned, uuid.UUID) else uuid.UUID(str(returned))

    def append_audit(
        self,
        *,
        actor_id: uuid.UUID,
        action: str,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        revision_id: uuid.UUID | None,
        payload: Mapping[str, Any],
    ) -> uuid.UUID:
        event = record_audit(
            self.session,
            actor_id=actor_id,
            action=action,
            object_type=OBJECT_TYPE,
            object_id=hypothesis_id,
            customer_id=customer_id,
            revision_id=revision_id,
            payload=dict(payload),
        )
        return event.id

    def customer_sector(self, customer_id: uuid.UUID) -> str:
        sector = self.session.execute(
            text("SELECT sector FROM customers.organizations WHERE id = :customer"),
            {"customer": customer_id},
        ).scalar_one_or_none()
        if sector is None:
            raise NotFoundError("Organization not found")
        return str(sector)


def record_hypothesis_author(
    session: Session,
    *,
    customer_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    author_id: uuid.UUID,
) -> uuid.UUID:
    """Record who generated the card; decisions fail closed without this row."""
    event = record_audit(
        session,
        actor_id=author_id,
        action=ACTION_PROPOSED,
        object_type=OBJECT_TYPE,
        object_id=hypothesis_id,
        customer_id=customer_id,
        payload={"authorId": str(author_id)},
    )
    return event.id


def record_generated_hypothesis_author(
    session: Session,
    *,
    customer_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    author_id: uuid.UUID,
    store: HuntReviewStore | None = None,
) -> uuid.UUID:
    """Post-generation provenance hook: record the card author once.

    Call immediately after the M10-04 generation use case persists a card so
    the human review gate can verify ``author != reviewer`` instead of failing
    closed with 403. Repeated calls for the same card return the first author.
    """
    review_store = store or SqlHuntReviewStore(session)
    existing = review_store.author_id(
        customer_id=customer_id, hypothesis_id=hypothesis_id
    )
    if existing is not None:
        return existing
    return record_hypothesis_author(
        session,
        customer_id=customer_id,
        hypothesis_id=hypothesis_id,
        author_id=author_id,
    )


def queue_hypotheses(
    identity: Identity, *, customer_id: uuid.UUID, store: HuntReviewStore
) -> list[HuntHypothesisView]:
    """Only PROPOSED / IN_REVIEW cards are shown to the reviewer scope."""
    require_customer_access(identity, customer_id)
    require_role(identity, *VIEW_ROLES)
    rows = store.list_queue(customer_id=customer_id)
    return [
        _hypothesis_view(row)
        for row in rows
        if row.card.status in QUEUE_STATUSES
    ]


def get_hunt_hypothesis(
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    store: HuntReviewStore,
) -> HuntHypothesisView:
    require_customer_access(identity, customer_id)
    require_role(identity, *VIEW_ROLES)
    stored = store.get(customer_id=customer_id, hypothesis_id=hypothesis_id)
    if stored is None:
        raise NotFoundError("Hunt hypothesis not found")
    return _hypothesis_view(stored)


def decide_hunt_hypothesis(
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    request: HuntDecisionRequest,
    store: HuntReviewStore,
    sector: str | None = None,
    clock: Callable[[], datetime] | None = None,
) -> HuntReviewOut:
    """One append-only human decision under CAS; author never reviews itself."""
    require_customer_access(identity, customer_id)
    require_role(identity, *REVIEW_ROLES)
    if request.linkedCustomerId is not None:
        require_customer_access(identity, request.linkedCustomerId)
    linked_asset_json = (
        request.linkedAsset.model_dump(mode="json")
        if request.linkedAsset is not None
        else None
    )
    assert_audit_safe({"note": request.note, "linkedAsset": linked_asset_json})

    resolved_sector = " ".join((sector or "").split())
    if len(resolved_sector) > MAX_SECTOR:
        raise ValidationError("sector is too long for hunt feedback")
    if request.decision == "ACCEPT" and not resolved_sector:
        raise ValidationError("sector is required for accepted hunt feedback")

    store.lock(customer_id=customer_id, hypothesis_id=hypothesis_id)
    stored = store.get(customer_id=customer_id, hypothesis_id=hypothesis_id)
    if stored is None:
        raise NotFoundError("Hunt hypothesis not found")
    card = stored.card
    if card.status not in QUEUE_STATUSES:
        raise ConflictError("Hunt hypothesis is already decided")
    if stored.revision_id != request.expectedRevisionId:
        raise ConflictError("Stale hunt hypothesis revision")

    author = store.author_id(customer_id=customer_id, hypothesis_id=hypothesis_id)
    if author is None:
        store.append_denial(
            customer_id=customer_id,
            hypothesis_id=hypothesis_id,
            reviewer_id=identity.user_id,
        )
        raise ForbiddenError("The hypothesis author is unknown; review is denied")
    if author == identity.user_id:
        store.append_denial(
            customer_id=customer_id,
            hypothesis_id=hypothesis_id,
            reviewer_id=identity.user_id,
        )
        raise ForbiddenError("The author cannot review their own hypothesis")

    now = (clock or (lambda: datetime.now(UTC)))()
    target_status: Literal["ACCEPTED", "REJECTED"] = (
        "ACCEPTED" if request.decision == "ACCEPT" else "REJECTED"
    )
    feedback_id = store.append_feedback(
        HuntFeedbackRecord(
            id=uuid.uuid4(),
            customer_id=customer_id,
            hypothesis_id=hypothesis_id,
            kind=request.decision,
            sector=resolved_sector or None,
            technique_id=card.techniqueId,
            accepted_statement=(
                card.statement if request.decision == "ACCEPT" else None
            ),
            reviewer_id=identity.user_id,
            created_at=now,
        )
    )
    new_revision = store.apply_decision(
        customer_id=customer_id,
        hypothesis_id=hypothesis_id,
        expected_revision_id=request.expectedRevisionId,
        status=target_status,
        note=request.note,
        linked_customer_id=request.linkedCustomerId,
        linked_asset=request.linkedAsset,
        feedback_ref=feedback_id,
    )
    payload: dict[str, Any] = {
        "decision": request.decision,
        "expectedRevisionId": str(request.expectedRevisionId),
        "revisionId": str(new_revision),
        "feedbackId": str(feedback_id),
        "techniqueId": card.techniqueId,
        "sector": resolved_sector or None,
        "note": request.note,
        "linkedCustomerId": (
            str(request.linkedCustomerId)
            if request.linkedCustomerId is not None
            else None
        ),
        "linkedAsset": linked_asset_json,
        "contentDigest": card.contentDigest,
    }
    assert_audit_safe(payload)
    action = ACTION_ACCEPTED if request.decision == "ACCEPT" else ACTION_REJECTED
    audit_id = store.append_audit(
        actor_id=identity.user_id,
        action=action,
        customer_id=customer_id,
        hypothesis_id=hypothesis_id,
        revision_id=new_revision,
        payload=payload,
    )
    updated = store.get(customer_id=customer_id, hypothesis_id=hypothesis_id)
    if updated is None:
        raise NotFoundError("Hunt hypothesis not found")
    few_shot_example: FewShotExample | None = None
    if request.decision == "ACCEPT":
        few_shot_example = build_few_shot_example(
            sector=resolved_sector,
            technique_id=card.techniqueId,
            statement=card.statement,
        )
    return HuntReviewOut(
        hypothesisId=hypothesis_id,
        status=target_status,
        decision=request.decision,
        reviewerId=identity.user_id,
        auditId=audit_id,
        feedbackId=feedback_id,
        revisionId=new_revision,
        card=updated.card,
        fewShotExample=few_shot_example,
        decidedAt=now,
    )


__all__ = [
    "ACTION_ACCEPTED",
    "ACTION_PROPOSED",
    "ACTION_REJECTED",
    "ACTION_REVIEW_DENIED",
    "HUNT_REVIEW_OBJECT_TYPE",
    "OBJECT_TYPE",
    "QUEUE_STATUSES",
    "REVIEW_ROLES",
    "VIEW_ROLES",
    "HuntDecisionRequest",
    "HuntFeedbackRecord",
    "HuntHypothesisView",
    "HuntReviewOut",
    "HuntReviewStore",
    "InMemoryHuntReviewStore",
    "SqlHuntReviewStore",
    "StoredHuntHypothesis",
    "assert_audit_safe",
    "contains_secret_material",
    "decide_hunt_hypothesis",
    "get_hunt_hypothesis",
    "queue_hypotheses",
    "record_generated_hypothesis_author",
    "record_hypothesis_author",
]
