"""Admiralty two-axis ratings: deterministic suggestion plus human decision.

Source reliability (A-F) is configuration, never inferred from content.
Credibility (1-6) starts as a deterministic prefilter and a mock AI suggestion;
both are stored as `PROPOSAL` rows. A human `ACCEPT`/`REJECT` is a separate
`DECISION` row with CAS on the latest proposal, and the author may never review
their own proposal. The ADR-009 scale stays a read-only reference: this module
stores the same two string codes and never touches `assessment.admiralty_ratings`.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.db_errors import integrity_error
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.policy import require_customer_access, require_role
from app.integrations.admiralty_proposal_port import (
    AdmiraltyProposalPort,
    MockAdmiraltyProposalPort,
)
from app.modules.audit.service import record as record_audit
from app.modules.intel.feed_ingestion import (
    item_row,
    scope_key,
    source_reliability,
)

Reliability = Literal["A", "B", "C", "D", "E", "F"]
Credibility = Literal["1", "2", "3", "4", "5", "6"]

PROPOSED_ACTION = "FEED_RATING_PROPOSED"
ACCEPTED_ACTION = "FEED_RATING_ACCEPTED"
REJECTED_ACTION = "FEED_RATING_REJECTED"
DENIED_ACTION = "FEED_RATING_REVIEW_DENIED"

MAX_RATIONALE = 2000
MAX_EXCERPT = 2000
_SECRET_KEY_MARKERS = ("token", "secret", "password", "credential", "auth", "key")


class SelfReviewDenied(ForbiddenError):
    """The authenticated reviewer is the author of the proposal."""

    message = "The author cannot review their own proposal"


class AdmiraltyProposalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    itemId: uuid.UUID


class AdmiraltyProposalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    itemId: uuid.UUID
    sourceReliability: Reliability
    credibility: int = Field(ge=1, le=6)
    rationale: str
    proposedBy: Literal["rule", "ai"]
    authorId: uuid.UUID
    revisionId: uuid.UUID
    createdAt: datetime


class RatingDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposalId: uuid.UUID
    expectedRevisionId: uuid.UUID
    decision: Literal["ACCEPT", "REJECT"]
    reviewerId: uuid.UUID
    rationale: str = Field(default="", max_length=MAX_RATIONALE)


class AdmiraltyRatingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    itemId: uuid.UUID
    proposalId: uuid.UUID
    sourceReliability: Reliability
    credibility: int = Field(ge=1, le=6)
    proposedBy: Literal["rule", "ai"]
    decision: Literal["ACCEPTED", "REJECTED"]
    decidedBy: uuid.UUID
    rationale: str
    createdAt: datetime


ConfidenceLabel = Literal["LOW", "MODERATE", "HIGH"]

_RELIABILITY_CONFIDENCE: dict[str, ConfidenceLabel] = {
    "A": "HIGH",
    "B": "HIGH",
    "C": "MODERATE",
    "D": "LOW",
    "E": "LOW",
    "F": "LOW",
}
_CREDIBILITY_CONFIDENCE: dict[str, ConfidenceLabel] = {
    "1": "HIGH",
    "2": "HIGH",
    "3": "MODERATE",
    "4": "LOW",
    "5": "LOW",
    "6": "LOW",
}
_CONFIDENCE_ORDER: dict[ConfidenceLabel, int] = {
    "LOW": 0,
    "MODERATE": 1,
    "HIGH": 2,
}


@dataclass(frozen=True)
class AdmiraltyWeakest:
    """The two independent Admiralty codes and their weakest-confidence label."""

    source_reliability: Reliability
    information_credibility: Credibility
    confidence: ConfidenceLabel


def weakest_confidence(
    source_reliability: Reliability, information_credibility: Credibility
) -> ConfidenceLabel:
    """Weakest evidence: the lower of the two independent code tiers.

    ADR-009 forbids arithmetic on the codes, so no average or numeric score is
    computed; the result is the weaker of the two discrete labels.
    """
    if source_reliability not in _RELIABILITY_CONFIDENCE:
        raise ValueError("source reliability must be one of A-F")
    if information_credibility not in _CREDIBILITY_CONFIDENCE:
        raise ValueError("information credibility must be one of 1-6")
    reliability_label = _RELIABILITY_CONFIDENCE[source_reliability]
    credibility_label = _CREDIBILITY_CONFIDENCE[information_credibility]
    return min(
        (reliability_label, credibility_label),
        key=lambda label: _CONFIDENCE_ORDER[label],
    )


def weakest_admiralty(
    source_reliability: Reliability, information_credibility: Credibility
) -> AdmiraltyWeakest:
    """The validated pair plus its weakest-evidence confidence label."""
    return AdmiraltyWeakest(
        source_reliability=source_reliability,
        information_credibility=information_credibility,
        confidence=weakest_confidence(source_reliability, information_credibility),
    )


def deterministic_credibility(payload: Mapping[str, Any]) -> tuple[int, str]:
    """The reproducible prefilter: sourced IOC+TTP is 2, a retelling is 5."""
    has_indicators = _has_non_empty(payload, ("indicators", "iocs", "observables"))
    has_ttps = _has_non_empty(
        payload, ("ttps", "techniques", "attack_techniques")
    )
    has_references = _has_non_empty(
        payload, ("references", "reference_urls", "sources")
    )
    if has_indicators and has_ttps and has_references:
        return 2, "IOC and TTP content with a named reference"
    if has_references and (has_indicators or has_ttps):
        return 3, "Indicators or TTPs plus a named reference"
    if has_references or has_indicators or has_ttps:
        return 4, "One partial evidence axis without a second corroboration"
    return 5, "Narrative retelling without indicators, TTPs or a reference"


def _has_non_empty(payload: Mapping[str, Any], keys: Sequence[str]) -> bool:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, Sequence) and not isinstance(value, str) and value:
            return True
        if isinstance(value, str) and value.strip():
            return True
    return False


def redacted_excerpt(payload: Mapping[str, Any], limit: int = MAX_EXCERPT) -> str:
    """Serialize a bounded excerpt with secret-shaped values masked."""

    def scrub(value: object, key: str = "") -> object:
        if any(marker in key.lower() for marker in _SECRET_KEY_MARKERS):
            return "***"
        if isinstance(value, Mapping):
            return {
                str(item_key): scrub(item_value, str(item_key))
                for item_key, item_value in value.items()
            }
        if isinstance(value, list):
            return [scrub(item) for item in value]
        return value

    cleaned = scrub(payload)
    rendered = json.dumps(cleaned, sort_keys=True, ensure_ascii=True, default=str)
    return rendered[:limit]


def _credibility_int(value: object) -> int:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return 6
    return parsed if 1 <= parsed <= 6 else 6


def _digest(material: Mapping[str, object]) -> str:
    canonical = json.dumps(
        material, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _rows(
    session: Session, identity: Identity, customer_id: uuid.UUID, item_id: uuid.UUID
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT id, customer_id, item_id, record_kind, proposal_id, "
            "source_reliability, credibility, proposed_by, author_id, decided_by, "
            "decision, rationale, created_at FROM intel.authorized_feed_ratings("
            ":scope_key, CAST(:ids AS uuid[])) WHERE item_id = :item_id"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": list(identity.customer_ids),
            "item_id": item_id,
        },
    ).mappings()
    return [dict(row) for row in rows]


def _latest_revision(
    session: Session, identity: Identity, customer_id: uuid.UUID, item_id: uuid.UUID
) -> uuid.UUID | None:
    proposals = [
        row for row in _rows(session, identity, customer_id, item_id)
        if row["record_kind"] == "PROPOSAL"
    ]
    if not proposals:
        return None
    proposals.sort(key=lambda row: (cast(datetime, row["created_at"]), str(row["id"])))
    return cast(uuid.UUID, proposals[-1]["id"])


def _proposal_out(
    row: Mapping[str, Any], revision_id: uuid.UUID
) -> AdmiraltyProposalOut:
    return AdmiraltyProposalOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        itemId=cast(uuid.UUID, row["item_id"]),
        sourceReliability=cast(Any, row["source_reliability"]),
        credibility=_credibility_int(row["credibility"]),
        rationale=str(row["rationale"]),
        proposedBy=cast(Any, row["proposed_by"]),
        authorId=cast(uuid.UUID, row["author_id"]),
        revisionId=revision_id,
        createdAt=cast(datetime, row["created_at"]),
    )


def propose_ratings(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    item_id: uuid.UUID,
    port: AdmiraltyProposalPort | None = None,
) -> list[AdmiraltyProposalOut]:
    """Append the rule proposal and one AI proposal; never a final rating."""
    require_customer_access(identity, customer_id)
    item = item_row(session, identity, customer_id=customer_id, item_id=item_id)
    if item is None:
        raise NotFoundError("Feed item not found")
    payload = item["raw"]
    if not isinstance(payload, Mapping):
        raise NotFoundError("Feed item not found")
    reliability = source_reliability(
        session,
        identity,
        customer_id=customer_id,
        feed_id=cast(uuid.UUID, item["source_id"]),
    )
    rule_credibility, rule_rationale = deterministic_credibility(payload)

    proposal_port = port or MockAdmiraltyProposalPort()
    suggestion = proposal_port.propose(
        str(item["content_digest"]), redacted_excerpt(payload)
    )
    ai_credibility = suggestion.credibility
    if ai_credibility not in ("2", "3", "4", "5", "6"):
        ai_credibility = str(rule_credibility)
        ai_rationale = f"AI suggestion outside the closed scale; rule used. {rule_rationale}"
    else:
        ai_rationale = suggestion.rationale[:MAX_RATIONALE]

    candidates = (
        ("rule", str(rule_credibility), rule_rationale),
        ("ai", ai_credibility, ai_rationale),
    )
    existing = {
        (
            str(row["proposed_by"]),
            str(row["credibility"]),
            str(row["rationale"]),
        )
        for row in _rows(session, identity, customer_id, item_id)
        if row["record_kind"] == "PROPOSAL"
    }
    for proposed_by, credibility, rationale in candidates:
        digest = _digest(
            {
                "item_id": str(item_id),
                "proposed_by": proposed_by,
                "credibility": credibility,
                "rationale": rationale,
            }
        )
        if (proposed_by, credibility, rationale) in existing:
            continue
        try:
            with session.begin_nested():
                session.execute(
                    text(
                        "INSERT INTO intel.feed_item_ratings ("
                        "id, customer_id, scope_key, item_id, record_kind, "
                        "source_reliability, credibility, proposed_by, author_id, "
                        "rationale, content_digest) "
                        "VALUES (:id, :customer_id, :scope_key, :item_id, 'PROPOSAL', "
                        ":source_reliability, :credibility, :proposed_by, :author_id, "
                        ":rationale, :content_digest)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "customer_id": customer_id,
                        "scope_key": scope_key(customer_id),
                        "item_id": item_id,
                        "source_reliability": reliability,
                        "credibility": credibility,
                        "proposed_by": proposed_by,
                        "author_id": identity.user_id,
                        "rationale": rationale,
                        "content_digest": digest,
                    },
                )
        except IntegrityError:
            # Another proposer appended the same digest between the check and
            # the insert; the unique index keeps one row and this is a no-op.
            continue
        record_audit(
            session,
            actor_id=identity.user_id,
            action=PROPOSED_ACTION,
            object_type="feed_rating",
            object_id=item_id,
            customer_id=customer_id,
            payload={
                "proposedBy": proposed_by,
                "credibility": credibility,
                "contentDigest": digest,
            },
        )
    session.flush()

    rows = [
        row for row in _rows(session, identity, customer_id, item_id)
        if row["record_kind"] == "PROPOSAL"
    ]
    rows.sort(key=lambda row: (str(row["proposed_by"]), str(row["id"])))
    revision_id = _latest_revision(session, identity, customer_id, item_id)
    if revision_id is None:
        raise RuntimeError("a stored proposal has no revision id")
    return [_proposal_out(row, revision_id) for row in rows]


def decide(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    proposal_id: uuid.UUID,
    request: RatingDecisionRequest,
) -> AdmiraltyRatingOut:
    """Append one human decision under CAS; the proposal row stays untouched."""
    require_role(identity, "REVIEWER")
    require_customer_access(identity, customer_id)
    if request.reviewerId != identity.user_id:
        raise ForbiddenError("Reviewer identity does not match the caller")
    if request.proposalId != proposal_id:
        raise ConflictError("The proposal id does not match the path")

    proposal = session.execute(
        text(
            "SELECT id, customer_id, item_id, source_reliability, credibility, "
            "proposed_by, author_id, rationale FROM intel.authorized_feed_ratings("
            ":scope_key, CAST(:ids AS uuid[])) "
            "WHERE id = :proposal_id AND record_kind = 'PROPOSAL'"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": list(identity.customer_ids),
            "proposal_id": proposal_id,
        },
    ).mappings().one_or_none()
    if proposal is None:
        raise NotFoundError("Admiralty proposal not found")
    item_id = cast(uuid.UUID, proposal["item_id"])
    if request.expectedRevisionId != _latest_revision(
        session, identity, customer_id, item_id
    ):
        raise ConflictError("Stale Admiralty revision")
    if proposal["author_id"] == identity.user_id:
        raise SelfReviewDenied()

    existing = session.execute(
        text(
            "SELECT id FROM intel.authorized_feed_ratings("
            ":scope_key, CAST(:ids AS uuid[])) "
            "WHERE proposal_id = :proposal_id AND record_kind = 'DECISION'"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": list(identity.customer_ids),
            "proposal_id": proposal_id,
        },
    ).first()
    if existing is not None:
        raise ConflictError("This proposal already has a decision")

    decision_id = uuid.uuid4()
    semantic = "ACCEPTED" if request.decision == "ACCEPT" else "REJECTED"
    rationale = request.rationale or f"Human {request.decision} decision"
    content_digest = _digest(
        {
            "proposal_id": str(proposal_id),
            "decision": semantic,
            "reviewer_id": str(identity.user_id),
            "rationale": rationale,
        }
    )
    try:
        session.execute(
            text(
                "INSERT INTO intel.feed_item_ratings ("
                "id, customer_id, scope_key, item_id, record_kind, proposal_id, "
                "source_reliability, credibility, proposed_by, author_id, decided_by, "
                "decision, rationale, content_digest) VALUES ("
                ":id, :customer_id, :scope_key, :item_id, 'DECISION', :proposal_id, "
                ":source_reliability, :credibility, :proposed_by, :author_id, "
                ":decided_by, :decision, :rationale, :content_digest)"
            ),
            {
                "id": decision_id,
                "customer_id": customer_id,
                "scope_key": scope_key(customer_id),
                "item_id": item_id,
                "proposal_id": proposal_id,
                "source_reliability": proposal["source_reliability"],
                "credibility": proposal["credibility"],
                "proposed_by": proposal["proposed_by"],
                "author_id": proposal["author_id"],
                "decided_by": identity.user_id,
                "decision": semantic,
                "rationale": rationale[:MAX_RATIONALE],
                "content_digest": content_digest,
            },
        )
    except IntegrityError as exc:
        raise integrity_error(
            exc,
            conflict="This proposal already has a decision",
            missing="Admiralty proposal not found",
        ) from exc
    record_audit(
        session,
        actor_id=identity.user_id,
        action=ACCEPTED_ACTION if semantic == "ACCEPTED" else REJECTED_ACTION,
        object_type="feed_rating",
        object_id=decision_id,
        customer_id=customer_id,
        payload={
            "proposalId": str(proposal_id),
            "itemId": str(item_id),
            "decision": semantic,
            "credibility": _credibility_int(proposal["credibility"]),
            "rationale": rationale[:MAX_RATIONALE],
        },
    )
    session.flush()
    # The definer projection is the only read path; re-read the appended row.
    row = session.execute(
        text(
            "SELECT id, customer_id, item_id, proposal_id, source_reliability, "
            "credibility, proposed_by, decision, decided_by, rationale, created_at "
            "FROM intel.authorized_feed_ratings("
            ":scope_key, CAST(:ids AS uuid[])) WHERE id = :id"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": list(identity.customer_ids),
            "id": decision_id,
        },
    ).mappings().one()
    return AdmiraltyRatingOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        itemId=cast(uuid.UUID, row["item_id"]),
        proposalId=cast(uuid.UUID, row["proposal_id"]),
        sourceReliability=cast(Any, row["source_reliability"]),
        credibility=_credibility_int(row["credibility"]),
        proposedBy=cast(Any, row["proposed_by"]),
        decision=cast(Any, row["decision"]),
        decidedBy=cast(uuid.UUID, row["decided_by"]),
        rationale=str(row["rationale"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def list_ratings(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    limit: int = 100,
    offset: int = 0,
) -> list[AdmiraltyRatingOut]:
    require_customer_access(identity, customer_id)
    bounded = max(1, min(limit, 200))
    start = max(0, offset)
    rows = session.execute(
        text(
            "SELECT id, customer_id, item_id, proposal_id, source_reliability, "
            "credibility, proposed_by, decision, decided_by, rationale, created_at "
            "FROM intel.authorized_feed_ratings("
            ":scope_key, CAST(:ids AS uuid[])) "
            "WHERE record_kind = 'DECISION' "
            "ORDER BY created_at DESC, id LIMIT :limit OFFSET :offset"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": list(identity.customer_ids),
            "limit": bounded,
            "offset": start,
        },
    ).mappings()
    return [
        AdmiraltyRatingOut(
            id=cast(uuid.UUID, row["id"]),
            customerId=cast(uuid.UUID, row["customer_id"]),
            itemId=cast(uuid.UUID, row["item_id"]),
            proposalId=cast(uuid.UUID, row["proposal_id"]),
            sourceReliability=cast(Any, row["source_reliability"]),
            credibility=_credibility_int(row["credibility"]),
            proposedBy=cast(Any, row["proposed_by"]),
            decision=cast(Any, row["decision"]),
            decidedBy=cast(uuid.UUID, row["decided_by"]),
            rationale=str(row["rationale"]),
            createdAt=cast(datetime, row["created_at"]),
        )
        for row in rows
    ]


def accepted_report_admiralty(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
) -> tuple[Reliability, Credibility] | None:
    """Canonical ACCEPTED rating linked to an authorized report, else None.

    Only a human ACCEPTED DECISION on this customer's feed item for the report
    counts. Missing, proposed or rejected ratings return None so callers never
    fabricate source reliability or information credibility.
    """
    require_customer_access(identity, customer_id)
    row = (
        session.execute(
            text(
                "SELECT r.source_reliability, r.credibility "
                "FROM intel.authorized_feed_ratings("
                ":scope_key, CAST(:ids AS uuid[])) r "
                "JOIN intel.authorized_feed_items("
                ":scope_key, CAST(:ids AS uuid[])) i ON i.id = r.item_id "
                "WHERE i.report_id = CAST(:report_id AS uuid) "
                "AND r.record_kind = 'DECISION' AND r.decision = 'ACCEPTED' "
                "ORDER BY r.created_at DESC, r.id DESC LIMIT 1"
            ),
            {
                "scope_key": scope_key(customer_id),
                "ids": [str(customer_id)],
                "report_id": report_id,
            },
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    reliability = str(row["source_reliability"])
    credibility = str(row["credibility"])
    if reliability not in _RELIABILITY_CONFIDENCE:
        return None
    if credibility not in _CREDIBILITY_CONFIDENCE:
        return None
    return cast(Reliability, reliability), cast(Credibility, credibility)


__all__ = [
    "ACCEPTED_ACTION",
    "DENIED_ACTION",
    "PROPOSED_ACTION",
    "REJECTED_ACTION",
    "AdmiraltyProposalIn",
    "AdmiraltyProposalOut",
    "AdmiraltyRatingOut",
    "AdmiraltyWeakest",
    "ConfidenceLabel",
    "RatingDecisionRequest",
    "SelfReviewDenied",
    "accepted_report_admiralty",
    "decide",
    "deterministic_credibility",
    "list_ratings",
    "propose_ratings",
    "redacted_excerpt",
    "weakest_admiralty",
    "weakest_confidence",
]
