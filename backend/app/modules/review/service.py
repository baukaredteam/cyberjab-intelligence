"""Review service: digest-bound independent decisions on submitted revisions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.modules.analysis.models import Analysis, Hypothesis, HypothesisRevision
from app.modules.assessment import schemas as assessment_schemas
from app.modules.assessment import service as assessment_service
from app.modules.audit.service import record
from app.modules.review.models import ReviewDecision

DECISIONS = {"APPROVE", "REJECT", "REQUEST_CHANGES"}
_NEXT_STATUS = {"APPROVE": "APPROVED", "REJECT": "REJECTED", "REQUEST_CHANGES": "DRAFT"}
ASSESSMENT_SUBJECTS = {"CLAIM", "RATING"}
ASSESSMENT_DECISIONS = {"ACCEPT", "REJECT", "REQUEST_EVIDENCE"}


def decide(
    session: Session,
    identity: Identity,
    *,
    analysis_id: uuid.UUID,
    revision_id: uuid.UUID,
    decision: str,
    rationale: str,
) -> Hypothesis:
    """Approve, reject or request changes; author != reviewer, exact revision only."""
    if decision not in DECISIONS:
        raise ConflictError("Unknown decision")
    if "REVIEWER" not in identity.roles:
        raise ForbiddenError("Reviewer role required")

    analysis = session.get(Analysis, analysis_id)
    if analysis is None or analysis.customer_id not in identity.customer_ids:
        raise NotFoundError("Analysis not found")
    hypothesis = session.execute(
        select(Hypothesis).where(Hypothesis.analysis_id == analysis_id).with_for_update()
    ).scalar_one()
    if hypothesis.author_id == identity.user_id:
        raise ForbiddenError("The author cannot review their own hypothesis")
    if hypothesis.status != "UNDER_REVIEW":
        raise ConflictError(f"Hypothesis is {hypothesis.status}; not under review")
    if hypothesis.current_revision_id != revision_id:
        raise ConflictError("Stale revision: a newer revision exists")
    revision = session.get(HypothesisRevision, revision_id)
    if revision is None:
        raise ConflictError("Revision not found")
    if revision.author_id == identity.user_id:
        raise ForbiddenError("The author of the revision cannot review it")

    existing = session.execute(
        select(ReviewDecision.id).where(
            ReviewDecision.hypothesis_revision_id == revision_id
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("This revision already has a decision")

    session.add(
        ReviewDecision(
            id=uuid.uuid4(),
            hypothesis_id=hypothesis.id,
            hypothesis_revision_id=revision_id,
            reviewer_id=identity.user_id,
            decision=decision,
            rationale=rationale,
        )
    )
    hypothesis.status = _NEXT_STATUS[decision]
    session.flush()
    record(
        session,
        actor_id=identity.user_id,
        action=f"hypothesis.review.{decision.lower()}",
        object_type="hypothesis",
        object_id=hypothesis.id,
        customer_id=hypothesis.customer_id,
        revision_id=revision_id,
        payload={
            "analysis_id": str(analysis_id),
            "revision_no": revision.revision_no,
            "decision": decision,
        },
    )
    return hypothesis


def queue(session: Session) -> list[dict[str, object]]:
    """Submitted revisions visible to the reviewer scope."""
    rows = session.execute(
        select(Hypothesis, HypothesisRevision, Analysis)
        .join(HypothesisRevision, HypothesisRevision.id == Hypothesis.current_revision_id)
        .join(Analysis, Analysis.id == Hypothesis.analysis_id)
        .where(Hypothesis.status == "UNDER_REVIEW")
        .order_by(HypothesisRevision.created_at)
    ).all()
    return [
        {
            "analysis_id": analysis.id,
            "hypothesis_id": hypothesis.id,
            "revision_id": revision.id,
            "revision_no": revision.revision_no,
            "statement": revision.statement,
            "rationale": revision.rationale,
            "content_digest": revision.content_digest,
            "customer_id": hypothesis.customer_id,
            "report_id": analysis.report_id,
            "author_id": hypothesis.author_id,
            "submitted_at": revision.created_at,
        }
        for hypothesis, revision, analysis in rows
    ]


def decide_assessment(
    session: Session,
    identity: Identity,
    *,
    subject_type: str,
    subject_id: uuid.UUID,
    decision: str,
    rationale: str,
) -> assessment_schemas.AssessmentReviewOut:
    """Append one review decision for a claim or rating revision.

    The author is read from the definer projection, never from the scoped audit
    read: shared claim/rating audit rows have no customer id. An advisory lock on
    `(subject_type, subject_id)` serialises concurrent decisions; the unique
    constraint `(subject_type, subject_id)` is the last barrier and is mapped to
    409. The table is append-only, so an approval is never updated to inactive:
    `active` is derived from the head revision on read.
    """
    if subject_type not in ASSESSMENT_SUBJECTS:
        raise ConflictError("Unknown assessment subject")
    if decision not in ASSESSMENT_DECISIONS:
        raise ConflictError("Unknown assessment decision")
    if "REVIEWER" not in identity.roles:
        raise ForbiddenError("Reviewer role required")

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"{subject_type}:{subject_id}"},
    )
    state = assessment_service.subject_state(session, subject_type, subject_id)
    if not state.exists:
        raise ConflictError("Stale revision: the subject does not exist")
    if state.author_id is None:
        raise ForbiddenError("The author is unknown; review is denied")
    if state.author_id == identity.user_id:
        raise ForbiddenError("The author cannot review their own assessment")
    if not state.is_head:
        raise ConflictError("Stale revision: a newer revision exists")
    if assessment_service.review_row(session, subject_type, subject_id) is not None:
        raise ConflictError("This subject already has a decision")

    review_id = uuid.uuid4()
    created_at = datetime.now(UTC)
    try:
        session.execute(
            text(
                "INSERT INTO review.assessment_reviews ("
                "id, subject_type, subject_id, decision, from_state, "
                "reviewer_id, rationale, created_at) VALUES ("
                ":id, :subject_type, :subject_id, :decision, :from_state, "
                ":reviewer_id, :rationale, :created_at)"
            ),
            {
                "id": review_id,
                "subject_type": subject_type,
                "subject_id": subject_id,
                "decision": decision,
                "from_state": "PENDING",
                "reviewer_id": identity.user_id,
                "rationale": rationale,
                "created_at": created_at,
            },
        )
    except IntegrityError as exc:
        raise ConflictError("This subject already has a decision") from exc
    assessment_service.record_shared_event(
        session,
        actor_id=identity.user_id,
        action=f"ASSESSMENT_REVIEW_{decision}",
        object_type=subject_type.lower(),
        object_id=subject_id,
        payload={"decision": decision, "subject_type": subject_type},
    )
    return assessment_schemas.AssessmentReviewOut(
        id=review_id,
        subject_type=cast(assessment_schemas.AssessmentSubject, subject_type),
        subject_id=subject_id,
        decision=cast(assessment_schemas.ReviewDecision, decision),
        from_state="PENDING",
        reviewer_id=identity.user_id,
        rationale=rationale,
        active=decision == "ACCEPT",
        created_at=created_at,
    )
