"""Analyst API routes (M1 subset). Thin routes; policy and queries are bounded."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.core.errors import ErrorEnvelope, NotFoundError
from app.core.policy import require_customer_access
from app.interfaces.analyst_api.customer_routes import router as customer_router
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.inventory_routes import router as inventory_router
from app.interfaces.analyst_api.pir_routes import router as pir_router
from app.interfaces.analyst_api.profile_import_routes import router as profile_import_router
from app.interfaces.analyst_api.schemas import (
    CustomerSummary,
    FactorOut,
    IntelligenceItem,
    MatchDetail,
    MeResponse,
    PreparedCard,
)
from app.modules.customers.models import Organization
from app.modules.relevance.engine import FactorResult, RelevanceResult
from app.modules.relevance.prepared_card import prepare_card

router = APIRouter(prefix="/api/analyst/v1", tags=["analyst"])
router.include_router(customer_router)
router.include_router(profile_import_router)
router.include_router(pir_router)
router.include_router(inventory_router)

MAX_QUERY_LENGTH = 200
MAX_PAGE_SIZE = 50

AUTH_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get(
    "/me",
    response_model=MeResponse,
    responses=AUTH_RESPONSES,
)
def me(identity: IdentityDep) -> MeResponse:
    return MeResponse(
        id=identity.user_id,
        email=identity.email,
        display_name=identity.display_name,
        roles=list(identity.roles),
        customer_ids=list(identity.customer_ids),
    )


@router.get(
    "/customers",
    response_model=list[CustomerSummary],
    responses=AUTH_RESPONSES,
)
def customers(identity: IdentityDep, session: SessionDep) -> list[CustomerSummary]:
    """Authorized organizations only; RLS filters again as defense in depth."""
    rows = session.query(Organization).filter(
        Organization.id.in_(identity.customer_ids)
    ).order_by(Organization.name).all()
    return [CustomerSummary(id=row.id, name=row.name, sector=row.sector) for row in rows]


def _feed(
    session: SessionDep,
    customer_id: uuid.UUID,
    outcome: str,
    q: str | None,
    limit: int,
    offset: int,
) -> list[IntelligenceItem]:
    params: dict[str, Any] = {
        "customer_id": customer_id,
        "outcome": outcome,
        "limit": limit,
        "offset": offset,
    }
    search = ""
    if q:
        params["q"] = f"%{_escape_like(q)}%"
        search = "AND (title ILIKE :q ESCAPE '\\' OR summary ILIKE :q ESCAPE '\\')"
    rows = session.execute(
        text(
            "SELECT customer_id, report_id, title, summary, outcome "
            "FROM intelligence.authorized_report_feed() "
            "WHERE customer_id = :customer_id AND outcome = :outcome "
            f"{search} ORDER BY title, report_id LIMIT :limit OFFSET :offset"
        ),
        params,
    ).mappings()
    return [
        IntelligenceItem(
            customer_id=row["customer_id"],
            report_id=row["report_id"],
            title=row["title"],
            summary=row["summary"],
            outcome=row["outcome"],
        )
        for row in rows
    ]


@router.get(
    "/intelligence",
    response_model=list[IntelligenceItem],
    responses=ERROR_RESPONSES,
)
def intelligence_feed(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=MAX_QUERY_LENGTH)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IntelligenceItem]:
    """Main feed: MATCH only for the selected organization."""
    require_customer_access(identity, customer_id)
    return _feed(session, customer_id, "MATCH", q, limit, offset)


@router.get(
    "/intelligence/needs-context",
    response_model=list[IntelligenceItem],
    responses=ERROR_RESPONSES,
)
def needs_context(
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[IntelligenceItem]:
    require_customer_access(identity, customer_id)
    return _feed(session, customer_id, "UNKNOWN", None, limit, offset)


@router.get(
    "/intelligence/{report_id}",
    response_model=IntelligenceItem,
    responses=ERROR_RESPONSES,
)
def intelligence_detail(
    report_id: uuid.UUID,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> IntelligenceItem:
    require_customer_access(identity, customer_id)
    row = session.execute(
        text(
            "SELECT customer_id, report_id, title, summary, outcome "
            "FROM intelligence.authorized_report_feed() "
            "WHERE customer_id = :customer_id AND report_id = :report_id"
        ),
        {"customer_id": customer_id, "report_id": report_id},
    ).mappings().one_or_none()
    if row is None:
        raise NotFoundError("No authorized report")
    return IntelligenceItem(
        customer_id=row["customer_id"],
        report_id=row["report_id"],
        title=row["title"],
        summary=row["summary"],
        outcome=row["outcome"],
    )


@router.get(
    "/intelligence/{report_id}/matches/{customer_id}",
    response_model=MatchDetail,
    responses=ERROR_RESPONSES,
)
def match_detail(
    report_id: uuid.UUID,
    customer_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> MatchDetail:
    require_customer_access(identity, customer_id)
    row = session.execute(
        text(
            "SELECT m.id AS match_id, mr.id AS revision_id, mr.revision_no, "
            "mr.rule_version, mr.outcome, mr.rationale, mr.factors "
            "FROM relevance.matches m "
            "JOIN relevance.match_revisions mr ON mr.id = m.current_revision_id "
            "WHERE m.customer_id = :customer_id AND m.report_id = :report_id"
        ),
        {"customer_id": customer_id, "report_id": report_id},
    ).mappings().one_or_none()
    if row is None:
        raise NotFoundError("No authorized match")
    report_title = session.execute(
        text(
            "SELECT title FROM intelligence.authorized_report_feed() "
            "WHERE customer_id = :customer_id AND report_id = :report_id"
        ),
        {"customer_id": customer_id, "report_id": report_id},
    ).scalar_one_or_none()
    if report_title is None:
        raise NotFoundError("No authorized report")

    reasons = session.execute(
        text(
            "SELECT factor, state, evidence_field, evidence_value, explanation "
            "FROM relevance.match_reasons WHERE match_revision_id = :revision_id "
            "ORDER BY factor"
        ),
        {"revision_id": row["revision_id"]},
    ).mappings().all()
    factors = [
        FactorOut(
            factor=reason["factor"],
            state=reason["state"],
            evidence_field=reason["evidence_field"],
            evidence_value=reason["evidence_value"],
            explanation=reason["explanation"],
        )
        for reason in reasons
    ]
    organization = session.get(Organization, customer_id)
    result = RelevanceResult(
        outcome=row["outcome"],
        factors=tuple(
            FactorResult(
                factor=f.factor,
                state=f.state,
                evidence_field=f.evidence_field,
                evidence_value=f.evidence_value,
                explanation=f.explanation,
            )
            for f in factors
        ),
        rationale=row["rationale"],
        rule_version=row["rule_version"],
    )
    card = prepare_card(
        organization=organization.name if organization else "the organization",
        report_title=report_title,
        result=result,
    )
    return MatchDetail(
        match_id=row["match_id"],
        revision_id=row["revision_id"],
        revision_no=row["revision_no"],
        rule_version=row["rule_version"],
        outcome=row["outcome"],
        rationale=row["rationale"],
        factors=factors,
        prepared_card=PreparedCard.model_validate(card),
    )
