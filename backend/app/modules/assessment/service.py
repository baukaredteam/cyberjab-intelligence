"""Assessment service: append-only claims, evidence and Admiralty ratings.

The runtime role cannot read the shared tables directly, so every read goes
through the SECURITY DEFINER projections created in migration 0027. Writes use
Core INSERT statements without RETURNING: the runtime role holds INSERT only and
a RETURNING clause would require SELECT on the returned columns.

A claim is one immutable revision. Revisions share a `claim_key` derived from
the stable source key, the claim kind and the statement; posting the same
assertion against a new source revision yields revision N+1 and leaves the old
review readable but inactive. The single-origin constants stay server-side.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_correlation_id
from app.modules.assessment import schemas

_CLAIM_NAMESPACE = uuid.UUID("6f1c6f8e-2d5a-4f5e-9c1e-1d2a3b4c5d6e")
_CLAIM_FEED_COLUMNS = (
    "id, claim_key, revision_no, content_digest, statement, claim_kind, "
    "estimative_language, confidence, severity, tlp, provenance, "
    "pending_research, caveat, truncated, freshness_basis, as_of, "
    "source_ref_id, source_revision_no, confirmed_by_other_sources, "
    "independent_lines, created_by, created_at"
)
_EVIDENCE_FEED_COLUMNS = (
    "id, claim_id, source_ref_id, source_revision_no, locator, relation, "
    "content_digest, provenance, pending_research, caveat, truncated, "
    "freshness_basis, as_of, created_by, created_at"
)
_RATING_FEED_COLUMNS = (
    "id, claim_id, evidence_id, source_reliability, information_credibility, "
    "analyst_confidence, rationale, author_id, content_digest, created_at"
)
_REVIEW_FEED_COLUMNS = (
    "id, subject_type, subject_id, decision, from_state, reviewer_id, "
    "rationale, created_at"
)


class SingleOriginError(ValidationError):
    """Credibility '1' needs two independent origins; M4 has one (M7 waiver)."""

    code = "SINGLE_ORIGIN"
    message = "Credibility 1 requires two independent origins"


@dataclass(frozen=True)
class SourceRefInfo:
    source_key: str
    report_revision_id: uuid.UUID
    report_revision_no: int


@dataclass(frozen=True)
class SubjectState:
    exists: bool
    author_id: uuid.UUID | None
    is_head: bool


@dataclass(frozen=True)
class ClaimRow:
    id: uuid.UUID
    claim_key: uuid.UUID
    revision_no: int
    content_digest: str
    statement: str
    claim_kind: str
    estimative_language: str | None
    confidence: str | None
    severity: str | None
    tlp: str | None
    provenance: str
    pending_research: bool
    caveat: str | None
    truncated: bool
    freshness_basis: str | None
    as_of: datetime | None
    source_ref_id: uuid.UUID
    source_revision_no: int
    confirmed_by_other_sources: bool
    independent_lines: int
    created_by: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True)
class EvidenceRow:
    id: uuid.UUID
    claim_id: uuid.UUID
    source_ref_id: uuid.UUID
    source_revision_no: int
    locator: str | None
    relation: str
    content_digest: str
    provenance: str
    pending_research: bool
    caveat: str | None
    truncated: bool
    freshness_basis: str | None
    as_of: datetime | None
    created_at: datetime


@dataclass(frozen=True)
class RatingRow:
    id: uuid.UUID
    claim_id: uuid.UUID
    evidence_id: uuid.UUID | None
    source_reliability: str | None
    information_credibility: str | None
    analyst_confidence: str | None
    rationale: str
    author_id: uuid.UUID
    content_digest: str
    created_at: datetime


@dataclass(frozen=True)
class ReviewRow:
    id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID
    decision: str
    from_state: str | None
    reviewer_id: uuid.UUID
    rationale: str | None
    created_at: datetime


def _digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _claim_key(source_key: str, claim_kind: str, statement: str) -> uuid.UUID:
    material = f"claim\x1f{source_key}\x1f{claim_kind}\x1f{statement}"
    return uuid.uuid5(_CLAIM_NAMESPACE, material)


def record_shared_event(
    session: Session,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    object_type: str,
    object_id: uuid.UUID,
    payload: dict[str, Any],
) -> None:
    """Append a shared (customer-less) audit event without RETURNING.

    `audit.service.record` uses the ORM, which asks PostgreSQL for the server
    default with RETURNING. The audit SELECT policy only exposes rows with a
    customer in scope, so a shared row cannot be returned to the runtime role;
    a plain INSERT passes the INSERT policy and needs no read grant.
    """
    session.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, actor_id, action, object_type, object_id, revision_id, "
            "customer_id, correlation_id, payload) VALUES "
            "(:id, :actor_id, :action, :object_type, :object_id, :object_id, "
            "NULL, :correlation_id, CAST(:payload AS jsonb))"
        ),
        {
            "id": uuid.uuid4(),
            "actor_id": actor_id,
            "action": action,
            "object_type": object_type,
            "object_id": object_id,
            "correlation_id": get_correlation_id() or "-",
            "payload": json.dumps(payload),
        },
    )


def _validate_claim(body: schemas.ClaimRequest) -> None:
    if body.truncated and not (body.caveat and body.caveat.strip()):
        raise ValidationError("A truncated claim requires a caveat")
    if body.claim_kind == "MACHINE_CORRELATION":
        if not (body.estimative_language and body.estimative_language.strip()):
            raise ValidationError(
                "MACHINE_CORRELATION requires estimative language"
            )
        lowered = body.statement.casefold()
        if "same campaign" in lowered or "attributed" in lowered:
            raise ValidationError(
                "MACHINE_CORRELATION must not assert identity"
            )


def _source_ref_info(
    session: Session, source_ref_id: uuid.UUID
) -> SourceRefInfo | None:
    row = session.execute(
        text(
            "SELECT source_key, report_revision_id, report_revision_no "
            "FROM assessment.source_ref_info(:source_ref_id)"
        ),
        {"source_ref_id": source_ref_id},
    ).first()
    if row is None:
        return None
    return SourceRefInfo(
        source_key=str(row[0]),
        report_revision_id=cast(uuid.UUID, row[1]),
        report_revision_no=int(row[2]),
    )


def _claim_row(session: Session, claim_id: uuid.UUID) -> ClaimRow | None:
    row = session.execute(
        text(
            f"SELECT {_CLAIM_FEED_COLUMNS} "
            "FROM assessment.authorized_claim_feed() WHERE id = :claim_id"
        ),
        {"claim_id": claim_id},
    ).first()
    if row is None:
        return None
    return ClaimRow(
        id=cast(uuid.UUID, row[0]),
        claim_key=cast(uuid.UUID, row[1]),
        revision_no=int(row[2]),
        content_digest=str(row[3]),
        statement=str(row[4]),
        claim_kind=str(row[5]),
        estimative_language=cast(str | None, row[6]),
        confidence=cast(str | None, row[7]),
        severity=cast(str | None, row[8]),
        tlp=cast(str | None, row[9]),
        provenance=str(row[10]),
        pending_research=bool(row[11]),
        caveat=cast(str | None, row[12]),
        truncated=bool(row[13]),
        freshness_basis=cast(str | None, row[14]),
        as_of=cast(datetime | None, row[15]),
        source_ref_id=cast(uuid.UUID, row[16]),
        source_revision_no=int(row[17]),
        confirmed_by_other_sources=bool(row[18]),
        independent_lines=int(row[19]),
        created_by=cast(uuid.UUID | None, row[20]),
        created_at=cast(datetime, row[21]),
    )


def _evidence_rows(session: Session, claim_id: uuid.UUID) -> list[EvidenceRow]:
    rows = session.execute(
        text(
            f"SELECT {_EVIDENCE_FEED_COLUMNS} "
            "FROM assessment.authorized_evidence_feed() WHERE claim_id = :claim_id "
            "ORDER BY created_at, id"
        ),
        {"claim_id": claim_id},
    ).all()
    return [
        EvidenceRow(
            id=cast(uuid.UUID, row[0]),
            claim_id=cast(uuid.UUID, row[1]),
            source_ref_id=cast(uuid.UUID, row[2]),
            source_revision_no=int(row[3]),
            locator=cast(str | None, row[4]),
            relation=str(row[5]),
            content_digest=str(row[6]),
            provenance=str(row[7]),
            pending_research=bool(row[8]),
            caveat=cast(str | None, row[9]),
            truncated=bool(row[10]),
            freshness_basis=cast(str | None, row[11]),
            as_of=cast(datetime | None, row[12]),
            created_at=cast(datetime, row[13]),
        )
        for row in rows
    ]


def _rating_rows(session: Session, claim_id: uuid.UUID) -> list[RatingRow]:
    rows = session.execute(
        text(
            f"SELECT {_RATING_FEED_COLUMNS} "
            "FROM assessment.authorized_rating_feed() WHERE claim_id = :claim_id "
            "ORDER BY created_at, id"
        ),
        {"claim_id": claim_id},
    ).all()
    return [
        RatingRow(
            id=cast(uuid.UUID, row[0]),
            claim_id=cast(uuid.UUID, row[1]),
            evidence_id=cast(uuid.UUID | None, row[2]),
            source_reliability=cast(str | None, row[3]),
            information_credibility=cast(str | None, row[4]),
            analyst_confidence=cast(str | None, row[5]),
            rationale=str(row[6]),
            author_id=cast(uuid.UUID, row[7]),
            content_digest=str(row[8]),
            created_at=cast(datetime, row[9]),
        )
        for row in rows
    ]


def review_row(
    session: Session, subject_type: str, subject_id: uuid.UUID
) -> ReviewRow | None:
    row = session.execute(
        text(
            f"SELECT {_REVIEW_FEED_COLUMNS} "
            "FROM review.authorized_assessment_review_feed() "
            "WHERE subject_type = :subject_type AND subject_id = :subject_id"
        ),
        {"subject_type": subject_type, "subject_id": subject_id},
    ).first()
    if row is None:
        return None
    return ReviewRow(
        id=cast(uuid.UUID, row[0]),
        subject_type=str(row[1]),
        subject_id=cast(uuid.UUID, row[2]),
        decision=str(row[3]),
        from_state=cast(str | None, row[4]),
        reviewer_id=cast(uuid.UUID, row[5]),
        rationale=cast(str | None, row[6]),
        created_at=cast(datetime, row[7]),
    )


def _head_revision_no(session: Session, claim_key: uuid.UUID) -> int | None:
    value = session.execute(
        text(
            "SELECT max(revision_no) FROM assessment.authorized_claim_feed() "
            "WHERE claim_key = :claim_key"
        ),
        {"claim_key": claim_key},
    ).scalar_one()
    return int(value) if value is not None else None


def subject_state(
    session: Session, subject_type: str, subject_id: uuid.UUID
) -> SubjectState:
    """Existence, author and head status for the review path (definer reads)."""
    if subject_type == "CLAIM":
        claim = _claim_row(session, subject_id)
        if claim is None:
            return SubjectState(exists=False, author_id=None, is_head=False)
        head = _head_revision_no(session, claim.claim_key)
        return SubjectState(
            exists=True,
            author_id=claim.created_by,
            is_head=head == claim.revision_no,
        )
    if subject_type == "RATING":
        row = session.execute(
            text(
                "SELECT author_id FROM assessment.authorized_rating_feed() "
                "WHERE id = :subject_id"
            ),
            {"subject_id": subject_id},
        ).first()
        if row is None:
            return SubjectState(exists=False, author_id=None, is_head=False)
        return SubjectState(
            exists=True, author_id=cast(uuid.UUID, row[0]), is_head=True
        )
    return SubjectState(exists=False, author_id=None, is_head=False)


def create_claim(
    session: Session, identity: Identity, body: schemas.ClaimRequest
) -> schemas.ClaimOut:
    source = _source_ref_info(session, body.source_ref_id)
    if source is None:
        raise NotFoundError("Source revision not found")
    if source.report_revision_no != body.source_revision_no:
        raise ValidationError(
            "source_revision_no does not match the cited source revision"
        )
    _validate_claim(body)

    claim_key = _claim_key(source.source_key, body.claim_kind, body.statement)
    digest = _digest(
        {
            "source_ref_id": str(body.source_ref_id),
            "source_revision_no": body.source_revision_no,
            "claim_kind": body.claim_kind,
            "statement": body.statement,
            "estimative_language": body.estimative_language,
            "confidence": body.confidence,
            "severity": body.severity,
            "tlp": body.tlp,
            "owner_id": str(body.owner_id) if body.owner_id else None,
            "next_step": body.next_step,
            "provenance": body.provenance,
            "pending_research": body.pending_research,
            "caveat": body.caveat,
            "truncated": body.truncated,
            "freshness_basis": body.freshness_basis,
            "as_of": body.as_of,
        }
    )

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": str(claim_key)},
    )
    current = session.execute(
        text(
            "SELECT coalesce(max(revision_no), 0), "
            "coalesce(bool_or(content_digest = :digest), false) "
            "FROM assessment.authorized_claim_feed() WHERE claim_key = :claim_key"
        ),
        {"digest": digest, "claim_key": claim_key},
    ).one()
    if bool(current[1]):
        raise ConflictError("A revision with this content already exists")
    revision_no = int(current[0]) + 1

    claim_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO assessment.claims ("
            "id, claim_key, revision_no, content_digest, statement, claim_kind, "
            "estimative_language, confidence, severity, tlp, owner_id, next_step, "
            "provenance, pending_research, caveat, truncated, freshness_basis, "
            "as_of, source_ref_id, source_revision_no, created_by) VALUES ("
            ":id, :claim_key, :revision_no, :content_digest, :statement, "
            ":claim_kind, :estimative_language, :confidence, :severity, :tlp, "
            ":owner_id, :next_step, :provenance, :pending_research, :caveat, "
            ":truncated, :freshness_basis, :as_of, :source_ref_id, "
            ":source_revision_no, :created_by)"
        ),
        {
            "id": claim_id,
            "claim_key": claim_key,
            "revision_no": revision_no,
            "content_digest": digest,
            "statement": body.statement,
            "claim_kind": body.claim_kind,
            "estimative_language": body.estimative_language,
            "confidence": body.confidence,
            "severity": body.severity,
            "tlp": body.tlp,
            "owner_id": body.owner_id,
            "next_step": body.next_step,
            "provenance": body.provenance,
            "pending_research": body.pending_research,
            "caveat": body.caveat,
            "truncated": body.truncated,
            "freshness_basis": body.freshness_basis,
            "as_of": body.as_of,
            "source_ref_id": body.source_ref_id,
            "source_revision_no": body.source_revision_no,
            "created_by": identity.user_id,
        },
    )
    record_shared_event(
        session,
        actor_id=identity.user_id,
        action="CLAIM_PROPOSED",
        object_type="claim",
        object_id=claim_id,
        payload={
            "claim_key": str(claim_key),
            "revision_no": revision_no,
        },
    )
    return schemas.ClaimOut(
        id=claim_id,
        claim_key=claim_key,
        revision_no=revision_no,
        content_digest=digest,
        review_state="PENDING",
        active=False,
    )


def create_evidence(
    session: Session, identity: Identity, body: schemas.EvidenceRequest
) -> schemas.EvidenceOut:
    if _claim_row(session, body.claim_id) is None:
        raise NotFoundError("Claim not found")
    source = _source_ref_info(session, body.source_ref_id)
    if source is None:
        raise NotFoundError("Source revision not found")
    if source.report_revision_no != body.source_revision_no:
        raise ValidationError(
            "source_revision_no does not match the cited source revision"
        )
    if body.truncated and not (body.caveat and body.caveat.strip()):
        raise ValidationError("A truncated evidence row requires a caveat")

    digest = _digest(
        {
            "claim_id": str(body.claim_id),
            "source_ref_id": str(body.source_ref_id),
            "source_revision_no": body.source_revision_no,
            "locator": body.locator,
            "relation": body.relation,
            "provenance": body.provenance,
            "pending_research": body.pending_research,
            "caveat": body.caveat,
            "truncated": body.truncated,
            "freshness_basis": body.freshness_basis,
            "as_of": body.as_of,
        }
    )
    evidence_id = uuid.uuid4()
    created_at = datetime.now(UTC)
    session.execute(
        text(
            "INSERT INTO assessment.evidence ("
            "id, claim_id, source_ref_id, source_revision_no, locator, relation, "
            "content_digest, provenance, pending_research, caveat, truncated, "
            "freshness_basis, as_of, created_by, created_at) VALUES ("
            ":id, :claim_id, :source_ref_id, :source_revision_no, :locator, "
            ":relation, :content_digest, :provenance, :pending_research, "
            ":caveat, :truncated, :freshness_basis, :as_of, :created_by, "
            ":created_at)"
        ),
        {
            "id": evidence_id,
            "claim_id": body.claim_id,
            "source_ref_id": body.source_ref_id,
            "source_revision_no": body.source_revision_no,
            "locator": body.locator,
            "relation": body.relation,
            "content_digest": digest,
            "provenance": body.provenance,
            "pending_research": body.pending_research,
            "caveat": body.caveat,
            "truncated": body.truncated,
            "freshness_basis": body.freshness_basis,
            "as_of": body.as_of,
            "created_by": identity.user_id,
            "created_at": created_at,
        },
    )
    return schemas.EvidenceOut(
        id=evidence_id,
        claim_id=body.claim_id,
        source_ref_id=body.source_ref_id,
        source_revision_no=body.source_revision_no,
        locator=body.locator,
        relation=body.relation,
        content_digest=digest,
        provenance=body.provenance,
        pending_research=body.pending_research,
        caveat=body.caveat,
        truncated=body.truncated,
        freshness_basis=body.freshness_basis,
        as_of=body.as_of,
        created_at=created_at,
    )


def create_rating(
    session: Session, identity: Identity, body: schemas.RatingRequest
) -> schemas.RatingOut:
    if _claim_row(session, body.claim_id) is None:
        raise NotFoundError("Claim not found")
    if body.evidence_id is not None:
        evidence = session.execute(
            text(
                "SELECT claim_id FROM assessment.authorized_evidence_feed() "
                "WHERE id = :evidence_id"
            ),
            {"evidence_id": body.evidence_id},
        ).first()
        if evidence is None or str(evidence[0]) != str(body.claim_id):
            raise NotFoundError("Evidence not found")
    # M4 waiver: one versioned origin, so credibility '1' is unreachable.
    if body.information_credibility == "1":
        raise SingleOriginError("Credibility 1 requires two independent origins")

    digest = _digest(
        {
            "claim_id": str(body.claim_id),
            "evidence_id": str(body.evidence_id) if body.evidence_id else None,
            "source_reliability": body.source_reliability,
            "information_credibility": body.information_credibility,
            "analyst_confidence": body.analyst_confidence,
            "rationale": body.rationale,
        }
    )
    rating_id = uuid.uuid4()
    created_at = datetime.now(UTC)
    try:
        session.execute(
            text(
                "INSERT INTO assessment.admiralty_ratings ("
                "id, claim_id, evidence_id, source_reliability, "
                "information_credibility, analyst_confidence, rationale, "
                "author_id, content_digest, created_at) VALUES ("
                ":id, :claim_id, :evidence_id, :source_reliability, "
                ":information_credibility, :analyst_confidence, :rationale, "
                ":author_id, :content_digest, :created_at)"
            ),
            {
                "id": rating_id,
                "claim_id": body.claim_id,
                "evidence_id": body.evidence_id,
                "source_reliability": body.source_reliability,
                "information_credibility": body.information_credibility,
                "analyst_confidence": body.analyst_confidence,
                "rationale": body.rationale,
                "author_id": identity.user_id,
                "content_digest": digest,
                "created_at": created_at,
            },
        )
    except IntegrityError as exc:
        raise ConflictError("This rating already exists") from exc
    record_shared_event(
        session,
        actor_id=identity.user_id,
        action="ADMIRALTY_PROPOSED",
        object_type="rating",
        object_id=rating_id,
        payload={"claim_id": str(body.claim_id)},
    )
    return schemas.RatingOut(
        id=rating_id,
        claim_id=body.claim_id,
        evidence_id=body.evidence_id,
        source_reliability=body.source_reliability,
        information_credibility=body.information_credibility,
        analyst_confidence=body.analyst_confidence,
        rationale=body.rationale,
        review_state="PENDING",
        active=False,
        created_at=created_at,
    )


def _rating_out(session: Session, row: RatingRow) -> schemas.RatingOut:
    review = review_row(session, "RATING", row.id)
    decision = review.decision if review is not None else "PENDING"
    return schemas.RatingOut(
        id=row.id,
        claim_id=row.claim_id,
        evidence_id=row.evidence_id,
        source_reliability=cast(schemas.Reliability | None, row.source_reliability),
        information_credibility=cast(
            schemas.Credibility | None, row.information_credibility
        ),
        analyst_confidence=cast(
            schemas.AnalystConfidence | None, row.analyst_confidence
        ),
        rationale=row.rationale,
        review_state=cast(schemas.ReviewState, decision),
        active=decision == "ACCEPT",
        created_at=row.created_at,
    )


def get_claim(session: Session, claim_id: uuid.UUID) -> schemas.ClaimDetail:
    claim = _claim_row(session, claim_id)
    if claim is None:
        raise NotFoundError("Claim not found")
    review = review_row(session, "CLAIM", claim.id)
    decision = review.decision if review is not None else "PENDING"
    head = _head_revision_no(session, claim.claim_key)
    active = (
        review is not None
        and review.decision == "ACCEPT"
        and head == claim.revision_no
    )
    return schemas.ClaimDetail(
        id=claim.id,
        claim_key=claim.claim_key,
        revision_no=claim.revision_no,
        content_digest=claim.content_digest,
        review_state=cast(schemas.ReviewState, decision),
        active=active,
        statement=claim.statement,
        claim_kind=cast(schemas.ClaimKind, claim.claim_kind),
        estimative_language=claim.estimative_language,
        confidence=cast(schemas.Confidence | None, claim.confidence),
        severity=cast(schemas.Severity | None, claim.severity),
        tlp=cast(schemas.Tlp | None, claim.tlp),
        provenance=cast(schemas.Provenance, claim.provenance),
        pending_research=claim.pending_research,
        caveat=claim.caveat,
        truncated=claim.truncated,
        freshness_basis=claim.freshness_basis,
        as_of=claim.as_of,
        source_ref_id=claim.source_ref_id,
        source_revision_no=claim.source_revision_no,
        confirmed_by_other_sources=False,
        independent_lines=1,
        evidence=[
            schemas.EvidenceOut(
                id=row.id,
                claim_id=row.claim_id,
                source_ref_id=row.source_ref_id,
                source_revision_no=row.source_revision_no,
                locator=row.locator,
                relation=cast(schemas.Relation, row.relation),
                content_digest=row.content_digest,
                provenance=cast(schemas.Provenance, row.provenance),
                pending_research=row.pending_research,
                caveat=row.caveat,
                truncated=row.truncated,
                freshness_basis=row.freshness_basis,
                as_of=row.as_of,
                created_at=row.created_at,
            )
            for row in _evidence_rows(session, claim.id)
        ],
        ratings=[
            _rating_out(session, row) for row in _rating_rows(session, claim.id)
        ],
    )
