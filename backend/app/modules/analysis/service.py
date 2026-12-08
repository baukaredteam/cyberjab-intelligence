"""Analysis service: start, CAS hypothesis edits and submit."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.modules.analysis.models import (
    Analysis,
    AnalysisStep,
    Hypothesis,
    HypothesisRevision,
    Observation,
    ObservationResult,
    ValidationOutcome,
)
from app.modules.audit.service import record
from app.modules.customers.importing import canonical_digest
from app.modules.relevance.models import MatchRevision
from app.modules.review.models import ReviewDecision

STEP_TITLES = ("Relevance review", "Hypothesis", "Limitations", "Independent review")

# P3-17 fixator: the validation path owns exactly these audit actions. The M4-C
# test asserts the set, so a new action cannot silently enter the lifecycle.
OBSERVATION_ACTIONS = frozenset({"observation.recorded"})
VALIDATION_ACTIONS = frozenset({"validation.outcome.recorded"})

# Validation is only meaningful after a human approval of the exact revision.
VALIDATABLE_STATUSES = frozenset(
    {"APPROVED", "OBSERVATION_SUPPORTED", "INSUFFICIENT_DATA"}
)
_OUTCOME_STATUS: dict[str, str] = {
    "OBSERVED": "OBSERVATION_SUPPORTED",
    "NOT_OBSERVED": "APPROVED",
    "INCONCLUSIVE": "INSUFFICIENT_DATA",
}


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


def _reviewed_revision(
    session: Session,
    hypothesis: Hypothesis,
    revision_id: uuid.UUID,
) -> HypothesisRevision:
    """The exact current revision must have passed human review.

    `OBSERVATION_SUPPORTED` and `INSUFFICIENT_DATA` are reachable only after
    this check, so a validation outcome can never precede an approval. The
    hypothesis row is already locked by the caller.
    """
    if hypothesis.current_revision_id != revision_id:
        raise ConflictError("Stale revision: a newer revision exists")
    revision = session.get(HypothesisRevision, revision_id)
    if revision is None or revision.hypothesis_id != hypothesis.id:
        raise ConflictError("Hypothesis revision not found")
    decision = session.execute(
        select(ReviewDecision.decision).where(
            ReviewDecision.hypothesis_revision_id == revision_id
        )
    ).scalar_one_or_none()
    if decision != "APPROVE":
        raise ConflictError("Hypothesis revision has not been approved")
    return revision


def _observation_facts(
    session: Session, observation_id: uuid.UUID
) -> dict[str, object]:
    row = session.execute(
        text(
            "SELECT id, hypothesis_revision_id, customer_id, result "
            "FROM analysis.observation_facts(:observation_id)"
        ),
        {"observation_id": observation_id},
    ).mappings().one_or_none()
    if row is None:
        raise NotFoundError("Observation not found")
    return dict(row)


def _check_observation_binding(
    facts: dict[str, object],
    *,
    hypothesis: Hypothesis,
    revision: HypothesisRevision,
) -> None:
    """A cited observation must belong to the same revision and customer.

    A mismatch is reported as 404, never as a distinguishable tenant error.
    """
    if (
        facts["hypothesis_revision_id"] != revision.id
        or facts["customer_id"] != hypothesis.customer_id
    ):
        raise NotFoundError("Observation not found")


def record_observation(
    session: Session,
    identity: Identity,
    *,
    analysis_id: uuid.UUID,
    hypothesis_revision_id: uuid.UUID,
    customer_id: uuid.UUID | None,
    claim_id: uuid.UUID | None,
    scope: str,
    period_start: date,
    period_end: date,
    method: str,
    result: ObservationResult,
    limitations: str | None,
    verifier_id: uuid.UUID,
) -> Observation:
    """Append one bounded observation to an approved hypothesis revision.

    Only the current revision can be observed. The verifier is the caller: a
    client cannot attribute an observation to another user. A supplied customer
    id must match the hypothesis tenant and is otherwise a plain 404.
    """
    hypothesis = _locked_hypothesis(session, analysis_id)
    if hypothesis.customer_id not in identity.customer_ids:
        raise NotFoundError("Analysis not found")
    if customer_id is not None and customer_id != hypothesis.customer_id:
        raise NotFoundError("Analysis not found")
    if verifier_id != identity.user_id:
        raise ForbiddenError("The verifier must be the caller")
    if hypothesis.status not in VALIDATABLE_STATUSES:
        raise ConflictError(
            f"Hypothesis is {hypothesis.status}; observations need an approved revision"
        )
    revision = _reviewed_revision(session, hypothesis, hypothesis_revision_id)
    if period_end < period_start:
        raise ValidationError("period_end must not precede period_start")
    if claim_id is not None:
        claim = session.execute(
            text(
                "SELECT 1 FROM assessment.authorized_claim_feed() WHERE id = :claim_id"
            ),
            {"claim_id": claim_id},
        ).first()
        if claim is None:
            raise NotFoundError("Claim not found")

    observation = Observation(
        id=uuid.uuid4(),
        hypothesis_revision_id=revision.id,
        customer_id=hypothesis.customer_id,
        claim_id=claim_id,
        scope=scope,
        period_start=period_start,
        period_end=period_end,
        method=method,
        result=result,
        limitations=limitations,
        verifier_id=identity.user_id,
        created_at=datetime.now(UTC),
    )
    session.add(observation)
    session.flush()
    record(
        session,
        actor_id=identity.user_id,
        action="observation.recorded",
        object_type="hypothesis",
        object_id=hypothesis.id,
        customer_id=hypothesis.customer_id,
        revision_id=revision.id,
        payload={
            "analysis_id": str(analysis_id),
            "revision_no": revision.revision_no,
            "observation_id": str(observation.id),
            "result": result,
        },
    )
    return observation


def record_validation_outcome(
    session: Session,
    identity: Identity,
    *,
    analysis_id: uuid.UUID,
    hypothesis_revision_id: uuid.UUID,
    customer_id: uuid.UUID | None,
    observation_id: uuid.UUID | None,
    outcome: ObservationResult,
    rationale: str,
) -> Hypothesis:
    """Append a validation outcome and project it onto the hypothesis.

    The outcome table is the source of truth; `hypotheses.validation_outcome`
    and `status` are derived projections of the latest outcome. `NOT_OBSERVED`
    keeps `APPROVED`, `OBSERVED` promotes only through an observation recorded
    as `OBSERVED` on the reviewed revision, and `INCONCLUSIVE` yields
    `INSUFFICIENT_DATA`. Neither immutable revisions nor review decisions are
    touched by this path.
    """
    hypothesis = _locked_hypothesis(session, analysis_id)
    if hypothesis.customer_id not in identity.customer_ids:
        raise NotFoundError("Analysis not found")
    if customer_id is not None and customer_id != hypothesis.customer_id:
        raise NotFoundError("Analysis not found")
    if hypothesis.status not in VALIDATABLE_STATUSES:
        raise ConflictError(
            f"Hypothesis is {hypothesis.status}; validation needs an approved revision"
        )
    revision = _reviewed_revision(session, hypothesis, hypothesis_revision_id)

    if outcome == "OBSERVED" and observation_id is None:
        raise ValidationError("OBSERVED requires a reviewed observation")
    if observation_id is not None:
        facts = _observation_facts(session, observation_id)
        _check_observation_binding(facts, hypothesis=hypothesis, revision=revision)
        if outcome == "OBSERVED" and facts["result"] != "OBSERVED":
            raise ValidationError(
                "OBSERVATION_SUPPORTED requires an observation recorded as OBSERVED"
            )

    validation = ValidationOutcome(
        id=uuid.uuid4(),
        hypothesis_revision_id=revision.id,
        customer_id=hypothesis.customer_id,
        observation_id=observation_id,
        outcome=outcome,
        rationale=rationale,
        recorded_by=identity.user_id,
        created_at=datetime.now(UTC),
    )
    session.add(validation)
    session.flush()

    hypothesis.validation_outcome = outcome
    hypothesis.status = _OUTCOME_STATUS[outcome]
    session.flush()
    record(
        session,
        actor_id=identity.user_id,
        action="validation.outcome.recorded",
        object_type="hypothesis",
        object_id=hypothesis.id,
        customer_id=hypothesis.customer_id,
        revision_id=revision.id,
        payload={
            "analysis_id": str(analysis_id),
            "revision_no": revision.revision_no,
            "validation_outcome_id": str(validation.id),
            "outcome": outcome,
            "status": hypothesis.status,
        },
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
