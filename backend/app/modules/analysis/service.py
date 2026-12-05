"""Analysis service: start, CAS hypothesis edits and submit."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.modules.analysis.models import (
    Analysis,
    AnalysisStep,
    Hypothesis,
    HypothesisRevision,
)
from app.modules.audit.service import record
from app.modules.customers.importing import canonical_digest
from app.modules.relevance.models import MatchRevision
from app.modules.review.models import ReviewDecision

STEP_TITLES = ("Relevance review", "Hypothesis", "Limitations", "Independent review")


@dataclass(frozen=True)
class StartedAnalysis:
    analysis: Analysis
    hypothesis: Hypothesis
    revision: HypothesisRevision


@dataclass(frozen=True)
class AnalysisDetail:
    analysis: Analysis
    hypothesis: Hypothesis
    revision: HypothesisRevision
    steps: list[AnalysisStep]


def _current_revision(session: Session, hypothesis: Hypothesis) -> HypothesisRevision:
    if hypothesis.current_revision_id is None:
        raise ConflictError("Hypothesis has no revision")
    revision = session.get(HypothesisRevision, hypothesis.current_revision_id)
    if revision is None:
        raise ConflictError("Hypothesis revision is missing")
    return revision


def start_analysis(
    session: Session,
    identity: Identity,
    *,
    match_revision_id: uuid.UUID,
    title: str,
    initial_statement: str,
    initial_rationale: str,
) -> StartedAnalysis:
    """Create analysis, steps, hypothesis and its first revision atomically.

    Customer, report and profile revision are derived from the match revision;
    none of them is accepted from the client.
    """
    match_revision = session.get(MatchRevision, match_revision_id)
    if match_revision is None or match_revision.customer_id not in identity.customer_ids:
        raise NotFoundError("Match revision not found in this customer scope")
    if match_revision.outcome != "MATCH":
        raise ConflictError(
            "Analysis can only start from a MATCH route; use the needs-context queue otherwise"
        )
    customer_id = match_revision.customer_id
    report_id = match_revision.report_id
    profile_revision_id = match_revision.profile_revision_id

    existing = session.execute(
        select(Analysis).where(
            Analysis.customer_id == customer_id,
            Analysis.report_id == report_id,
            Analysis.match_revision_id == match_revision_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        hypothesis = session.execute(
            select(Hypothesis).where(Hypothesis.analysis_id == existing.id)
        ).scalar_one()
        return StartedAnalysis(existing, hypothesis, _current_revision(session, hypothesis))

    analysis = Analysis(
        id=uuid.uuid4(),
        customer_id=customer_id,
        report_id=report_id,
        match_revision_id=match_revision_id,
        profile_revision_id=profile_revision_id,
        title=title,
        created_by=identity.user_id,
    )
    try:
        with session.begin_nested():
            session.add(analysis)
            session.flush()
    except IntegrityError:
        # A concurrent request created the same analysis first.
        existing = session.execute(
            select(Analysis).where(
                Analysis.customer_id == customer_id,
                Analysis.report_id == report_id,
                Analysis.match_revision_id == match_revision_id,
            )
        ).scalar_one()
        hypothesis = session.execute(
            select(Hypothesis).where(Hypothesis.analysis_id == existing.id)
        ).scalar_one()
        return StartedAnalysis(
            existing, hypothesis, _current_revision(session, hypothesis)
        )
    for index, step_title in enumerate(STEP_TITLES, start=1):
        session.add(
            AnalysisStep(
                id=uuid.uuid4(),
                analysis_id=analysis.id,
                step_no=index,
                title=step_title,
                status="DONE" if index < 4 else "PENDING",
            )
        )

    hypothesis = Hypothesis(
        id=uuid.uuid4(),
        analysis_id=analysis.id,
        customer_id=customer_id,
        author_id=identity.user_id,
        status="DRAFT",
    )
    session.add(hypothesis)
    session.flush()

    revision = _append_revision(
        session,
        hypothesis,
        identity,
        revision_no=1,
        statement=initial_statement,
        rationale=initial_rationale,
        alternatives="",
        criteria="",
    )
    hypothesis.current_revision_id = revision.id
    session.flush()

    record(
        session,
        actor_id=identity.user_id,
        action="analysis.started",
        object_type="analysis",
        object_id=analysis.id,
        customer_id=customer_id,
        revision_id=revision.id,
    )
    return StartedAnalysis(analysis, hypothesis, revision)


def _append_revision(
    session: Session,
    hypothesis: Hypothesis,
    identity: Identity,
    *,
    revision_no: int,
    statement: str,
    rationale: str,
    alternatives: str,
    criteria: str,
) -> HypothesisRevision:
    digest = canonical_digest(
        {
            "statement": statement,
            "rationale": rationale,
            "alternatives": alternatives,
            "criteria": criteria,
        }
    )
    revision = HypothesisRevision(
        id=uuid.uuid4(),
        hypothesis_id=hypothesis.id,
        customer_id=hypothesis.customer_id,
        revision_no=revision_no,
        statement=statement,
        rationale=rationale,
        alternatives=alternatives,
        criteria=criteria,
        content_digest=digest,
        author_id=identity.user_id,
    )
    session.add(revision)
    session.flush()
    return revision


def _locked_hypothesis(session: Session, analysis_id: uuid.UUID) -> Hypothesis:
    hypothesis = session.execute(
        select(Hypothesis).where(Hypothesis.analysis_id == analysis_id).with_for_update()
    ).scalar_one_or_none()
    if hypothesis is None:
        raise NotFoundError("Analysis not found")
    return hypothesis


def edit_hypothesis(
    session: Session,
    identity: Identity,
    *,
    analysis_id: uuid.UUID,
    expected_revision: int,
    statement: str,
    rationale: str,
    alternatives: str,
    criteria: str,
) -> HypothesisRevision:
    """Compare-and-swap: exactly one write wins for one expected revision."""
    hypothesis = _locked_hypothesis(session, analysis_id)
    if hypothesis.customer_id not in identity.customer_ids:
        raise NotFoundError("Analysis not found")
    if hypothesis.author_id != identity.user_id:
        raise ForbiddenError("Only the hypothesis author can edit it")
    if hypothesis.status != "DRAFT":
        raise ConflictError(f"Hypothesis is {hypothesis.status}; edits are not allowed")
    current = _current_revision(session, hypothesis)
    if current.revision_no != expected_revision:
        raise ConflictError(
            f"Stale revision: expected {expected_revision}, current {current.revision_no}"
        )
    new_digest = canonical_digest(
        {
            "statement": statement,
            "rationale": rationale,
            "alternatives": alternatives,
            "criteria": criteria,
        }
    )
    if new_digest == current.content_digest:
        return current

    revision = _append_revision(
        session,
        hypothesis,
        identity,
        revision_no=expected_revision + 1,
        statement=statement,
        rationale=rationale,
        alternatives=alternatives,
        criteria=criteria,
    )
    hypothesis.current_revision_id = revision.id
    session.flush()
    record(
        session,
        actor_id=identity.user_id,
        action="hypothesis.revised",
        object_type="hypothesis",
        object_id=hypothesis.id,
        customer_id=hypothesis.customer_id,
        revision_id=revision.id,
        payload={"analysis_id": str(hypothesis.analysis_id), "revision_no": revision.revision_no},
    )
    return revision


def submit_hypothesis(
    session: Session, identity: Identity, *, analysis_id: uuid.UUID, expected_revision: int
) -> Hypothesis:
    hypothesis = _locked_hypothesis(session, analysis_id)
    if hypothesis.customer_id not in identity.customer_ids:
        raise NotFoundError("Analysis not found")
    if hypothesis.author_id != identity.user_id:
        raise ForbiddenError("Only the hypothesis author can submit it")
    if hypothesis.status != "DRAFT":
        raise ConflictError(f"Hypothesis is {hypothesis.status}; cannot submit")
    current = _current_revision(session, hypothesis)
    if current.revision_no != expected_revision:
        raise ConflictError(
            f"Stale revision: expected {expected_revision}, current {current.revision_no}"
        )
    decided = session.execute(
        select(ReviewDecision.id).where(
            ReviewDecision.hypothesis_revision_id == current.id
        )
    ).scalar_one_or_none()
    if decided is not None:
        raise ConflictError("This revision already has a review decision; create a new revision")
    hypothesis.status = "UNDER_REVIEW"
    session.flush()
    record(
        session,
        actor_id=identity.user_id,
        action="hypothesis.submitted",
        object_type="hypothesis",
        object_id=hypothesis.id,
        customer_id=hypothesis.customer_id,
        revision_id=current.id,
        payload={"analysis_id": str(hypothesis.analysis_id), "revision_no": current.revision_no},
    )
    return hypothesis


def analysis_detail(
    session: Session, identity: Identity, analysis_id: uuid.UUID
) -> AnalysisDetail:
    analysis = session.get(Analysis, analysis_id)
    if analysis is None or analysis.customer_id not in identity.customer_ids:
        raise NotFoundError("Analysis not found")
    hypothesis = session.execute(
        select(Hypothesis).where(Hypothesis.analysis_id == analysis_id)
    ).scalar_one()
    revision = _current_revision(session, hypothesis)
    steps = session.execute(
        select(AnalysisStep)
        .where(AnalysisStep.analysis_id == analysis_id)
        .order_by(AnalysisStep.step_no)
    ).scalars()
    return AnalysisDetail(
        analysis=analysis,
        hypothesis=hypothesis,
        revision=revision,
        steps=list(steps),
    )


def history(
    session: Session, identity: Identity, analysis_id: uuid.UUID
) -> list[dict[str, object]]:
    analysis = session.get(Analysis, analysis_id)
    if analysis is None or analysis.customer_id not in identity.customer_ids:
        raise NotFoundError("Analysis not found")
    rows = session.execute(
        text(
            "SELECT e.id, e.occurred_at, e.action, e.object_type, e.object_id, "
            "e.revision_id, e.correlation_id, u.email AS actor_email "
            "FROM governance.audit_events e "
            "LEFT JOIN identity.users u ON u.id = e.actor_id "
            "WHERE e.object_id = :object_id OR e.payload ->> 'analysis_id' = :analysis_id "
            "ORDER BY e.occurred_at, e.id"
        ),
        {"object_id": str(analysis_id), "analysis_id": str(analysis_id)},
    ).mappings()
    return [dict(row) for row in rows]
