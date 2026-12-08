"""Analysis workflow routes (M1-06a): start, edit with CAS, submit, history."""

from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter

from app.core.errors import ErrorEnvelope
from app.core.policy import require_customer_access
from app.interfaces.analyst_api.analysis_schemas import (
    AnalysisResponse,
    AnalysisStepOut,
    EditHypothesisRequest,
    HistoryEntry,
    HypothesisOut,
    HypothesisRevisionOut,
    ObservationOut,
    ObservationRequest,
    StartAnalysisRequest,
    SubmitHypothesisRequest,
    ValidationOutcomeRequest,
)
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.analysis import service
from app.modules.analysis.models import (
    HypothesisRevision,
    HypothesisStatus,
    ObservationResult,
)

router = APIRouter(prefix="/api/analyst/v1", tags=["analysis"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

# The two M4-C routes are hidden from the frozen contract until M4-E; this dict
# only drives their (not yet generated) documentation.
VALIDATION_RESPONSES: dict[int | str, dict[str, Any]] = {
    **RESPONSES,
    403: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
}


def _revision_out(revision: HypothesisRevision) -> HypothesisRevisionOut:
    return HypothesisRevisionOut(
        id=revision.id,
        revision_no=revision.revision_no,
        statement=revision.statement,
        rationale=revision.rationale,
        alternatives=revision.alternatives,
        criteria=revision.criteria,
        content_digest=revision.content_digest,
        author_id=revision.author_id,
        created_at=revision.created_at,
    )


def _detail(session: SessionDep, identity: IdentityDep, analysis_id: uuid.UUID) -> AnalysisResponse:
    data = service.analysis_detail(session, identity, analysis_id)
    analysis = data.analysis
    hypothesis = data.hypothesis
    revision = data.revision
    steps = data.steps
    return AnalysisResponse(
        id=analysis.id,
        customer_id=analysis.customer_id,
        report_id=analysis.report_id,
        title=analysis.title,
        match_revision_id=analysis.match_revision_id,
        profile_revision_id=analysis.profile_revision_id,
        created_at=analysis.created_at,
        hypothesis=HypothesisOut(
            id=hypothesis.id,
            status=cast(HypothesisStatus, hypothesis.status),
            validation_outcome=hypothesis.validation_outcome,
            current_revision=_revision_out(revision),
        ),
        steps=[
            AnalysisStepOut(step_no=step.step_no, title=step.title, status=step.status)
            for step in steps
        ],
    )


@router.post("/analyses", response_model=AnalysisResponse, responses=RESPONSES)
def start_analysis(
    body: StartAnalysisRequest, identity: IdentityDep, session: SessionDep
) -> AnalysisResponse:
    require_customer_access(identity, _customer_of_match(session, body.match_revision_id))
    started = service.start_analysis(
        session,
        identity,
        match_revision_id=body.match_revision_id,
        title=body.title,
        initial_statement=body.statement,
        initial_rationale=body.rationale,
    )
    return _detail(session, identity, started.analysis.id)


@router.get("/analyses/{analysis_id}", response_model=AnalysisResponse, responses=RESPONSES)
def get_analysis(
    analysis_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> AnalysisResponse:
    return _detail(session, identity, analysis_id)


@router.patch(
    "/analyses/{analysis_id}/hypothesis",
    response_model=AnalysisResponse,
    responses=RESPONSES,
)
def edit_hypothesis(
    analysis_id: uuid.UUID,
    body: EditHypothesisRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> AnalysisResponse:
    service.edit_hypothesis(
        session,
        identity,
        analysis_id=analysis_id,
        expected_revision=body.expected_revision,
        statement=body.statement,
        rationale=body.rationale,
        alternatives=body.alternatives,
        criteria=body.criteria,
    )
    return _detail(session, identity, analysis_id)


@router.post(
    "/analyses/{analysis_id}/submit",
    response_model=AnalysisResponse,
    responses=RESPONSES,
)
def submit_hypothesis(
    analysis_id: uuid.UUID,
    body: SubmitHypothesisRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> AnalysisResponse:
    service.submit_hypothesis(
        session, identity, analysis_id=analysis_id, expected_revision=body.expected_revision
    )
    return _detail(session, identity, analysis_id)


@router.get(
    "/analyses/{analysis_id}/history",
    response_model=list[HistoryEntry],
    responses=RESPONSES,
)
def get_history(
    analysis_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[HistoryEntry]:
    rows = service.history(session, identity, analysis_id)
    return [HistoryEntry.model_validate(row) for row in rows]


@router.post(
    "/analyses/{analysis_id}/observations",
    response_model=ObservationOut,
    status_code=201,
    responses=VALIDATION_RESPONSES,
    # M4-E mounts these paths in the frozen analyst contract and regenerates it.
    include_in_schema=False,
)
def record_observation(
    analysis_id: uuid.UUID,
    body: ObservationRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> ObservationOut:
    observation = service.record_observation(
        session,
        identity,
        analysis_id=analysis_id,
        hypothesis_revision_id=body.hypothesis_revision_id,
        customer_id=body.customer_id,
        claim_id=body.claim_id,
        scope=body.scope,
        period_start=body.period_start,
        period_end=body.period_end,
        method=body.method,
        result=body.result,
        limitations=body.limitations,
        verifier_id=body.verifier_id,
    )
    return ObservationOut(
        id=observation.id,
        hypothesis_revision_id=observation.hypothesis_revision_id,
        customer_id=observation.customer_id,
        claim_id=observation.claim_id,
        scope=observation.scope,
        period_start=observation.period_start,
        period_end=observation.period_end,
        method=observation.method,
        result=cast(ObservationResult, observation.result),
        limitations=observation.limitations,
        verifier_id=observation.verifier_id,
        created_at=observation.created_at,
    )


@router.post(
    "/analyses/{analysis_id}/validation-outcomes",
    response_model=HypothesisOut,
    status_code=201,
    responses=VALIDATION_RESPONSES,
    # M4-E mounts these paths in the frozen analyst contract and regenerates it.
    include_in_schema=False,
)
def record_validation_outcome(
    analysis_id: uuid.UUID,
    body: ValidationOutcomeRequest,
    identity: IdentityDep,
    session: SessionDep,
) -> HypothesisOut:
    service.record_validation_outcome(
        session,
        identity,
        analysis_id=analysis_id,
        hypothesis_revision_id=body.hypothesis_revision_id,
        customer_id=body.customer_id,
        observation_id=body.observation_id,
        outcome=body.outcome,
        rationale=body.rationale,
    )
    return _detail(session, identity, analysis_id).hypothesis


def _customer_of_match(session: SessionDep, match_revision_id: uuid.UUID) -> uuid.UUID:
    from app.modules.relevance.models import MatchRevision

    revision = session.get(MatchRevision, match_revision_id)
    if revision is None:
        from app.core.errors import NotFoundError

        raise NotFoundError("Match revision not found")
    return revision.customer_id
