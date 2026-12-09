"""Environment-aware hypothesis generation (M6-R4-C).

A generation run is built from exactly three inputs: the synthetic technique
context from the mock intelligence port, the fields available in the current
declaration revision, and a mandatory discriminator. Code, not the model,
validates the discriminator and the declared log sources, treats an exact
content+discriminator repeat as idempotent while a content repeat under a
different discriminator is a conflict, caps a run at three proposals and always
records a reason.

A proposal is written only as `PROPOSED`. A human decision is an append-only
`governance.audit_events` row and the effective status is derived from it, so an
immutable proposal row is never updated and the author can never approve their
own proposal. The environment result is consumed through a structural protocol,
so this module does not import the parallel M6-R4-B implementation.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.policy import require_role
from app.integrations.mock_intel_port import IntelPort, MockIntelPort, ThreatSnippet
from app.modules.audit.models import AuditEvent
from app.modules.audit.service import record as record_audit
from app.modules.customers.environment import (
    DeclarationSummaryOut,
    get_declaration_summary,
    latest_declaration,
)

MAX_PROPOSALS_PER_RUN = 3
NEAR_DUPLICATE_THRESHOLD = 0.5
MAX_REASON = 2000

ProposalStatus = Literal["PROPOSED", "ACCEPTED", "REJECTED"]
GenerationRunStatus = Literal["requested", "generated", "paused", "failed"]
Decision = Literal["ACCEPT", "REJECT"]

ACCEPTED_ACTION = "HYPOTHESIS_PROPOSAL_ACCEPTED"
REJECTED_ACTION = "HYPOTHESIS_PROPOSAL_REJECTED"
PROPOSED_ACTION = "HYPOTHESIS_PROPOSED"
DENIED_ACTION = "HYPOTHESIS_PROPOSAL_REVIEW_DENIED"

_ACTION_STATUS: dict[str, ProposalStatus] = {
    ACCEPTED_ACTION: "ACCEPTED",
    REJECTED_ACTION: "REJECTED",
}


class EnvironmentGap(Protocol):
    """The structural shape of one named gap from the frozen M6-R4-B result."""

    kind: str
    name: str


class EnvironmentResult(Protocol):
    """The frozen structural result; the concrete B implementation is not imported."""

    status: str
    gaps: Sequence[EnvironmentGap]
    declarationDigest: str
    techniqueId: str


class EnvironmentResultPort(Protocol):
    """Frozen Protocol C codes against; B supplies the implementation in the join."""

    def evaluate(self, techniqueId: str, declarationDigest: str) -> EnvironmentResult: ...


class HypothesisDraftIn(BaseModel):
    """One draft proposed for a declaration; provider-shaped keys are refused."""

    model_config = ConfigDict(extra="forbid")

    declarationRevisionId: uuid.UUID | None = None
    techniqueId: str = Field(min_length=1, max_length=64)
    discriminator: str = Field(min_length=1, max_length=2000)
    title: str = Field(min_length=1, max_length=300)
    logSources: list[str] = Field(min_length=1, max_length=100)
    rationale: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def _bounded_and_non_blank(self) -> HypothesisDraftIn:
        if not normalize_discriminator(self.discriminator):
            raise ValueError("discriminator must not be blank")
        normalized_sources = [source.strip() for source in self.logSources]
        if any(not source for source in normalized_sources):
            raise ValueError("log sources must not be blank")
        if len(normalized_sources) != len(set(normalized_sources)):
            raise ValueError("log sources must be unique")
        if any(len(source) > 120 for source in normalized_sources):
            raise ValueError("a log source name exceeds the bounded length")
        self.logSources = normalized_sources
        return self


class HypothesisDraftOut(BaseModel):
    """The stored proposal plus its derived human-review status."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    declarationRevisionId: uuid.UUID
    declarationDigest: str
    techniqueId: str
    discriminator: str
    title: str
    logSources: list[str]
    rationale: str
    status: ProposalStatus
    contentDigest: str
    createdAt: datetime


class GenerationRunOut(BaseModel):
    """A run always exposes a non-empty reason, even with zero proposals."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    status: GenerationRunStatus
    reason: str
    techniqueId: str
    declarationRevisionId: uuid.UUID
    proposalIds: list[uuid.UUID]
    createdAt: datetime


class GenerationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run: GenerationRunOut
    proposals: list[HypothesisDraftOut]


class DecisionRequest(BaseModel):
    """A human decision; the reviewer is the authenticated identity."""

    model_config = ConfigDict(extra="forbid")

    expectedRevisionId: uuid.UUID
    decision: Decision
    reviewerId: uuid.UUID | None = None
    rationale: str = Field(default="", max_length=4000)


class DecisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposalId: uuid.UUID
    status: ProposalStatus
    decision: Decision
    reviewerId: uuid.UUID
    rationale: str
    auditId: uuid.UUID
    decidedAt: datetime


@dataclass(frozen=True)
class GenerationOutcome:
    run: GenerationRunOut
    proposals: list[HypothesisDraftOut]
    created: bool


@dataclass(frozen=True)
class ExistingProposal:
    """The dedup projection of one stored proposal."""

    id: uuid.UUID
    technique_id: str
    log_sources: tuple[str, ...]
    title_words: frozenset[str]
    content_digest: str
    discriminator_digest: str


@dataclass(frozen=True)
class CandidatePlan:
    accepted: tuple[HypothesisDraftIn, ...]
    duplicate_ids: tuple[uuid.UUID, ...]
    near_duplicate_ids: tuple[uuid.UUID, ...]
    content_conflict_ids: tuple[uuid.UUID, ...]
    batch_duplicates: int
    cap_truncated: int


class SelfReviewDenied(ForbiddenError):
    """The authenticated reviewer is the author of the proposal."""

    message = "The author cannot review their own proposal"


def normalize_discriminator(value: str) -> str:
    """Whitespace-normalized discriminator; blank after normalization is invalid."""
    return " ".join(value.split())


def normalized_title_words(title: str) -> tuple[str, ...]:
    """Case-folded word set used by the content dedup key."""
    return tuple(sorted(re.findall(r"\w+", title.casefold(), flags=re.UNICODE)))


def discriminator_digest(value: str) -> str:
    return hashlib.sha256(normalize_discriminator(value).encode("utf-8")).hexdigest()


def content_digest(
    *, technique_id: str, log_sources: Sequence[str], title: str
) -> str:
    """Stable key: technique + sorted log sources + normalized title words."""
    payload = json.dumps(
        {
            "technique": technique_id,
            "logSources": sorted({source for source in log_sources}),
            "titleWords": normalized_title_words(title),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_prompt(
    *,
    technique_id: str,
    discriminator: str,
    field_names: Sequence[str],
    intel: IntelPort,
) -> str:
    """Exactly three inputs: TTP context, declared fields, discriminator."""
    snippets: Sequence[ThreatSnippet] = intel.search_threats(technique_id)
    if not snippets:
        raise LookupError("no synthetic threat context is available")
    ttp = "\n".join(
        f"- {snippet.id} [{snippet.tacticTechnique}] "
        f"{' '.join(snippet.summary.split())}"
        for snippet in sorted(snippets, key=lambda item: item.id)
    )
    fields = "\n".join(sorted(set(field_names)))
    return (
        f"TTP:\n{ttp}\n\n"
        f"DECLARED FIELDS:\n{fields}\n\n"
        f"DISCRIMINATOR:\n{normalize_discriminator(discriminator)}"
    )


def plan_candidates(
    drafts: Sequence[HypothesisDraftIn],
    *,
    existing: Sequence[ExistingProposal],
) -> CandidatePlan:
    """Dedup by content, surface near-duplicates and cap a run at three.

    Only an exact content+discriminator repeat is idempotent. The same content
    under a different discriminator is a conflict, so a stored discriminator is
    never returned for a request that asked for another one.
    """
    accepted: list[HypothesisDraftIn] = []
    duplicate_ids: list[uuid.UUID] = []
    near_duplicate_ids: list[uuid.UUID] = []
    content_conflict_ids: list[uuid.UUID] = []
    batch_duplicates = 0
    cap_truncated = 0
    known: dict[str, list[ExistingProposal]] = {}
    for proposal in existing:
        known.setdefault(proposal.content_digest, []).append(proposal)
    seen_batch: set[str] = set()

    for draft in drafts:
        digest = content_digest(
            technique_id=draft.techniqueId,
            log_sources=draft.logSources,
            title=draft.title,
        )
        discriminator = discriminator_digest(draft.discriminator)
        matches = known.get(digest, [])
        exact = next(
            (
                proposal
                for proposal in matches
                if proposal.discriminator_digest == discriminator
            ),
            None,
        )
        if exact is not None:
            duplicate_ids.append(exact.id)
            continue
        if matches:
            content_conflict_ids.append(matches[0].id)
            continue
        if digest in seen_batch:
            batch_duplicates += 1
            continue
        for proposal in existing:
            if _is_near_duplicate(draft, proposal):
                near_duplicate_ids.append(proposal.id)
                break
        if len(accepted) >= MAX_PROPOSALS_PER_RUN:
            cap_truncated += 1
            continue
        accepted.append(draft)
        seen_batch.add(digest)

    return CandidatePlan(
        accepted=tuple(accepted),
        duplicate_ids=tuple(duplicate_ids),
        near_duplicate_ids=tuple(near_duplicate_ids),
        content_conflict_ids=tuple(content_conflict_ids),
        batch_duplicates=batch_duplicates,
        cap_truncated=cap_truncated,
    )


def _is_near_duplicate(draft: HypothesisDraftIn, proposal: ExistingProposal) -> bool:
    if proposal.technique_id != draft.techniqueId:
        return False
    if tuple(sorted(set(draft.logSources))) != proposal.log_sources:
        return False
    left = set(normalized_title_words(draft.title))
    right = set(proposal.title_words)
    if not left or not right:
        return False
    return len(left & right) / len(left | right) >= NEAR_DUPLICATE_THRESHOLD


def _require_customer(identity: Identity, customer_id: uuid.UUID) -> None:
    if customer_id not in set(identity.customer_ids):
        raise NotFoundError("Customer not found")


def _proposal_rows(
    session: Session, customer_id: uuid.UUID
) -> list[Mapping[str, Any]]:
    result = session.execute(
        text(
            "SELECT id, customer_id, declaration_revision_id, "
            "declaration_digest, technique_id, discriminator, "
            "discriminator_digest, title, log_sources, rationale, "
            "content_digest, status, created_at "
            "FROM m6.authorized_proposals(CAST(:customer_ids AS uuid[])) "
            "WHERE customer_id = :customer_id "
            "ORDER BY created_at, id"
        ),
        {"customer_ids": [str(customer_id)], "customer_id": customer_id},
    )
    return [cast(Mapping[str, Any], row) for row in result.mappings().all()]


def _proposal_row(
    session: Session, customer_id: uuid.UUID, proposal_id: uuid.UUID
) -> Mapping[str, Any] | None:
    for row in _proposal_rows(session, customer_id):
        if cast(uuid.UUID, row["id"]) == proposal_id:
            return row
    return None


def _existing(row: Mapping[str, Any]) -> ExistingProposal:
    title = str(row["title"])
    sources = cast(Sequence[str], row["log_sources"])
    return ExistingProposal(
        id=cast(uuid.UUID, row["id"]),
        technique_id=str(row["technique_id"]),
        log_sources=tuple(sorted(sources)),
        title_words=frozenset(normalized_title_words(title)),
        content_digest=str(row["content_digest"]),
        discriminator_digest=str(row["discriminator_digest"]),
    )


def _proposal_out(
    row: Mapping[str, Any], *, status: ProposalStatus = "PROPOSED"
) -> HypothesisDraftOut:
    return HypothesisDraftOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        declarationRevisionId=cast(uuid.UUID, row["declaration_revision_id"]),
        declarationDigest=str(row["declaration_digest"]),
        techniqueId=str(row["technique_id"]),
        discriminator=str(row["discriminator"]),
        title=str(row["title"]),
        logSources=list(cast(Sequence[str], row["log_sources"])),
        rationale=str(row["rationale"]),
        status=status,
        contentDigest=str(row["content_digest"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def _run_row(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> Mapping[str, Any] | None:
    result = session.execute(
        text(
            "SELECT id, customer_id, declaration_revision_id, "
            "declaration_digest, technique_id, discriminator_digest, status, "
            "reason, proposal_ids, created_at "
            "FROM m6.authorized_generation_runs(CAST(:customer_ids AS uuid[])) "
            "WHERE customer_id = :customer_id AND id = :id"
        ),
        {
            "customer_ids": [str(customer_id)],
            "customer_id": customer_id,
            "id": run_id,
        },
    )
    row = result.mappings().first()
    return cast(Mapping[str, Any], row) if row is not None else None


def _run_out(row: Mapping[str, Any]) -> GenerationRunOut:
    return GenerationRunOut(
        id=cast(uuid.UUID, row["id"]),
        status=cast(GenerationRunStatus, row["status"]),
        reason=str(row["reason"]),
        techniqueId=str(row["technique_id"]),
        declarationRevisionId=cast(uuid.UUID, row["declaration_revision_id"]),
        proposalIds=[
            item for item in cast(Sequence[uuid.UUID], row["proposal_ids"])
        ],
        createdAt=cast(datetime, row["created_at"]),
    )


def _insert_run(
    session: Session,
    *,
    customer_id: uuid.UUID,
    declaration_revision_id: uuid.UUID,
    declaration_digest: str,
    technique_id: str,
    discriminator_digest_value: str,
    status: GenerationRunStatus,
    reason: str,
    proposal_ids: Sequence[uuid.UUID],
) -> GenerationRunOut:
    run_id = uuid.uuid4()
    bounded_reason = " ".join(reason.split())[:MAX_REASON] or "no reason recorded"
    session.execute(
        text(
            "INSERT INTO m6.generation_runs ("
            "id, customer_id, declaration_revision_id, declaration_digest, "
            "technique_id, discriminator_digest, status, reason, proposal_ids) "
            "VALUES (:id, :customer_id, :declaration_revision_id, "
            ":declaration_digest, :technique_id, :discriminator_digest, "
            ":status, :reason, CAST(:proposal_ids AS uuid[]))"
        ),
        {
            "id": run_id,
            "customer_id": customer_id,
            "declaration_revision_id": declaration_revision_id,
            "declaration_digest": declaration_digest,
            "technique_id": technique_id,
            "discriminator_digest": discriminator_digest_value,
            "status": status,
            "reason": bounded_reason,
            "proposal_ids": [str(item) for item in proposal_ids],
        },
    )
    row = _run_row(session, customer_id, run_id)
    if row is None:
        raise RuntimeError("the generation run was not readable after insert")
    return _run_out(row)


def _resolve_declaration(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    revision_id: uuid.UUID | None,
) -> DeclarationSummaryOut:
    if revision_id is not None:
        return get_declaration_summary(
            session,
            customer_id=customer_id,
            revision_id=revision_id,
            allowed_customer_ids=list(identity.customer_ids),
        )
    summary = latest_declaration(
        session,
        customer_id=customer_id,
        allowed_customer_ids=list(identity.customer_ids),
    )
    if summary is None:
        raise NotFoundError("Declaration not found")
    return summary


def generate(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    draft: HypothesisDraftIn,
    environment: EnvironmentResultPort,
    intel: IntelPort | None = None,
) -> GenerationOutcome:
    """Validate, dedup and record one run; a proposal is always `PROPOSED`."""
    _require_customer(identity, customer_id)
    declaration = _resolve_declaration(
        session, identity, customer_id, draft.declarationRevisionId
    )

    discriminator = normalize_discriminator(draft.discriminator)
    if not discriminator:
        raise ValidationError("discriminator must not be blank")
    sources = sorted({source.strip() for source in draft.logSources})
    unknown = sorted(set(sources) - set(declaration.sourceNames))
    if unknown:
        raise ValidationError(
            "log sources are not declared: " + ", ".join(unknown)
        )

    digest = discriminator_digest(discriminator)
    result = environment.evaluate(draft.techniqueId, declaration.declarationDigest)
    if (
        result.techniqueId != draft.techniqueId
        or result.declarationDigest != declaration.declarationDigest
    ):
        run = _insert_run(
            session,
            customer_id=customer_id,
            declaration_revision_id=declaration.id,
            declaration_digest=declaration.declarationDigest,
            technique_id=draft.techniqueId,
            discriminator_digest_value=digest,
            status="failed",
            reason="ENVIRONMENT_RESULT_MISMATCH",
            proposal_ids=[],
        )
        return GenerationOutcome(run=run, proposals=[], created=False)

    if result.status == "BLOCKED_TELEMETRY":
        gaps = ", ".join(
            f"{gap.kind}:{gap.name}"
            for gap in sorted(result.gaps, key=lambda item: (item.kind, item.name))
        )
        run = _insert_run(
            session,
            customer_id=customer_id,
            declaration_revision_id=declaration.id,
            declaration_digest=declaration.declarationDigest,
            technique_id=draft.techniqueId,
            discriminator_digest_value=digest,
            status="paused",
            reason=f"BLOCKED_TELEMETRY: {gaps or 'named gap'}",
            proposal_ids=[],
        )
        return GenerationOutcome(run=run, proposals=[], created=False)

    if result.status != "READY":
        run = _insert_run(
            session,
            customer_id=customer_id,
            declaration_revision_id=declaration.id,
            declaration_digest=declaration.declarationDigest,
            technique_id=draft.techniqueId,
            discriminator_digest_value=digest,
            status="failed",
            reason="ENVIRONMENT_STATUS_UNKNOWN",
            proposal_ids=[],
        )
        return GenerationOutcome(run=run, proposals=[], created=False)

    port: IntelPort = intel or MockIntelPort()
    try:
        build_prompt(
            technique_id=draft.techniqueId,
            discriminator=discriminator,
            field_names=declaration.fieldNames,
            intel=port,
        )
    except (LookupError, ValueError):
        run = _insert_run(
            session,
            customer_id=customer_id,
            declaration_revision_id=declaration.id,
            declaration_digest=declaration.declarationDigest,
            technique_id=draft.techniqueId,
            discriminator_digest_value=digest,
            status="failed",
            reason="NO_THREAT_CONTEXT",
            proposal_ids=[],
        )
        return GenerationOutcome(run=run, proposals=[], created=False)

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {
            "key": (
                f"m6-r4c:{customer_id}:{declaration.declarationDigest}:"
                f"{draft.techniqueId}:{digest}"
            )
        },
    )
    rows = _proposal_rows(session, customer_id)
    plan = plan_candidates(
        [draft],
        existing=[
            _existing(row)
            for row in rows
            if str(row["declaration_digest"]) == declaration.declarationDigest
        ],
    )
    if plan.content_conflict_ids:
        # The content key matches but the discriminator differs. Returning the
        # stored row would hand the caller someone else's discriminator, so the
        # request stays a conflict instead of an idempotent replay.
        raise ConflictError(
            message="Duplicate proposal content under a different discriminator"
        )
    if plan.duplicate_ids:
        # AC-04: an identical discriminator/content digest is idempotent; the
        # caller gets the stored proposal back with 200 instead of a conflict.
        duplicate_id = plan.duplicate_ids[0]
        duplicate_row = next(
            row for row in rows if cast(uuid.UUID, row["id"]) == duplicate_id
        )
        status = _decision_rows(session, customer_id, [duplicate_id]).get(
            duplicate_id, ("PROPOSED", None)
        )[0]
        run = _insert_run(
            session,
            customer_id=customer_id,
            declaration_revision_id=declaration.id,
            declaration_digest=declaration.declarationDigest,
            technique_id=draft.techniqueId,
            discriminator_digest_value=digest,
            status="generated",
            reason=f"idempotent duplicate of {duplicate_id}",
            proposal_ids=[duplicate_id],
        )
        return GenerationOutcome(
            run=run,
            proposals=[_proposal_out(duplicate_row, status=status)],
            created=False,
        )

    near_note = (
        f"; near-duplicate of {plan.near_duplicate_ids[0]}"
        if plan.near_duplicate_ids
        else ""
    )
    proposal_id = uuid.uuid4()
    stored_content_digest = content_digest(
        technique_id=draft.techniqueId,
        log_sources=sources,
        title=draft.title,
    )
    try:
        session.execute(
            text(
                "INSERT INTO m6.hypothesis_proposals ("
                "id, customer_id, declaration_revision_id, declaration_digest, "
                "technique_id, discriminator, discriminator_digest, title, "
                "log_sources, rationale, content_digest, status) VALUES ("
                ":id, :customer_id, :declaration_revision_id, :declaration_digest, "
                ":technique_id, :discriminator, :discriminator_digest, :title, "
                ":log_sources, :rationale, :content_digest, 'PROPOSED')"
            ),
            {
                "id": proposal_id,
                "customer_id": customer_id,
                "declaration_revision_id": declaration.id,
                "declaration_digest": declaration.declarationDigest,
                "technique_id": draft.techniqueId,
                "discriminator": discriminator,
                "discriminator_digest": digest,
                "title": " ".join(draft.title.split()),
                "log_sources": sources,
                "rationale": " ".join(draft.rationale.split()),
                "content_digest": stored_content_digest,
            },
        )
    except IntegrityError as exc:
        # The database exact key is the last barrier; a content-level variant
        # that reuses the same discriminator is still a conflict, never a 500.
        raise ConflictError(message="Duplicate proposal") from exc
    record_audit(
        session,
        actor_id=identity.user_id,
        action=PROPOSED_ACTION,
        object_type="hypothesis_proposal",
        object_id=proposal_id,
        customer_id=customer_id,
        payload={
            "declarationRevisionId": str(declaration.id),
            "declarationDigest": declaration.declarationDigest,
            "techniqueId": draft.techniqueId,
            "discriminatorDigest": digest,
            "contentDigest": stored_content_digest,
        },
    )
    run = _insert_run(
        session,
        customer_id=customer_id,
        declaration_revision_id=declaration.id,
        declaration_digest=declaration.declarationDigest,
        technique_id=draft.techniqueId,
        discriminator_digest_value=digest,
        status="generated",
        reason=f"generated 1 proposal{near_note}",
        proposal_ids=[proposal_id],
    )
    row = _proposal_row(session, customer_id, proposal_id)
    if row is None:
        raise RuntimeError("the hypothesis proposal was not readable after insert")
    return GenerationOutcome(
        run=run,
        proposals=[_proposal_out(row, status="PROPOSED")],
        created=True,
    )


def _decision_rows(
    session: Session, customer_id: uuid.UUID, object_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[ProposalStatus, datetime]]:
    if not object_ids:
        return {}
    result = session.execute(
        text(
            "SELECT id, object_id, action, occurred_at "
            "FROM governance.audit_events "
            "WHERE customer_id = :customer_id "
            "AND object_type = 'hypothesis_proposal' "
            "AND action IN (:accepted, :rejected) "
            "AND object_id = ANY(CAST(:object_ids AS uuid[])) "
            "ORDER BY occurred_at, id"
        ),
        {
            "customer_id": customer_id,
            "accepted": ACCEPTED_ACTION,
            "rejected": REJECTED_ACTION,
            "object_ids": [str(item) for item in object_ids],
        },
    )
    latest: dict[uuid.UUID, tuple[ProposalStatus, datetime]] = {}
    for row in result.mappings().all():
        status = _ACTION_STATUS.get(str(row["action"]))
        if status is not None:
            latest[cast(uuid.UUID, row["object_id"])] = (
                status,
                cast(datetime, row["occurred_at"]),
            )
    return latest


def list_proposals(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[HypothesisDraftOut]:
    _require_customer(identity, customer_id)
    rows = _proposal_rows(session, customer_id)
    decisions = _decision_rows(
        session, customer_id, [cast(uuid.UUID, row["id"]) for row in rows]
    )
    return [
        _proposal_out(
            row,
            status=decisions.get(cast(uuid.UUID, row["id"]), ("PROPOSED", None))[0],
        )
        for row in rows
    ]


def decide(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    proposal_id: uuid.UUID,
    request: DecisionRequest,
) -> DecisionOut:
    """Append one human decision under CAS; the immutable proposal is untouched."""
    require_role(identity, "REVIEWER")
    _require_customer(identity, customer_id)
    if request.reviewerId is not None and request.reviewerId != identity.user_id:
        raise ForbiddenError("Reviewer identity does not match the caller")
    row = _proposal_row(session, customer_id, proposal_id)
    if row is None:
        raise NotFoundError("Hypothesis proposal not found")
    if request.expectedRevisionId != proposal_id:
        raise ConflictError("Stale proposal revision")

    author = session.execute(
        text(
            "SELECT actor_id FROM governance.audit_events "
            "WHERE customer_id = :customer_id "
            "AND object_type = 'hypothesis_proposal' AND object_id = :object_id "
            "AND action = :action ORDER BY occurred_at, id LIMIT 1"
        ),
        {
            "customer_id": customer_id,
            "object_id": proposal_id,
            "action": PROPOSED_ACTION,
        },
    ).scalar_one_or_none()
    if author is None:
        raise ForbiddenError("The author is unknown; review is denied")
    if author == identity.user_id:
        raise SelfReviewDenied()

    if _decision_rows(session, customer_id, [proposal_id]):
        raise ConflictError("This proposal already has a decision")

    action = ACCEPTED_ACTION if request.decision == "ACCEPT" else REJECTED_ACTION
    event: AuditEvent = record_audit(
        session,
        actor_id=identity.user_id,
        action=action,
        object_type="hypothesis_proposal",
        object_id=proposal_id,
        customer_id=customer_id,
        payload={
            "decision": request.decision,
            "expectedRevisionId": str(request.expectedRevisionId),
            "rationale": request.rationale,
            "authorId": str(author),
            "techniqueId": str(row["technique_id"]),
            "declarationDigest": str(row["declaration_digest"]),
        },
    )
    decided_at = session.execute(
        text(
            "SELECT occurred_at FROM governance.audit_events WHERE id = :id"
        ),
        {"id": event.id},
    ).scalar_one()
    return DecisionOut(
        proposalId=proposal_id,
        status=_ACTION_STATUS[action],
        decision=request.decision,
        reviewerId=identity.user_id,
        rationale=request.rationale,
        auditId=event.id,
        decidedAt=cast(datetime, decided_at),
    )


__all__ = [
    "ACCEPTED_ACTION",
    "DENIED_ACTION",
    "MAX_PROPOSALS_PER_RUN",
    "PROPOSED_ACTION",
    "CandidatePlan",
    "DecisionOut",
    "DecisionRequest",
    "EnvironmentGap",
    "EnvironmentResult",
    "EnvironmentResultPort",
    "ExistingProposal",
    "GenerationOut",
    "GenerationOutcome",
    "GenerationRunOut",
    "GenerationRunStatus",
    "HypothesisDraftIn",
    "HypothesisDraftOut",
    "ProposalStatus",
    "SelfReviewDenied",
    "build_prompt",
    "content_digest",
    "decide",
    "discriminator_digest",
    "generate",
    "list_proposals",
    "normalize_discriminator",
    "normalized_title_words",
    "plan_candidates",
]
