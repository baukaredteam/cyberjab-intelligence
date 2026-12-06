"""Explicit single-match reassessment bound to approved context (M2-05).

A reassessment is a new immutable system revision. Its content digest is the
key described by D-M2-07: report revision + approved profile + approved PIR +
approved inventory + rule version. The same key is a no-op; a stale CAS value
is a conflict. Nothing here rewrites an existing revision and nothing runs
implicitly after an approval. A human decision whose context key is unchanged
stays effective while the system revision becomes the new head (D-M2-05).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, NotFoundError
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record
from app.modules.customers import approval_service
from app.modules.customers.importing import canonical_digest
from app.modules.customers.inventory_models import InventoryRevision
from app.modules.customers.models import ProfileRevision
from app.modules.customers.pir_models import PirRevision
from app.modules.relevance.engine import (
    RULE_VERSION_V2,
    RelevanceInput,
    RelevanceResult,
    evaluate,
)
from app.modules.relevance.models import Match, MatchReason, MatchRevision

REASSESS_ACTION = "MATCH_REASSESS"
REASSESS_ROLES = ("ANALYST", "CUSTOMER_STEWARD", "REVIEWER")


@dataclass(frozen=True)
class ReassessmentOutcome:
    revision_id: uuid.UUID


@dataclass(frozen=True)
class Context:
    profile: ProfileRevision | None
    pir: PirRevision | None
    inventory: InventoryRevision | None

    @property
    def complete(self) -> bool:
        return (
            self.profile is not None
            and self.pir is not None
            and self.inventory is not None
        )


def _match_for_write(
    session: Session, identity: Identity, match_id: uuid.UUID
) -> Match:
    match = session.execute(
        select(Match).where(Match.id == match_id).with_for_update()
    ).scalar_one_or_none()
    if match is None:
        raise NotFoundError("Match not found")
    # A foreign tenant is indistinguishable from a missing match.
    require_customer_access(identity, match.customer_id)
    return match


def match_for_read(session: Session, identity: Identity, match_id: uuid.UUID) -> Match:
    match = session.execute(
        select(Match).where(Match.id == match_id)
    ).scalar_one_or_none()
    if match is None:
        raise NotFoundError("Match not found")
    require_customer_access(identity, match.customer_id)
    return match


def latest_revision(session: Session, match_id: uuid.UUID) -> MatchRevision | None:
    return session.execute(
        select(MatchRevision)
        .where(MatchRevision.match_id == match_id)
        .order_by(MatchRevision.revision_no.desc())
        .limit(1)
    ).scalar_one_or_none()


def list_match_revisions(
    session: Session, identity: Identity, match_id: uuid.UUID
) -> list[MatchRevision]:
    match = match_for_read(session, identity, match_id)
    return list(
        session.execute(
            select(MatchRevision)
            .where(MatchRevision.match_id == match.id)
            .order_by(MatchRevision.revision_no.desc())
        )
        .scalars()
        .all()
    )


def approved_context(session: Session, customer_id: uuid.UUID) -> Context:
    return Context(
        profile=cast(
            ProfileRevision | None,
            approval_service.approved_revision(session, customer_id, "profile"),
        ),
        pir=cast(
            PirRevision | None,
            approval_service.approved_revision(session, customer_id, "pir"),
        ),
        inventory=cast(
            InventoryRevision | None,
            approval_service.approved_revision(session, customer_id, "inventory"),
        ),
    )


def authorized_report_row(session: Session, report_id: uuid.UUID) -> dict[str, Any]:
    """Latest report revision the caller is authorized to see for this report."""
    row = session.execute(
        text(
            "SELECT report_id, report_revision_id, revision_no, title, summary, "
            "affected_platforms, applicability, sectors, geography, content_digest "
            "FROM intelligence.authorized_latest_report(:report_id)"
        ),
        {"report_id": report_id},
    ).mappings().one_or_none()
    if row is None:
        raise NotFoundError("No authorized report")
    return dict(row)


def latest_report_revision_id(
    session: Session, report_id: uuid.UUID
) -> uuid.UUID | None:
    row = session.execute(
        text(
            "SELECT report_revision_id "
            "FROM intelligence.authorized_latest_report(:report_id)"
        ),
        {"report_id": report_id},
    ).scalar_one_or_none()
    return cast(uuid.UUID | None, row)


def _factors_payload(result: RelevanceResult) -> list[dict[str, Any]]:
    return [
        {
            "factor": factor.factor,
            "state": factor.state,
            "evidence_field": factor.evidence_field,
            "evidence_value": factor.evidence_value,
            "explanation": factor.explanation,
        }
        for factor in result.factors
    ]


def context_key(
    *,
    report_revision_id: uuid.UUID,
    context: Context,
) -> dict[str, Any]:
    return {
        "report_revision_id": str(report_revision_id),
        "profile_revision_id": (
            str(context.profile.id) if context.profile is not None else None
        ),
        "pir_revision_id": str(context.pir.id) if context.pir is not None else None,
        "inventory_revision_id": (
            str(context.inventory.id) if context.inventory is not None else None
        ),
        "rule_version": RULE_VERSION_V2,
        "context_complete": context.complete,
    }


def _evaluate(feed: dict[str, Any], context: Context) -> RelevanceResult:
    content = context.profile.content if context.profile is not None else {}
    return evaluate(
        RelevanceInput(
            platforms=tuple(feed["affected_platforms"]),
            applicability=feed["applicability"],
            sectors=tuple(feed["sectors"] or ()),
            geography=tuple(feed["geography"] or ()),
            org_platforms=tuple(content.get("platforms") or ()),
            org_sector=content.get("sector"),
            org_geo=tuple(content.get("geo") or ()),
            context_complete=context.complete,
            inventory_approved=context.inventory is not None,
            rule_version=RULE_VERSION_V2,
        )
    )


def _preserved_human_revision(
    session: Session,
    match: Match,
    *,
    report_revision_id: uuid.UUID,
    context: Context,
) -> MatchRevision | None:
    """The effective human decision survives a reassessment on the same context.

    D-M2-05: a human decision stays effective while its input context is
    unchanged. A different key means the decision is stale and the fresh
    system revision takes over; the human row itself is never rewritten.
    """
    if match.effective_revision_id is None:
        return None
    effective = session.get(MatchRevision, match.effective_revision_id)
    if effective is None or effective.actor != "human":
        return None
    if (
        effective.report_revision_id == report_revision_id
        and effective.profile_revision_id
        == (context.profile.id if context.profile is not None else None)
        and effective.pir_revision_id
        == (context.pir.id if context.pir is not None else None)
        and effective.inventory_revision_id
        == (context.inventory.id if context.inventory is not None else None)
    ):
        return effective
    return None


def reassess(
    session: Session,
    identity: Identity,
    *,
    match_id: uuid.UUID,
    expected_revision: int,
) -> ReassessmentOutcome:
    """Append one v2 revision or return the current one for the same key."""
    match = _match_for_write(session, identity, match_id)
    require_role(identity, *REASSESS_ROLES)
    current = latest_revision(session, match.id)
    if current is None:
        raise ConflictError("Match has no revision to reassess", message="No revision")
    if expected_revision != current.revision_no:
        raise ConflictError("Stale revision: a newer revision exists")

    report = authorized_report_row(session, match.report_id)
    context = approved_context(session, match.customer_id)
    result = _evaluate(report, context)

    report_revision_id = cast(uuid.UUID, report["report_revision_id"])
    key = context_key(report_revision_id=report_revision_id, context=context)
    preserved = _preserved_human_revision(
        session, match, report_revision_id=report_revision_id, context=context
    )
    digest = canonical_digest(
        {
            **key,
            "outcome": result.outcome,
            "factors": _factors_payload(result),
            "report_revision_no": report["revision_no"],
            "report_content_digest": report["content_digest"],
        },
        allow_nan=False,
    )

    existing = session.execute(
        select(MatchRevision).where(
            MatchRevision.match_id == match.id,
            MatchRevision.content_digest == digest,
        )
    ).scalar_one_or_none()
    if existing is not None:
        # AC-41: the same key never mints a duplicate revision. An older match
        # is allowed to become effective again (context reverted); the head
        # number stays monotonic for CAS. A live human decision wins over the
        # system revision for the same context.
        effective_target = preserved.id if preserved is not None else existing.id
        if match.effective_revision_id != effective_target:
            effective_before = match.effective_revision_id
            match.effective_revision_id = effective_target
            session.flush()
            record(
                session,
                actor_id=identity.user_id,
                action=REASSESS_ACTION,
                object_type="match_revision",
                object_id=existing.id,
                customer_id=match.customer_id,
                revision_id=existing.id,
                payload={
                    "match_id": str(match.id),
                    "revision_no": existing.revision_no,
                    "content_digest": existing.content_digest,
                    "rule_version": RULE_VERSION_V2,
                    "context_complete": context.complete,
                    "no_op": True,
                    "effective_before": (
                        str(effective_before) if effective_before is not None else None
                    ),
                    "effective_after": str(effective_target),
                    "preserved_human_revision_id": (
                        str(preserved.id) if preserved is not None else None
                    ),
                    **{
                        key_name: value
                        for key_name, value in key.items()
                        if key_name.endswith("_revision_id")
                    },
                },
            )
        return ReassessmentOutcome(existing.id)

    revision_id = uuid.uuid4()
    session.add(
        MatchRevision(
            id=revision_id,
            match_id=match.id,
            customer_id=match.customer_id,
            report_id=match.report_id,
            report_revision_id=report_revision_id,
            profile_revision_id=context.profile.id if context.profile is not None else None,
            pir_revision_id=context.pir.id if context.pir is not None else None,
            inventory_revision_id=(
                context.inventory.id if context.inventory is not None else None
            ),
            revision_no=current.revision_no + 1,
            rule_version=RULE_VERSION_V2,
            outcome=result.outcome,
            rationale=result.rationale,
            factors=_factors_payload(result),
            content_digest=digest,
            actor="system",
        )
    )
    session.flush()
    for factor in result.factors:
        session.add(
            MatchReason(
                id=uuid.uuid4(),
                match_revision_id=revision_id,
                factor=factor.factor,
                state=factor.state,
                evidence_field=factor.evidence_field,
                evidence_value=factor.evidence_value,
                explanation=factor.explanation,
            )
        )
    match.current_revision_id = revision_id
    match.effective_revision_id = (
        preserved.id if preserved is not None else revision_id
    )
    session.flush()

    record(
        session,
        actor_id=identity.user_id,
        action=REASSESS_ACTION,
        object_type="match_revision",
        object_id=revision_id,
        customer_id=match.customer_id,
        revision_id=revision_id,
        payload={
            "match_id": str(match.id),
            "revision_no": current.revision_no + 1,
            "content_digest": digest,
            "rule_version": RULE_VERSION_V2,
            "context_complete": context.complete,
            "effective_after": str(match.effective_revision_id),
            "preserved_human_revision_id": (
                str(preserved.id) if preserved is not None else None
            ),
            **{
                key_name: value
                for key_name, value in key.items()
                if key_name.endswith("_revision_id")
            },
        },
    )
    return ReassessmentOutcome(revision_id)


def requires_reassessment(
    session: Session, customer_id: uuid.UUID, revision: MatchRevision
) -> bool:
    """True when the revision is v1, incomplete, or bound to older context.

    A human decision is stale only when the input context actually changed:
    an incomplete context is what the human confirmed, not a reason to ask
    for a system reassessment on its own.
    """
    if revision.rule_version != RULE_VERSION_V2:
        return True
    latest_report = latest_report_revision_id(session, revision.report_id)
    if latest_report is not None and latest_report != revision.report_revision_id:
        return True
    if revision.actor != "human" and (
        revision.profile_revision_id is None
        or revision.pir_revision_id is None
        or revision.inventory_revision_id is None
    ):
        # Any NULL id means that context type was not approved when this
        # system revision was created; absence must keep asking.
        return True
    return (
        revision.profile_revision_id
        != approval_service.approved_revision_id(session, customer_id, "profile")
        or revision.pir_revision_id
        != approval_service.approved_revision_id(session, customer_id, "pir")
        or revision.inventory_revision_id
        != approval_service.approved_revision_id(session, customer_id, "inventory")
    )
