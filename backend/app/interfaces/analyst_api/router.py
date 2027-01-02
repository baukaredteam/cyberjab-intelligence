"""Analyst API routes: thin handlers; policy and queries are bounded."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from app.core.errors import ConflictError, ErrorEnvelope, NotFoundError
from app.core.policy import require_customer_access
from app.interfaces.analyst_api.agent_routes import router as agent_router
from app.interfaces.analyst_api.assessment_routes import router as assessment_router
from app.interfaces.analyst_api.cloud_routes import router as cloud_router
from app.interfaces.analyst_api.copilot_routes import router as copilot_router
from app.interfaces.analyst_api.customer_routes import router as customer_router
from app.interfaces.analyst_api.deliverables_routes import (
    router as deliverables_router,
)
from app.interfaces.analyst_api.delivery_routes import router as delivery_router
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.interfaces.analyst_api.egress_routes import router as egress_router
from app.interfaces.analyst_api.export_routes import router as export_router
from app.interfaces.analyst_api.feed_routes import router as feed_router
from app.interfaces.analyst_api.harness_routes import enforce_harness_read_scope
from app.interfaces.analyst_api.harness_routes import (
    router as harness_router,
)
from app.interfaces.analyst_api.hunt_generation_routes import (
    router as hunt_generation_router,
)
from app.interfaces.analyst_api.hunt_routes import router as hunt_router
from app.interfaces.analyst_api.hunting_routes import router as hunting_router
from app.interfaces.analyst_api.intel_notification_routes import (
    router as intel_notification_router,
)
from app.interfaces.analyst_api.inventory_routes import router as inventory_router
from app.interfaces.analyst_api.match_presenter import match_detail as load_match_detail
from app.interfaces.analyst_api.memory_routes import router as memory_router
from app.interfaces.analyst_api.multiagent_routes import router as multiagent_router
from app.interfaces.analyst_api.onboarding_routes import router as onboarding_router
from app.interfaces.analyst_api.override_routes import router as override_router
from app.interfaces.analyst_api.pir_routes import router as pir_router
from app.interfaces.analyst_api.profile_import_routes import router as profile_import_router
from app.interfaces.analyst_api.reassessment_routes import router as reassessment_router
from app.interfaces.analyst_api.report_link_routes import router as report_link_router
from app.interfaces.analyst_api.schemas import (
    CustomerSummary,
    IntelligenceItem,
    MatchDetail,
    MeResponse,
)
from app.interfaces.analyst_api.search_routes import router as search_router
from app.modules.customers.approval_service import approved_revision
from app.modules.customers.models import Organization
from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    DigestStr,
    RelevanceAssessment,
    RunContextTrigger,
    Scope,
    TriggerRef,
    trigger_digest,
)
from app.modules.hunting.relevance_gate import gate_relevance
from app.modules.identity.scope import apply_identity_scope
from app.modules.relevance.engine import RULE_VERSION
from app.modules.relevance.service import relevance_input_for_profile

router = APIRouter(prefix="/api/analyst/v1", tags=["analyst"])
router.include_router(customer_router)
router.include_router(profile_import_router)
router.include_router(pir_router)
router.include_router(inventory_router)
router.include_router(reassessment_router)
router.include_router(override_router)
# The analysis routes stay mounted on their own router in main.py; only the
# assessment slice joins here, so the frozen contract gains its paths once.
router.include_router(assessment_router)
router.include_router(search_router)
router.include_router(memory_router)
router.include_router(hunting_router)
# These routers carry absolute customer paths and no prefix, so this router
# applies `/api/analyst/v1` exactly once. They stay additive: no operator path,
# verb or payload field enters the analyst contract here.
router.include_router(feed_router)
router.include_router(onboarding_router)
router.include_router(agent_router)
router.include_router(hunt_router)
# Registered before the {hypothesis_id} routes so "generate" is not read as an id.
router.include_router(hunt_generation_router)
# These routers carry absolute customer paths and no prefix, so the shared
# router applies `/api/analyst/v1` exactly once.
router.include_router(egress_router)
router.include_router(report_link_router)
router.include_router(cloud_router)
# Export and delivery modules already carry the absolute `/api/analyst/v1`
# prefix because their slice tests mount them on the app directly. Extending the
# route table registers them here without applying this router's prefix twice.
router.routes.extend(export_router.routes)
router.routes.extend(delivery_router.routes)
router.routes.extend(intel_notification_router.routes)
router.routes.extend(deliverables_router.routes)
router.include_router(harness_router)
router.include_router(copilot_router)
# The M15 multi-agent slice carries absolute customer paths and no prefix, so
# the shared router applies `/api/analyst/v1` exactly once. It stays additive:
# no operator path, verb or payload field enters the analyst contract here.
router.include_router(multiagent_router)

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


class RunContextDraft(BaseModel):
    """Server-computed pins for the S0 RUN_CONTEXT artifact of a report run."""

    model_config = ConfigDict(extra="forbid")

    trigger: RunContextTrigger
    reportId: uuid.UUID
    reportRevisionId: uuid.UUID
    reportDigest: DigestStr
    profileRevisionId: uuid.UUID
    profileDigest: DigestStr
    inventoryRevisionId: uuid.UUID
    inventoryDigest: DigestStr
    relevance: RelevanceAssessment
    scope: Scope
    stageSetVersion: str


@router.get(
    "/customers/{customer_id}/harness/report-run-context",
    response_model=RunContextDraft,
    responses=ERROR_RESPONSES,
)
def report_run_context(
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> RunContextDraft:
    """Compute S0 pins and relevance without writing a run or an artifact.

    The analyst still posts the returned pins as the S0 RUN_CONTEXT artifact;
    G0 recomputes the same authority server-side before accepting them.
    """
    apply_identity_scope(session, identity)
    enforce_harness_read_scope(request, identity, customer_id)
    row = (
        session.execute(
            text(
                "SELECT report_id, report_revision_id, affected_platforms, "
                "applicability, sectors, geography, content_digest "
                "FROM intelligence.authorized_latest_report(:report_id, :customer_ids) "
                "WHERE report_id = :report_id"
            ),
            {"report_id": report_id, "customer_ids": [customer_id]},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFoundError("Authorized report not found")
    profile = approved_revision(session, customer_id, "profile")
    inventory = approved_revision(session, customer_id, "inventory")
    if profile is None:
        raise ConflictError("Approved profile is required to start a run")
    if inventory is None:
        raise ConflictError("Approved inventory is required to start a run")
    relevance_input = relevance_input_for_profile(
        profile.content,
        platforms=tuple(str(item) for item in (row["affected_platforms"] or ())),
        applicability=row["applicability"],
        sectors=tuple(str(item) for item in (row["sectors"] or ())),
        geography=tuple(str(item) for item in (row["geography"] or ())),
        context_complete=True,
        inventory_approved=True,
        rule_version=RULE_VERSION,
    )
    gate_out = gate_relevance(customer_id, relevance_input)
    factors = tuple(
        sorted({f"{factor.factor}:{factor.state}" for factor in gate_out.factors})
    )
    trigger_ref = TriggerRef(
        reportId=row["report_id"],
        reportRevisionId=row["report_revision_id"],
        reportDigest=str(row["content_digest"]),
    )
    return RunContextDraft(
        trigger=RunContextTrigger(
            kind="REPORT_REVISION",
            ref=trigger_ref,
            triggerDigest=trigger_digest(trigger_ref),
        ),
        reportId=row["report_id"],
        reportRevisionId=row["report_revision_id"],
        reportDigest=str(row["content_digest"]),
        profileRevisionId=profile.id,
        profileDigest=profile.content_digest,
        inventoryRevisionId=inventory.id,
        inventoryDigest=inventory.content_digest,
        relevance=RelevanceAssessment(
            outcome=gate_out.outcome,
            ruleVersion=gate_out.ruleVersion,
            factors=factors,
        ),
        scope=Scope(),
        stageSetVersion=STAGE_SET_VERSION,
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
    return load_match_detail(
        session, customer_id=customer_id, report_id=report_id
    )
