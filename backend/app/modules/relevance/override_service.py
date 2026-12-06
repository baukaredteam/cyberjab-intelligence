"""Human override of a match outcome as an immutable revision (M2-06, D-05).

A human decision is a new `match_revision` with `actor='human'`, a required
rationale and a self-link to the revision it replaces. It never rewrites the
system revision. The override is bound to the current approved context so a
fresh decision is not stale; a later context change makes it stale until the
human confirms again (D-M2-05).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import cast

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ValidationError
from app.core.policy import require_role
from app.modules.audit.service import record
from app.modules.customers import approval_service
from app.modules.customers.importing import canonical_digest
from app.modules.relevance.engine import RULE_VERSION_V2
from app.modules.relevance.models import MatchRevision
from app.modules.relevance.reassessment_service import (
    approved_context,
    authorized_report_row,
    context_key,
    latest_report_revision_id,
    latest_revision,
    match_for_write,
)

OVERRIDE_ACTION = "MATCH_OVERRIDE"
OVERRIDE_ROLES = ("ANALYST", "CUSTOMER_STEWARD", "REVIEWER")
OUTCOMES = frozenset({"MATCH", "NO_MATCH", "UNKNOWN"})


@dataclass(frozen=True)
class OverrideOutcome:
    revision_id: uuid.UUID


def latest_human_revision(
    session: Session, match_id: uuid.UUID
) -> MatchRevision | None:
    return session.execute(
        select(MatchRevision)
        .where(
            MatchRevision.match_id == match_id,
            MatchRevision.actor == "human",
        )
        .order_by(MatchRevision.revision_no.desc())
        .limit(1)
    ).scalar_one_or_none()


def revision_context_is_current(
    session: Session, customer_id: uuid.UUID, revision: MatchRevision
) -> bool:
    """True when the revision is bound to the still-current context.

    This is the exact binding comparison, without the v1/incomplete rules of
    `requires_reassessment`: a v1 revision on unchanged context stays
    overridable, while a v2 revision assessed on older context is stale.
    """
    latest_report = latest_report_revision_id(session, revision.report_id)
    if latest_report is not None and latest_report != revision.report_revision_id:
        return False
    return (
        revision.profile_revision_id
        == approval_service.approved_revision_id(session, customer_id, "profile")
        and revision.pir_revision_id
        == approval_service.approved_revision_id(session, customer_id, "pir")
        and revision.inventory_revision_id
        == approval_service.approved_revision_id(session, customer_id, "inventory")
    )


def override_is_stale(
    session: Session, customer_id: uuid.UUID, match_id: uuid.UUID
) -> bool:
    """True when the latest human decision was bound to older context.

    Mirrors the reassessment key: the latest authorized report revision and
    the still-active approved profile/PIR/inventory revisions. A missing
    approved revision compares equal to a NULL binding recorded by the human.
    """
    human = latest_human_revision(session, match_id)
    if human is None:
        return False
    return not revision_context_is_current(session, customer_id, human)


def override(
    session: Session,
    identity: Identity,
    *,
    match_id: uuid.UUID,
    expected_revision: int,
    outcome: str,
    rationale: str,
) -> OverrideOutcome:
    """Append one immutable human revision and make it effective."""
    match = match_for_write(session, identity, match_id)
    require_role(identity, *OVERRIDE_ROLES)
    if outcome not in OUTCOMES:
        raise ValidationError("Unknown outcome")
    decision = rationale.strip()
    if not decision:
        raise ValidationError("Rationale is required")

    current = latest_revision(session, match.id)
    if current is None:
        raise ConflictError("Match has no revision to override", message="No revision")
    if expected_revision != current.revision_no:
        raise ConflictError("Stale revision: a newer revision exists")

    # The human sees (and overrides) the effective revision. Its evidence is
    # only valid for the context it was assessed on; binding new context ids
    # to old factors would forge provenance (P2-1). Legacy v1 revisions keep
    # their old overridable behaviour because M2 approval context did not
    # exist when they were evaluated.
    effective = current
    if match.effective_revision_id is not None:
        candidate = session.get(MatchRevision, match.effective_revision_id)
        if candidate is not None and candidate.match_id == match.id:
            effective = candidate
    if effective.rule_version == RULE_VERSION_V2 and not revision_context_is_current(
        session, match.customer_id, effective
    ):
        raise ConflictError(
            "The effective revision was assessed on older context",
            message="Context changed; reassess before overriding",
        )

    report = authorized_report_row(session, match.report_id)
    context = approved_context(session, match.customer_id)
    report_revision_id = cast(uuid.UUID, report["report_revision_id"])
    key = context_key(report_revision_id=report_revision_id, context=context)
    digest = canonical_digest(
        {
            **key,
            "actor": "human",
            "outcome": outcome,
            "rationale": decision,
            "overrides_revision_id": str(effective.id),
        },
        allow_nan=False,
    )

    revision_id = uuid.uuid4()
    effective_before = match.effective_revision_id
    session.add(
        MatchRevision(
            id=revision_id,
            match_id=match.id,
            customer_id=match.customer_id,
            report_id=match.report_id,
            report_revision_id=report_revision_id,
            profile_revision_id=(
                context.profile.id if context.profile is not None else None
            ),
            pir_revision_id=context.pir.id if context.pir is not None else None,
            inventory_revision_id=(
                context.inventory.id if context.inventory is not None else None
            ),
            overrides_revision_id=effective.id,
            revision_no=current.revision_no + 1,
            rule_version=RULE_VERSION_V2,
            outcome=outcome,
            rationale=decision,
            # Evidence from the exact revision the human overrode, never from
            # a newer head bound to a different context.
            factors=list(effective.factors),
            content_digest=digest,
            actor="human",
        )
    )
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError as exc:
        raise ConflictError("Stale revision: a newer revision exists") from exc

    match.current_revision_id = revision_id
    match.effective_revision_id = revision_id
    session.flush()

    record(
        session,
        actor_id=identity.user_id,
        action=OVERRIDE_ACTION,
        object_type="match_revision",
        object_id=revision_id,
        customer_id=match.customer_id,
        revision_id=revision_id,
        payload={
            "match_id": str(match.id),
            "revision_no": current.revision_no + 1,
            "outcome": outcome,
            "rationale": decision,
            "content_digest": digest,
            "rule_version": RULE_VERSION_V2,
            "context_complete": context.complete,
            "overrides_revision_id": str(effective.id),
            "head_revision_no": current.revision_no,
            "effective_before": (
                str(effective_before) if effective_before is not None else None
            ),
            "effective_after": str(revision_id),
            **{
                key_name: value
                for key_name, value in key.items()
                if key_name.endswith("_revision_id")
            },
        },
    )
    return OverrideOutcome(revision_id)
