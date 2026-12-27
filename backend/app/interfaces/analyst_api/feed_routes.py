"""Thin analyst routes for the M7-A feed and Admiralty triage.

The router carries absolute customer paths but no `/api/analyst/v1` prefix: the
join ticket registers it on the shared analyst router. Policy, idempotency and
the human gate live in `app.modules.intel`; these handlers only translate HTTP.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ErrorEnvelope, ServiceUnavailableError
from app.core.logging import get_correlation_id
from app.core.policy import require_customer_access, require_role
from app.integrations.admiralty_proposal_port import (
    AdmiraltyProposalPort,
    MockAdmiraltyProposalPort,
)
from app.integrations.mcp_source.egress_policy import EgressDisabledError
from app.integrations.mcp_source.live_adapter import SecretResolver
from app.integrations.threadlinqs_feed_port import ThreadlinqsFeedPort
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.intel import admiralty, feed_ingestion, live_fetch, report_import
from app.modules.intel.egress_policy import TransportFactory

router = APIRouter(tags=["feed"])

LIVE_ROLES = ("ANALYST",)
MAX_LIVE_TERMS = 32


class LiveFetchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    terms: list[str] = Field(min_length=1, max_length=MAX_LIVE_TERMS)


class LiveFetchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sourceId: uuid.UUID
    egressStatus: Literal["OK", "FAILED", "DENIED", "DISABLED"]
    auditId: uuid.UUID | None = None
    tool: str
    queryDigest: str | None = None
    attempts: int
    bytesOut: int
    bytesIn: int
    destinationHost: str
    failureReason: str | None = None
    stored: int
    duplicates: int
    tlpRestricted: int
    adapterError: bool

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

IMPORT_RESPONSES: dict[int | str, dict[str, Any]] = {
    **RESPONSES,
    200: {
        "model": report_import.ReportImportOut,
        "description": "Identical report already imported (created: false)",
    },
}


def get_feed_port(request: Request) -> ThreadlinqsFeedPort | None:
    """A configured port wins; otherwise the service builds the mock per source."""
    return cast(
        ThreadlinqsFeedPort | None,
        getattr(request.app.state, "threadlinqs_feed_port", None),
    )


def get_admiralty_port(request: Request) -> AdmiraltyProposalPort:
    configured = getattr(request.app.state, "admiralty_proposal_port", None)
    if configured is not None:
        return cast(AdmiraltyProposalPort, configured)
    return MockAdmiraltyProposalPort()


FeedPortDep = Annotated[ThreadlinqsFeedPort | None, Depends(get_feed_port)]
AdmiraltyPortDep = Annotated[AdmiraltyProposalPort, Depends(get_admiralty_port)]


def _record_self_review_denial(
    request: Request,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    proposal_id: uuid.UUID,
) -> None:
    """Persist the denial on its own connection; the request transaction rolls back."""
    engine = request.app.state.denial_engine
    if engine is None:
        return
    with Session(engine) as denial, denial.begin():
        denial.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(customer_id)},
        )
        denial.execute(
            text(
                "INSERT INTO governance.audit_events "
                "(id, actor_id, action, object_type, object_id, customer_id, "
                "correlation_id, payload) VALUES "
                "(:id, :actor_id, :action, 'feed_rating', :object_id, "
                ":customer_id, :correlation_id, CAST(:payload AS jsonb))"
            ),
            {
                "id": uuid.uuid4(),
                "actor_id": identity.user_id,
                "action": admiralty.DENIED_ACTION,
                "object_id": proposal_id,
                "customer_id": customer_id,
                "correlation_id": get_correlation_id() or "-",
                "payload": '{"reason": "author_is_reviewer"}',
            },
        )


@router.post(
    "/customers/{customer_id}/feed-sources",
    response_model=feed_ingestion.McpSourceConfigOut,
    status_code=201,
    responses=RESPONSES,
)
def create_feed_source(
    customer_id: uuid.UUID,
    body: feed_ingestion.McpSourceConfigIn,
    identity: IdentityDep,
    session: SessionDep,
) -> feed_ingestion.McpSourceConfigOut:
    out = feed_ingestion.create_source(
        session, identity, customer_id=customer_id, body=body
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/feed-sources",
    response_model=list[feed_ingestion.McpSourceConfigOut],
    responses=RESPONSES,
)
def list_feed_sources(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[feed_ingestion.McpSourceConfigOut]:
    return feed_ingestion.list_sources(session, identity, customer_id=customer_id)


@router.post(
    "/customers/{customer_id}/feed-sources/{source_id}/status",
    response_model=feed_ingestion.McpSourceConfigOut,
    responses=RESPONSES,
)
def set_feed_source_status(
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    body: feed_ingestion.McpSourceStatusIn,
    identity: IdentityDep,
    session: SessionDep,
) -> feed_ingestion.McpSourceConfigOut:
    out = feed_ingestion.update_source_status(
        session,
        identity,
        customer_id=customer_id,
        source_id=source_id,
        body=body,
    )
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/feed-sources/{source_id}/fetch",
    response_model=feed_ingestion.FeedSyncOut,
    responses=RESPONSES,
)
def fetch_feed_source(
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    feed_port: FeedPortDep,
) -> feed_ingestion.FeedSyncOut:
    out = feed_ingestion.fetch_source(
        session,
        identity,
        customer_id=customer_id,
        source_id=source_id,
        feed_port=feed_port,
    )
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/feed-sources/{source_id}/imports",
    response_model=report_import.ReportImportOut,
    status_code=201,
    responses=IMPORT_RESPONSES,
)
def import_feed_report(
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    body: report_import.ReportImportIn,
    response: Response,
    identity: IdentityDep,
    session: SessionDep,
) -> report_import.ReportImportOut:
    out, created = report_import.import_report(
        session,
        identity,
        customer_id=customer_id,
        source_id=source_id,
        body=body,
    )
    report_import.commit_import(session)
    if not created:
        response.status_code = 200
    return out


@router.post(
    "/customers/{customer_id}/feed-sources/{source_id}/fetch-live",
    response_model=LiveFetchOut,
    responses=RESPONSES,
)
def fetch_feed_source_live(
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    body: LiveFetchIn,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> LiveFetchOut:
    require_customer_access(identity, customer_id)
    require_role(identity, *LIVE_ROLES)
    enabled = bool(getattr(request.app.state, "threadlinqs_live_enabled", False))
    resolver = cast(
        SecretResolver | None,
        getattr(request.app.state, "vault_secret_resolver", None),
    )
    if not enabled or resolver is None:
        raise ServiceUnavailableError("live fetch is not enabled")
    factory = cast(
        TransportFactory | None,
        getattr(request.app.state, "egress_transport_factory", None),
    )
    try:
        result = live_fetch.fetch_source_live(
            session,
            identity,
            customer_id=customer_id,
            source_id=source_id,
            terms=body.terms,
            secret_resolver=resolver,
            transport_factory=factory,
        )
    except EgressDisabledError as exc:
        raise ServiceUnavailableError(str(exc)) from exc
    session.commit()
    outcome = result.outcome
    return LiveFetchOut(
        sourceId=source_id,
        egressStatus=(
            cast(Literal["OK", "FAILED", "DENIED", "DISABLED"], outcome.status)
            if outcome is not None
            else "DISABLED"
        ),
        auditId=uuid.UUID(result.auditId) if result.auditId is not None else None,
        tool=outcome.tool if outcome is not None else "",
        queryDigest=outcome.queryDigest if outcome is not None else None,
        attempts=result.attempts,
        bytesOut=outcome.bytesOut if outcome is not None else 0,
        bytesIn=outcome.bytesIn if outcome is not None else 0,
        destinationHost=outcome.destinationHost if outcome is not None else "",
        failureReason=outcome.failureReason if outcome is not None else None,
        stored=result.stored,
        duplicates=result.duplicates,
        tlpRestricted=result.rejectedTlp,
        adapterError=result.adapter_error,
    )


@router.get(
    "/customers/{customer_id}/feed-items",
    response_model=list[feed_ingestion.FeedItemOut],
    responses=RESPONSES,
)
def list_feed_items(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[feed_ingestion.FeedItemOut]:
    return feed_ingestion.list_items(session, identity, customer_id=customer_id)


@router.post(
    "/customers/{customer_id}/feed-proposals",
    response_model=list[admiralty.AdmiraltyProposalOut],
    status_code=201,
    responses=RESPONSES,
)
def propose_feed_ratings(
    customer_id: uuid.UUID,
    body: admiralty.AdmiraltyProposalIn,
    identity: IdentityDep,
    session: SessionDep,
    port: AdmiraltyPortDep,
) -> list[admiralty.AdmiraltyProposalOut]:
    out = admiralty.propose_ratings(
        session,
        identity,
        customer_id=customer_id,
        item_id=body.itemId,
        port=port,
    )
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/feed-proposals/{proposal_id}/decisions",
    response_model=admiralty.AdmiraltyRatingOut,
    status_code=201,
    responses=RESPONSES,
)
def decide_feed_rating(
    customer_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: admiralty.RatingDecisionRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> admiralty.AdmiraltyRatingOut:
    try:
        out = admiralty.decide(
            session,
            identity,
            customer_id=customer_id,
            proposal_id=proposal_id,
            request=body,
        )
    except admiralty.SelfReviewDenied:
        _record_self_review_denial(
            request,
            identity,
            customer_id=customer_id,
            proposal_id=proposal_id,
        )
        raise
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/feed-ratings",
    response_model=list[admiralty.AdmiraltyRatingOut],
    responses=RESPONSES,
)
def list_feed_ratings(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[admiralty.AdmiraltyRatingOut]:
    return admiralty.list_ratings(session, identity, customer_id=customer_id)
