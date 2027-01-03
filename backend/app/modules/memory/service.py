"""Relational memory service: human-accepted decisions bound to exact revisions.

M5 has no model call. A reviewer accepts a human-authored proposal; the record is
immutable, the cited revision must be the current head (CAS through
`expected_revision_id`) and the author of the cited revision cannot accept it.
Reads go through the SECURITY DEFINER `memory.authorized_history`: the caller's
private records plus explicitly shared ones, in a deterministic order. A record
whose exact context changed after acceptance is returned as `UNKNOWN` with
`needsContext`, never silently rewritten or dropped.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.modules.assessment.service import record_shared_event
from app.modules.audit.service import record
from app.modules.customers.importing import canonical_digest

ENTITY_TYPES = frozenset({"HYPOTHESIS", "CLAIM"})
EPISTEMIC_CLASSES = frozenset(
    {"SOURCE_ASSERTION", "HYPOTHESIS", "OBSERVATION", "DECISION", "UNKNOWN"}
)
LINK_TYPES = frozenset(
    {"DERIVED_FROM", "SUPPORTS", "CONTRADICTS", "SUPERSEDES", "RELATES_TO"}
)

_RETENTION = timedelta(days=1826)  # five years, including one leap day


@dataclass(frozen=True)
class EntityRef:
    type: str
    entity_id: uuid.UUID
    revision_id: uuid.UUID


@dataclass(frozen=True)
class SourceRef:
    entity: str
    revision_id: uuid.UUID
    digest: str


@dataclass(frozen=True)
class Link:
    type: str
    to_id: uuid.UUID
    to_revision_id: uuid.UUID


@dataclass(frozen=True)
class Proposal:
    entity_ref: EntityRef
    scope_key: str
    epistemic_class: str
    source_refs: tuple[SourceRef, ...]
    statement: str
    uncertainty: str
    rationale: str
    expected_revision_id: uuid.UUID
    links: tuple[Link, ...]


@dataclass(frozen=True)
class SourceRefView:
    entity: str
    revision_id: uuid.UUID
    digest: str


@dataclass(frozen=True)
class LinkView:
    type: str
    to_id: uuid.UUID
    to_revision_id: uuid.UUID
    to_digest: str


@dataclass(frozen=True)
class RecordView:
    id: uuid.UUID
    customer_id: uuid.UUID | None
    scope_key: str
    entity_type: str
    entity_id: uuid.UUID
    revision_id: uuid.UUID
    content_digest: str
    epistemic_class: str
    status: str
    statement: str
    uncertainty: str
    rationale: str
    source_refs: tuple[SourceRefView, ...]
    links: tuple[LinkView, ...]
    occurred_at: datetime
    retention_until: datetime
    needs_context: bool
    outcome: str
    unknown_factors: tuple[str, ...]


@dataclass(frozen=True)
class _RevisionFact:
    entity_id: uuid.UUID
    customer_id: uuid.UUID | None
    revision_id: uuid.UUID
    author_id: uuid.UUID | None
    content_digest: str
    is_head: bool


@dataclass(frozen=True)
class _RecordRef:
    customer_id: uuid.UUID | None
    revision_id: uuid.UUID
    content_digest: str
    scope_key: str
    entity_type: str


def _fact(session: Session, entity_type: str, revision_id: uuid.UUID) -> _RevisionFact | None:
    row = (
        session.execute(
            text(
                "SELECT entity_id, customer_id, revision_id, author_id, "
                "content_digest, is_head FROM memory.revision_fact("
                ":entity_type, :revision_id)"
            ),
            {"entity_type": entity_type, "revision_id": revision_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return _RevisionFact(
        entity_id=cast(uuid.UUID, row["entity_id"]),
        customer_id=cast(uuid.UUID | None, row["customer_id"]),
        revision_id=cast(uuid.UUID, row["revision_id"]),
        author_id=cast(uuid.UUID | None, row["author_id"]),
        content_digest=str(row["content_digest"]),
        is_head=bool(row["is_head"]),
    )


def _record_ref(session: Session, record_id: uuid.UUID) -> _RecordRef | None:
    row = (
        session.execute(
            text(
                "SELECT customer_id, revision_id, content_digest, scope_key, "
                "entity_type FROM memory.record_ref(:record_id)"
            ),
            {"record_id": record_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return _RecordRef(
        customer_id=cast(uuid.UUID | None, row["customer_id"]),
        revision_id=cast(uuid.UUID, row["revision_id"]),
        content_digest=str(row["content_digest"]),
        scope_key=str(row["scope_key"]),
        entity_type=str(row["entity_type"]),
    )


def _customer_ids(identity: Identity) -> str:
    return "{" + ",".join(str(value) for value in identity.customer_ids) + "}"


def _record_denial(
    engine: Engine | None,
    identity: Identity,
    proposal: Proposal,
    *,
    customer_id: uuid.UUID | None,
    reason: str,
) -> None:
    """Persist a self-review refusal outside the rolled-back request transaction."""
    if engine is None:
        return
    payload = {
        "scope": proposal.scope_key,
        "reason": reason,
        "entity_type": proposal.entity_ref.type,
    }
    with Session(engine) as denial, denial.begin():
        denial.execute(
            text("SELECT set_config('app.user_id', :value, true)"),
            {"value": str(identity.user_id)},
        )
        denial.execute(
            text("SELECT set_config('app.customer_ids', :value, true)"),
            {"value": ",".join(str(value) for value in identity.customer_ids)},
        )
        if customer_id is None:
            record_shared_event(
                denial,
                actor_id=identity.user_id,
                action="memory.record.denied",
                object_type="memory",
                object_id=proposal.entity_ref.entity_id,
                payload=payload,
            )
        else:
            record(
                denial,
                actor_id=identity.user_id,
                action="memory.record.denied",
                object_type="memory",
                object_id=proposal.entity_ref.entity_id,
                customer_id=customer_id,
                revision_id=proposal.entity_ref.revision_id,
                payload=payload,
            )


def _validate_sources(
    session: Session,
    identity: Identity,
    proposal: Proposal,
    *,
    customer_id: uuid.UUID | None,
) -> None:
    for source in proposal.source_refs:
        fact = _fact(session, source.entity, source.revision_id)
        if fact is None:
            raise NotFoundError("Memory source revision not found")
        if fact.content_digest != source.digest:
            raise ValidationError("Source digest does not match the exact revision")
        if fact.customer_id is not None and fact.customer_id not in identity.customer_ids:
            raise NotFoundError("Memory source revision not found")
        if customer_id is None and fact.customer_id is not None:
            raise ValidationError("A shared record cannot cite a private revision")
        if (
            customer_id is not None
            and fact.customer_id is not None
            and fact.customer_id != customer_id
        ):
            raise ValidationError("A source ref must belong to the record tenant")


def _validate_links(
    session: Session,
    proposal: Proposal,
    *,
    customer_id: uuid.UUID | None,
) -> tuple[_RecordRef, ...]:
    targets: list[_RecordRef] = []
    for link in proposal.links:
        target = _record_ref(session, link.to_id)
        if target is None or target.customer_id != customer_id:
            raise NotFoundError("Memory link target not found")
        if target.revision_id != link.to_revision_id:
            raise ConflictError("Stale link: the target revision does not match")
        if target.scope_key != proposal.scope_key:
            raise ValidationError("A link must stay in the same scope")
        targets.append(target)
    return tuple(targets)


def accept(
    session: Session,
    identity: Identity,
    proposal: Proposal,
    *,
    denial_engine: Engine | None = None,
) -> RecordView:
    """Accept one human-authored proposal as an immutable memory record."""
    if "REVIEWER" not in identity.roles:
        raise ForbiddenError("Reviewer role required")
    if proposal.epistemic_class not in EPISTEMIC_CLASSES:
        raise ValidationError("Unknown epistemic class")
    if proposal.entity_ref.type not in ENTITY_TYPES:
        raise NotFoundError("Memory entity type is not supported")

    entity = _fact(
        session, proposal.entity_ref.type, proposal.entity_ref.revision_id
    )
    if entity is None or entity.entity_id != proposal.entity_ref.entity_id:
        raise NotFoundError("Memory entity revision not found")
    if entity.customer_id is not None and entity.customer_id not in identity.customer_ids:
        raise NotFoundError("Memory entity revision not found")

    expected = _fact(
        session, proposal.entity_ref.type, proposal.expected_revision_id
    )
    if (
        expected is None
        or expected.entity_id != proposal.entity_ref.entity_id
        or not expected.is_head
    ):
        raise ConflictError("Stale revision: the expected revision is not current")

    if entity.customer_id is None:
        if proposal.entity_ref.type != "CLAIM":
            raise ValidationError("A shared record must cite a shared claim")
    elif proposal.entity_ref.type != "HYPOTHESIS":
        raise ValidationError("A private record must cite a private revision")

    if entity.author_id is None:
        _record_denial(
            denial_engine,
            identity,
            proposal,
            customer_id=entity.customer_id,
            reason="UNKNOWN_AUTHOR",
        )
        raise ForbiddenError("The author is unknown; acceptance is denied")
    if entity.author_id == identity.user_id:
        _record_denial(
            denial_engine,
            identity,
            proposal,
            customer_id=entity.customer_id,
            reason="SELF_REVIEW",
        )
        raise ForbiddenError("The author cannot accept their own record")

    _validate_sources(
        session, identity, proposal, customer_id=entity.customer_id
    )
    targets = _validate_links(session, proposal, customer_id=entity.customer_id)

    # One accepted decision per exact revision and epistemic class. The advisory
    # lock serialises concurrent reviewers; the partial unique index is the last
    # barrier and is mapped to 409, never 500.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {
            "key": (
                f"memory:{entity.entity_id}:{entity.revision_id}:"
                f"{proposal.epistemic_class}"
            )
        },
    )
    exists = session.execute(
        text(
            "SELECT memory.decision_exists("
            ":entity_type, :entity_id, :revision_id, :epistemic_class)"
        ),
        {
            "entity_type": proposal.entity_ref.type,
            "entity_id": proposal.entity_ref.entity_id,
            "revision_id": proposal.entity_ref.revision_id,
            "epistemic_class": proposal.epistemic_class,
        },
    ).scalar_one()
    if bool(exists):
        raise ConflictError(
            "This revision already has an accepted decision in that class"
        )

    now = datetime.now(UTC)
    retention_until = now + _RETENTION
    record_id = uuid.uuid4()
    digest = canonical_digest(
        {
            "entity": {
                "type": proposal.entity_ref.type,
                "id": str(proposal.entity_ref.entity_id),
                "revision_id": str(proposal.entity_ref.revision_id),
            },
            "scope_key": proposal.scope_key,
            "epistemic_class": proposal.epistemic_class,
            "statement": proposal.statement,
            "uncertainty": proposal.uncertainty,
            "rationale": proposal.rationale,
            "source_refs": [
                {
                    "entity": source.entity,
                    "revision_id": str(source.revision_id),
                    "digest": source.digest,
                }
                for source in proposal.source_refs
            ],
            "links": [
                {
                    "type": link.type,
                    "to_id": str(link.to_id),
                    "to_revision_id": str(link.to_revision_id),
                }
                for link in proposal.links
            ],
        }
    )
    source_refs_payload = [
        {
            "entity": source.entity,
            "revisionId": str(source.revision_id),
            "digest": source.digest,
        }
        for source in proposal.source_refs
    ]

    try:
        session.execute(
            text(
                "INSERT INTO memory.records ("
                "id, customer_id, entity_type, entity_id, revision_id, "
                "source_refs, epistemic_class, status, scope_key, content_digest, "
                "statement, uncertainty, rationale, occurred_at, retention_until) "
                "VALUES ("
                ":id, :customer_id, :entity_type, :entity_id, :revision_id, "
                "CAST(:source_refs AS jsonb), :epistemic_class, 'ACCEPTED', "
                ":scope_key, :content_digest, :statement, :uncertainty, "
                ":rationale, :occurred_at, :retention_until)"
            ),
            {
                "id": record_id,
                "customer_id": entity.customer_id,
                "entity_type": proposal.entity_ref.type,
                "entity_id": proposal.entity_ref.entity_id,
                "revision_id": proposal.entity_ref.revision_id,
                "source_refs": _json(source_refs_payload),
                "epistemic_class": proposal.epistemic_class,
                "scope_key": proposal.scope_key,
                "content_digest": digest,
                "statement": proposal.statement,
                "uncertainty": proposal.uncertainty,
                "rationale": proposal.rationale,
                "occurred_at": now,
                "retention_until": retention_until,
            },
        )
        for link in proposal.links:
            session.execute(
                text(
                    "INSERT INTO memory.relationships ("
                    "id, customer_id, from_record_id, to_record_id, link_type, "
                    "created_by, occurred_at) VALUES ("
                    ":id, :customer_id, :from_record_id, :to_record_id, "
                    ":link_type, :created_by, :occurred_at)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer_id": entity.customer_id,
                    "from_record_id": record_id,
                    "to_record_id": link.to_id,
                    "link_type": link.type,
                    "created_by": identity.user_id,
                    "occurred_at": now,
                },
            )
    except IntegrityError as exc:
        raise ConflictError(
            "This revision already has an accepted decision in that class"
        ) from exc

    link_views = tuple(
        LinkView(
            type=link.type,
            to_id=link.to_id,
            to_revision_id=target.revision_id,
            to_digest=target.content_digest,
        )
        for link, target in zip(proposal.links, targets, strict=True)
    )
    if entity.customer_id is None:
        record_shared_event(
            session,
            actor_id=identity.user_id,
            action="memory.record.accepted",
            object_type="memory",
            object_id=proposal.entity_ref.entity_id,
            payload={
                "record_id": str(record_id),
                "scope": proposal.scope_key,
                "epistemic_class": proposal.epistemic_class,
                "revision_id": str(proposal.entity_ref.revision_id),
            },
        )
    else:
        record(
            session,
            actor_id=identity.user_id,
            action="memory.record.accepted",
            object_type="memory",
            object_id=proposal.entity_ref.entity_id,
            customer_id=entity.customer_id,
            revision_id=proposal.entity_ref.revision_id,
            payload={
                "record_id": str(record_id),
                "scope": proposal.scope_key,
                "epistemic_class": proposal.epistemic_class,
            },
        )

    return RecordView(
        id=record_id,
        customer_id=entity.customer_id,
        scope_key=proposal.scope_key,
        entity_type=proposal.entity_ref.type,
        entity_id=proposal.entity_ref.entity_id,
        revision_id=proposal.entity_ref.revision_id,
        content_digest=digest,
        epistemic_class=proposal.epistemic_class,
        status="ACCEPTED",
        statement=proposal.statement,
        uncertainty=proposal.uncertainty,
        rationale=proposal.rationale,
        source_refs=tuple(
            SourceRefView(
                entity=source.entity,
                revision_id=source.revision_id,
                digest=source.digest,
            )
            for source in proposal.source_refs
        ),
        links=link_views,
        occurred_at=now,
        retention_until=retention_until,
        needs_context=False,
        outcome="KNOWN",
        unknown_factors=(),
    )


def history(session: Session, identity: Identity, *, scope_key: str) -> list[RecordView]:
    """Return the caller's private records plus explicitly shared ones."""
    # `authorized_history` intersects the argument with the session scope, so the
    # read must carry the authenticated tenant into the transaction as well.
    session.execute(
        text("SELECT set_config('app.customer_ids', :value, true)"),
        {"value": ",".join(str(value) for value in identity.customer_ids)},
    )
    rows = (
        session.execute(
            text(
                "SELECT id, customer_id, scope_key, entity_type, entity_id, "
                "revision_id, content_digest, epistemic_class, status, statement, "
                "uncertainty, rationale, source_refs, links, occurred_at, "
                "retention_until FROM memory.authorized_history("
                ":scope_key, CAST(:customer_ids AS uuid[]))"
            ),
            {"scope_key": scope_key, "customer_ids": _customer_ids(identity)},
        )
        .mappings()
        .all()
    )
    views: list[RecordView] = []
    for row in rows:
        raw_refs = cast(list[dict[str, Any]], row["source_refs"])
        raw_links = cast(list[dict[str, Any]], row["links"])
        source_refs = tuple(
            SourceRefView(
                entity=str(item["entity"]),
                revision_id=uuid.UUID(str(item["revisionId"])),
                digest=str(item["digest"]),
            )
            for item in raw_refs
        )
        links = tuple(
            LinkView(
                type=str(item["type"]),
                to_id=uuid.UUID(str(item["toId"])),
                to_revision_id=uuid.UUID(str(item["toRevisionId"])),
                to_digest=str(item["toDigest"]),
            )
            for item in raw_links
        )
        factors: set[str] = set()
        for source in source_refs:
            fact = _fact(session, source.entity, source.revision_id)
            if fact is None:
                factors.add("SOURCE_REF_MISSING")
            elif fact.content_digest != source.digest:
                factors.add("SOURCE_DIGEST_MISMATCH")
            elif not fact.is_head:
                factors.add("SOURCE_REVISION_STALE")
        entity = _fact(session, str(row["entity_type"]), cast(uuid.UUID, row["revision_id"]))
        if entity is None:
            factors.add("ENTITY_REVISION_MISSING")
        elif not entity.is_head:
            factors.add("ENTITY_REVISION_STALE")
        unknown_factors = tuple(sorted(factors))
        views.append(
            RecordView(
                id=cast(uuid.UUID, row["id"]),
                customer_id=cast(uuid.UUID | None, row["customer_id"]),
                scope_key=str(row["scope_key"]),
                entity_type=str(row["entity_type"]),
                entity_id=cast(uuid.UUID, row["entity_id"]),
                revision_id=cast(uuid.UUID, row["revision_id"]),
                content_digest=str(row["content_digest"]),
                epistemic_class=str(row["epistemic_class"]),
                status=str(row["status"]),
                statement=str(row["statement"]),
                uncertainty=str(row["uncertainty"]),
                rationale=str(row["rationale"]),
                source_refs=source_refs,
                links=links,
                occurred_at=cast(datetime, row["occurred_at"]),
                retention_until=cast(datetime, row["retention_until"]),
                needs_context=bool(unknown_factors),
                outcome="UNKNOWN" if unknown_factors else "KNOWN",
                unknown_factors=unknown_factors,
            )
        )
    return views


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
