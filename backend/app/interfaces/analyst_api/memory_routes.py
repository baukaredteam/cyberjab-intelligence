"""Relational memory API: accepted decisions and scope history (M5-D).

`POST /memory/records` is the human ACCEPT action: the reviewer accepts a
human-authored proposal bound to an exact revision. `GET /memory/history`
returns the caller's private records plus explicitly shared ones. The router is
mounted under `/api/analyst/v1` by the join ticket; this module keeps no prefix so
the shared router registers it once.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import Engine

from app.core.errors import ErrorEnvelope
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.memory import service as memory_service

router = APIRouter(tags=["memory"])

EpistemicClass = Literal[
    "SOURCE_ASSERTION", "HYPOTHESIS", "OBSERVATION", "DECISION", "UNKNOWN"
]
LinkType = Literal[
    "DERIVED_FROM", "SUPPORTS", "CONTRADICTS", "SUPERSEDES", "RELATES_TO"
]
EntityType = Literal["HYPOTHESIS", "CLAIM"]
Uncertainty = Literal["LOW", "MODERATE", "HIGH"]
RecordStatus = Literal["PROPOSED", "ACCEPTED", "REJECTED", "SUPERSEDED"]
RecordOutcome = Literal["KNOWN", "UNKNOWN"]

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


class EntityRefIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: EntityType
    id: uuid.UUID
    revisionId: uuid.UUID


class SourceRefIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity: EntityType
    revisionId: uuid.UUID
    digest: str = Field(min_length=8, max_length=64)


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: LinkType
    toId: uuid.UUID
    toRevisionId: uuid.UUID


class MemoryProposalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entityRef: EntityRefIn
    scopeKey: str = Field(min_length=1, max_length=120)
    epistemicClass: EpistemicClass
    sourceRefs: list[SourceRefIn] = Field(min_length=1, max_length=50)
    statement: str = Field(min_length=1, max_length=4000)
    uncertainty: Uncertainty
    rationale: str = Field(min_length=1, max_length=4000)
    expectedRevisionId: uuid.UUID
    links: list[LinkIn] = Field(default_factory=list, max_length=20)


class MemorySourceRefOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity: str
    revisionId: uuid.UUID
    digest: str


class LinkOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: LinkType
    toId: uuid.UUID
    toRevisionId: uuid.UUID
    toDigest: str


class MemoryRecordOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID | None
    scopeKey: str
    entityType: str
    entityId: uuid.UUID
    revisionId: uuid.UUID
    contentDigest: str
    epistemicClass: EpistemicClass
    status: RecordStatus
    statement: str
    uncertainty: Uncertainty
    rationale: str
    sourceRefs: list[MemorySourceRefOut]
    links: list[LinkOut]
    occurredAt: datetime
    retentionUntil: datetime
    needsContext: bool
    outcome: RecordOutcome
    unknownFactors: list[str]


def _proposal(body: MemoryProposalIn) -> memory_service.Proposal:
    return memory_service.Proposal(
        entity_ref=memory_service.EntityRef(
            type=body.entityRef.type,
            entity_id=body.entityRef.id,
            revision_id=body.entityRef.revisionId,
        ),
        scope_key=body.scopeKey,
        epistemic_class=body.epistemicClass,
        source_refs=tuple(
            memory_service.SourceRef(
                entity=source.entity,
                revision_id=source.revisionId,
                digest=source.digest,
            )
            for source in body.sourceRefs
        ),
        statement=body.statement,
        uncertainty=body.uncertainty,
        rationale=body.rationale,
        expected_revision_id=body.expectedRevisionId,
        links=tuple(
            memory_service.Link(
                type=link.type,
                to_id=link.toId,
                to_revision_id=link.toRevisionId,
            )
            for link in body.links
        ),
    )


def _out(view: memory_service.RecordView) -> MemoryRecordOut:
    return MemoryRecordOut(
        id=view.id,
        customerId=view.customer_id,
        scopeKey=view.scope_key,
        entityType=view.entity_type,
        entityId=view.entity_id,
        revisionId=view.revision_id,
        contentDigest=view.content_digest,
        epistemicClass=cast(EpistemicClass, view.epistemic_class),
        status=cast(RecordStatus, view.status),
        statement=view.statement,
        uncertainty=cast(Uncertainty, view.uncertainty),
        rationale=view.rationale,
        sourceRefs=[
            MemorySourceRefOut(
                entity=source.entity,
                revisionId=source.revision_id,
                digest=source.digest,
            )
            for source in view.source_refs
        ],
        links=[
            LinkOut(
                type=cast(LinkType, link.type),
                toId=link.to_id,
                toRevisionId=link.to_revision_id,
                toDigest=link.to_digest,
            )
            for link in view.links
        ],
        occurredAt=view.occurred_at,
        retentionUntil=view.retention_until,
        needsContext=view.needs_context,
        outcome=cast(RecordOutcome, view.outcome),
        unknownFactors=list(view.unknown_factors),
    )


@router.post(
    "/memory/records",
    response_model=MemoryRecordOut,
    responses=RESPONSES,
)
def create_memory_record(
    request: Request,
    body: MemoryProposalIn,
    identity: IdentityDep,
    session: SessionDep,
) -> MemoryRecordOut:
    denial_engine = cast(Engine | None, request.app.state.denial_engine)
    view = memory_service.accept(
        session,
        identity,
        _proposal(body),
        denial_engine=denial_engine,
    )
    out = _out(view)
    session.commit()
    return out


@router.get(
    "/memory/history",
    response_model=list[MemoryRecordOut],
    responses=RESPONSES,
)
def memory_history(
    identity: IdentityDep,
    session: SessionDep,
    scope: Annotated[str, Query(min_length=1, max_length=120)],
) -> list[MemoryRecordOut]:
    return [
        _out(view)
        for view in memory_service.history(session, identity, scope_key=scope)
    ]
