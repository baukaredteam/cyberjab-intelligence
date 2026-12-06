"""Read models for a match and its immutable revision history (M2-05)."""

from __future__ import annotations

import uuid
from typing import Any, cast

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.interfaces.analyst_api.schemas import (
    FactorOut,
    MatchDetail,
    MatchRevisionOut,
    PreparedCard,
)
from app.modules.customers.models import Organization
from app.modules.relevance import override_service, reassessment_service
from app.modules.relevance.engine import (
    FactorResult,
    FactorState,
    Outcome,
    RelevanceResult,
)
from app.modules.relevance.models import Match, MatchRevision
from app.modules.relevance.prepared_card import prepare_card


def _factor_out(item: Any) -> FactorOut:
    return FactorOut(
        factor=item["factor"],
        state=cast(FactorState, item["state"]),
        evidence_field=item["evidence_field"],
        evidence_value=item["evidence_value"],
        explanation=item["explanation"],
    )


def _factors(session: Session, revision: MatchRevision) -> list[FactorOut]:
    rows = session.execute(
        text(
            "SELECT factor, state, evidence_field, evidence_value, explanation "
            "FROM relevance.match_reasons WHERE match_revision_id = :revision_id "
            "ORDER BY factor"
        ),
        {"revision_id": revision.id},
    ).mappings().all()
    items = rows or cast(list[dict[str, str]], revision.factors)
    return [_factor_out(item) for item in items]


def _revision(
    session: Session,
    *,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> MatchRevision:
    revision = session.execute(
        select(MatchRevision).where(
            MatchRevision.id == revision_id,
            MatchRevision.customer_id == customer_id,
            MatchRevision.report_id == report_id,
        )
    ).scalar_one_or_none()
    if revision is None:
        raise NotFoundError("No authorized match revision")
    return revision


def match_detail(
    session: Session,
    *,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    revision_id: uuid.UUID | None = None,
) -> MatchDetail:
    match = session.execute(
        select(Match).where(
            Match.customer_id == customer_id, Match.report_id == report_id
        )
    ).scalar_one_or_none()
    if match is None:
        raise NotFoundError("No authorized match")
    effective_id = match.effective_revision_id or match.current_revision_id
    if revision_id is None:
        if effective_id is None:
            raise NotFoundError("No authorized match")
        revision_id = effective_id
    revision = _revision(
        session,
        customer_id=customer_id,
        report_id=report_id,
        revision_id=revision_id,
    )
    head = reassessment_service.latest_revision(session, match.id)
    if head is None:
        raise NotFoundError("No authorized match")
    effective_no = (
        revision.revision_no
        if effective_id is None or effective_id == revision.id
        else session.execute(
            text(
                "SELECT revision_no FROM relevance.match_revisions WHERE id = :id"
            ),
            {"id": effective_id},
        ).scalar_one()
    )

    report_title = session.execute(
        text(
            "SELECT title FROM intelligence.authorized_report_feed() "
            "WHERE customer_id = :customer_id AND report_id = :report_id"
        ),
        {"customer_id": customer_id, "report_id": report_id},
    ).scalar_one_or_none()
    if report_title is None:
        raise NotFoundError("No authorized report")

    factors = _factors(session, revision)
    outcome = cast(Outcome, revision.outcome)
    result = RelevanceResult(
        outcome=outcome,
        factors=tuple(
            FactorResult(
                factor=factor.factor,
                state=factor.state,
                evidence_field=factor.evidence_field,
                evidence_value=factor.evidence_value,
                explanation=factor.explanation,
            )
            for factor in factors
        ),
        rationale=revision.rationale,
        rule_version=revision.rule_version,
    )
    organization = session.get(Organization, customer_id)
    card = prepare_card(
        organization=organization.name if organization else "the organization",
        report_title=report_title,
        result=result,
    )
    return MatchDetail(
        match_id=revision.match_id,
        revision_id=revision.id,
        revision_no=revision.revision_no,
        rule_version=revision.rule_version,
        outcome=outcome,
        rationale=revision.rationale,
        factors=factors,
        prepared_card=PreparedCard.model_validate(card),
        report_revision_id=revision.report_revision_id,
        profile_revision_id=revision.profile_revision_id,
        pir_revision_id=revision.pir_revision_id,
        inventory_revision_id=revision.inventory_revision_id,
        content_digest=revision.content_digest,
        actor=revision.actor,
        created_at=revision.created_at,
        reassessment_required=reassessment_service.requires_reassessment(
            session, customer_id, revision
        ),
        override_stale=override_service.override_is_stale(
            session, customer_id, revision.match_id
        ),
        head_revision_no=head.revision_no,
        effective_revision_no=effective_no,
    )


def revision_out(revision: MatchRevision, *, current_id: uuid.UUID | None) -> MatchRevisionOut:
    factors = [_factor_out(item) for item in cast(list[dict[str, str]], revision.factors)]
    return MatchRevisionOut(
        id=revision.id,
        match_id=revision.match_id,
        customer_id=revision.customer_id,
        report_id=revision.report_id,
        report_revision_id=revision.report_revision_id,
        profile_revision_id=revision.profile_revision_id,
        pir_revision_id=revision.pir_revision_id,
        inventory_revision_id=revision.inventory_revision_id,
        overrides_revision_id=revision.overrides_revision_id,
        revision_no=revision.revision_no,
        rule_version=revision.rule_version,
        outcome=cast(Outcome, revision.outcome),
        rationale=revision.rationale,
        factors=factors,
        content_digest=revision.content_digest,
        actor=revision.actor,
        created_at=revision.created_at,
        current=revision.id == current_id,
    )
